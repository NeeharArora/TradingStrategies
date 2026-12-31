"""The structured description of a strategy that the chat fills in, and what can be worked out from it.

spec = {symbols, interval, direction, sides: {long: {entry, exit}, short: {entry, exit}}, filters, filter_side,
        exit_mode, max_bars, stop, target, flat_at_close, name}
A rule (entry or exit) is a list of alternatives (OR); each alternative is a list of conditions that must all hold (AND).
A condition compares two operands: {"op": "above", "left": {"k": "rsi", "n": 14}, "right": {"k": "num", "v": 30}},
or is {"op": "streak", "dir": "up", "n": 3, "by": "open"} or {"op": "time", "from": 600, "to": 900} (minutes after midnight, New York).
"""
import copy
import math
import re

from .. import config

OPS = {"above": "is above", "below": "is below", "crosses_above": "crosses above", "crosses_below": "crosses below"}
FLIP = {"above": "below", "below": "above", "crosses_above": "crosses_below", "crosses_below": "crosses_above"}
SWAP = {"highest": "lowest", "lowest": "highest", "bb_upper": "bb_lower", "bb_lower": "bb_upper", "or_high": "or_low", "or_low": "or_high",
        "high": "low", "low": "high"}
SCALE = {**{k: "price" for k in ("price", "open", "high", "low", "sma", "ema", "bb_upper", "bb_lower", "bb_mid", "vwap", "or_high", "or_low",
                                 "highest", "lowest")},
         "rsi": "osc", "stoch": "osc", "adx": "strength", "roc": "roc", "macd": "macd", "macd_signal": "macd", "macd_hist": "macd",
         "volume": "volume", "vol_avg": "volume", "num": "num"}
DEFAULT_N = {"rsi": 14, "sma": 50, "ema": 20, "bb_upper": 20, "bb_lower": 20, "bb_mid": 20, "stoch": 14, "adx": 14, "roc": 10, "vol_avg": 20,
             "highest": 20, "lowest": 20, "or_high": 30, "or_low": 30}
SHORT_NAME = {"rsi": "RSI", "sma": "SMA", "ema": "EMA", "bb_upper": "Bollinger", "bb_lower": "Bollinger", "bb_mid": "Bollinger", "stoch": "Stochastic",
              "adx": "ADX", "roc": "Momentum", "vol_avg": "Volume", "volume": "Volume", "highest": "Breakout", "lowest": "Breakout", "vwap": "VWAP",
              "or_high": "Opening Range", "or_low": "Opening Range", "macd": "MACD", "macd_signal": "MACD", "macd_hist": "MACD"}
INTRADAY_ONLY = {"vwap", "or_high", "or_low"}
MINUTES = {k: v["minutes"] for k, v in config.INTERVALS.items()}
BARS_PER_DAY = {k: 1 if m >= 1440 else math.ceil(390 / m) for k, m in MINUTES.items()}
# roughly how many bars of free history there are, to refuse averages that are longer than the data
HISTORY_BARS = {"1m": 2000, "5m": 3000, "15m": 1000, "30m": 500, "60m": 3400, "1d": 5000}


class CannotBuild(ValueError):
    """A rule that cannot be turned into a strategy. The message is shown to the user."""


def new_spec() -> dict:
    return {"symbols": [], "interval": None, "direction": None, "sides": {"long": {"entry": None, "exit": None}, "short": {"entry": None, "exit": None}},
            "filters": [], "filter_side": "long", "filter_asked": False, "exit_mode": None, "max_bars": None, "stop": None, "target": None,
            "flat_at_close": None, "name": None, "pending": None, "unclear": []}


def other(side: str) -> str:
    return "short" if side == "long" else "long"


def is_intraday(interval) -> bool:
    return MINUTES.get(interval or "1d", 1440) < 1440


def label(interval) -> str:
    return config.INTERVALS[interval]["label"]


def bar_size(interval) -> str:
    """For use before "bars" or "chart": 5-minute, 1-hour, daily."""
    n, unit = label(interval).split()
    return "daily" if unit.startswith("day") else f"{n}-{unit.rstrip('s')}"


