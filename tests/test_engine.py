"""Engine tests. Expected numbers are worked out by hand in the comments, not taken from the engine."""
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lab import config
from lab.engine import METRIC_INFO, backtest_strategy, compute_metrics, lookahead_check, run_backtest
from lab.strategy import Strategy

NAN = float("nan")
FREE = {"cost_bps": 0}


def bars(rows, start="2024-01-02", index=None):
    """rows of (open, high, low, close)."""
    index = pd.bdate_range(start, periods=len(rows), name="date") if index is None else index
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=index, dtype=float)
    return df.assign(volume=1000.0)


def sig(df, signal, stop=0.05, target=NAN):
    return pd.DataFrame({"signal": signal, "stop_pct": stop, "target_pct": target}, index=df.index)


def run(rows, signal, stop=0.05, target=NAN, settings=FREE, **kw):
    df = bars(rows, index=kw.pop("index", None))
    return run_backtest({"SPY": df}, {"SPY": sig(df, signal, stop, target)}, settings=settings, **kw)


def flat(p, n):
    return [(p, p, p, p)] * n


def identity(r):
    closed = sum(t["pnl"] for t in r["trades"] if t["reason"] != "open")
    still_open = sum(p["pnl"] for p in r["open_positions"])
    assert r["metrics"]["final_equity"] == pytest.approx(r["settings"]["initial_cash"] + closed + still_open, abs=1e-6)


# ------------------------------------------------------------------ hand-computed single trades
# No fees, $1,000, 1% risk = $10. Stop 5% away, so the position is 10 / 0.05 = $200.

def test_long_signal_exit():
    # Signal at close of bar 0, filled at bar 1's open of 100: 2 shares. Signal off at bar 2, out at bar 3's open of 110: +$20.
    r = run([(90, 91, 89, 90), (100, 104, 99, 103), (105, 109, 104, 108), (110, 111, 109, 110), (120, 121, 119, 120)], [1, 1, 0, 0, 0])
    t, = r["trades"]
    assert (t["side"], t["reason"], t["entry_price"], t["exit_price"], t["bars"]) == ("long", "signal", 100, 110, 2)
    assert (t["entry_time"], t["exit_time"]) == ("2024-01-03", "2024-01-05")
    assert (t["shares"], t["value"], t["stop_price"], t["pnl"]) == pytest.approx((2, 200, 95, 20))
    assert (t["return"], t["account_pct"]) == pytest.approx((0.10, 0.02))
    assert r["series"]["equity"] == pytest.approx([1000, 1006, 1016, 1020, 1020])   # 2 shares times each close


def test_short_signal_exit():
    # Short 2 shares at 100, bought back at 90: +$20.
    r = run([(110, 111, 109, 110), (100, 101, 96, 97), (95, 96, 91, 92), (90, 91, 89, 90)], [-1, -1, 0, 0])
    t, = r["trades"]
    assert (t["side"], t["reason"], t["exit_price"]) == ("short", "signal", 90)
    assert (t["shares"], t["stop_price"], t["pnl"], t["return"]) == pytest.approx((2, 105, 20, 0.10))
    assert r["series"]["equity"] == pytest.approx([1000, 1006, 1016, 1020])


def test_fees_on_both_sides_of_a_long_and_a_short():
    s = {"cost_bps": 100, "risk_per_trade": 0.01, "max_exposure": 1.0}
    # 1% fee. Long: loss at the stop per $1 = 0.05 + 0.01 * (1 + 0.95) = 0.0695, so value = 10 / 0.0695.
    long = run([(100,) * 4, (100, 100, 100, 100), (110, 110, 110, 110)], [1, 0, 0], settings=s)["trades"][0]
    value = 10 / 0.0695
    assert long["value"] == pytest.approx(value)
    assert long["fees"] == pytest.approx(value * 0.01 + value * 1.1 * 0.01)
    assert long["pnl"] == pytest.approx(value * 0.10 - value * 0.021)
    # Short: loss at the stop per $1 = 0.05 + 0.01 * (1 + 1.05) = 0.0705.
    short = run([(100,) * 4, (100, 100, 100, 100), (90, 90, 90, 90)], [-1, 0, 0], settings=s)["trades"][0]
    value = 10 / 0.0705
    assert short["pnl"] == pytest.approx(value * 0.10 - value * (0.01 + 0.009))


