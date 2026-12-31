"""Turn a finished spec into Python (the app's strategy file) and the matching Pine Script v6 for TradingView.

Both come from the same `effective(spec)` rules. Only validated numbers, names from fixed lists and a cleaned
strategy name reach the generated text, never raw text typed by the user.
"""
import ast
import re

from .. import config
from ..strategy import slugify
from . import spec as S

RISK = config.RISK_PER_TRADE
FEE = config.COST_BPS / 10_000


def _var(o) -> str:
    k = o["k"]
    fixed = {"price": "close", "open": "open_price", "high": "high", "low": "low", "vwap": "vwap_today", "or_high": "range_high", "or_low": "range_low",
             "macd": "macd_line", "macd_signal": "macd_signal", "macd_hist": "macd_hist", "volume": "volume"}
    if k in fixed:
        return fixed[k]
    if k == "num":
        return "num"
    n = f"{o.get('n') or S.DEFAULT_N[k]:g}".replace(".", "_") + ("" if o.get("u") in (None, "bar") else o["u"][0])
    if k.startswith("bb_"):
        return {"bb_upper": "upper", "bb_lower": "lower", "bb_mid": "middle"}[k] + f"_band_{n}"
    return {"stoch": "stochastic", "vol_avg": "average_volume"}.get(k, k) + f"_{n}"


def _num(o, ref) -> str:
    p = ref(o["p"])
    return {None: p, "100-": f"(100 - {p})", "-": f"-{p}"}[o.get("flip")]


def _all_conditions(e):
    for side in ("long", "short"):
        if e[side]:
            for rule in (e[side]["entry"], e[side]["exit"]):
                for alt in rule or []:
                    yield from alt


# ------------------------------------------------------------------ Python

def _py_condition(c) -> str:
    ref = lambda p: f'params["{p}"]'
    if c["op"] == "streak":
        better = ("close > open_price" if c["dir"] == "up" else "close < open_price") if c["by"] == "open" else ("close > close.shift(1)" if c["dir"] == "up" else "close < close.shift(1)")
        return f"(({better}).astype(float).rolling({ref(c['p'])}).sum() == {ref(c['p'])})"
    if c["op"] == "time":
        parts = ([f"(clock >= {c['from']})"] if c.get("from") is not None else []) + ([f"(clock < {c['to']})"] if c.get("to") is not None else [])
        return " & ".join(parts)
    a, b = _var(c["left"]), _num(c["right"], ref) if c["right"]["k"] == "num" else _var(c["right"])
    if c["right"]["k"] == "vol_avg":
        b = f"{ref(c['right']['pm'])} * {b}"
    return {"above": f"({a} > {b})", "below": f"({a} < {b})"}.get(c["op"]) or f"{c['op']}({a}, {b})"


def _py_rule(rule) -> str:
    alts = [" & ".join(_py_condition(c) for c in alt) for alt in rule]
    return alts[0] if len(alts) == 1 else " | ".join(f"({a})" for a in alts)


def _dict_text(d, indent=0) -> str:
    """A readable literal for META."""
    pad = " " * (indent + 4)
    lines = []
    for k, v in d.items():
        if isinstance(v, dict) and v and any(isinstance(x, dict) for x in v.values()):
            text = _dict_text(v, indent + 4)
        elif isinstance(v, list) and k == "rules":
            text = "[\n" + "".join(f"{pad}    {x!r},\n" for x in v) + pad + "]"
        else:
            text = repr(v)
        lines.append(f"{pad}{k!r}: {text},\n")
    return "{\n" + "".join(lines) + " " * indent + "}"


def category(spec) -> str:
    kinds = {o["k"] for c in S.conditions(spec) for o in S.operands(c)}
    if kinds & {"highest", "lowest", "or_high", "or_low"}:
        return "Breakout"
    if kinds & {"rsi", "stoch", "bb_upper", "bb_lower"}:
        return "Reversal"
    return "Trend" if kinds & {"sma", "ema", "macd", "macd_hist", "adx", "roc"} else "Custom"


