"""Backtest engine: turns signals into trades, an account curve and plain-English measures. See CONTRACT.md.

What happens on each bar t, in this order (the signal used is always the one from bar t-1):
  1. At the open: close every position whose signal changed.
  2. At the open: a position that opened past its stop or its target is closed at that open.
  3. At the open: open new positions where the signal has just changed to 1 or -1, in symbol order.
  4. During the bar: stops first, then targets (so if a bar touches both, the stop is assumed).
  5. On the last bar of the day, if flat_at_close: close everything at the close.
  6. At the close: value the account.
Only signals from bars inside the test period are traded, so the first possible fill is the open of its second bar.
A signal that was already on before the period is not a new signal: the engine waits until it changes.
"""
import math

import numpy as np
import pandas as pd

from . import config

MIN_FILL = 0.10        # skip a trade when there is room for less than this share of its normal size (no dust trades)
MAX_POINTS = 2000      # most points in a result's series
MIN_DAYS_CAGR = 180    # calendar days
MIN_DAYS_SHARPE = 20   # trading days
DAY_MINUTES = 390      # regular US trading day
CLOSE_MINUTE = 16 * 60

BENCHMARK_KEYS = ("total_return", "final_equity", "max_drawdown", "cagr", "sharpe", "sortino", "calmar", "volatility")

# "good" is about the stored number: losses and drops are stored as negative numbers, so for them higher is better.
METRIC_INFO = [
    {"key": "total_return", "label": "Total return", "format": "percent", "good": "high",
     "explain": "How much the account grew or shrank over the whole test, after fees."},
    {"key": "final_equity", "label": "Final account value", "format": "money", "good": "high",
     "explain": "What the account was worth at the end of the test."},
    {"key": "cagr", "label": "Yearly return", "format": "percent", "good": "high",
     "explain": "The steady growth per year that would give the same total return; blank for tests shorter than 180 days."},
    {"key": "max_drawdown", "label": "Worst drop", "format": "percent", "good": "high",
     "explain": "The biggest fall from a high point to a later low point, measured at each day's close."},
    {"key": "sharpe", "label": "Sharpe ratio", "format": "number", "good": "high",
     "explain": "Return compared with how bumpy the ride was; above 1 is usually seen as good, below 0 means it lost money."},
    {"key": "sortino", "label": "Sortino ratio", "format": "number", "good": "high",
     "explain": "Like the Sharpe ratio, but only days that lost money count as bumpy."},
    {"key": "calmar", "label": "Calmar ratio", "format": "number", "good": "high",
     "explain": "Yearly return divided by the worst drop; above 1 means a typical year earned more than the worst fall lost."},
    {"key": "volatility", "label": "Ups and downs", "format": "percent", "good": "low",
     "explain": "How much the account value typically swings in a year; lower is calmer."},
    {"key": "num_trades", "label": "Finished trades", "format": "int", "good": "none",
     "explain": f"How many trades were opened and closed; fewer than {config.MIN_TRADES} is too few to judge a strategy."},
    {"key": "win_rate", "label": "Winning trades", "format": "percent", "good": "high",
     "explain": "The share of finished trades that made money after fees; a low number can still be fine if wins are bigger than losses."},
    {"key": "profit_factor", "label": "Profit factor", "format": "number", "good": "high",
     "explain": "Money made on winning trades for every $1 lost on losing trades; above 1 means the finished trades made money. Blank if there were no losing trades."},
    {"key": "avg_trade", "label": "Average trade", "format": "percent", "good": "high",
     "explain": "What a typical finished trade added to or took from the account, after fees."},
    {"key": "avg_win", "label": "Average win", "format": "percent", "good": "high",
     "explain": "How much of the account a winning trade added on average."},
    {"key": "avg_loss", "label": "Average loss", "format": "percent", "good": "high",
     "explain": "How much of the account a losing trade cost on average."},
    {"key": "largest_loss", "label": "Biggest single loss", "format": "percent", "good": "high",
     "explain": "The most any one finished trade cost, as a share of the account when it was opened."},
    {"key": "losses_over_limit", "label": "Losses over the limit", "format": "int", "good": "low",
     "explain": "Trades that lost more than the allowed amount because the price jumped past the stop."},
    {"key": "avg_hold_text", "label": "Average time in a trade", "format": "text", "good": "none",
     "explain": "How long a finished trade was held on average, counting only the hours the market is open."},
    {"key": "exposure", "label": "Time in the market", "format": "percent", "good": "none",
     "explain": "The share of the test during which at least one trade was open."},
    {"key": "total_fees", "label": "Fees paid", "format": "money", "good": "low",
     "explain": "All buying and selling fees added up."},
    {"key": "return_before_fees", "label": "Return before fees", "format": "percent", "good": "high",
     "explain": "The total return with the fees added back; compare it with the total return to see what fees cost."},
    {"key": "long_trades", "label": "Buy trades", "format": "int", "good": "none",
     "explain": "Finished trades that bet on the price going up."},
    {"key": "short_trades", "label": "Short trades", "format": "int", "good": "none",
     "explain": "Finished trades that bet on the price going down."},
    {"key": "long_pnl", "label": "Profit from buy trades", "format": "money", "good": "high",
     "explain": "Money made or lost on finished buy trades, after fees."},
    {"key": "short_pnl", "label": "Profit from short trades", "format": "money", "good": "high",
     "explain": "Money made or lost on finished short trades, after fees."},
    {"key": "skipped_trades", "label": "Skipped trades", "format": "int", "good": "low",
     "explain": "Trades not taken because the account had no room left under its limits."},
]