def bars(n, unit, interval) -> int:
    """Turn '20 days' or '2 hours' into a number of bars."""
    interval = interval or "1d"
    per_day, minutes = BARS_PER_DAY[interval], MINUTES[interval]
    if unit in (None, "bar"):
        return int(n)
    if unit in ("day", "week", "month"):
        return int(n * {"day": 1, "week": 5, "month": 21}[unit] * per_day)
    total = n * (60 if unit == "hour" else 1)
    if minutes >= 1440:
        raise CannotBuild(f"{n:g} {unit}s is shorter than one daily bar. Choose a smaller bar size for that, such as 15 minutes.")
    return max(1, round(total / minutes))


# ------------------------------------------------------------------ walking and mirroring

def conditions(spec) -> list[dict]:
    out = list(spec["filters"])
    for side in spec["sides"].values():
        for rule in (side["entry"], side["exit"]):
            for alt in rule or []:
                out += alt
    return out


def operands(cond) -> list[dict]:
    return [cond[s] for s in ("left", "right") if isinstance(cond.get(s), dict)]


def needs_intraday(spec) -> bool:
    return bool(spec["flat_at_close"]) or any(c["op"] == "time" or any(o["k"] in INTRADAY_ONLY for o in operands(c)) for c in conditions(spec))


def mirror_condition(c: dict) -> dict:
    c = copy.deepcopy(c)
    if c["op"] == "time":
        return c
    if c["op"] == "streak":
        c["dir"] = "down" if c["dir"] == "up" else "up"
        return c
    scale = SCALE[c["left"]["k"]]
    if scale in ("volume", "strength"):       # activity and trend strength mean the same for both directions
        return c
    c["op"] = FLIP[c["op"]]
    for o in operands(c):
        if o["k"] in SWAP:
            o["k"] = SWAP[o["k"]]
        elif o["k"] == "num":
            if scale == "price":
                raise CannotBuild(f"A rule with a fixed price ({o['v']:g}) has no mirror image for shorts.")
            if scale == "osc":
                o["v"], o["flip"] = 100 - o["v"], None if o.get("flip") else "100-"
            else:
                o["v"], o["flip"] = -o["v"], None if o.get("flip") else "-"
    return c


def mirror(rule):
    return [[mirror_condition(c) for c in alt] for alt in rule] if rule else rule


# ------------------------------------------------------------------ settings (numbers the user can change later)

class _Params:
    def __init__(self):
        self.items, self.shared = {}, {}

    def add(self, name, default, text, lo, hi, step, share=None):
        if share is not None and share in self.shared:
            return self.shared[share]
        base, i = name, 2
        while name in self.items:
            name, i = f"{base}_{i}", i + 1
        self.items[name] = {"default": default, "min": lo, "max": hi, "step": step, "label": text}
        if share is not None:
            self.shared[share] = name
        return name