@pytest.mark.parametrize("side,rows,exit_price", [
    (1, [(100,) * 4, (100, 101, 99, 100), (99, 100, 94, 98), (98, 99, 97, 98)], 95),
    (-1, [(100,) * 4, (100, 101, 99, 100), (101, 106, 100, 102), (102, 103, 101, 102)], 105)])
def test_stop(side, rows, exit_price):
    r = run(rows, [side] * 4)
    t, = r["trades"]          # the signal stays on, but there is no second entry until it changes
    assert (t["reason"], t["bars"]) == ("stop", 2)
    assert (t["exit_price"], t["pnl"], t["account_pct"]) == pytest.approx((exit_price, -10, -0.01))
    assert r["metrics"]["losses_over_limit"] == 0


@pytest.mark.parametrize("side,rows,exit_price", [
    (1, [(100,) * 4, (100, 101, 99, 100), (101, 111, 100, 105), (105,) * 4], 110),
    (-1, [(100,) * 4, (100, 101, 99, 100), (99, 100, 89, 95), (95,) * 4], 90)])
def test_target(side, rows, exit_price):
    t, = run(rows, [side] * 4, target=0.10)["trades"]
    assert t["reason"] == "target"
    assert (t["exit_price"], t["target_price"], t["pnl"]) == pytest.approx((exit_price, exit_price, 20))


@pytest.mark.parametrize("side,rows,exit_price", [
    (1, [(100,) * 4, (100, 101, 99, 100), (90, 96, 89, 95), (95,) * 4], 90),       # opened at 90, stop was 95
    (-1, [(100,) * 4, (100, 101, 99, 100), (110, 111, 104, 105), (105,) * 4], 110)])
def test_gap_past_the_stop_fills_at_the_open(side, rows, exit_price):
    r = run(rows, [side] * 4)
    t, = r["trades"]
    assert (t["reason"], t["exit_price"], t["bars"]) == ("stop", exit_price, 1)
    assert t["pnl"] == pytest.approx(-20)          # twice the 1% limit
    assert r["metrics"]["losses_over_limit"] == 1
    assert any("lost more than the 1% limit" in w and "2.0%" in w for w in r["warnings"])


@pytest.mark.parametrize("side,rows,exit_price", [
    (1, [(100,) * 4, (100, 101, 99, 100), (115, 116, 90, 115), (115,) * 4], 115),
    (-1, [(100,) * 4, (100, 101, 99, 100), (85, 110, 84, 85), (85,) * 4], 85)])
def test_gap_past_the_target_fills_at_the_open(side, rows, exit_price):
    t, = run(rows, [side] * 4, target=0.10)["trades"]
    assert (t["reason"], t["exit_price"]) == ("target", exit_price)
    assert t["pnl"] == pytest.approx(30)


@pytest.mark.parametrize("side,exit_price", [(1, 95), (-1, 105)])
def test_stop_wins_when_one_bar_touches_both(side, exit_price):
    t, = run([(100,) * 4, (100, 101, 99, 100), (100, 115, 85, 100), (100,) * 4], [side] * 4, target=0.10)["trades"]
    assert (t["reason"], t["exit_price"]) == ("stop", pytest.approx(exit_price))


@pytest.mark.parametrize("side,exit_price", [(1, 95), (-1, 105)])
def test_stop_on_the_entry_bar(side, exit_price):
    r = run([(100,) * 4, (100, 106, 94, 100), (100,) * 4], [side] * 3)
    t, = r["trades"]
    assert (t["entry_time"], t["exit_time"], t["bars"]) == ("2024-01-03", "2024-01-03", 1)
    assert (t["reason"], t["exit_price"], t["pnl"]) == ("stop", pytest.approx(exit_price), pytest.approx(-10))
    assert r["series"]["equity"] == pytest.approx([1000, 990, 990])


def test_target_on_the_entry_bar():
    t, = run([(100,) * 4, (100, 111, 99, 100), (100,) * 4], [1] * 3, target=0.10)["trades"]
    assert (t["reason"], t["exit_price"], t["bars"]) == ("target", pytest.approx(110), 1)