# ---------------------------------------------------------------- small helpers

def _clean(x):
    """Make a value safe for JSON: plain Python types, and null instead of NaN or infinity."""
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_clean(v) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    return x


def _settings(overrides):
    s = {"cost_bps": config.COST_BPS, "initial_cash": config.INITIAL_CASH, "risk_per_trade": config.RISK_PER_TRADE,
         "max_open_risk": config.MAX_OPEN_RISK, "max_exposure": config.MAX_EXPOSURE, "allow_short": config.ALLOW_SHORT}
    for k, v in (overrides or {}).items():
        if k not in s:
            raise ValueError(f"Unknown account setting: {k}")
        if v is None:
            continue
        if k == "allow_short":
            s[k] = bool(v)
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ValueError(f"The account setting {k} must be a number") from None
        if not math.isfinite(v) or v < 0 or (v == 0 and k != "cost_bps"):
            raise ValueError(f"The account setting {k} must be {'zero or more' if k == 'cost_bps' else 'more than zero'}")
        s[k] = v
    if s["cost_bps"] >= 10_000 or s["risk_per_trade"] > 1 or s["max_open_risk"] > 1:
        raise ValueError("The fee and the risk limits must be below 100%")
    return s


def _stamp(x):
    t = pd.Timestamp(x)
    return t.tz_localize(None) if t.tzinfo else t


def _bounds(index, start, end):
    """Positions [a, b) of the bars from start to end. An end given as a plain date includes that whole day."""
    a, b = 0, len(index)
    if start is not None:
        a = int(index.searchsorted(_stamp(start), side="left"))
    if end is not None:
        e = _stamp(end)
        b = int(index.searchsorted(e + pd.Timedelta(days=1), side="left") if e == e.normalize()
                else index.searchsorted(e, side="right"))
    return a, max(a, b)


def _fmt(ts, interval):
    return ts.strftime("%Y-%m-%d" if interval == "1d" else "%Y-%m-%dT%H:%M")


def _plural(n, word):
    return f"{n:,} {word}" + ("" if n == 1 else "s")