def _add_params(rule_conds, role, params, interval):
    for c in rule_conds:
        if c["op"] == "streak":
            c["p"] = params.add("bars_in_a_row", int(c["n"]), f"{role}: bars in a row", 1, max(10, int(c["n"]) * 2), 1)
        for o in operands(c):
            k = o["k"]
            if k == "num":
                left, v = c["left"]["k"], float(o["v"])
                what = {"rsi": "RSI level", "stoch": "Stochastic level", "adx": "ADX level", "roc": "price change (%)"}.get(left, "MACD level" if left.startswith("macd") else "price level")
                name = {"rsi": "rsi", "stoch": "stochastic", "adx": "adx", "roc": "change"}.get(left, "macd" if left.startswith("macd") else "price") + "_level"
                if SCALE[left] in ("osc", "strength"):
                    lo, hi, step = 0.0, 100.0, 1.0 if v == int(v) else 0.5
                elif SCALE[left] == "price":
                    lo, hi, step = 0.0, max(10.0, v * 5), 1.0
                else:
                    lo, hi, step = -max(20.0, abs(v) * 4), max(20.0, abs(v) * 4), 0.5
                o["p"] = params.add(f"{role.split()[0].lower()}_{name}", v, f"{role}: {what}", lo, hi, step)
            elif k in DEFAULT_N:
                n, unit = o.get("n") or DEFAULT_N[k], o.get("u")
                if k in ("or_high", "or_low"):
                    o["p"] = params.add("opening_minutes", int(n), "Opening range (minutes)", 1, max(120, int(n) * 2), 1, ("or", n))
                    continue
                count = bars(n, unit, interval)
                kind = {"bb_upper": "bb", "bb_lower": "bb", "bb_mid": "bb", "highest": "hl", "lowest": "hl"}.get(k, k)
                base, text = {"rsi": ("rsi_length", "RSI length (bars)"), "sma": (f"sma_{n}", f"{say_length(n, unit)} simple average: length (bars)"),
                              "ema": (f"ema_{n}", f"{say_length(n, unit)} EMA: length (bars)"), "bb": ("band_length", "Bollinger Bands: length (bars)"),
                              "stoch": ("stochastic_length", "Stochastic length (bars)"), "adx": ("adx_length", "ADX length (bars)"),
                              "roc": ("change_bars", "Price change measured over (bars)"), "vol_avg": ("volume_bars", "Volume average: length (bars)"),
                              "hl": ("lookback", "High/low lookback (bars)")}[kind]
                o["p"] = params.add(base, count, text, 1 if kind in ("roc", "hl") else 2, max(50, count * 4), 1, (kind, n, unit))
                if kind == "bb":
                    m = float(o.get("m") or 2)
                    o["pm"] = params.add("band_width", m, "Bollinger Bands: width", min(0.5, m), max(5.0, m * 2), 0.1, ("bbm", n, unit, m))
                if k == "vol_avg":
                    m = float(o.get("m") or 1)
                    o["pm"] = params.add("volume_multiple", m, "Volume compared with its average (times)", min(0.1, m), max(5.0, m * 2), 0.1, ("volm", n, unit, m))


def effective(spec) -> dict:
    """The full rules for each traded side, with every number tied to a named setting."""
    s = copy.deepcopy(spec)
    interval, direction = s["interval"] or "1d", s["direction"] or ("short" if not s["sides"]["long"]["entry"] else "long")
    params, sides = _Params(), s["sides"]
    names = {("long", "entry"): "Buy", ("long", "exit"): "Sell", ("short", "entry"): "Short", ("short", "exit"): "Cover"}
    for side in ("long", "short"):
        for part in ("entry", "exit"):
            for alt in sides[side][part] or []:
                _add_params(alt, names[side, part], params, interval)
    _add_params(s["filters"], "Filter", params, interval)
    out = {"long": None, "short": None}
    active = ["long", "short"] if direction == "both" else [direction]
    for side in active:
        o = other(side)
        own = sides[side]["entry"]
        entry = own or mirror(sides[o]["entry"])
        if not entry:
            raise CannotBuild("There is no rule for getting into a trade yet.")
        exit_, exit_mirrored = sides[side]["exit"], False
        if not exit_ and sides[o]["exit"]:
            exit_, exit_mirrored = mirror(sides[o]["exit"]), True
        if not exit_ and s["exit_mode"] == "opposite":
            exit_ = None if direction == "both" and not s["filters"] else (sides[o]["entry"] or mirror(entry))
        filters = s["filters"] if side == s["filter_side"] else [mirror_condition(c) for c in s["filters"]]
        out[side] = {"entry": [alt + copy.deepcopy(filters) for alt in entry], "exit": copy.deepcopy(exit_), "mirrored": not own, "exit_mirrored": exit_mirrored}
    if s["max_bars"]:
        n = bars(s["max_bars"]["n"], s["max_bars"].get("u"), interval)
        params.add("max_bars", n, "Longest time in a trade (bars)", 1, max(100, n * 4), 1)
    stop, target = s["stop"] or {"kind": "pct", "v": 2.0}, s["target"] or {"kind": "none"}
    if stop["kind"] == "pct":
        params.add("stop_percent", float(stop["v"]), "Stop-loss (% from entry)", 0.1, max(20.0, stop["v"] * 2.0), 0.1)
    else:
        params.add("stop_atr", float(stop["v"]), "Stop-loss (times the normal bar range, ATR)", 0.1, max(10.0, stop["v"] * 2.0), 0.1)
    if target["kind"] == "pct":
        params.add("target_percent", float(target["v"]), "Profit target (% from entry)", 0.1, max(50.0, target["v"] * 2.0), 0.1)
    elif target["kind"] == "r":
        params.add("target_multiple", float(target["v"]), "Profit target (times the stop distance)", 0.1, max(10.0, target["v"] * 2.0), 0.1)
    return {**out, "direction": direction, "params": params.items, "stop": stop, "target": target, "interval": interval,
            "max_bars": bool(s["max_bars"]), "flat_at_close": bool(s["flat_at_close"])}


