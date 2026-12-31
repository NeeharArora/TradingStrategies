"""Tests for the real-life check, practice trading and alerts. Synthetic prices and tmp folders only."""
import json

import numpy as np
import pandas as pd
import pytest

from lab import config, data, paper, reality, signals
from lab.strategy import Strategy

FEE = config.COST_BPS / 10_000


# ---------- helpers ----------

def daily(closes, start="2016-01-04", spread=0.002):
    closes = np.asarray(closes, float)
    index = pd.bdate_range(start, periods=len(closes), name="date")
    opens = np.concatenate([[closes[0]], closes[:-1]])
    return pd.DataFrame({"open": opens, "high": np.maximum(opens, closes) * (1 + spread), "low": np.minimum(opens, closes) * (1 - spread),
                         "close": closes, "volume": 1e6}, index=index)


def make(fn, params=None, id="fake", symbols=("AAA",), **meta):
    m = {"name": "Fake", "symbols": list(symbols), "interval": "1d", "intervals": ["1d", "5m"],
         "params": {k: {"default": v, "min": lo, "max": hi, "step": step, "label": k} for k, (v, lo, hi, step) in (params or {}).items()}, **meta}
    return Strategy(id, "preset", m, "", None, fn)


def frame(df, signal, stop=0.05, target=np.nan):
    return pd.DataFrame({"signal": np.asarray(signal), "stop_pct": stop, "target_pct": target}, index=df.index)


def wave(n=2600, period=40, size=0.15, noise=0.002, seed=1):
    t = np.arange(n)
    return daily(100 * np.exp(size * np.sin(2 * np.pi * t / period) + np.random.default_rng(seed).normal(0, noise, n)))


def random_walk(n=2600, seed=5):
    return daily(100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0, 0.01, n))))


def swing_generate(prices, params):
    """Follows the direction of the last few bars: plainly good on a smooth wave."""
    out = {}
    for s, df in prices.items():
        move = df.close - df.close.shift(params["look"])
        out[s] = frame(df, np.sign(move.fillna(0)).astype(int))
    return out