def _hold_text(bars, interval):
    """Average holding time in market hours, e.g. '3 days', '45 minutes'."""
    if not bars:
        return "none"
    avg = sum(bars) / len(bars)
    if interval == "1d":
        value, unit = avg, "day"
    else:
        minutes = avg * config.INTERVALS[interval]["minutes"]
        if minutes < 90:
            value, unit = round(minutes), "minute"
        elif minutes < DAY_MINUTES:
            value, unit = minutes / 60, "hour"
        else:
            value, unit = minutes / DAY_MINUTES, "day"
    text = f"{value:.1f}".removesuffix(".0")
    return f"{text} {unit}" + ("" if text == "1" else "s")


def _length_text(days, trading_days):
    return f"{days / 365.25:.1f} years" if days >= 365 else _plural(trading_days, "trading day")


def _bar_text(interval):
    return "daily bars" if interval == "1d" else config.INTERVALS[interval]["label"].removesuffix("s").replace(" ", "-") + " bars"


def _aligned(prices):
    """All frames on one shared index, without unusable rows."""
    if not prices:
        raise ValueError("Choose at least one symbol to test")
    cols = ["open", "high", "low", "close"]
    frames = {}
    for sym, df in prices.items():
        ok = np.isfinite(df[cols].to_numpy(dtype=float)).all(axis=1)
        frames[sym] = df if ok.all() else df[ok]
    index = next(iter(frames.values())).index
    for df in frames.values():
        if not df.index.equals(index):
            index = index.intersection(df.index)
    index = index.sort_values()
    return index, {s: (df if df.index.equals(index) else df.reindex(index)) for s, df in frames.items()}


def _last_bars_of_day(index, interval):
    """True on each day's final bar. The newest bar only counts when it really reaches the market close."""
    n = len(index)
    last = np.ones(n, dtype=bool)
    if interval == "1d" or n == 0:
        return last
    day = index.normalize()
    last[:-1] = day[1:] != day[:-1]
    t = index[-1]
    last[-1] = t.hour * 60 + t.minute + config.INTERVALS[interval]["minutes"] >= CLOSE_MINUTE
    return last


# ---------------------------------------------------------------- the engine