def problems(spec) -> list[str]:
    """Reasons the spec cannot be built as it stands, in plain words."""
    out = []
    try:
        e = effective(spec)
    except CannotBuild as err:
        return [str(err)]
    if spec["interval"] and not is_intraday(spec["interval"]) and needs_intraday(spec):
        out.append("VWAP, the opening range, times of day and closing at the end of the day only make sense on bars shorter than a day.")
    for c in conditions(spec):
        if c.get("right", {}).get("k") == "num" and SCALE[c["left"]["k"]] in ("osc", "strength") and not 0 <= c["right"]["v"] <= 100:
            out.append(f"{say_condition(c)}: this value always stays between 0 and 100.")
    if spec["interval"]:
        have = HISTORY_BARS[spec["interval"]]
        for c in conditions(spec):
            for o in operands(c):
                if o["k"] in DEFAULT_N and o["k"] not in ("or_high", "or_low"):
                    n = bars(o.get("n") or DEFAULT_N[o["k"]], o.get("u"), spec["interval"])
                    if n > have * 0.6:
                        out.append(f"{say_operand(o, spec['interval'])} needs {n:,} bars, but the free data only has about {have:,} {bar_size(spec['interval'])} bars. "
                                   "Use a longer bar size or a shorter length.")
    del e
    return list(dict.fromkeys(out))


# ------------------------------------------------------------------ plain English

def say_length(n, unit) -> str:
    return f"{n:g}-{unit or 'bar'}"


def say_operand(o, interval=None) -> str:
    k = o["k"]
    if k == "num":
        return f"{o['v']:g}"
    n, unit = o.get("n") or DEFAULT_N.get(k), o.get("u")
    length = say_length(n, unit) if n else ""
    if unit not in (None, "bar") and interval and k not in ("or_high", "or_low"):
        try:
            count = bars(n, unit, interval)
            if count != n:
                length = f"{length} ({count:,} bars)"
        except CannotBuild:
            pass
    return {"price": "the price", "open": "the opening price", "high": "the bar's high", "low": "the bar's low", "vwap": "VWAP (today's average price)",
            "sma": f"the {length} simple average", "ema": f"the {length} EMA", "rsi": f"the {length} RSI", "stoch": f"the {length} Stochastic",
            "adx": f"the {length} ADX (trend strength)", "roc": f"the {length} price change", "macd": "the MACD line", "macd_signal": "its signal line",
            "macd_hist": "the MACD histogram", "bb_upper": f"the upper Bollinger Band ({length})", "bb_lower": f"the lower Bollinger Band ({length})",
            "bb_mid": f"the middle Bollinger Band ({length})", "or_high": f"the high of the first {n:g} minutes" if n else "", "or_low": f"the low of the first {n:g} minutes" if n else "",
            "highest": f"the previous {length} high", "lowest": f"the previous {length} low", "volume": "the volume",
            "vol_avg": (f"{o.get('m') or 1:g} times " if (o.get("m") or 1) != 1 else "") + f"its {length} average"}[k]


def say_clock(m) -> str:
    return f"{(m // 60 - 1) % 12 + 1}:{m % 60:02d} {'am' if m < 720 else 'pm'}"