def test_reversal():
    # Long 2 at 100, out at 110 (+20). Account is 1020 at that open, so the short risks 10.20: 204 / 110 shares.
    r = run([(100,) * 4, (100, 102, 99, 101), (110, 111, 108, 109), (99, 100, 98, 99), (99,) * 4], [1, -1, -1, 0, 0], target=NAN)
    a, b = r["trades"]
    assert (a["side"], a["exit_time"], a["exit_price"]) == ("long", "2024-01-04", 110)
    assert (b["side"], b["entry_time"], b["entry_price"]) == ("short", "2024-01-04", 110)
    assert b["shares"] == pytest.approx(204 / 110)
    assert b["pnl"] == pytest.approx(204 / 110 * 11)
    identity(r)


def test_reenters_only_after_the_signal_changes():
    rows = flat(100, 2) + [(100, 100, 94, 100)] + flat(100, 5)
    r = run(rows, [1, 1, 1, 1, 0, 1, 1, 1])
    assert [(t["entry_time"], t["reason"]) for t in r["trades"]] == [("2024-01-03", "stop"), ("2024-01-10", "open")]


def five_minute_days(days, per_day=4, first="15:40"):
    days = pd.bdate_range("2024-03-04", periods=days)
    return pd.DatetimeIndex([d + pd.Timedelta(first + ":00") + pd.Timedelta(minutes=5 * i) for d in days for i in range(per_day)], name="date")


def test_end_of_day_close():
    # Bars 15:40, 15:45, 15:50, 15:55 on two days. In at 15:45's open of 100, out at 15:55's close of 103: 2 shares, +$6.
    idx = five_minute_days(2)
    rows = [(100,) * 4, (100, 101, 99, 100), (100, 102, 99, 101), (101, 104, 100, 103)] + flat(120, 4)
    r = run(rows, [1] * 8, index=idx, interval="5m", flat_at_close=True)
    t, = r["trades"]          # still long the next day, but that is not a new signal
    assert (t["reason"], t["entry_time"], t["exit_time"], t["bars"]) == ("end of day", "2024-03-04T15:45", "2024-03-04T15:55", 3)
    assert (t["exit_price"], t["pnl"]) == (103, pytest.approx(6))
    assert r["open_positions"] == []
    # without the setting the trade is kept overnight
    assert run(rows, [1] * 8, index=idx, interval="5m")["trades"][0]["reason"] == "open"


def test_the_newest_bar_is_not_the_end_of_an_unfinished_day():
    idx = five_minute_days(2)[:6]     # the second day stops at 15:45
    r = run(flat(100, 6), [0, 0, 0, 1, 1, 1], index=idx, interval="5m", flat_at_close=True)
    assert r["trades"][0]["reason"] == "open" and len(r["open_positions"]) == 1


def test_trade_still_open_at_the_end():
    r = run([(100,) * 4, (100, 101, 99, 100), (100, 108, 99, 107)], [1, 1, 1], settings={"cost_bps": 10})
    value = 10 / (0.05 + 0.001 * 1.95)
    t, = r["trades"]
    p, = r["open_positions"]
    assert (t["reason"], t["exit_time"], t["exit_price"], t["bars"]) == ("open", None, 107, 2)
    assert t["pnl"] == p["pnl"] == pytest.approx(value * 0.07 - value * 0.001)     # only the entry fee so far
    assert p["value"] == pytest.approx(value * 1.07)
    assert r["metrics"]["num_trades"] == 0 and r["metrics"]["win_rate"] == 0
    identity(r)


# ------------------------------------------------------------------ sizing, limits, accounting

@pytest.mark.parametrize("side", [1, -1])
@pytest.mark.parametrize("stop", [0.02, 0.05, 0.3])
def test_a_stop_out_loses_exactly_the_risk_with_fees(side, stop):
    hit = 100 * (1 - side * stop)
    rows = [(100,) * 4, (100,) * 4, (100, max(100, hit), min(100, hit), 100)]
    t, = run(rows, [side] * 3, stop=stop, settings={"cost_bps": 10})["trades"]
    assert t["reason"] == "stop"
    assert t["pnl"] == pytest.approx(-10, abs=1e-9) and t["account_pct"] == pytest.approx(-0.01, abs=1e-12)