def run_backtest(prices, signals, *, interval="1d", start=None, end=None, flat_at_close=False, settings=None) -> dict:
    """Trade the signals on the prices. Returns a BacktestResult without the strategy fields."""
    if interval not in config.INTERVALS:
        raise ValueError(f"Unknown bar size: {interval}. Choose one of {', '.join(config.INTERVALS)}")
    cfg = _settings(settings)
    fee, cash0 = cfg["cost_bps"] / 10_000, cfg["initial_cash"]
    risk_limit, open_risk_limit, max_exp = cfg["risk_per_trade"], cfg["max_open_risk"], cfg["max_exposure"]

    full_index, frames = _aligned(prices)
    symbols = list(frames)
    a, b = _bounds(full_index, start, end)
    index, n = full_index[a:b], b - a
    day_end = _last_bars_of_day(full_index, interval)[a:b].tolist()

    # Plain lists: much faster than pandas for reading one number at a time.
    O, H, L, C, SIG, STOP, TARGET = {}, {}, {}, {}, {}, {}, {}
    before = dict.fromkeys(symbols, 0)    # the signal on the last bar before the test period
    for s in symbols:
        df = frames[s]
        O[s], H[s], L[s], C[s] = (df[c].to_numpy(dtype=float)[a:b].tolist() for c in ("open", "high", "low", "close"))
        f = signals.get(s)
        if f is None:
            SIG[s], STOP[s], TARGET[s] = [0] * n, [math.nan] * n, [math.nan] * n
            continue
        if not f.index.equals(full_index):
            f = f.reindex(full_index)
        raw = np.sign(np.nan_to_num(f["signal"].to_numpy(dtype=float))).astype(int)
        if not cfg["allow_short"]:
            raw = np.maximum(raw, 0)
        SIG[s] = raw[a:b].tolist()
        before[s] = int(raw[a - 1]) if a else 0
        for col, store in (("stop_pct", STOP), ("target_pct", TARGET)):
            store[s] = f[col].to_numpy(dtype=float)[a:b].tolist() if col in f else [math.nan] * n

    cash = cash0
    pos: dict[str, dict] = {}
    trades, equity = [], np.empty(n)
    skipped = default_stops = bars_in_market = 0
    ruined = False

    def record(s, p, price, t, reason, bars, fees):
        pnl = p["side"] * p["shares"] * (price - p["entry"]) - fees
        return {"symbol": s, "side": "long" if p["side"] > 0 else "short", "entry_time": _fmt(index[p["t"]], interval),
                "entry_price": p["entry"], "exit_time": None if reason == "open" else _fmt(index[t], interval),
                "exit_price": price, "shares": p["shares"], "value": p["value"], "stop_price": p["stop"],
                "target_price": p["target"], "return": pnl / p["value"], "pnl": pnl, "account_pct": pnl / p["account"],
                "fees": fees, "bars": bars, "reason": reason, "_order": (p["t"], symbols.index(s))}

    def close(s, price, t, reason, at_open):
        nonlocal cash
        p = pos.pop(s)
        cost = p["shares"] * price * fee
        cash += p["side"] * p["shares"] * price - cost
        trades.append(record(s, p, price, t, reason, t - p["t"] + (0 if at_open else 1), p["fee"] + cost))

    for t in range(n):
        if t > 0:
            # 1. the signal changed: out at the open
            for s in list(pos):
                if SIG[s][t - 1] != pos[s]["side"]:
                    close(s, O[s][t], t, "signal", True)
            # 2. the bar opened past the stop or the target: out at the open
            for s in list(pos):
                p, o = pos[s], O[s][t]
                if (o - p["stop"]) * p["side"] <= 0:
                    close(s, o, t, "stop", True)
                elif p["target"] is not None and (o - p["target"]) * p["side"] >= 0:
                    close(s, o, t, "target", True)
            # 3. new entries, all sized from the account value at this open
            wanted = [s for s in symbols if SIG[s][t - 1] and SIG[s][t - 1] != (SIG[s][t - 2] if t > 1 else before[s])]
            if wanted:
                account = cash + sum(p["side"] * p["shares"] * O[s][t] for s, p in pos.items())
                fees_now = 0.0
                for s in wanted:
                    if account <= 0:
                        ruined = True
                        skipped += 1
                        continue
                    side, price, stop, target = SIG[s][t - 1], O[s][t], STOP[s][t - 1], TARGET[s][t - 1]
                    no_stop = not (math.isfinite(stop) and stop > 0)
                    if no_stop:
                        stop = config.DEFAULT_STOP_PCT
                    if side > 0:
                        stop = min(stop, 1.0)   # a price cannot fall more than 100%
                    # Loss at the stop per $1 of position, with both fees; the exit fee is paid on the stop price.
                    loss = stop + fee * (2 - side * stop)
                    room_risk = open_risk_limit * account - sum(p["risk"] for p in pos.values())
                    room_value = max_exp * (account - fees_now) - sum(p["shares"] * O[q][t] for q, p in pos.items())
                    grow = 1 + max_exp * fee    # the entry fee itself shrinks the account
                    normal = min(risk_limit * account / loss, open_risk_limit * account / loss, max_exp * account / grow)
                    value = min(normal, room_risk / loss, room_value / grow)
                    if value < MIN_FILL * normal:
                        skipped += 1
                        continue
                    default_stops += no_stop
                    cost = value * fee
                    cash -= side * value + cost
                    fees_now += cost
                    has_target = math.isfinite(target) and target > 0
                    pos[s] = {"side": side, "t": t, "entry": price, "shares": value / price, "value": value, "fee": cost,
                              "stop": price * (1 - side * stop), "risk": value * loss, "account": account,
                              "target": max(price * (1 + side * target), 0.0) if has_target else None}
        bars_in_market += bool(pos)
        # 4. inside the bar: the stop first, then the target
        for s in list(pos):
            p = pos[s]
            worst, best = (L[s][t], H[s][t]) if p["side"] > 0 else (H[s][t], L[s][t])
            if (worst - p["stop"]) * p["side"] <= 0:
                close(s, p["stop"], t, "stop", False)
            elif p["target"] is not None and (best - p["target"]) * p["side"] >= 0:
                close(s, p["target"], t, "target", False)
        # 5. end of the day
        if flat_at_close and pos and day_end[t]:
            for s in list(pos):
                close(s, C[s][t], t, "end of day", False)
        # 6. value the account
        equity[t] = cash + sum(p["side"] * p["shares"] * C[s][t] for s, p in pos.items())

    limit = -risk_limit * (1 + 1e-6)
    over = [x["account_pct"] for x in trades if x["account_pct"] < limit]
    open_positions = []
    for s, p in pos.items():
        last = C[s][-1]
        x = record(s, p, last, n - 1, "open", n - p["t"], p["fee"])
        trades.append(x)
        open_positions.append({**{k: x[k] for k in ("symbol", "side", "entry_time", "entry_price", "shares", "stop_price",
                                                    "target_price")}, "value": p["shares"] * last, "pnl": x["pnl"]})
    trades.sort(key=lambda x: x["_order"])
    for x in trades:
        del x["_order"]

    eq = pd.Series(equity, index=index, dtype=float)
    bench = pd.Series(_benchmark(O, C, n, cash0, fee), index=index, dtype=float)
    metrics = compute_metrics(eq, trades, initial_cash=cash0, interval=interval, exposure=bars_in_market / n if n else 0.0,
                              skipped_trades=skipped, losses_over_limit=len(over))
    bench_all = compute_metrics(bench, [], initial_cash=cash0, interval=interval)

    days = int((index[-1].normalize() - index[0].normalize()).days) if n else 0
    trading_days = int(index.normalize().nunique()) if n else 0
    yearly, monthly = _calendar_returns(eq, bench, cash0)
    if n:
        first, last = _fmt(index[0], interval), _fmt(index[-1], interval)
    else:
        first, last = (_fmt(_stamp(x), interval) if x is not None else "" for x in (start, end))
    done = metrics["num_trades"]
    warnings = _warnings(symbols, interval, days, trading_days, done, trades, over, risk_limit, skipped, default_stops, ruined)
    unchanged = [s for s in symbols if n and before[s] and all(x == before[s] for x in SIG[s])]
    if unchanged:
        warnings.append(f"The signal for {_names(unchanged)} was already on before the test began and never changed, so there was no "
                        "new signal to trade.")
    return _clean({
        "symbols": symbols, "interval": interval, "start": first, "end": last, "days": days, "bars": n,
        "period_text": f"{_length_text(days, trading_days)} of {_bar_text(interval)}, {_plural(done, 'trade')}",
        "settings": cfg, "metrics": metrics, "benchmark_metrics": {k: bench_all[k] for k in BENCHMARK_KEYS},
        "series": _series(eq, bench, cash0, interval), "yearly_returns": yearly, "monthly_returns": monthly,
        "trades": trades, "open_positions": open_positions,
        "warnings": warnings,
    })