def meta(spec) -> dict:
    e = S.effective(spec)
    name = S.clean_name(spec["name"] or S.auto_name(spec)) or "My strategy"
    minutes = S.MINUTES[spec["interval"]]
    fixed_bars = S.needs_intraday(spec) or any(o.get("u") not in (None, "bar") for c in S.conditions(spec) for o in S.operands(c)) or (
        spec["max_bars"] and spec["max_bars"].get("u") not in (None, "bar"))
    if fixed_bars:                      # lengths in days or minutes were worked out for this bar size
        intervals = [spec["interval"]]
    else:
        intervals = list(config.INTERVALS)
    first = next(r for r in S.rules_in_english(spec))
    return {"id": slugify(name), "name": name, "category": category(spec), "style": "Scalping" if minutes <= 15 else "Swing",
            "description": first, "rules": S.rules_in_english(spec), "symbols": list(spec["symbols"]), "symbols_editable": True,
            "interval": spec["interval"], "intervals": intervals, "direction": e["direction"], "flat_at_close": e["flat_at_close"], "params": e["params"]}


def python_code(spec) -> str:
    e, m = S.effective(spec), meta(spec)
    interval = e["interval"]
    ref = lambda p: f'params["{p}"]'
    conds = list(_all_conditions(e))
    used, lines, done = {"signal_frame", "hold_between"}, [], set()

    def line(key, text, *functions):
        if key not in done:
            done.add(key)
            used.update(functions)
            lines.append(text)

    kinds = {o["k"] for c in conds for o in S.operands(c)}
    line("close", 'close = df["close"]')
    if "open" in kinds or any(c["op"] == "streak" and c["by"] == "open" for c in conds):
        line("open", 'open_price = df["open"]')
    if "volume" in kinds:
        line("volume", 'volume = df["volume"]')
    if any(c["op"] == "time" for c in conds) or e["flat_at_close"]:
        line("clock", "clock = pd.Series(df.index.hour * 60 + df.index.minute, index=df.index)   # minutes after midnight, New York time")
    for c in conds:
        if c["op"].startswith("crosses"):
            used.add(c["op"])
        for o in S.operands(c):
            k, v = o["k"], _var(o)
            if k in ("num", "price", "open", "volume"):
                continue
            if k in ("high", "low"):
                line(v, f'{v} = df["{k}"]')
            elif k == "vwap":
                line(v, f"{v} = vwap(df)", "vwap")
            elif k in ("or_high", "or_low"):
                line("or", f"range_high, range_low = opening_range(df, {ref(o['p'])})", "opening_range")
            elif k.startswith("macd"):
                line("macd", "macd_line, macd_signal, macd_hist = macd(close)", "macd")
            elif k.startswith("bb_"):
                tail = v.split("_band_")[1]
                line("bb" + tail, f"middle_band_{tail}, upper_band_{tail}, lower_band_{tail} = bollinger(close, {ref(o['p'])}, {ref(o['pm'])})", "bollinger")
            elif k in ("highest", "lowest"):
                side = "high" if k == "highest" else "low"
                line(v, f'{v} = {k}(df["{side}"], {ref(o["p"])}).shift(1)   # up to the bar before, so a breakout can happen', k)
            elif k in ("stoch", "adx"):
                f = "stochastic" if k == "stoch" else "adx"
                line(v, f"{v} = {f}(df, {ref(o['p'])})", f)
            elif k == "vol_avg":
                line(v, f'{v} = sma(df["volume"], {ref(o["p"])})', "sma")
            else:
                line(v, f"{v} = {k}(close, {ref(o['p'])})", k)

    body, args = [], []
    if e["flat_at_close"]:
        body.append(f"last_bar = clock >= {16 * 60 - S.MINUTES[interval]}   # the last bar before the 4 pm close")
    for side, enter, leave in (("long", "buy", "sell"), ("short", "short", "cover")):
        r = e[side]
        if not r:
            continue
        body.append(f"# {'Buy' if side == 'long' else 'Short'} when {S.say_rule(r['entry'], interval)}")
        body.append(f"{enter} = {_py_rule(r['entry'])}")
        args.append(f"{side}_entry={enter}")
        out = _py_rule(r["exit"]) if r["exit"] else None
        if out:
            body.append(f"# Get out of a {'buy' if side == 'long' else 'short'} when {S.say_rule(r['exit'], interval)}")
        if e["flat_at_close"]:
            out = f"({out}) | last_bar" if out else "last_bar"
        if out:
            body.append(f"{leave} = {out}")
            args.append(f"{side}_exit={leave}")
    if e["max_bars"]:
        args.append(f"max_bars={ref('max_bars')}")
    if e["stop"]["kind"] == "pct":
        stop = f"stop = {ref('stop_percent')} / 100"
    else:
        used.add("atr")
        stop = f"stop = {ref('stop_atr')} * atr(df, 14) / close"
    target = {"none": "target = None   # no profit target", "pct": f"target = {ref('target_percent')} / 100" if e["target"]["kind"] == "pct" else "",
              "r": f"target = {ref('target_multiple')} * stop" if e["target"]["kind"] == "r" else ""}[e["target"]["kind"]]
    indent = "\n        "
    return (f'"""{m["name"]}\n\nWritten by the Strategy Lab chat. Decides at the close of each bar; the app trades at the next open.\n"""\n'
            f"import pandas as pd\n\nfrom lab.indicators import {', '.join(sorted(used))}\n\nMETA = {_dict_text(m)}\n\n\n"
            "def generate(prices: dict[str, pd.DataFrame], params: dict) -> dict[str, pd.DataFrame]:\n"
            "    out = {}\n    for sym, df in prices.items():\n        # Indicators\n        " + indent.join(lines) +
            "\n\n        # Rules\n        " + indent.join(body) +
            f"\n        signal = hold_between({', '.join(args)})\n\n        # Distances from the entry price\n        {stop}\n        {target}\n"
            "        out[sym] = signal_frame(signal, stop_pct=stop, target_pct=target)\n    return out\n")