def test_wide_stop_that_never_triggers():
    # Stop 50% away: value = 10 / 0.5 = $20 at 100 = 0.2 shares. Last close 180: 0.2 * 80 = +$16.
    r = run([(90,) * 4, (100, 120, 80, 110), (110, 150, 70, 140), (140, 190, 130, 180)], [1] * 4, stop=0.5)
    assert r["metrics"]["final_equity"] == pytest.approx(1016)
    assert r["metrics"]["total_return"] == pytest.approx(0.016)
    # Benchmark with no fees = the symbol's own return from the first fill: 180 / 100 - 1.
    assert r["benchmark_metrics"]["total_return"] == pytest.approx(0.80)
    assert r["series"]["benchmark"] == pytest.approx([1000, 1100, 1400, 1800])


def test_benchmark_two_symbols_with_fees():
    a, b = bars([(10,) * 4, (10,) * 4, (20,) * 4]), bars([(50,) * 4, (50,) * 4, (25,) * 4])
    r = run_backtest({"A": a, "B": b}, {}, settings={"cost_bps": 100})
    assert r["metrics"]["final_equity"] == 1000 and r["trades"] == []
    assert r["benchmark_metrics"]["final_equity"] == pytest.approx(500 / 1.01 * 2 + 500 / 1.01 * 0.5)


def test_exposure_cap_never_borrows():
    r = run(flat(100, 3), [1] * 3, stop=0.005, settings={"cost_bps": 100, "max_exposure": 1.0})
    # 1% fee, 0.5% stop: loss per $1 = 0.005 + 0.01 * 1.995 = 0.02495, so $400.80 of shares fits.
    assert r["trades"][0]["value"] == pytest.approx(10 / 0.02495)
    # Risking 5% asks for $2,004; the cap leaves shares + fee = the whole account.
    r = run(flat(100, 3), [1] * 3, stop=0.005, settings={"cost_bps": 100, "risk_per_trade": 0.05})
    assert r["trades"][0]["value"] == pytest.approx(1000 / 1.01)


def test_limits_when_many_symbols_signal_on_one_bar():
    syms = [f"S{i}" for i in range(8)]
    df = bars(flat(100, 3))
    prices, signals = {s: df for s in syms}, {s: sig(df, [1, 1, 1], stop=0.10) for s in syms}
    # 10% stop: $100 each and 1% risk each, so the 5% open-risk limit stops after five.
    r = run_backtest(prices, signals, settings=FREE)
    assert [t["value"] for t in r["trades"]] == pytest.approx([100] * 5)
    assert r["metrics"]["skipped_trades"] == 3 and any("3 trades were skipped" in w for w in r["warnings"])
    # 4% stop: $250 each, so the account is full after four.
    signals = {s: sig(df, [1, 1, 1], stop=0.04) for s in syms}
    assert [t["value"] for t in run_backtest(prices, signals, settings=FREE)["trades"]] == pytest.approx([250] * 4)
    # 3.5% stop: $285.71 each; the fourth gets the $142.86 that is left.
    signals = {s: sig(df, [1, 1, 1], stop=0.035) for s in syms}
    assert [t["value"] for t in run_backtest(prices, signals, settings=FREE)["trades"]] == pytest.approx([1000 / 3.5] * 3 + [500 / 3.5])


def test_an_exit_frees_room_for_an_entry_on_the_same_open():
    df = bars(flat(100, 4))
    s = {"cost_bps": 0, "risk_per_trade": 0.05}
    # B is listed after A in one order and before it in the other; both must work.
    for order in (("A", "B"), ("B", "A")):
        signals = {"A": sig(df, [1, 0, 0, 0], stop=0.05), "B": sig(df, [0, 1, 1, 1], stop=0.05)}
        r = run_backtest({k: df for k in order}, signals, settings=s)
        assert [t["symbol"] for t in r["trades"]] == ["A", "B"] and r["metrics"]["skipped_trades"] == 0