def _benchmark(O, C, n, cash0, fee):
    """Buy every symbol with equal money at the first bar where the strategy could trade, then hold."""
    out = np.full(n, cash0, dtype=float)
    if n > 1:
        each = cash0 / len(O)
        out[1:] = sum(each / (O[s][1] * (1 + fee)) * np.array(C[s][1:]) for s in O)
    return out


# ---------------------------------------------------------------- measures

def compute_metrics(equity, trades, **extra) -> dict:
    """Measures from daily closing account values. Trade measures use finished trades only.

    extra: initial_cash (default: the first value) and interval (for the holding time); any other
    name (exposure, skipped_trades, losses_over_limit, ...) is stored as given.
    """
    interval = extra.pop("interval", "1d")
    base = extra.pop("initial_cash", None)
    if base is None:
        base = float(equity.iloc[0]) if len(equity) else config.INITIAL_CASH
    daily = equity.groupby(equity.index.normalize()).last() if len(equity) else pd.Series(dtype=float)
    values = np.concatenate([[base], daily.to_numpy(dtype=float)])
    final = float(values[-1])
    total = final / base - 1
    drawdown = float((values / np.maximum.accumulate(values) - 1).min())
    days = (daily.index[-1] - daily.index[0]).days if len(daily) else 0

    before = values[:-1]
    returns = np.divide(values[1:], before, out=np.ones(len(before)), where=before > 0) - 1
    spread = float(returns.std(ddof=1)) if len(returns) > 1 else 0.0
    cagr = sharpe = sortino = calmar = None
    if days >= MIN_DAYS_CAGR:
        cagr = (final / base) ** (365.25 / days) - 1 if final > 0 else -1.0
        if drawdown < -1e-12:
            calmar = cagr / -drawdown
    if len(returns) >= MIN_DAYS_SHARPE:
        year = math.sqrt(config.TRADING_DAYS)
        downside = math.sqrt(float(np.mean(np.minimum(returns, 0) ** 2)))
        if spread > 1e-12:
            sharpe = float(returns.mean()) / spread * year
        if downside > 1e-12:
            sortino = float(returns.mean()) / downside * year

    done = [t for t in trades if t["reason"] != "open"]
    pnl = [t["pnl"] for t in done]
    pct = [t["account_pct"] for t in done]
    wins, losses = [p for p in pct if p > 0], [p for p in pct if p <= 0]
    lost = -sum(p for p in pnl if p < 0)
    fees = sum(t["fees"] for t in trades)

    def mean(xs):
        return sum(xs) / len(xs) if xs else 0.0

    m = {"total_return": total, "final_equity": final, "max_drawdown": drawdown, "cagr": cagr, "sharpe": sharpe,
         "sortino": sortino, "calmar": calmar, "volatility": spread * math.sqrt(config.TRADING_DAYS),
         "win_rate": len(wins) / len(done) if done else 0.0,
         "profit_factor": sum(p for p in pnl if p > 0) / lost if lost > 0 else None,
         "num_trades": len(done), "avg_trade": mean(pct), "avg_win": mean(wins), "avg_loss": mean(losses),
         "largest_loss": min(losses, default=0.0), "avg_hold_text": _hold_text([t["bars"] for t in done], interval),
         "exposure": 0.0, "total_fees": fees, "return_before_fees": total + fees / base,
         "long_trades": sum(t["side"] == "long" for t in done), "short_trades": sum(t["side"] == "short" for t in done),
         "long_pnl": sum(t["pnl"] for t in done if t["side"] == "long"),
         "short_pnl": sum(t["pnl"] for t in done if t["side"] == "short"), "skipped_trades": 0, "losses_over_limit": 0}
    m.update(extra)
    return _clean(m)


