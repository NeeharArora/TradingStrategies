"""Practice trading with fake money on new prices only. See CONTRACT.md.

An account file holds the start time and settings. Everything else is worked out again from prices on each read,
so there is no scheduler. Sizes, stops and fees are the engine's.
"""
import json
import math
import os
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
from pandas.tseries.holiday import (AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr, USMemorialDay,
                                    USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday)

from . import config, data, engine
from .reality import clean_json
from .strategy import load_strategy

NEW_YORK = ZoneInfo("America/New_York")
OPEN, CLOSE = pd.Timedelta(hours=9, minutes=30), pd.Timedelta(hours=16)
_ID = re.compile(r"[a-z0-9_]{1,60}-\d{14}-[0-9a-f]{6}")
MAX_CASH = 1e9


class _ExchangeHolidays(AbstractHolidayCalendar):
    """Days the New York Stock Exchange is closed."""
    rules = [Holiday("New Year", month=1, day=1, observance=sunday_to_monday), USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
             Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
             Holiday("Independence Day", month=7, day=4, observance=nearest_workday), USLaborDay, USThanksgivingDay,
             Holiday("Christmas", month=12, day=25, observance=nearest_workday)]


TRADING_DAY = pd.offsets.CustomBusinessDay(calendar=_ExchangeHolidays())


def _now():
    """New York wall-clock time without a time zone, like the price index."""
    return datetime.now(NEW_YORK).replace(tzinfo=None)


# ---------- account files ----------

def _path(id):
    if not isinstance(id, str) or not _ID.fullmatch(id):
        raise KeyError(id)
    return config.PAPER_DIR / f"{id}.json"