def random_market(seed, n=250, syms=5):
    rng = np.random.default_rng(seed)
    prices, signals = {}, {}
    for i in range(syms):
        close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        open_ = np.r_[100, close[:-1]] * np.exp(rng.normal(0, 0.01, n))
        high = np.maximum(open_, close) * (1 + rng.random(n) * 0.02)
        low = np.minimum(open_, close) * (1 - rng.random(n) * 0.02)
        df = bars(np.c_[open_, high, low, close])
        want = np.repeat(rng.integers(-1, 2, n // 5 + 1), 5)[:n]
        prices[f"S{i}"] = df
        signals[f"S{i}"] = sig(df, want, stop=rng.uniform(0.01, 0.08, n), target=np.where(rng.random(n) < 0.5, NAN, rng.uniform(0.02, 0.1, n)))
    return prices, signals


@pytest.mark.parametrize("seed", range(6))
def test_random_markets_keep_the_books_and_the_limits(seed):
    prices, signals = random_market(seed)
    r = run_backtest(prices, signals)
    fee, trades = 0.001, r["trades"]
    assert len(trades) > 30
    identity(r)
    json.dumps(r, allow_nan=False)
    assert r["metrics"]["total_fees"] == pytest.approx(sum(t["fees"] for t in trades))
    dates = [f"{d:%Y-%m-%d}" for d in prices["S0"].index]
    # Rebuild the account at each entry from the trade list alone, then check both limits there.
    for day in {t["entry_time"] for t in trades}:
        i = dates.index(day)
        price = {s: float(df.open.iloc[i]) for s, df in prices.items()}
        gone = [t for t in trades if t["exit_time"] and (t["exit_time"] < day or (t["exit_time"] == day and t["entry_time"] < day
                and t["exit_price"] == price[t["symbol"]]))]
        held = [t for t in trades if t["entry_time"] <= day and t not in gone]
        side = lambda t: 1 if t["side"] == "long" else -1
        old = [t for t in held if t["entry_time"] < day]
        account = 1000 + sum(t["pnl"] for t in gone) + sum(
            side(t) * t["shares"] * (price[t["symbol"]] - t["entry_price"]) - t["value"] * fee for t in old)
        for t in held:
            if t["entry_time"] == day:
                assert t["entry_price"] == price[t["symbol"]]
                assert t["pnl"] / t["account_pct"] == pytest.approx(account)
        risk = sum(t["shares"] * abs(t["entry_price"] - t["stop_price"]) + fee * t["shares"] * (t["entry_price"] + t["stop_price"]) for t in held)
        assert risk <= 0.05 * account * (1 + 1e-9)
        paid = sum(t["value"] * fee for t in held if t["entry_time"] == day)
        assert sum(t["shares"] * price[t["symbol"]] for t in held) <= (account - paid) * (1 + 1e-9)


# ------------------------------------------------------------------ timing

def test_a_signal_never_touches_its_own_bar():
    rows = [(100,) * 4, (100, 160, 60, 150), (150,) * 4]
    r = run(rows, [0, 1, 1])
    assert r["series"]["equity"][:2] == [1000, 1000]
    assert r["trades"][0]["entry_time"] == "2024-01-04"


@pytest.mark.parametrize("t", [40, 111, 200])
def test_the_future_never_changes_the_past(t):
    prices, signals = random_market(3)
    before = run_backtest(prices, signals)["series"]["equity"]
    prices = {s: df.copy() for s, df in prices.items()}
    signals = {s: f.copy() for s, f in signals.items()}
    for s in prices:
        prices[s].iloc[t + 1:, :4] *= 1.7
        signals[s].iloc[t:, 0] = -1        # the signal at t may only matter from t+1
    after = run_backtest(prices, signals)["series"]["equity"]
    assert after[:t + 1] == before[:t + 1] and after[t + 1:] != before[t + 1:]


def test_period_with_a_new_signal_on_its_first_bar():
    # Bars 2, 3 and 4 are tested. The signal comes on at bar 2, so the first fill is bar 3's open of 130.
    df = bars([(p,) * 4 for p in (100, 110, 120, 130, 140, 150)])
    r = run_backtest({"SPY": df}, {"SPY": sig(df, [0, 0, 1, 1, 1, 1], stop=0.5)}, start="2024-01-04", end="2024-01-08", settings=FREE)
    assert (r["start"], r["end"], r["bars"]) == ("2024-01-04", "2024-01-08", 3)
    assert (r["trades"][0]["entry_time"], r["trades"][0]["entry_price"]) == ("2024-01-05", 130)
    assert r["benchmark_metrics"]["total_return"] == pytest.approx(140 / 130 - 1)


@pytest.mark.parametrize("signal,entries", [
    ([0, 1, 1, 1, 1, 1], []),                                   # already on before the period and never changes
    ([0, 1, 1, 0, 1, 1], [("long", "2024-01-09")]),             # off, then on again
    ([0, 1, 1, -1, -1, -1], [("short", "2024-01-08")])])        # turns into the opposite signal
def test_a_signal_from_before_the_period_is_not_new(signal, entries):
    df = bars(flat(100, 6))
    r = run_backtest({"SPY": df}, {"SPY": sig(df, signal)}, start="2024-01-04", settings=FREE)
    assert [(t["side"], t["entry_time"]) for t in r["trades"]] == entries
    assert any("already on before the test began" in w for w in r["warnings"]) == (not entries)


def test_a_later_start_only_drops_trades_and_never_invents_them():
    prices, signals = random_market(4, syms=1)
    when = lambda r: {(t["entry_time"], t["side"], t["entry_price"]) for t in r["trades"]}
    everything = when(run_backtest(prices, signals))
    for i in range(20, 200, 7):
        start = prices["S0"].index[i]
        part = when(run_backtest(prices, signals, start=start))
        assert part == {t for t in everything if t[0] > f"{start:%Y-%m-%d}"}


def test_a_plain_end_date_includes_the_whole_day():
    idx = five_minute_days(3)
    r = run(flat(100, 12), [0] * 12, index=idx, interval="5m", end="2024-03-05")
    assert r["end"] == "2024-03-05T15:55" and r["bars"] == 8


@pytest.mark.parametrize("start", ["2024-01-04", "2030-01-01"])
def test_one_bar_or_none(start):
    df = bars(flat(100, 3))
    r = run_backtest({"SPY": df}, {"SPY": sig(df, [1] * 3)}, start=start)
    assert r["bars"] == (1 if start < "2025" else 0)
    assert r["metrics"]["final_equity"] == 1000 and r["metrics"]["max_drawdown"] == 0 and r["trades"] == []
    json.dumps(r, allow_nan=False)


# ------------------------------------------------------------------ settings and warnings

def test_no_shorts_when_switched_off():
    r = run(flat(100, 6), [1, -1, -1, 0, 1, 1], settings={"cost_bps": 0, "allow_short": False})
    assert [t["side"] for t in r["trades"]] == ["long", "long"]
    assert not any("borrow" in w for w in r["warnings"])


@pytest.mark.parametrize("bad", [{"cash": 5}, {"cost_bps": -1}, {"initial_cash": 0}, {"risk_per_trade": "x"}, {"risk_per_trade": 2}])
def test_bad_settings_are_refused(bad):
    with pytest.raises(ValueError):
        run(flat(100, 3), [0] * 3, settings=bad)


def test_warnings():
    df = bars(flat(100, 4))
    r = run_backtest({"SPY": df, "AAPL": df}, {"SPY": sig(df, [-1] * 4, stop=NAN)})
    text = " ".join(r["warnings"])
    assert "Apple is in this test" in text and "S&P" not in text
    assert "borrowing the shares" in text and "standard stop 2% away" in text and "0 finished trades" in text
    assert r["trades"][0]["stop_price"] == pytest.approx(102)
    idx = five_minute_days(3)
    r = run(flat(100, 12), [0] * 12, index=idx, interval="5m")
    assert any("only 3 trading days" in w for w in r["warnings"])
    assert r["period_text"] == "3 trading days of 5-minute bars, 0 trades"


# ------------------------------------------------------------------ measures

def test_metrics_by_hand():
    idx = pd.bdate_range("2024-01-01", periods=3)
    m = compute_metrics(pd.Series([1000.0, 1100, 990], index=idx), [])
    assert (m["total_return"], m["max_drawdown"]) == pytest.approx((-0.01, -0.10))
    r = np.array([0, 0.10, -0.10])
    assert m["volatility"] == pytest.approx(r.std(ddof=1) * math.sqrt(252))
    assert m["cagr"] is m["sharpe"] is m["sortino"] is m["calmar"] is m["profit_factor"] is None
    # Doubling in exactly 731 days: 2 ** (365.25 / 731) - 1. Up days of 1% and down days of 0.5% for the ratios.
    idx = pd.date_range("2024-01-01", periods=732)
    m = compute_metrics(pd.Series(np.linspace(1000, 2000, 732), index=idx), [])
    assert m["cagr"] == pytest.approx(2 ** (365.25 / 731) - 1)
    r = np.tile([0.01, -0.005], 20)
    eq = pd.Series(1000 * np.cumprod(1 + r), index=pd.bdate_range("2024-01-01", periods=40))
    m = compute_metrics(eq, [], initial_cash=1000)
    assert m["sharpe"] == pytest.approx(0.0025 / r.std(ddof=1) * math.sqrt(252))
    assert m["sortino"] == pytest.approx(0.0025 / math.sqrt(0.005 ** 2 / 2) * math.sqrt(252))
    assert m["max_drawdown"] == pytest.approx(-0.005)


def test_trade_measures_by_hand():
    # +$20, then -$10.20 (1% of 1020), no fees.
    rows = flat(100, 2) + [(110,) * 4] + flat(110, 2) + [(110, 110, 100, 104), (104,) * 4]
    r = run(rows, [1, 0, 0, 1, 1, 1, 1])
    m = r["metrics"]
    assert [t["pnl"] for t in r["trades"]] == pytest.approx([20, -10.2])
    assert (m["num_trades"], m["win_rate"], m["profit_factor"]) == (2, 0.5, pytest.approx(20 / 10.2))
    assert (m["avg_win"], m["avg_loss"], m["largest_loss"], m["avg_trade"]) == pytest.approx((0.02, -0.01, -0.01, 0.005))
    assert m["exposure"] == pytest.approx(3 / 7)       # bars 1, 4 and 5
    assert m["avg_hold_text"] == "1.5 days"            # 1 and 2 bars
    assert m["long_pnl"] == pytest.approx(9.8) and m["short_pnl"] == 0


def test_fees_added_back():
    r = run(flat(100, 4), [1, 0, 0, 0], settings={"cost_bps": 10})
    assert r["metrics"]["total_return"] < 0 and r["metrics"]["return_before_fees"] == pytest.approx(0)


def test_intraday_measures_use_daily_closes_and_count_the_first_day():
    idx = five_minute_days(2)
    # Bought at 100 with 2 shares, day 1 closes at 98 (-$4), a dip to a 96 close inside day 2 is not a daily close.
    rows = flat(100, 3) + [(98,) * 4, (98,) * 4, (96,) * 4, (99,) * 4, (99,) * 4]
    r = run(rows, [1] * 8, index=idx, interval="5m")
    assert r["metrics"]["max_drawdown"] == pytest.approx(-0.004)
    assert min(r["series"]["drawdown"]) == pytest.approx(-0.008)
    assert r["yearly_returns"][0]["strategy"] == pytest.approx(-0.002)
    assert r["monthly_returns"]["2024"][2] == pytest.approx(-0.002) and r["monthly_returns"]["2024"][0] is None


def test_yearly_returns_multiply_to_the_total():
    prices, signals = random_market(1, n=700)
    r = run_backtest(prices, signals)
    total = math.prod(1 + y["strategy"] for y in r["yearly_returns"])
    assert total == pytest.approx(1 + r["metrics"]["total_return"])
    months = [v for year in r["monthly_returns"].values() for v in year if v is not None]
    assert math.prod(1 + v for v in months) == pytest.approx(total)


def test_long_series_are_thinned_but_keep_what_matters():
    prices, signals = random_market(2, n=5000, syms=2)
    r = run_backtest(prices, signals)
    s = r["series"]
    assert len({len(v) for v in s.values()}) == 1 and len(s["dates"]) <= 2000
    assert s["dates"][-1] == r["end"] and s["equity"][-1] == pytest.approx(r["metrics"]["final_equity"], abs=1e-3)
    assert min(s["drawdown"]) == pytest.approx(r["metrics"]["max_drawdown"], abs=1e-5)
    assert min(s["benchmark_drawdown"]) == pytest.approx(r["benchmark_metrics"]["max_drawdown"], abs=1e-5)


def test_every_measure_is_explained():
    r = run(flat(100, 3), [0] * 3)
    assert {m["key"] for m in METRIC_INFO} == set(r["metrics"])
    for m in METRIC_INFO:
        assert set(m) == {"key", "label", "format", "good", "explain"} and m["good"] in ("high", "low", "none")


# ------------------------------------------------------------------ whole strategies

def strategy(rule, interval="1d", symbols=("SPY",), stop=lambda df: 0.03, flat_at_close=False):
    def generate(prices, params):
        return {s: pd.DataFrame({"signal": rule(df), "stop_pct": stop(df), "target_pct": NAN}, index=df.index) for s, df in prices.items()}
    return Strategy("t", "preset", {"name": "T", "symbols": list(symbols), "interval": interval, "flat_at_close": flat_at_close,
                                    "params": {}}, "", None, generate)


def cross(df):
    fast, slow = df.close.ewm(span=9, adjust=False).mean(), df.close.ewm(span=30, adjust=False).mean()
    return np.where(np.arange(len(df)) < 30, 0, np.sign(fast - slow))


def two(cond, a=1, b=0):
    return np.where(cond, a, b)


HONEST = {
    "average cross": strategy(cross),
    "volatility stop": strategy(cross, stop=lambda df: 2 * (df.high - df.low).rolling(14).mean() / df.close),
    "high so far": strategy(lambda df: two(df.close >= df.close.cummax())),
}
CHEATS = {
    "next close, long": strategy(lambda df: two(df.close.shift(-1) > df.close)),
    "next close, short": strategy(lambda df: two(df.close.shift(-1) < df.close, -1)),
    "next close, always in": strategy(lambda df: two(df.close.shift(-1) > df.close, 1, -1)),
    "only the exit cheats": strategy(lambda df: two((df.close > df.close.rolling(20).mean()) & ~(df.close.shift(-1) < df.close * 0.99))),
    "highest price of all time": strategy(lambda df: two(df.close > 0.8 * df.close.max())),
    "average of all time": strategy(lambda df: two(df.close > df.close.mean(), 1, -1)),
    "stop from the whole history": strategy(cross, stop=lambda df: df.close.pct_change().std() * 2),
    "centred average": strategy(lambda df: two(df.close > df.close.rolling(5, center=True).mean())),
}


@pytest.mark.parametrize("name", HONEST)
def test_lookahead_passes_honest(name):
    prices = {"SPY": random_market(5, n=600)[0]["S0"]}
    r = lookahead_check(HONEST[name], prices)
    assert r["ok"] is True, r["detail"]


@pytest.mark.parametrize("name", CHEATS)
@pytest.mark.parametrize("seed", [5, 6, 7])
def test_lookahead_catches_cheats(name, seed):
    # Made to rise over time like real prices. If the all-time high came on day one, using it would not be cheating.
    df = random_market(seed, n=600)[0]["S0"]
    df = df.mul(np.linspace(1, 3, len(df)), axis=0)
    r = lookahead_check(CHEATS[name], {"SPY": df})
    assert r["ok"] is False and "looks into the future" in r["detail"]


def test_backtest_strategy_warms_up_and_defaults_to_ten_years():
    df = random_market(8, n=3500, syms=1)[0]["S0"]
    s = strategy(cross)
    r = backtest_strategy(s, prices={"SPY": df})
    first = df.index[df.index >= df.index[-1] - pd.DateOffset(years=config.TEST_YEARS)][0]
    assert r["start"] == f"{first:%Y-%m-%d}" and (r["strategy_id"], r["name"], r["params"]) == ("t", "T", {})
    # Same as running the engine on signals made from the full history.
    assert r["trades"] == run_backtest({"SPY": df}, s.signals({"SPY": df}), start=first)["trades"]
    # A cut-off end date must hide later prices from the strategy too.
    seen = []
    spy = strategy(lambda d: seen.append(d.index[-1]) or np.zeros(len(d)))
    backtest_strategy(spy, prices={"SPY": df}, end="2030-06-30")
    assert seen and max(seen) == pd.Timestamp("2030-06-28")   # that Friday
    with pytest.raises(ValueError):
        backtest_strategy(s, prices={"SPY": df}, start="2021-01-01", end="2020-01-01")


@pytest.mark.parametrize("interval,symbols", [("5m", ["SPY", "QQQ", "GLD"]), ("1d", config.DEFAULT_SYMBOLS)])
def test_speed_on_real_prices(interval, symbols):
    files = {s: config.PRICES_DIR / f"{s}_{interval}.csv" for s in symbols}
    if not all(f.exists() for f in files.values()):
        pytest.skip("price files not downloaded")
    prices = {s: pd.read_csv(f, index_col="date", parse_dates=True) for s, f in files.items()}
    t = time.perf_counter()
    r = backtest_strategy(strategy(cross, interval, symbols, flat_at_close=interval == "5m"), prices=prices)
    assert time.perf_counter() - t < 3
    assert r["metrics"]["num_trades"] > 20
    identity(r)
    json.dumps(r, allow_nan=False)