def _calendar_returns(eq, bench, cash0):
    """Return of each calendar year and month; the first one starts from the opening cash."""
    if not len(eq):
        return [], {}

    def by(series, freq):
        ends = series.groupby(series.index.to_period(freq)).last()
        return ends / ends.shift(1, fill_value=cash0) - 1

    ys, yb, ms = by(eq, "Y"), by(bench, "Y"), by(eq, "M")
    monthly = {}
    for period, value in ms.items():
        monthly.setdefault(str(period.year), [None] * 12)[period.month - 1] = float(value)
    return [{"year": p.year, "strategy": float(ys[p]), "benchmark": float(yb[p])} for p in ys.index], monthly


def _series(eq, bench, cash0, interval):
    """Chart data for every bar, thinned to MAX_POINTS but always with the last point and both worst drops."""
    n = len(eq)
    if n == 0:
        return {"dates": [], "equity": [], "benchmark": [], "drawdown": [], "benchmark_drawdown": []}
    e, b = eq.to_numpy(), bench.to_numpy()
    dd = e / np.maximum(np.maximum.accumulate(e), cash0) - 1
    bd = b / np.maximum(np.maximum.accumulate(b), cash0) - 1
    keep = np.arange(n)
    if n > MAX_POINTS:
        keep = np.unique(np.concatenate([np.linspace(0, n - 1, MAX_POINTS - 2).round().astype(int),
                                         [int(dd.argmin()), int(bd.argmin())]]))
    return {"dates": [_fmt(t, interval) for t in eq.index[keep]], "equity": e[keep].round(4).tolist(),
            "benchmark": b[keep].round(4).tolist(), "drawdown": dd[keep].round(6).tolist(),
            "benchmark_drawdown": bd[keep].round(6).tolist()}