# ------------------------------------------------------------------ Pine Script v6

def _pine_condition(c) -> str:
    ref = lambda p: f"i_{p}"
    if c["op"] == "streak":
        better = ("close > open" if c["dir"] == "up" else "close < open") if c["by"] == "open" else ("close > close[1]" if c["dir"] == "up" else "close < close[1]")
        return f"math.sum({better} ? 1.0 : 0.0, {ref(c['p'])}) == {ref(c['p'])}"
    if c["op"] == "time":
        parts = ([f"clock >= {c['from']}"] if c.get("from") is not None else []) + ([f"clock < {c['to']}"] if c.get("to") is not None else [])
        return " and ".join(parts)
    fix = {"open_price": "open"}
    a = fix.get(_var(c["left"]), _var(c["left"]))
    b = _num(c["right"], ref) if c["right"]["k"] == "num" else fix.get(_var(c["right"]), _var(c["right"]))
    if c["right"]["k"] == "vol_avg":
        b = f"{ref(c['right']['pm'])} * {b}"
    return {"above": f"{a} > {b}", "below": f"{a} < {b}", "crosses_above": f"ta.crossover({a}, {b})", "crosses_below": f"ta.crossunder({a}, {b})"}[c["op"]]


def pine_code(spec) -> str:
    e, m = S.effective(spec), meta(spec)
    out = ["//@version=6", f"// {m['name']}. Written by the Strategy Lab chat. Use it on a {S.bar_size(e['interval'])} chart."]
    out += [f"// {r}" for r in m["rules"]]
    out.append(f"// TradingView trades whole shares only, so with ${config.INITIAL_CASH:,.0f} most trades would round to zero shares.")
    out.append("// This script starts with $100,000 instead: compare percentages with the app, not dollars.")
    out.append(f'strategy("{m["name"]}", overlay=true, initial_capital=100000, commission_type=strategy.commission.percent, '
               f"commission_value={FEE * 100:g}, default_qty_type=strategy.fixed, pyramiding=0, margin_long=0, margin_short=0)")
    out += ["", "// Settings"]
    for name, p in m["params"].items():
        kind = "int" if isinstance(p["default"], int) else "float"
        out.append(f'i_{name} = input.{kind}({p["default"]}, "{p["label"]}", minval={p["min"]}, maxval={p["max"]}, step={p["step"]})')
    out += ["", "// Indicators"]
    conds, done = list(_all_conditions(e)), set()

    def line(key, *text):
        if key not in done:
            done.add(key)
            out.extend(text)

    kinds = {o["k"] for c in conds for o in S.operands(c)}
    if any(c["op"] == "time" for c in conds) or e["flat_at_close"] or kinds & {"or_high", "or_low"}:
        line("clock", 'clock = hour(time, "America/New_York") * 60 + minute(time, "America/New_York")')
    for c in conds:
        for o in S.operands(c):
            k, v, n = o["k"], _var(o), f"i_{o.get('p')}"
            if k in ("num", "price", "open", "high", "low", "volume"):
                continue
            if k == "vwap":
                line(v, f"{v} = ta.vwap(hlc3)")
            elif k in ("or_high", "or_low"):
                line("or", "var float day_high = na", "var float day_low = na", f"in_range = clock >= 570 and clock < 570 + {n}", 'if timeframe.change("D")',
                     "    day_high := na", "    day_low := na", "if in_range", "    day_high := na(day_high) ? high : math.max(day_high, high)",
                     "    day_low := na(day_low) ? low : math.min(day_low, low)", "float range_high = in_range ? na : day_high", "float range_low = in_range ? na : day_low")
            elif k.startswith("macd"):
                line("macd", "[macd_line, macd_signal, macd_hist] = ta.macd(close, 12, 26, 9)")
            elif k.startswith("bb_"):
                tail = v.split("_band_")[1]
                line("bb" + tail, f"[middle_band_{tail}, upper_band_{tail}, lower_band_{tail}] = ta.bb(close, {n}, i_{o['pm']})")
            elif k in ("highest", "lowest"):
                line(v, f"{v} = ta.{k}({'high' if k == 'highest' else 'low'}, {n})[1]")
            elif k == "stoch":
                line(v, f"{v} = ta.stoch(close, high, low, {n})")
            elif k == "adx":
                line(v, f"[plus_{v}, minus_{v}, {v}] = ta.dmi({n}, {n})")
            elif k == "vol_avg":
                line(v, f"{v} = ta.sma(volume, {n})")
            else:
                line(v, f"{v} = ta.{k}(close, {n})")
    if e["stop"]["kind"] == "atr":
        out.append("atr_14 = ta.atr(14)")
    out += ["", "// Rules"]
    count = 0

    def rule(target, r, extra=None):
        nonlocal count
        alts = []
        for alt in r or []:
            names = []
            for c in alt:
                count += 1
                out.append(f"bool c{count} = {_pine_condition(c)}")
                names.append(f"c{count}")
            alts.append("(" + " and ".join(names) + ")")
        if extra:
            alts.append(extra)
        out.append(f"bool {target} = " + (" or ".join(alts) if alts else "false"))

    if e["flat_at_close"]:
        out.append(f"bool last_bar = clock >= {16 * 60 - S.MINUTES[e['interval']]}")
    last = "last_bar" if e["flat_at_close"] else None
    for side, enter, leave in (("long", "long_entry", "long_exit"), ("short", "short_entry", "short_exit")):
        r = e[side] or {"entry": None, "exit": None}
        rule(enter, r["entry"])
        rule(leave, r["exit"], last if e[side] else None)
    out += ["", "// The position wanted: 1 long, -1 short, 0 none. A stopped trade is not re-entered until this changes.",
            "bool go_long = long_entry and not long_exit and not (short_entry and not short_exit)",
            "bool go_short = short_entry and not short_exit and not (long_entry and not long_exit)",
            "var int want = 0", "var int held = 0", "int before = want", "held += 1",
            "if go_long and want != 1", "    want := 1", "    held := 0",
            "else if go_short and want != -1", "    want := -1", "    held := 0",
            "else if (want == 1 and long_exit) or (want == -1 and short_exit)" + (" or (want != 0 and held >= i_max_bars)" if e["max_bars"] else ""), "    want := 0",
            "", f"// Orders: a stop-out, fees included, loses about {RISK * 100:g}% of the account. Never more than the account is worth.",
            "float stop_part = " + ("i_stop_percent / 100" if e["stop"]["kind"] == "pct" else "i_stop_atr * atr_14 / close"),
            f"float quantity = math.min(strategy.equity * {RISK:g} / (close * (stop_part + {2 * FEE:g})), strategy.equity / close)",
            "float stop_ticks = close * stop_part / syminfo.mintick"]
    target = {"none": None, "pct": "i_target_percent / 100", "r": "i_target_multiple * stop_part"}[e["target"]["kind"]]
    profit = ""
    if target:
        out.append(f"float target_ticks = close * {target} / syminfo.mintick")
        profit = ", profit=target_ticks"
    out += ["if want != before and not na(stop_part)", "    if want == 1", '        strategy.entry("Long", strategy.long, qty=quantity)',
            f'        strategy.exit("Long exit", from_entry="Long", loss=stop_ticks{profit})', "    else if want == -1",
            '        strategy.entry("Short", strategy.short, qty=quantity)', f'        strategy.exit("Short exit", from_entry="Short", loss=stop_ticks{profit})',
            "    else", "        strategy.close_all(" + ("immediately=last_bar" if e["flat_at_close"] else "") + ")"]
    plots = [o for c in conds for o in S.operands(c) if S.SCALE[o["k"]] == "price" and o["k"] not in ("num", "price", "open", "high", "low")]
    seen = []
    for o in plots:
        if _var(o) not in seen:
            seen.append(_var(o))
    if seen:
        out += ["", "// Lines on the chart"] + [f'plot({v}, "{v.replace("_", " ")}")' for v in seen]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ renaming a finished draft

