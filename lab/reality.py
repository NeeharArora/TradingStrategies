"""Would this have worked in real life? Eight plain checks on one strategy. See CONTRACT.md."""
import math
import time

import numpy as np
import pandas as pd

from . import config, data, engine
from .strategy import load_strategy

MAX_VARIATIONS = 12        # most runs in the nearby-settings check
TIME_BUDGET = 11.0         # seconds after which no new variation is started
NUDGE = 0.20               # how far each setting is moved
RESAMPLES = 5_000          # bootstrap size
SEED = 7                   # fixed, so the same strategy always gets the same answer
MIN_LATER_TRADES = 10      # fewer later trades than this says little
MIN_DAYS_DAILY = 3 * 365   # "enough time" for daily bars
MIN_DAYS_INTRADAY = 180    # "enough time" for intraday bars

DISCLAIMER = ("This is a test on past prices with fake money. Passing does not mean the strategy will make money in the future, "
              "and nothing here is advice to trade.")


# ---------- small helpers ----------

def _num(x):
    """A finite float, or None."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _pct(x, digits=1):
    x = _num(x)
    if x is None:
        return "unknown"
    text = f"{x * 100:,.{digits}f}%"
    return text[1:] if text.startswith("-") and not text.strip("-0.,%") else text


def _moved(x):
    """'made 4.2%' or 'lost 3.0%'."""
    x = _num(x) or 0.0
    return f"made {_pct(x)}" if x > 0 else f"lost {_pct(-x)}" if x < 0 else "made nothing"


def _span(days):
    days = int(days or 0)
    if days >= 700:
        return f"{days / 365.25:.0f} years"
    return f"{days / 30.4:.0f} months" if days >= 60 else f"{days} days"


def _label(ts, interval):
    return ts.strftime("%Y-%m-%d" if interval == "1d" else "%Y-%m-%dT%H:%M")


def clean_json(x):
    """Plain Python types only, and null instead of NaN or Infinity."""
    if isinstance(x, dict):
        return {str(k): clean_json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean_json(v) for v in x]
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    return x


def _closed(result):
    return [t for t in result.get("trades", []) if t.get("exit_time") and t.get("reason") != "open"]


def _check(id, name, status, summary, why, worry=""):
    return {"id": id, "name": name, "status": status, "summary": summary, "why": why, "_worry": worry}


# ---------- the checks ----------

def split_window(index, start, end, interval):
    """(last bar of the earlier part, first bar of the later part) inside the tested period; intraday splits between days."""
    stop = pd.Timestamp(end)
    if stop == stop.normalize():
        stop += pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    window = index[(index >= pd.Timestamp(start)) & (index <= stop)]
    days = window.normalize().unique()
    if len(days) < 4:
        return None
    first_day = days[max(1, int(round(len(days) * (1 - config.HOLDOUT_FRACTION))))]
    return window[window < first_day][-1], window[window >= first_day][0]


def check_holdout(kind, before, after, split_text):
    if kind == "user":
        name = "Works on held-back data"
        why = ("The last 30% of history was held back and judged on its own. A strategy that only fits the past it was built on usually falls "
               "apart here. It stops being held back once you change the strategy because of this result.")
    else:
        name = "Works on later data"
        why = ("The last 30% of history is judged on its own, to see if the idea kept working. This is later data, not unseen data: "
               "these textbook settings were already well known.")
    why += " It is never proof about the future."
    if before is None or after is None:
        return _check("holdout", name, "warn", "There is too little history to split into an earlier and a later part.", why,
                      "there is too little history to test a later period")
    b, a = before["metrics"], after["metrics"]
    rb, ra = _num(b.get("total_return")) or 0.0, _num(a.get("total_return")) or 0.0
    nb, na = len(_closed(before)), len(_closed(after))
    tb, ta = _num(b.get("avg_trade")) or 0.0, _num(a.get("avg_trade")) or 0.0
    text = (f"Before {split_text} it {_moved(rb)} over {nb} trades. From then on it {_moved(ra)} over {na} trades "
            f"(average trade {_pct(tb, 2)} of the account before, {_pct(ta, 2)} after).")
    if ra < 0:
        return _check("holdout", name, "fail", text, why, f"it lost {_pct(-ra)} on the later data")
    if na < MIN_LATER_TRADES:
        return _check("holdout", name, "warn", text + f" Fewer than {MIN_LATER_TRADES} later trades say very little.", why,
                      f"only {na} trades fell in the later period")
    if ra == 0:
        return _check("holdout", name, "warn", text, why, "it made nothing on the later data")
    if rb <= 0:
        return _check("holdout", name, "warn", text + " It only worked in one of the two parts.", why, "it did not make money in the earlier part")
    if ta < 0.5 * tb:
        return _check("holdout", name, "warn", text + " The average trade got much weaker.", why, "its trades got much weaker on the later data")
    return _check("holdout", name, "pass", text, why)


def check_enough_trades(n, days, interval):
    need = MIN_DAYS_DAILY if interval == "1d" else MIN_DAYS_INTRADAY
    why = "A handful of trades, or a few weeks of prices, can look great or terrible by pure chance."
    name = "Enough trades to judge"
    text = f"It finished {n} trades in {_span(days)}."
    if n < config.MIN_TRADES:
        return _check("enough_trades", name, "fail", text + f" At least {config.MIN_TRADES} are needed.", why, f"there were only {n} trades")
    if days < need:
        return _check("enough_trades", name, "warn", text + f" That is enough trades but a short time: at least {_span(need)} would show more kinds of market.",
                      why, f"the test covers only {_span(days)}")
    return _check("enough_trades", name, "pass", text, why)


def check_fees(base, doubled, cost_bps):
    m, d = base["metrics"], doubled["metrics"]
    r, rd = _num(m.get("total_return")) or 0.0, _num(d.get("total_return")) or 0.0
    fee = cost_bps / 10_000
    name = "Survives higher costs"
    why = "Real orders fill at slightly worse prices than a test assumes. A strategy that only works with cheap, perfect fills will not work for real."
    text = (f"With the normal cost of {_pct(fee, 2)} per buy or sell it {_moved(r)}. With costs doubled to {_pct(2 * fee, 2)}, to allow for worse "
            f"fills, it {_moved(rd)}. Fees in the normal test came to ${_num(m.get('total_fees')) or 0:,.0f}.")
    if r <= 0:
        return _check("fees", name, "fail", text, why, "it did not make money even with normal costs")
    if rd <= 0:
        return _check("fees", name, "fail", text, why, "doubling the costs wipes out the profit")
    if rd < 0.4 * r:
        return _check("fees", name, "warn", text + " Most of the profit goes when costs rise.", why, "higher costs take most of the profit")
    return _check("fees", name, "pass", text, why)


def nearby_settings(meta_params, params, limit=MAX_VARIATIONS):
    """[(label, params)] with one number setting moved about 20% down or up, inside its limits."""
    out = []
    for key, value in params.items():
        spec = meta_params.get(key, {})
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        whole = isinstance(value, int)
        step = _num(spec.get("step")) or (1 if whole else 0)
        lo, hi = _num(spec.get("min")), _num(spec.get("max"))
        for sign in (-1, 1):
            move = abs(value) * NUDGE
            if step:
                move = max(1, round(move / step)) * step
            new = value + sign * move
            new = new if lo is None else max(lo, new)
            new = new if hi is None else min(hi, new)
            new = int(round(new)) if whole else round(float(new), 10)
            if new != value:
                out.append((f"{spec.get('label', key)} = {new:g}", {**params, key: new}))
    if len(out) > limit:   # too many settings: spread the runs evenly over all of them
        out = [out[int(i)] for i in np.linspace(0, len(out) - 1, limit).round()]
    first = [x for i, x in enumerate(out) if i % 4 in (0, 3)]   # one move per setting first, in case time runs out
    return first + [x for x in out if x not in first]


def check_nearby(returns, base_return, skipped=0, late=0):
    """returns: [(label, total_return)] of the variations that ran; skipped = not allowed by the strategy, late = no time left."""
    name = "Works with nearby settings"
    why = "If a small change to a setting turns profit into loss, the original settings were probably lucky."
    if not returns:
        if skipped or late:
            return _check("nearby_settings", name, "warn", "None of the nearby settings could be tested.", why, "nearby settings could not be tested")
        return _check("nearby_settings", name, "pass", "This strategy has no number settings to move, so there is nothing that could be fine-tuned to the past.", why)
    good = sum(r > 0 for _, r in returns)
    share = good / len(returns)
    worst = min(returns, key=lambda x: x[1])
    text = (f"Each setting was moved about 20% down and up: {good} of {len(returns)} variations made money. "
            f"The original {_moved(base_return)}; the weakest variation ({worst[0]}) {_moved(worst[1])}.")
    if skipped:
        text += f" {skipped} more did not fit this strategy's rules."
    if late:
        text += f" {late} more were left out to keep this check quick."
    status = "pass" if share >= 0.8 else "warn" if share >= 0.5 else "fail"
    return _check("nearby_settings", name, status, text, why, f"{f'only {good}' if good else 'none'} of {len(returns)} nearby settings made money")


def period_profits(series, interval, days):
    """([(label, dollars, return)], word) per calendar year (long daily tests) or per equal slice of time."""
    if len(series.get("dates", [])) < 3:
        return [], "periods"
    eq = pd.Series([float(v) for v in series["equity"]], index=pd.DatetimeIndex([pd.Timestamp(d) for d in series["dates"]]))
    first, last = eq.index[0], eq.index[-1]
    if interval == "1d" and days >= MIN_DAYS_DAILY:
        stub = pd.Timedelta(days=90)   # a stub year of under 90 days joins its neighbour
        edges = [pd.Timestamp(y, 1, 1) for y in range(first.year + 1, last.year + 1)]
        edges = [e for e in edges if e - first >= stub and last - e >= stub]
        names, word = [str(edges[0].year - 1)] + [str(e.year) for e in edges], "years"
    else:
        n = 8 if days >= 365 else 6
        edges = [first + (last - first) * k / n for k in range(1, n)]
        names, word = [str(k + 1) for k in range(n)], f"equal slices of about {max(1, round(days / n))} days"
    values = [eq.iloc[0]] + [eq[eq.index < e].iloc[-1] for e in edges] + [eq.iloc[-1]]
    return [(name, b - a, b / a - 1 if a else 0.0) for name, a, b in zip(names, values, values[1:])], word


def check_steady(base, interval):
    name = "Steady over time"
    why = "Profit that comes from one lucky trade or one special year is unlikely to repeat."
    periods, word = period_profits(base["series"], interval, base.get("days") or 0)
    trades = _closed(base)
    if not periods or not trades:
        return _check("steady", name, "warn", "There is too little history to look at separate periods.", why, "there are too few periods to compare")
    good, total = sum(p[1] > 0 for p in periods), len(periods)
    share = good / total
    worst, best = min(periods, key=lambda p: p[2]), max(periods, key=lambda p: p[1])
    text = f"It made money in {good} of {total} {word}. The weakest one {_moved(worst[2])}" + (f" ({worst[0]})." if word == "years" else ".")
    net = sum(p[1] for p in periods)
    if net <= 0:
        return _check("steady", name, "fail", text + " Over the whole test it did not make money.", why, "it did not make money over the whole test")
    best_trade = max(_num(t.get("pnl")) or 0.0 for t in trades)
    text += f" The best single trade brought ${best_trade:,.0f} and the best period ${best[1]:,.0f}, against ${net:,.0f} of total profit."
    if best_trade >= net:
        return _check("steady", name, "fail", text + " Without that one trade there is no profit.", why, "one trade made all the profit")
    if share < 0.4:
        return _check("steady", name, "fail", text, why, f"it made money in only {good} of {total} periods")
    if best_trade >= 0.5 * net:
        return _check("steady", name, "warn", text, why, "one trade made most of the profit")
    if best[1] >= 0.8 * net:
        return _check("steady", name, "warn", text, why, "one period made nearly all the profit")
    if share < 0.6:
        return _check("steady", name, "warn", text, why, f"it made money in only {good} of {total} periods")
    return _check("steady", name, "pass", text, why)


def check_beats_holding(base, companies):
    m, b = base["metrics"], base["benchmark_metrics"]
    r, h = _num(m.get("total_return")) or 0.0, _num(b.get("total_return")) or 0.0
    dr, dh = abs(_num(m.get("max_drawdown")) or 0.0), abs(_num(b.get("max_drawdown")) or 0.0)
    name = "Compared with just holding"
    why = "Buying and holding takes no work. A strategy should either earn more or give a clearly smoother ride."
    if companies:
        why += " Holding looks extra good here because these companies were picked for being big today."
    text = (f"The strategy {_moved(r)} and its largest drop was {_pct(dr)}. Simply buying and holding the same symbols {_moved(h)}, "
            f"with a largest drop of {_pct(dh)}.")
    if r > 0 and r >= h:
        return _check("beats_holding", name, "pass", text, why)
    if r > 0 and dr <= 0.6 * dh:
        return _check("beats_holding", name, "warn", text + " It earned less, but with a clearly smaller drop.", why, "simply holding earned more")
    if r >= h:
        return _check("beats_holding", name, "warn", text + " It did no worse than holding, but it made no money.", why, "it made no money")
    return _check("beats_holding", name, "fail", text, why, "simply holding did better")


def chance_of_no_edge(trades, resamples=RESAMPLES, seed=SEED):
    """Share of redraws in which the average trade is zero or worse. Trades opened on one day stay together, because they move together."""
    days = {}
    for t in trades:
        x = _num(t.get("account_pct"))
        if x is not None:
            day = str(t["entry_time"])[:10]
            days[day] = days.get(day, 0.0) + x
    if not days:
        return None
    sums = np.array(list(days.values()))
    rng = np.random.default_rng(seed)
    bad = done = 0
    while done < resamples:   # in batches, so thousands of trades do not need much memory
        k = min(500, resamples - done)
        bad += int((sums[rng.integers(0, len(sums), (k, len(sums)))].sum(axis=1) <= 1e-15).sum())   # the sum and the average share a sign
        done += k
    return bad / resamples


def check_luck(base):
    name = "Unlikely to be luck"
    why = "A bad idea can look good by luck. This redraws the strategy's own trades thousands of times to see how often the profit disappears."
    trades = _closed(base)
    p = chance_of_no_edge(trades)
    if p is None:
        return _check("luck", name, "fail", "There were no finished trades to examine.", why, "there were no trades")
    avg = float(np.mean([_num(t.get("account_pct")) or 0.0 for t in trades]))
    shown = "less than 0.1%" if p < 0.001 else _pct(p)
    text = (f"The average trade changed the account by {_pct(avg, 2)}. In {shown} of {RESAMPLES:,} redraws of its {len(trades)} trades, "
            "the average was zero or worse.")
    status = "pass" if p <= 0.05 else "warn" if p <= 0.20 else "fail"
    return _check("luck", name, status, text, why, "the profit could easily be luck" if avg > 0 else "the average trade lost money")


def check_no_peeking(look):
    name = "Does not peek at the future"
    why = "In real life nobody knows tomorrow's price. A test that uses it by mistake shows profits that can never happen."
    detail = str(look.get("detail") or "").strip()   # the engine words it, including the bar where a signal changed
    if look.get("ok"):
        return _check("no_peeking", name, "pass", detail or "The signals stay the same when later prices are hidden.", why)
    return _check("no_peeking", name, "fail", detail or "The signals change when later prices are hidden.", why, "it seems to use future prices")


# ---------- the verdict ----------

def decide(checks, n_trades, days, total_return, after_return, split_text):
    """(verdict, headline). Peeking comes first, then too few trades, then a loss on the later data."""
    by = {c["id"]: c for c in checks}
    n_pass, total = sum(c["status"] == "pass" for c in checks), len(checks)
    if by["no_peeking"]["status"] == "fail":
        return "failed", "These results cannot be trusted: the strategy did not pass the test that it only uses prices known at the time."
    if n_trades < config.MIN_TRADES:
        return "not_enough_data", f"Too few trades to judge: it finished {n_trades} in {_span(days)}, and at least {config.MIN_TRADES} are needed."
    if after_return is not None and after_return < 0:
        return "failed", f"It did not hold up: on the later data (from {split_text}) it lost {_pct(-after_return)}."
    fails = [c for c in checks if c["status"] == "fail"]
    warns = [c for c in checks if c["status"] == "warn"]
    solid = by["enough_trades"]["status"] == by["holdout"]["status"] == "pass"
    if not fails and solid and n_pass >= total - 1:
        extra = f" One weak spot: {warns[0]['_worry']}." if warns else ""
        return "passed", f"It held up on past data: {n_pass} of {total} checks passed over {_span(days)}.{extra} That is encouraging, not a promise."
    if total_return <= 0:
        return "mixed", (f"Not convincing: it {_moved(total_return)} over the whole test, even though it did not lose on the later data. "
                         f"Only {n_pass} of {total} checks passed.")
    worries = [c["_worry"] for c in fails + warns if c["_worry"]][:2]
    return "mixed", f"Mixed result: {n_pass} of {total} checks passed. Main worry: {' and '.join(worries)}."


def check_strategy(strategy, params=None, symbols=None, interval=None):
    began = time.perf_counter()
    if isinstance(strategy, str):
        strategy = load_strategy(strategy)
    params = strategy.params_with(params)
    interval = interval or strategy.interval
    prices = data.get_prices(symbols or strategy.symbols, interval)
    symbols = list(prices)

    def run(p=params, **kw):
        return engine.backtest_strategy(strategy, params=p, symbols=symbols, interval=interval, prices=prices, **kw)

    base = run()
    start, end = base["start"], base["end"]
    cost = float(base.get("settings", {}).get("cost_bps", config.COST_BPS))
    cut = split_window(next(iter(prices.values())).index, start, end, interval)
    before = after = None
    split_text = ""
    if cut:
        split_text = cut[1].strftime("%Y-%m-%d")
        before = run(start=start, end=_label(cut[0], interval))
        after = run(start=_label(cut[1], interval), end=end)
    doubled = run(start=start, end=end, settings={"cost_bps": 2 * cost})
    look = engine.lookahead_check(strategy, prices, params)

    returns, skipped, late = [], 0, 0
    for label, p in nearby_settings(strategy.meta.get("params", {}), params):
        if time.perf_counter() - began > TIME_BUDGET:
            late += 1
            continue
        try:
            returns.append((label, _num(run(p, start=start, end=end)["metrics"].get("total_return")) or 0.0))
        except ValueError:   # a combination the strategy does not allow, such as fast above slow
            skipped += 1

    n, days = len(_closed(base)), base.get("days") or 0
    companies = [s for s in symbols if s not in config.FUNDS]
    checks = [check_holdout(strategy.kind, before, after, split_text),
              check_enough_trades(n, days, interval),
              check_fees(base, doubled, cost),
              check_nearby(returns, base["metrics"].get("total_return"), skipped, late),
              check_steady(base, interval),
              check_beats_holding(base, companies),
              check_luck(base),
              check_no_peeking(look)]
    after_return = _num(after["metrics"].get("total_return")) if after else None
    verdict, headline = decide(checks, n, days, _num(base["metrics"].get("total_return")) or 0.0, after_return, split_text)
    disclaimer = DISCLAIMER
    if companies:
        disclaimer += " The companies tested were chosen because they are big today, which makes past results look better than they would have been."
    return clean_json({
        "strategy_id": strategy.id, "name": strategy.meta["name"], "params": params, "symbols": symbols, "interval": interval,
        "verdict": verdict, "headline": headline,
        "passed": sum(c["status"] == "pass" for c in checks), "total": len(checks), "period_text": base.get("period_text", ""),
        "checks": [{k: v for k, v in c.items() if k != "_worry"} for c in checks],
        "split": {"date": split_text, "before": {"metrics": before["metrics"] if before else {}},
                  "after": {"metrics": after["metrics"] if after else {}},
                  "benchmark_after": {"metrics": after["benchmark_metrics"] if after else {}}},
        "series": base["series"], "disclaimer": disclaimer})