def _names(symbols):
    names = [config.SYMBOL_NAMES.get(s, s) for s in symbols]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _warnings(symbols, interval, days, trading_days, done, trades, over, risk_limit, skipped, default_stops, ruined):
    out = []
    if days < (3 * 365 if interval != "1d" else 365):
        out.append(f"Short test: it covers only {_length_text(days, trading_days)}. The market may have been in one mood the "
                   "whole time, so the result says little about other times.")
    if done < config.MIN_TRADES:
        out.append(f"Only {_plural(done, 'finished trade')}. With fewer than {config.MIN_TRADES}, luck can explain the result.")
    big = [s for s in symbols if s in config.SYMBOL_NAMES and s not in config.FUNDS]
    if big:
        out.append(f"{_names(big)} {'is' if len(big) == 1 else 'are'} in this test because {'it is' if len(big) == 1 else 'they are'} "
                   "among the biggest companies today. Nobody knew that in advance, so past results look better than they "
                   "would have been in real life.")
    other = [s for s in symbols if s not in config.SYMBOL_NAMES and s not in config.FUNDS]
    if other:
        out.append(f"{_names(other)} {'was' if len(other) == 1 else 'were'} picked by hand. If the reason was a strong past, the "
                   "result looks better than it would have been in real life.")
    if any(t["side"] == "short" for t in trades):
        out.append("Short trades leave out the cost of borrowing the shares, so real results would be somewhat worse.")
    if over:
        out.append(f"{_plural(len(over), 'trade')} lost more than the {risk_limit * 100:g}% limit because the price jumped past the "
                   f"stop. The worst one lost {-min(over) * 100:.1f}% of the account.")
    if skipped:
        out.append(f"{_plural(skipped, 'trade')} {'was' if skipped == 1 else 'were'} skipped because the account had no room left "
                   "under its limits.")
    if default_stops:
        out.append(f"The strategy gave no stop for {_plural(default_stops, 'trade')}, so a standard stop "
                   f"{config.DEFAULT_STOP_PCT * 100:g}% away was used.")
    if ruined:
        out.append("The account ran out of money during this test, so later trades were not taken.")
    return out


# ---------------------------------------------------------------- strategies