def rename(code: str, pine: str | None, name: str) -> tuple[str, str | None]:
    """Put a new name into META and the Pine title. Works for code from either provider."""
    name = S.clean_name(name)
    if not name:
        raise ValueError("Please give the strategy a name with letters or numbers")
    tree = ast.parse(code)
    edits = []
    for n in tree.body:
        if isinstance(n, ast.Assign) and isinstance(n.value, ast.Dict) and any(isinstance(t, ast.Name) and t.id == "META" for t in n.targets):
            for k, v in zip(n.value.keys, n.value.values):
                if isinstance(k, ast.Constant) and k.value in ("name", "id") and isinstance(v, ast.Constant):
                    edits.append((v.lineno, v.col_offset, v.end_lineno, v.end_col_offset, name if k.value == "name" else slugify(name)))
    lines = code.encode("utf-8").split(b"\n")
    for l1, c1, l2, c2, text in sorted(edits, reverse=True):
        if l1 == l2:
            lines[l1 - 1] = lines[l1 - 1][:c1] + repr(text).encode() + lines[l1 - 1][c2:]
    code = b"\n".join(lines).decode("utf-8")
    if pine:
        pine = re.sub(r'(\bstrategy\(\s*(?:title\s*=\s*)?)"[^"\n]*"', lambda m: f'{m.group(1)}"{name}"', pine, count=1)
    return code, pine