def _read(id):
    try:
        return json.loads(_path(id).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise KeyError(id) from None


def _write(account):
    path = _path(account["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.stem}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(clean_json(account), allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# ---------- time ----------

def bar_open(ts, interval):
    """When a bar starts trading. Daily bars are stamped with the date only."""
    return ts.normalize() + OPEN if interval == "1d" else ts


def next_bar(ts, interval):
    """Stamp of the bar after this one. Weekends and exchange holidays are skipped."""
    if interval != "1d":
        later = ts + pd.Timedelta(minutes=config.INTERVALS[interval]["minutes"])
        if later < ts.normalize() + CLOSE:
            return later
        return ts.normalize() + TRADING_DAY + OPEN
    return ts.normalize() + TRADING_DAY


def bar_text(ts, interval):
    return ts.strftime("%Y-%m-%d" if interval == "1d" else "%Y-%m-%dT%H:%M")


def first_new_bar(index, started, interval):
    """Position of the first bar that opens after `started`; len(index) when there is none yet."""
    opens = index.normalize() + OPEN if interval == "1d" else index
    return int((opens <= pd.Timestamp(started)).sum())


def only_fresh(signal, first):
    """The signal with everything that was already on at the start removed.

    `first` is the first bar the account can trade at. The bar before it can still give a fresh signal (it fills at `first`).
    The position wanted one bar earlier was already filled, so it is ignored until the signal changes.
    """
    values = signal.fillna(0).astype(int).to_numpy().copy()
    held = values[first - 2] if 2 <= first <= len(values) + 1 else 0
    begin = max(first - 1, 0)
    values[:begin] = 0
    if held:
        i = begin
        while i < len(values) and values[i] == held:
            values[i] = 0
            i += 1
    return pd.Series(values, index=signal.index)


# ---------- working out an account ----------

@dataclass
class State:
    """Everything known about an account right now. signals.py uses the same one, so alerts and the account always agree."""
    strategy: object
    prices: dict            # from a few bars before the start
    signals: dict           # fresh signals only
    waiting: dict           # symbol -> 1/-1 while an old position is still being ignored
    first: int              # position of the first new bar inside `prices`
    result: dict | None     # engine result; None before the first new bar
    entries: dict = field(default_factory=dict)   # symbol -> trade the engine would open at the next bar
    exits: dict = field(default_factory=dict)     # symbol -> True when it would close at the next bar

    @property
    def index(self):
        return next(iter(self.prices.values())).index

    @property
    def last(self):
        return self.index[-1]

    @property
    def positions(self):
        return {p["symbol"]: p for p in (self.result or {}).get("open_positions", [])}

    def wants_new(self, symbol):
        """True when the latest bar changed the signal to long or short."""
        s = self.signals[symbol]["signal"]
        return bool(s.iloc[-1]) and (len(s) < 2 or s.iloc[-1] != s.iloc[-2])


def _run(account, strategy, prices, signals):
    return engine.run_backtest(prices, signals, interval=account["interval"], flat_at_close=strategy.flat_at_close,
                               settings={"initial_cash": account["cash"]})


def evaluate(account, refresh=False, until=None):
    strategy = load_strategy(account["strategy_id"])
    interval, started = account["interval"], pd.Timestamp(account["started_at"])
    prices = data.get_prices(account["symbols"], interval, refresh=refresh)
    if until is not None:
        end = first_new_bar(next(iter(prices.values())).index, until, interval)
        prices = {s: df.iloc[:end] for s, df in prices.items()}
    index = next(iter(prices.values())).index
    frames = strategy.signals(prices, account["params"])
    first = first_new_bar(index, started, interval)
    if first == len(index) and bar_open(next_bar(index[-1], interval), interval) <= started:
        first += 1    # the next bar also opened before the start, so the latest signal is already an old one
    signals, waiting = {}, {}
    begin = max(0, min(first, len(index)) - 3)
    for s, frame in frames.items():
        fresh = only_fresh(frame["signal"], first)
        wanted = int(frame["signal"].fillna(0).iloc[-1])
        if wanted and not fresh.iloc[-1]:
            waiting[s] = wanted
        signals[s] = frame.assign(signal=fresh).iloc[begin:]
    prices = {s: df.iloc[begin:] for s, df in prices.items()}
    state = State(strategy, prices, signals, waiting, first - begin, None)
    if first < len(index):
        state.result = _run(account, strategy, prices, signals)
    _look_ahead_one_bar(account, state)
    return state


def _look_ahead_one_bar(account, state):
    """Ask the engine itself what it would do at the next open, by adding one quiet bar at the last price."""
    stamp = next_bar(state.last, account["interval"])
    prices, signals = {}, {}
    for s, df in state.prices.items():
        price = float(df["close"].iloc[-1])
        bar = pd.DataFrame({"open": price, "high": price, "low": price, "close": price, "volume": 0.0}, index=[stamp])
        prices[s] = pd.concat([df, bar]).rename_axis("date")
        frame = state.signals[s]
        signals[s] = pd.concat([frame, frame.iloc[[-1]].set_axis([stamp])]).rename_axis("date")
    label = bar_text(stamp, account["interval"])
    held = state.positions
    for t in _run(account, state.strategy, prices, signals)["trades"]:
        if t["entry_time"] == label:
            state.entries[t["symbol"]] = t
        elif t.get("exit_time") == label and t["reason"] == "signal" and t["symbol"] in held:
            state.exits[t["symbol"]] = True


def _benchmark(account, state):
    """Value of buying the same symbols equally at the first new open and holding them, with the same fee."""
    fee, share = config.COST_BPS / 10_000, account["cash"] / len(state.prices)
    total = 0.0
    for df in state.prices.values():
        new = df.iloc[state.first:]
        total = total + share / (float(new["open"].iloc[0]) * (1 + fee)) * new["close"]
    return total


def _series(account, state):
    """Account value since the start, beginning with the starting cash."""
    interval, cash = account["interval"], account["cash"]
    out = {"dates": [], "equity": [], "benchmark": []}
    bench = _benchmark(account, state)
    raw = state.result["series"]
    daily = all(len(d) == 10 for d in raw["dates"])
    if daily:
        bench = bench.groupby(bench.index.normalize()).last()
    first = state.index[state.first].normalize() if daily else state.index[state.first]
    for d, value in zip(raw["dates"], raw["equity"]):
        ts = pd.Timestamp(d)
        if ts >= first and ts >= bench.index[0]:
            out["dates"].append(d)
            out["equity"].append(value)
            out["benchmark"].append(float(bench[:ts].iloc[-1]))
    begin = account["started_at"][:10 if daily else 16]
    if not out["dates"] or begin < out["dates"][0]:
        out = {"dates": [begin] + out["dates"], "equity": [cash] + out["equity"], "benchmark": [cash] + out["benchmark"]}
    return out


def _money(x):
    return f"${x:,.2f}"


def next_action(state):
    """One plain sentence per symbol about the next open."""
    out, held = [], state.positions
    for s in state.prices:
        side = "long" if held.get(s, {}).get("side") == "long" else "short"
        want = int(state.signals[s]["signal"].iloc[-1])
        if s in state.entries:
            t = state.entries[s]
            act = "BUY" if t["side"] == "long" else "SHORT"
            first = f"close the {side} position and " if s in held else ""
            out.append(f"{s}: the strategy's rule says {first}{act} at the next open, with a stop-loss near {_money(t['stop_price'])}.")
        elif s in state.exits:
            out.append(f"{s}: the strategy's rule says CLOSE the {side} position at the next open.")
        elif s in held:
            out.append(f"{s}: the strategy keeps its {side} position, with a stop-loss at {_money(held[s]['stop_price'])}.")
        elif s in state.waiting:
            old = "long" if state.waiting[s] > 0 else "short"
            out.append(f"{s}: the strategy was already {old} when this account began, so it waits for the next fresh signal.")
        elif state.wants_new(s):
            out.append(f"{s}: there is a new signal, but the account has no room for another trade.")
        elif want:
            out.append(f"{s}: nothing to do until the strategy gives a new signal.")
        else:
            out.append(f"{s}: no position wanted right now.")
    return " ".join(out)


def _blank(account):
    """What an account shows before anything has happened."""
    cash, begin = account["cash"], account["started_at"][:10 if account["interval"] == "1d" else 16]
    return {**{k: account[k] for k in ("id", "strategy_id", "name", "params", "symbols", "interval")},
            "started": account["started_at"][:16], "status": account["status"], "cash": cash, "equity": cash, "return": 0.0,
            "benchmark_return": 0.0, "days": max(0, (pd.Timestamp(_now()) - pd.Timestamp(account["started_at"])).days),
            "series": {"dates": [begin], "equity": [cash], "benchmark": [cash]}, "open_positions": [], "trades": [],
            "next_action": "", "note": ""}


def _view(account, state):
    view = _blank(account)
    view["next_action"] = next_action(state)
    if state.result is None:
        view["note"] = ("Practice trading has started. There are no new prices since then, so nothing has been traded yet. "
                        "Come back after the next " + ("trading day." if account["interval"] == "1d" else "bar has finished."))
        return view
    result, cash = state.result, account["cash"]
    view["series"] = _series(account, state)
    view["equity"] = float(result["metrics"]["final_equity"])
    view["return"] = view["equity"] / cash - 1
    view["benchmark_return"] = float(_benchmark(account, state).iloc[-1]) / cash - 1
    view["trades"], view["open_positions"] = result["trades"], result["open_positions"]
    n = len(result["trades"])
    view["note"] = (f"Fake money only. Prices up to {bar_text(state.last, account['interval']).replace('T', ' ')} are included."
                    + (" No trade has been opened yet." if not n else ""))
    return view


def _problem(account, error):
    view = _blank(account)
    if isinstance(error, KeyError):
        view["note"] = "The strategy used by this account was removed, so its results can no longer be worked out."
    else:
        text = str(error) if isinstance(error, ValueError) else "Something went wrong while working out this account."
        view["note"] = f"The results could not be updated just now, so the starting amount is shown. {text}"
    return view


# ---------- public functions ----------

def start_paper(strategy, params=None, symbols=None, interval=None, cash=None):
    if isinstance(strategy, str):
        strategy = load_strategy(strategy)
    params = strategy.params_with(params)
    interval = interval or strategy.interval
    allowed = strategy.meta.get("intervals", [strategy.interval])
    if interval not in allowed or interval not in config.INTERVALS:
        raise ValueError(f"This strategy works with these bar sizes: {', '.join(allowed)}.")
    try:
        cash = config.INITIAL_CASH if cash is None else float(cash)
    except (TypeError, ValueError):
        raise ValueError("The starting amount must be a number.") from None
    if not math.isfinite(cash) or not 1 <= cash <= MAX_CASH:
        raise ValueError("The starting amount must be between $1 and $1,000,000,000.")
    symbols = list(data.get_prices(symbols or strategy.symbols, interval))   # also proves that the symbols exist
    now = _now()
    account = {"id": f"{strategy.id}-{now:%Y%m%d%H%M%S}-{secrets.token_hex(3)}", "strategy_id": strategy.id, "name": strategy.meta["name"],
               "params": params, "symbols": symbols, "interval": interval, "started_at": now.isoformat(timespec="seconds"),
               "status": "active", "cash": cash}
    _write(account)
    return get_paper(account["id"])


def accounts():
    """The stored accounts, newest first. A damaged file is skipped."""
    out = []
    for path in config.PAPER_DIR.glob("*.json"):
        try:
            account = _read(path.stem)
            if account["id"] == path.stem and account["started_at"]:
                out.append(account)
        except (KeyError, TypeError, ValueError, OSError):
            print(f"[paper] skipped {path.name}")
    return sorted(out, key=lambda a: a["started_at"], reverse=True)


def view_account(account):
    if account["status"] == "stopped" and account.get("final"):
        return account["final"]
    try:
        return clean_json(_view(account, evaluate(account)))
    except Exception as error:   # one broken account must not hide the others
        print(f"[paper] {account['id']}: {type(error).__name__}: {error}")
        return clean_json(_problem(account, error))


def list_paper():
    return [view_account(a) for a in accounts()]


def get_paper(id):
    return view_account(_read(id))


def stop_paper(id):
    """Freeze the account as it is now. Open positions stay valued at the last price."""
    account = _read(id)
    if account["status"] == "stopped":
        return view_account(account)
    now = _now()
    account["status"], account["stopped_at"] = "stopped", now.isoformat(timespec="seconds")
    stopped = f"Stopped on {account['stopped_at'][:16].replace('T', ' ')} New York time."
    try:
        final = _view(account, evaluate(account, until=now))
        still = len(final["open_positions"])
        final["note"] = stopped + (f" {still} open position{'s are' if still > 1 else ' is'} valued at the last price." if still else "")
    except KeyError as error:   # the strategy is gone for good, so there is nothing to wait for
        final = _problem(account, error)
        final["note"] = f"{stopped} {final['note']}"
    except Exception as error:   # freezing now would store a wrong result for ever
        print(f"[paper] {id}: {type(error).__name__}: {error}")
        raise ValueError("The account could not be stopped because its results cannot be worked out just now. Try again in a minute.") from error
    final["next_action"] = "This practice account is stopped, so it does nothing more."
    account["final"] = clean_json(final)
    _write(account)
    return account["final"]