def noise_generate(prices, params):
    """A coin toss that depends only on the date, so it does not peek."""
    return {s: frame(df, [(hash((d.toordinal() // 5) * 2654435761 % 1000003) % 3) - 1 for d in df.index], 0.02) for s, df in prices.items()}


def cheat_generate(prices, params):
    return {s: frame(df, np.sign((df.close.shift(-2) - df.close).fillna(0)).astype(int)) for s, df in prices.items()}


SWING = make(swing_generate, {"look": (4, 2, 20, 1)})


@pytest.fixture
def market(monkeypatch):
    """Puts synthetic prices behind data.get_prices. market["AAA"] = frame."""
    prices = {}
    monkeypatch.setattr(data, "get_prices", lambda symbols, interval="1d", start=None, end=None, refresh=False:
                        {s: prices[s].copy() for s in ([symbols] if isinstance(symbols, str) else symbols)})
    return prices


def checks(result):
    json.dumps(result, allow_nan=False)
    assert result["passed"] == sum(c["status"] == "pass" for c in result["checks"]) and result["total"] == len(result["checks"])
    return {c["id"]: c for c in result["checks"]}


# ---------- the real-life check ----------

def test_good_strategy_passes(market):
    market["AAA"] = wave()
    r = reality.check_strategy(SWING)
    c = checks(r)
    assert r["verdict"] == "passed", r
    assert set(c) == {"holdout", "enough_trades", "fees", "nearby_settings", "steady", "beats_holding", "luck", "no_peeking"}
    assert all(c[k]["status"] == "pass" for k in ("holdout", "fees", "luck", "no_peeking", "nearby_settings"))
    assert "later data" in c["holdout"]["name"] and "never proof" in c["holdout"]["why"]
    assert all(x["summary"] and x["why"] and set(x) == {"id", "name", "status", "summary", "why"} for x in r["checks"])
    assert r["disclaimer"] and "not a promise" in r["headline"]


def test_later_part_is_the_last_30_percent_of_the_tested_window(market):
    market["AAA"] = wave()
    r = reality.check_strategy(SWING)
    tested = market["AAA"].index[market["AAA"].index >= market["AAA"].index[-1] - pd.DateOffset(years=config.TEST_YEARS)]
    assert abs((tested < r["split"]["date"]).mean() - 0.70) < 0.01


def test_noise_does_not_pass(market):
    market["AAA"] = random_walk()
    r = reality.check_strategy(make(noise_generate))
    c = checks(r)
    assert r["verdict"] in ("failed", "mixed") and c["no_peeking"]["status"] == "pass"
    assert c["luck"]["status"] != "pass" or c["fees"]["status"] != "pass"


def test_cheat_is_failed(market):
    market["AAA"] = random_walk()
    r = reality.check_strategy(make(cheat_generate))
    assert r["verdict"] == "failed" and checks(r)["no_peeking"]["status"] == "fail" and "cannot be trusted" in r["headline"]


def test_cheat_with_few_trades_is_still_failed(market):
    def rare(prices, params):
        out = cheat_generate(prices, params)
        return {s: f.assign(signal=f.signal.where(np.arange(len(f)) % 200 == 50, 0)) for s, f in out.items()}
    market["AAA"] = random_walk()
    r = reality.check_strategy(make(rare))
    assert checks(r)["enough_trades"]["status"] == "fail" and r["verdict"] == "failed"


def test_few_trades_is_not_enough_data(market):
    market["AAA"] = wave()
    r = reality.check_strategy(make(lambda p, _: {s: frame(d, (np.arange(len(d)) // 300) % 2) for s, d in p.items()}))
    assert r["verdict"] == "not_enough_data" and "Too few trades" in r["headline"]


def test_loss_on_later_data_is_failed(market):
    n = 2600
    prices = wave(n).close.to_numpy().copy()
    zigzag = np.where(np.arange(n) % 8 < 4, 0.02, -0.02)       # turns every 4 days: following the last 4 days always comes too late
    prices[1900:] = prices[1899] * np.exp(np.cumsum(zigzag))[: n - 1900]
    market["AAA"] = daily(prices)
    r = reality.check_strategy(SWING)
    assert r["split"]["after"]["metrics"]["total_return"] < 0
    assert r["verdict"] == "failed" and "did not hold up" in r["headline"] and checks(r)["holdout"]["status"] == "fail"


def test_user_strategy_holdout_is_labelled_held_back(market):
    market["AAA"] = wave()
    strategy = make(swing_generate, {"look": (4, 2, 20, 1)})
    strategy.kind = "user"
    c = checks(reality.check_strategy(strategy))["holdout"]
    assert "held-back" in c["name"] and "stops being held back" in c["why"]


def test_intraday_split_is_between_days_and_short_history_cannot_pass(market):
    days = pd.bdate_range("2026-10-01", periods=60)
    index = pd.DatetimeIndex([d + pd.Timedelta(minutes=570 + 5 * k) for d in days for k in range(78)], name="date")
    df = wave(len(index), size=0.05, noise=0.0002)
    market["AAA"] = df.set_axis(index)
    r = reality.check_strategy(SWING, interval="5m")
    c = checks(r)
    assert c["enough_trades"]["status"] == "warn" and r["verdict"] == "mixed"
    last, first = reality.split_window(index, "2026-10-01T09:30", index[-1], "5m")
    assert last.normalize() < first.normalize() and first.strftime("%H:%M") == "09:30" and last.strftime("%H:%M") == "15:55"


def test_nearby_settings_stay_inside_limits():
    meta = {"a": {"min": 2, "max": 11, "step": 1}, "b": {"min": 0.5, "max": 3.0, "step": 0.1}, "on": {}, "small": {"min": 1, "max": 9, "step": 1}}
    got = [p for _, p in reality.nearby_settings(meta, {"a": 10, "b": 2.0, "on": True, "small": 1})]
    assert sorted(p["a"] for p in got if p["a"] != 10) == [8, 11] and sorted(p["b"] for p in got if p["b"] != 2.0) == [1.6, 2.4]
    assert [p["small"] for p in got if p["small"] != 1] == [2] and all(p["on"] is True for p in got)
    many = {f"p{i}": 10 for i in range(20)}
    assert len(reality.nearby_settings({k: {"min": 1, "max": 50, "step": 1} for k in many}, many)) == reality.MAX_VARIATIONS


def test_when_time_runs_out_every_setting_was_still_moved_once(market, monkeypatch):
    params = {k: 10 for k in "abcdef"}
    got = reality.nearby_settings({k: {"min": 1, "max": 50, "step": 1} for k in params}, params)
    at_limits = {"a": 1, "b": 10, "c": 50}
    edge = reality.nearby_settings({k: {"min": 1, "max": 50, "step": 1} for k in at_limits}, at_limits)
    assert [[k for k in p if p[k] != at_limits[k]] for _, p in edge[:3]] == [["a"], ["b"], ["c"]]
    assert len(got) == 12 and {k for _, p in got[:6] for k in p if p[k] != 10} == set(params)
    market["AAA"] = wave()
    monkeypatch.setattr(reality, "TIME_BUDGET", 0)
    c = checks(reality.check_strategy(SWING))["nearby_settings"]
    assert c["status"] == "warn"


def test_luck_is_repeatable_and_sensible():
    def trades(xs):
        return [{"entry_time": f"2020-01-{i % 28 + 1:02d}T{i:04d}", "account_pct": x} for i, x in enumerate(xs)]
    rng = np.random.default_rng(0)
    good, none = trades(rng.normal(0.01, 0.01, 200)), trades(rng.normal(0, 0.01, 200) - 0.0005)
    assert reality.chance_of_no_edge(good) < 0.001 < 0.2 < reality.chance_of_no_edge(none)
    assert reality.chance_of_no_edge(none) == reality.chance_of_no_edge(none) and reality.chance_of_no_edge([]) is None


def test_one_trade_making_all_profit_fails_steady():
    dates = pd.bdate_range("2018-01-01", "2022-12-30")
    equity = np.where(np.arange(len(dates)) < 600, 1000.0, 1100.0)
    trades = [{"exit_time": "x", "reason": "signal", "pnl": p} for p in (120, -10, -10)]
    base = {"series": {"dates": [f"{d:%Y-%m-%d}" for d in dates], "equity": equity.tolist()}, "days": 1824, "trades": trades}
    c = reality.check_steady(base, "1d")
    assert c["status"] == "fail" and "one trade" in c["_worry"]


def test_stub_year_joins_its_neighbour():
    dates = pd.bdate_range("2016-12-20", "2026-12-18")
    series = {"dates": [f"{d:%Y-%m-%d}" for d in dates], "equity": np.linspace(1000, 2000, len(dates)).tolist()}
    periods, word = reality.period_profits(series, "1d", 3650)
    assert word == "years" and [p[0] for p in periods] == [str(y) for y in range(2017, 2027)]
    assert sum(p[1] for p in periods) == pytest.approx(1000)


# ---------- practice trading ----------

START = "2026-03-02"   # a Monday


@pytest.fixture
def desk(monkeypatch, tmp_path, market):
    """A practice desk with a clock, a scripted signal per bar and prices that can grow."""
    monkeypatch.setattr(config, "PAPER_DIR", tmp_path / "paper")

    class Desk:
        script = [0] * 10
        closes = [100.0] * 10
        stop = 0.05

        def bars(self, n):
            market["AAA"] = daily(self.closes[:n], START, spread=0.0)
            return market["AAA"].index

        def clock(self, text):
            monkeypatch.setattr(paper, "_now", lambda: pd.Timestamp(text).to_pydatetime())

    d = Desk()
    d.strategy = make(lambda p, _: {s: frame(df, d.script[:len(df)], d.stop) for s, df in p.items()})
    monkeypatch.setattr(paper, "load_strategy", lambda id: d.strategy)
    return d


def ok(view):
    json.dumps(view, allow_nan=False)
    s = view["series"]
    assert len(s["dates"]) == len(s["equity"]) == len(s["benchmark"]) >= 1 and view["next_action"]
    assert s["equity"][-1] == pytest.approx(view["equity"], abs=1e-3)
    return view


# bars: 0 Mon 03-02, 1 Tue, 2 Wed 03-04, 3 Thu 03-05, 4 Fri 03-06, 5 Mon 03-09 ...

def test_before_any_new_bar(desk):
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    v = ok(paper.start_paper(desk.strategy))
    assert v["equity"] == v["cash"] == config.INITIAL_CASH and v["return"] == 0 and v["trades"] == [] and "no new prices" in v["note"]
    assert v["started"] == "2026-03-04T19:00" and v["series"]["dates"] == ["2026-03-04"] and v["status"] == "active"


def test_old_position_is_ignored_until_the_signal_changes(desk):
    desk.script = [0, 1, 1, 1, 1, 0, 1, 1, 1, 1]
    desk.closes = [100, 100, 100, 110, 120, 130, 130, 130, 143, 143]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    id = paper.start_paper(desk.strategy)["id"]
    desk.bars(5)
    v = ok(paper.get_paper(id))
    assert v["trades"] == [] and v["equity"] == config.INITIAL_CASH and "already long" in v["next_action"]
    assert v["benchmark_return"] == pytest.approx(1.2 / (1 + FEE) - 1)      # holding does start at the first new open (100)
    index = desk.bars(10)
    v = ok(paper.get_paper(id))
    assert [t["entry_time"] for t in v["trades"]] == [f"{index[7]:%Y-%m-%d}"] and v["equity"] > config.INITIAL_CASH
    assert v["open_positions"][0]["symbol"] == "AAA"


def test_fresh_signal_on_the_last_bar_before_the_start_counts(desk):
    desk.script = [0, 0, 1, 1, 1, 1, 1, 1, 1, 1]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")          # after the close of bar 2, before the open of bar 3
    v = ok(paper.start_paper(desk.strategy))
    assert "says BUY" in v["next_action"] and v["trades"] == []
    index = desk.bars(4)
    v = ok(paper.get_paper(v["id"]))
    assert [t["entry_time"] for t in v["trades"]] == [f"{index[3]:%Y-%m-%d}"]


def test_start_in_the_middle_of_a_bar(desk):
    desk.script = [0, 0, 1, 1, 0, 1, 1, 1, 1, 1]
    desk.bars(3)
    desk.clock("2026-03-05 11:00")          # bar 3 is trading: the signal of bar 2 was filled at its open, before the start
    v = ok(paper.start_paper(desk.strategy))
    assert "already long" in v["next_action"] and signals.current_signals()["signals"][0]["action"] == "NONE"
    index = desk.bars(8)
    v = ok(paper.get_paper(v["id"]))
    assert [t["entry_time"] for t in v["trades"]] == [f"{index[6]:%Y-%m-%d}"]


def test_reversal_after_the_start_is_fresh(desk):
    desk.script = [0, 1, 1, 1, -1, -1, -1, -1, -1, -1]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    id = paper.start_paper(desk.strategy)["id"]
    index = desk.bars(7)
    v = ok(paper.get_paper(id))
    assert [(t["side"], t["entry_time"]) for t in v["trades"]] == [("short", f"{index[5]:%Y-%m-%d}")]


def test_stopped_account_is_frozen(desk):
    desk.script = [0, 0, 0, 1, 1, 1, 1, 1, 1, 1]
    desk.closes = [100, 100, 100, 100, 100, 104, 200, 300, 400, 500]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    id = paper.start_paper(desk.strategy)["id"]
    desk.bars(6)
    desk.clock("2026-03-09 19:00")
    stopped = ok(paper.stop_paper(id))
    assert stopped["status"] == "stopped" and stopped["equity"] > config.INITIAL_CASH and "valued at the last price" in stopped["note"]
    desk.bars(10)
    desk.clock("2026-03-30 19:00")
    assert paper.get_paper(id) == paper.stop_paper(id) == paper.list_paper()[0] == stopped
    assert signals.current_signals()["signals"] == []


@pytest.mark.parametrize("id", ["../x", "..\\x", "", "fake", "fake-20260304190000-abcdeg", "a/b-20260304190000-abcdef", None, 5,
                                "fake-20260304190000-abcdef\n", "fake-20260304190000-abcdef"])
def test_bad_ids_are_refused(desk, id):
    for action in (paper.get_paper, paper.stop_paper):
        with pytest.raises(KeyError):
            action(id)


def test_bad_input_is_refused(desk):
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    for bad in ({"cash": -5}, {"cash": float("nan")}, {"cash": "lots"}, {"interval": "1m"}, {"params": {"nope": 1}}):
        with pytest.raises(ValueError):
            paper.start_paper(desk.strategy, **bad)
    assert paper.list_paper() == []


def test_one_broken_account_does_not_hide_the_others(desk, monkeypatch):
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    paper.start_paper(desk.strategy)
    gone = make(desk.strategy._generate, id="gone")
    other = paper.start_paper(gone)["id"]

    def load(id):
        if id == "gone":
            raise KeyError(id)
        return desk.strategy
    monkeypatch.setattr(paper, "load_strategy", load)
    (config.PAPER_DIR / "damaged-20260304190000-abcdef.json").write_text("{", encoding="utf-8")
    views = {v["strategy_id"]: ok(v) if v["strategy_id"] == "fake" else v for v in paper.list_paper()}
    assert len(views) == 2 and "removed" in views["gone"]["note"]
    assert {s["strategy_id"] for s in signals.current_signals()["signals"]} == {"fake"}
    assert paper.stop_paper(other)["status"] == "stopped"
    assert not list(config.PAPER_DIR.glob("*.tmp"))


def test_next_bar_skips_exchange_holidays():
    def after(day):
        return f"{paper.next_bar(pd.Timestamp(day), '1d'):%Y-%m-%d}"
    assert after("2026-12-31") == "2027-01-04" and after("2026-04-02") == "2026-04-06" and after("2026-11-25") == "2026-11-27"
    assert after("2021-12-31") == "2022-01-03" and after("2026-10-09") == "2026-10-12"      # no Friday off, and Columbus Day is a trading day
    assert paper.next_bar(pd.Timestamp("2026-12-31 15:55"), "5m") == pd.Timestamp("2027-01-04 09:30")
    assert paper.next_bar(pd.Timestamp("2026-12-30 15:50"), "5m") == pd.Timestamp("2026-12-30 15:55")


def test_account_started_on_a_holiday(desk, market):
    desk.script = [0, 0, 1, 1]
    index = pd.DatetimeIndex(["2026-12-29", "2026-12-30", "2026-12-31", "2027-01-04"], name="date")
    full = daily([100.0] * 4, spread=0.0).set_axis(index)
    market["AAA"] = full.iloc[:3]
    desk.clock("2027-01-01 12:00")
    id = paper.start_paper(desk.strategy)["id"]
    row = only(signals.current_signals())
    assert row["action"] == "BUY" and "2027-01-04 09:30" in row["text"] and "passed" not in row["text"]
    market["AAA"] = full
    assert [t["entry_time"] for t in ok(paper.get_paper(id))["trades"]] == ["2027-01-04"]


# ---------- alerts ----------

def only(result):
    json.dumps(result, allow_nan=False)
    (row,) = result["signals"]
    assert "should" not in row["text"].lower()
    return row


@pytest.mark.parametrize("side, stop", [(1, 0.05), (-1, 0.05), (1, 0.02)])
def test_entry_alert_risks_one_percent(desk, side, stop):
    desk.script, desk.stop = [0, 0, side], stop
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    paper.start_paper(desk.strategy)
    row = only(signals.current_signals())
    word = "BUY" if side > 0 else "SHORT"
    assert row["action"] == word and row["is_new"] and row["time"] == "2026-03-04" and f"The strategy's rule says {word}" in row["text"]
    assert row["stop_price"] == pytest.approx(100 * (1 - side * stop))
    lost = row["suggested_shares"] * (abs(100 - row["stop_price"]) + FEE * (100 + row["stop_price"]))
    assert lost == pytest.approx(10.0) and row["suggested_shares"] * 100 <= config.INITIAL_CASH
    assert only(signals.current_signals())["id"] == row["id"]        # the same on every poll


def test_tight_stop_never_borrows(desk):
    desk.script, desk.stop = [0, 0, 1], 0.001
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    paper.start_paper(desk.strategy)
    assert only(signals.current_signals())["suggested_shares"] * 100 * (1 + FEE) <= config.INITIAL_CASH + 1e-6


def test_hold_then_close_then_nothing(desk):
    desk.script = [0, 0, 0, 1, 1, 0, 0, 0, 0, 0]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    paper.start_paper(desk.strategy)
    seen = []
    for n, day in ((4, "2026-03-05"), (5, "2026-03-06"), (6, "2026-03-09"), (7, "2026-03-10")):
        desk.bars(n)
        desk.clock(day + " 19:00")
        row = only(signals.current_signals())
        seen.append((row["action"], row["is_new"], row["time"]))
    assert seen == [("BUY", True, "2026-03-05"), ("HOLD", False, "2026-03-05"), ("CLOSE", True, "2026-03-09"), ("NONE", False, "2026-03-10")]


def test_after_a_stop_out_the_old_signal_is_not_repeated(desk):
    desk.script = [0, 0, 0, 1, 1, 1, 1, 1, 1, 1]
    desk.closes = [100, 100, 100, 100, 100, 80, 80, 80, 80, 80]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    id = paper.start_paper(desk.strategy)["id"]
    desk.bars(6)
    desk.clock("2026-03-09 19:00")
    row = only(signals.current_signals())
    assert row["action"] == "CLOSE" and "stop-loss was reached" in row["text"] and row["is_new"]
    desk.bars(7)
    desk.clock("2026-03-10 19:00")
    assert only(signals.current_signals())["action"] == "NONE" and paper.get_paper(id)["open_positions"] == []


def test_old_prices_are_not_news(desk):
    desk.script = [0, 0, 1]
    desk.bars(3)
    desk.clock("2026-03-04 19:00")
    paper.start_paper(desk.strategy)
    desk.clock("2026-03-20 19:00")
    assert not only(signals.current_signals())["is_new"]


def test_intraday_account_that_closes_every_day(desk, market):
    index = pd.DatetimeIndex([d + pd.Timedelta(minutes=570 + 5 * k) for d in pd.bdate_range("2026-03-02", periods=2) for k in range(78)], name="date")
    full = daily([100.0] * len(index), spread=0.0).set_axis(index)
    script = pd.Series(0, index=index)
    script["2026-03-03 10:00":] = 1
    strategy = make(lambda p, _: {s: frame(df, script[df.index], 0.02) for s, df in p.items()}, interval="5m", flat_at_close=True)
    desk.strategy = strategy
    market["AAA"] = full[:"2026-03-03 09:35"]
    desk.clock("2026-03-03 09:42")
    id = paper.start_paper(strategy)["id"]
    market["AAA"] = full[:"2026-03-03 11:00"]
    desk.clock("2026-03-03 11:05:30")
    v = ok(paper.get_paper(id))
    assert v["trades"][0]["entry_time"] == "2026-03-03T10:05" and v["trades"][0]["reason"] == "open"      # the day is not over yet
    assert only(signals.current_signals())["action"] == "HOLD"
    market["AAA"] = full
    desk.clock("2026-03-03 16:10")
    v = ok(paper.get_paper(id))
    assert v["trades"][0]["reason"] == "end of day" and v["open_positions"] == []
    row = only(signals.current_signals())
    assert row["action"] == "CLOSE" and "overnight" in row["text"]