def say_condition(c, interval=None) -> str:
    if c["op"] == "streak":
        what = ("green" if c["dir"] == "up" else "red") if c["by"] == "open" else ("rising" if c["dir"] == "up" else "falling")
        return f"there have been {c['n']} {what} bars in a row"
    if c["op"] == "time":
        if c.get("from") is not None and c.get("to") is not None:
            return f"the time is between {say_clock(c['from'])} and {say_clock(c['to'])} New York time"
        return f"the time is {'after ' + say_clock(c['from']) if c.get('from') is not None else 'before ' + say_clock(c['to'])} New York time"
    text = f"{say_operand(c['left'], interval)} {OPS[c['op']]} {say_operand(c['right'], interval)}"
    return text + "%" if c["left"]["k"] == "roc" else text


def say_rule(rule, interval=None) -> str:
    return ", or when ".join(" and ".join(say_condition(c, interval) for c in alt) for alt in rule)


def say_stop(stop) -> str:
    return f"{stop['v']:g}% from the entry price" if stop["kind"] == "pct" else f"{stop['v']:g} times the normal bar range (ATR) from the entry price"


def say_target(target) -> str:
    return {"none": "none, only the exit rule closes a winner", "pct": f"{target.get('v', 0):g}% from the entry price",
            "r": f"{target.get('v', 0):g} times the stop distance"}[target["kind"]]


def say_symbols(symbols) -> str:
    names = [config.SYMBOL_NAMES.get(s, s) for s in symbols]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else "nothing yet"


def say_length_of(m, interval) -> str:
    n, unit = m["n"], m.get("u") or "bar"
    text = f"{n:g} {unit}{'' if n == 1 else 's'}"
    if unit == "bar" or not interval:
        return text
    try:
        count = bars(n, unit, interval)
    except CannotBuild:
        return text
    return text if count == n else f"{text} ({count:,} bars)"


def rules_in_english(spec) -> list[str]:
    """Every rule of the finished strategy, one sentence each."""
    e, i = effective(spec), spec["interval"]
    out = []
    for side, enter, leave in (("long", "Buy", "Sell (close the buy)"), ("short", "Short", "Close the short")):
        r = e[side]
        if not r:
            continue
        out.append(f"{enter} when {say_rule(r['entry'], i)}" + (" (the buy rule turned around)." if r["mirrored"] and side == "short" else
                                                                " (the short rule turned around)." if r["mirrored"] else "."))
        if r["exit"]:
            out.append(f"{leave} when {say_rule(r['exit'], i)}" + (" (turned around)." if r["exit_mirrored"] else "."))
    if spec["exit_mode"] == "opposite" and e["direction"] == "both" and not any(e[x]["exit"] for x in ("long", "short")):
        out.append("Get out when the opposite signal appears, and switch sides.")
    if spec["max_bars"]:
        out.append(f"Get out after {say_length_of(spec['max_bars'], i)} at the latest.")
    if spec["flat_at_close"]:
        out.append("Close everything at the end of each day.")
    out.append(f"Stop-loss: {say_stop(e['stop'])}.")
    out.append(f"Profit target: {say_target(e['target'])}.")
    return out


def auto_name(spec) -> str:
    kinds = []
    first = spec["sides"]["long"]["entry"] or spec["sides"]["short"]["entry"] or []
    for c in [c for alt in first for c in alt]:
        found = [SHORT_NAME[o["k"]] for o in operands(c) if o["k"] in SHORT_NAME]
        if c["op"] == "streak":
            found = ["Streak"]
        for f in found or (["Price"] if c["op"] != "time" else []):
            if f not in kinds:
                kinds.append(f)
    word = {"both": "Long and Short", "long": "Buy", "short": "Short"}[spec["direction"] or "long"]
    what = " ".join(kinds[:2]) or "Price"
    where = "" if len(spec["symbols"]) != 1 else " " + re.sub(r"\s*\(.*\)", "", config.SYMBOL_NAMES.get(spec["symbols"][0], spec["symbols"][0]))
    return f"{what} {word}{where} {bar_size(spec['interval'] or '1d')}"


def clean_name(text: str) -> str:
    """A strategy name that is safe to place inside Python and Pine text."""
    text = re.sub(r"[^A-Za-z0-9 &+%.,()\-]", " ", str(text))
    return re.sub(r"\s+", " ", text).strip(" .,-")[:60].strip()