def backtest_strategy(strategy, params=None, symbols=None, interval=None, start=None, end=None, settings=None, prices=None) -> dict:
    """Backtest a Strategy and return the full BacktestResult. Indicators warm up on the bars before start."""
    interval = interval or strategy.interval
    if interval not in config.INTERVALS:
        raise ValueError(f"Unknown bar size: {interval}. Choose one of {', '.join(config.INTERVALS)}")
    if start is not None and end is not None and _stamp(start) > _stamp(end):
        raise ValueError("The start date must be before the end date")
    if prices is None:
        from .data import get_prices
        prices = get_prices(symbols or strategy.symbols, interval=interval)
    else:
        wanted = symbols or [s for s in strategy.symbols if s in prices] or list(prices)
        missing = [s for s in wanted if s not in prices]
        if missing:
            raise ValueError(f"No prices for {', '.join(missing)}")
        prices = {s: prices[s] for s in wanted}
    index, prices = _aligned(prices)
    if end is not None:   # the strategy never even sees later bars
        _, b = _bounds(index, None, end)
        index, prices = index[:b], {s: df.iloc[:b] for s, df in prices.items()}
    if start is None and interval == "1d" and len(index):
        start = index[-1] - pd.DateOffset(years=config.TEST_YEARS)
    signals = strategy.signals(prices, params) if len(index) else {}
    result = run_backtest(prices, signals, interval=interval, start=start, end=end,
                          flat_at_close=strategy.flat_at_close, settings=settings)
    return {"strategy_id": strategy.id, "name": strategy.meta["name"], "params": _clean(strategy.params_with(params)), **result}


def _signal_arrays(frame, index):
    f = frame if frame.index.equals(index) else frame.reindex(index)
    sig = np.sign(np.nan_to_num(f["signal"].to_numpy(dtype=float)))
    cols = [f[c].to_numpy(dtype=float) if c in f else np.full(len(index), np.nan) for c in ("stop_pct", "target_pct")]
    return [sig] + [np.where(sig != 0, c, np.nan) for c in cols]   # stops only matter while a position is wanted


def _spread(items, k):
    """Up to k items, evenly spread."""
    return [items[i] for i in np.unique(np.linspace(0, len(items) - 1, min(k, len(items))).round().astype(int))] if items else []


def lookahead_check(strategy, prices, params=None, cuts=5) -> dict:
    """Hide the later bars and see whether earlier signals change. An honest strategy gives the same answer.

    Cuts are placed at evenly spread dates (catches whole-history values such as a full-sample maximum) and
    exactly on bars where the signal changes (catches a peek at the next bar).
    """
    index, prices = _aligned(prices)
    n = len(index)
    if n < 3:
        return {"ok": False, "detail": "Not enough price history to check for looking ahead."}
    full = strategy.signals(prices, params)
    arrays = {s: _signal_arrays(full[s], index) for s in prices if s in full}
    changes = {1: set(), -1: set(), 0: set()}
    for sig, _, _ in arrays.values():
        for t in np.flatnonzero(np.diff(sig)) + 1:
            changes[int(sig[t])].add(int(t))
    picks = {int(n * (i + 1) / (cuts + 1)) for i in range(cuts)}
    for bars in changes.values():
        picks.update(_spread(sorted(t for t in bars if t < n - 1), max(2, cuts // 2)))

    def when(t):
        return f"{index[t]:%Y-%m-%d %H:%M}".removesuffix(" 00:00")

    for cut in sorted(t for t in picks if 1 <= t < n - 1):
        try:
            part = strategy.signals({s: df.iloc[:cut + 1] for s, df in prices.items()}, params)
        except Exception as e:
            return {"ok": False, "detail": f"The strategy stopped with an error when it was given prices only up to {when(cut)}: {e}"}
        for s, whole in arrays.items():
            if s not in part:
                return {"ok": False, "detail": f"The strategy gave no signals for {s} with prices only up to {when(cut)}."}
            for name, x, y in zip(("signal", "stop", "target"), whole, _signal_arrays(part[s], index[:cut + 1])):
                bad = ~np.isclose(x[:cut + 1], y, rtol=1e-6, atol=1e-9, equal_nan=True)
                if bad.any():
                    return {"ok": False, "detail": f"The strategy looks into the future: its {name} for {s} on "
                                                   f"{when(int(np.flatnonzero(bad)[-1]))} changes when prices after {when(cut)} are hidden."}
    if not any(changes.values()):
        return {"ok": True, "detail": "The strategy never asked for a trade on this data, so there was little to check."}
    return {"ok": True, "detail": "The signals stay the same when later prices are hidden, so the strategy does not look into the future."}
