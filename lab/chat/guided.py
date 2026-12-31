"""Guided chat: understands plain English with rules, asks for what is missing, builds and tests the strategy. Needs no API key."""
import copy
import re

from .. import config, safety
from . import render
from . import spec as S
from .parser import CAN_TEST, parse

REST = "Use your suggestions for the rest"
AFTER_DRAFT = ["Save it", "Change something", "Start over"]
EXAMPLES = ["Buy when RSI drops below 30, sell when it goes above 70", "Buy when the 9 EMA crosses above the 21 EMA", "Buy when the price goes above its 20 day high",
            "Bollinger bounce", "MACD crossover", "Opening range breakout"]
YES = re.compile(r"(?:yes|yeah|yep|yup|y|ok|okay|sure|fine|default|the default|suggested|your suggestion|you (?:choose|decide|pick)|not sure|i don'?t know|idk|no idea|whatever|any|go ahead|sounds good|good|correct|right|perfect|do it)[.! ]*", re.I)
NO = re.compile(r"(?:no|nope|none|nothing|no thanks|skip|no extra filter|no filter)[.! ]*", re.I)
BUILD = re.compile(r"(?:(?:yes|ok|okay|yep|sure)[, ]*)?(?:build|test|run|create|go|start|make|do)(?: (?:it|and test it|and build it|now|ahead|the strategy|the test))*[.! ]*", re.I)

START_OVER = re.compile(r"(?:please )?(?:start over|restart|reset|start again|new strategy|begin again)[.! ]*", re.I)
SAVE = re.compile(r"(?:yes[, ]*)?(?:please )?save(?: (?:it|this|the strategy|this strategy))?(?: (?:as|with the name|and call it|named|called) (.+?))?[.! ]*", re.I)


def say(state, text, options=(), multi=False):
    state["messages"].append({"role": "assistant", "text": text, "options": list(options), "multi": multi})


def start(state):
    state["spec"], state["draft"], state["stage"] = S.new_spec(), None, "asking"
    state["spec"]["pending"] = "entry"
    say(state, "Tell me your trading idea in plain English and I will turn it into a strategy, test it on past prices and show you the result. "
               "For example: \"buy Apple when RSI drops below 30 and sell when it goes above 70, 1 hour chart, 1% stop\". Or pick one of these to start from.", EXAMPLES)


# ------------------------------------------------------------------ what to ask next

def _base(spec):
    return "short" if spec["sides"]["short"]["entry"] and not spec["sides"]["long"]["entry"] else "long"


def _has_exit(spec):
    return bool(spec["exit_mode"] or spec["max_bars"] or spec["flat_at_close"] or any(s["exit"] for s in spec["sides"].values()))


def _missing(spec):
    if not any(s["entry"] for s in spec["sides"].values()):
        return "entry"
    checks = [("direction", spec["direction"]), ("exit", _has_exit(spec)), ("symbols", spec["symbols"]), ("interval", spec["interval"]), ("stop", spec["stop"]),
              ("target", spec["target"]), ("overnight", not S.is_intraday(spec["interval"]) or spec["flat_at_close"] is not None),
              ("filter", spec["filter_asked"] or spec["filters"]), ("name", spec["name"])]
    return next((k for k, done in checks if not done), None)


def _can_mirror(spec):
    base = _base(spec)
    try:
        S.mirror(spec["sides"][base]["entry"]), S.mirror(spec["sides"][base]["exit"])
        return True
    except S.CannotBuild:
        return False


def _suggested_exit(spec):
    """(label, change) for the exit that fits the entry best."""
    base = _base(spec)
    first = spec["sides"][base]["entry"][0]
    rule = spec.get("suggest_exit")
    if rule and base == "short":
        rule = S.mirror(rule)
    if not rule:
        for c in first:
            if c.get("left", {}).get("k") in ("rsi", "stoch") and c["right"]["k"] == "num":
                rule = [[{"op": "above" if c["op"].endswith("below") else "below", "left": copy.deepcopy(c["left"]), "right": {"k": "num", "v": 50.0}}]]
            elif c.get("right", {}).get("k") in ("bb_lower", "bb_upper"):
                low = c["right"]["k"] == "bb_lower"
                if low == (base == "long"):
                    rule = [[{"op": "above" if low else "below", "left": {"k": "price"}, "right": {**c["right"], "k": "bb_mid"}}]]
    if rule:
        return "When " + S.say_rule(rule, spec["interval"]), {"rule": [base, "exit", rule]}
    return "On the opposite signal", {"exit_mode": "opposite"}


def _question(spec, key):
    """(text, [(button, change to the spec)]). The first button is the suggestion."""
    base, i = _base(spec), spec["interval"]
    if key == "entry":
        return "When should it get into a trade? Describe it in your own words, or pick one.", [(e, None) for e in EXAMPLES]
    if key == "direction":
        word, other = ("buy", "short (earn when the price falls)") if base == "long" else ("short", "buy")
        one = ("Only buy", {"direction": "long"}) if base == "long" else ("Only short", {"direction": "short"})
        if not _can_mirror(spec):
            return f"This rule uses a fixed price, so it cannot be turned around. It will only {word}. All right?", [one]
        return (f"Should it only {word}, or also {other} using the same rule turned around? Turned around means: "
                f"{S.say_rule(S.mirror(spec['sides'][base]['entry']), i)}."), [("Both: buy and short", {"direction": "both"}), one]
    if key == "exit":
        label, change = _suggested_exit(spec)
        options = [(label, change)]
        if change.get("exit_mode") != "opposite" and _can_mirror(spec):
            options.append(("On the opposite signal", {"exit_mode": "opposite"}))
        elif not _can_mirror(spec):
            options = [o for o in options if o[1].get("exit_mode") != "opposite"]
        return "When should it get out of the trade?", options + [("After 10 bars", {"max_bars": {"n": 10, "u": None}}), ("Only the stop-loss and target", {"max_bars": {"n": 20, "u": None}, "stop_only": True})]
    if key == "symbols":
        return "What should it trade? You can also type names or tickers.", [
            ("S&P 500, Nasdaq 100 and Gold", {"symbols": ["SPY", "QQQ", "GLD"]}), ("S&P 500", {"symbols": ["SPY"]}), ("The 10 largest companies", {"symbols": [s for s in config.DEFAULT_SYMBOLS if s not in config.FUNDS]}),
            ("All 13", {"symbols": list(config.DEFAULT_SYMBOLS)})]
    if key == "interval":
        order = ["5m", "15m", "1m", "60m"] if S.needs_intraday(spec) or spec.get("style") == "scalp" else ["1d", "60m", "15m", "5m"]
        return "Which bar size? Each bar is one step on the chart. Small bars suit scalping, 1 hour and 1 day suit swing trading. Free data goes back about 60 days for 5 to 30 minute bars, 2 years for 1 hour and 20 years for 1 day.", [
            (S.label(k), {"interval": k}) for k in order]
    if key == "stop":
        order = {"1m": (0.5, 0.3, 1), "5m": (0.5, 1, 0.3), "15m": (1, 0.5, 2), "30m": (1, 2, 0.5), "60m": (2, 1, 3), "1d": (3, 2, 5)}[i or "1d"]
        return ("Where should the stop-loss go? It closes a losing trade automatically. The app sizes every trade so that hitting the stop loses about 1% of the account.",
                [(f"{v:g}%", {"stop": {"kind": "pct", "v": v}}) for v in order] + [("2 ATR (adapts to how much the price moves)", {"stop": {"kind": "atr", "v": 2}})])
    if key == "target":
        return "Should it take profit at a fixed target?", [("2 times the stop", {"target": {"kind": "r", "v": 2}}), ("3 times the stop", {"target": {"kind": "r", "v": 3}}), ("No target, use the exit rule", {"target": {"kind": "none"}})]
    if key == "overnight":
        yes, no = ("Yes, close at the end of each day", {"flat_at_close": True}), ("No, hold overnight if needed", {"flat_at_close": False})
        return "Should it close everything before the market closes each day? Holding overnight risks a price jump past the stop.", [yes, no] if S.MINUTES[i] <= 15 else [no, yes]
    if key == "filter":
        side = base == "long"
        trend = {"op": "above" if side else "below", "left": {"k": "price"}, "right": {"k": "sma", "n": 200}}
        volume = {"op": "above", "left": {"k": "volume"}, "right": {"k": "vol_avg", "n": 20, "m": 1.0}}
        strong = {"op": "above", "left": {"k": "adx", "n": 14}, "right": {"k": "num", "v": 25.0}}
        return "Do you want an extra filter, so it skips weaker trades?", [("No extra filter", {"filter_asked": True}), ("Only with the 200-bar trend", {"filters": [trend]}),
                                                                       ("Only when the volume is above average", {"filters": [volume]}), ("Only when the trend is strong (ADX above 25)", {"filters": [strong]})]
    if key == "name":
        return "What should I call it?", [(S.auto_name(spec), {"name": S.auto_name(spec), "own_name": False})]
    return "", []


def _change(spec, change):
    change = copy.deepcopy(change)
    if "rule" in change:
        side, part, rule = change.pop("rule")
        spec["sides"][side][part] = rule
    if "filters" in change:
        spec["filter_side"], spec["filter_asked"] = _base(spec), True
    spec.update(change)


def _ask(state, intro=""):
    spec = state["spec"]
    key = _missing(spec)
    if key is None:
        return _confirm(state, intro)
    text, options = _question(spec, key)
    spec["pending"] = key
    buttons = [label for label, _ in options]
    if key != "entry":
        text += f" I suggest: {buttons[0]}."
    if key not in ("entry", "name"):
        buttons.append(REST)
    say(state, (intro + "\n\n" if intro else "") + text, buttons)
    state["stage"] = "asking"


def _confirm(state, intro=""):
    spec = state["spec"]
    bad = S.problems(spec)
    if bad:
        return _stuck(state, bad, intro)
    spec["pending"] = "confirm"
    state["stage"] = "asking"
    lines = "\n".join(f"- {r}" for r in S.rules_in_english(spec))
    text = f"Please check that I have this right.\n\n{spec['name']}\nTrades {S.say_symbols(spec['symbols'])} on {S.bar_size(spec['interval'])} bars.\n{lines}"
    if spec["unclear"]:
        text += "\n\nNot included, because I could not use it: " + "; ".join(spec["unclear"]) + "."
    if any(sum(c["op"].startswith("crosses") for c in alt) > 1 for s in spec["sides"].values() for alt in s["entry"] or []):
        text += "\n\nNote: two crossings must happen on the same bar, which is rare. Saying \"is above\" instead of \"crosses above\" for one of them gives more trades."
    say(state, (intro + "\n\n" if intro else "") + text, ["Build and test it", "Change something", "Start over"])


def _stuck(state, bad, intro=""):
    spec = state["spec"]
    spec["pending"], state["stage"] = "fix", "asking"
    options = []
    if S.needs_intraday(spec) and not S.is_intraday(spec["interval"]):
        options = ["Use 5 minute bars", "Use 15 minute bars", "Use 1 hour bars"]
    elif any("free data" in b for b in bad):
        options = ["Use 1 day bars", "Use 1 hour bars"]
    elif any("fixed price" in b for b in bad):
        options = ["Only buy" if _base(spec) == "long" else "Only short"]
    elif any("daily bar" in b for b in bad):
        options = ["Use 15 minute bars", "Use 1 hour bars"]
    say(state, (intro + "\n\n" if intro else "") + "I cannot build it like this yet. " + " ".join(bad) + " What would you like to change?", options + ["Start over"])


# ------------------------------------------------------------------ taking in what was understood

def _merge(spec, p):
    """Put everything that was understood into the spec. Returns plain sentences about what changed."""
    out, i = [], p.interval or spec["interval"]
    symbols = list(p.symbols)
    for s in p.maybe_symbols:
        if p.symbols_op == "remove" or s in spec["symbols"]:
            symbols.append(s)
            continue
        try:
            from ..data import validate_symbol
            check = validate_symbol(s)
        except Exception:
            check = {"ok": False, "message": "I could not check it just now"}
        if check["ok"]:
            symbols.append(check["symbol"])
        else:
            p.unclear.append(f"\"{s}\": {str(check['message']).rstrip('.')}")
    if symbols:
        old = spec["symbols"]
        if p.symbols_op == "remove":
            left = [s for s in old if s not in symbols]
            if left:
                spec["symbols"] = left
            else:
                p.unclear.append("removing the last symbol: a strategy needs at least one")
        else:
            spec["symbols"] = old + [s for s in symbols if s not in old] if p.symbols_op == "add" else symbols
        if spec["symbols"] != old:
            out.append(f"Trades {S.say_symbols(spec['symbols'])}.")
    if p.interval:
        spec["interval"] = p.interval
        out.append(f"Uses {S.bar_size(p.interval)} bars.")
        if not S.is_intraday(p.interval) and spec["flat_at_close"] and p.flat is None:
            spec["flat_at_close"] = None
            out.append("No closing at the end of each day, because one bar is now a whole day.")
    if p.style:
        spec["style"] = p.style
    if p.suggest_exit:
        spec["suggest_exit"] = p.suggest_exit
    if p.loose and not any(s["entry"] for s in spec["sides"].values()) and not any(part == "entry" for _, part in p.rules):
        p.rules["long", "entry"], p.loose = p.loose, None
    entry_sides = [side for side, part in p.rules if part == "entry"]
    if len(entry_sides) == 2 and not p.direction:
        p.direction = "both"
    names = {("long", "entry"): "Buys when", ("long", "exit"): "Sells when", ("short", "entry"): "Shorts when", ("short", "exit"): "Closes a short when"}
    for (side, part), rule in p.rules.items():
        spec["sides"][side][part] = rule
        if part == "exit":
            spec["exit_mode"] = None
        elif spec["direction"] and spec["direction"] not in ("both", side) and not p.direction:
            p.direction = "both"
        out.append(f"{names[side, part]} {S.say_rule(rule, i)}.")
    if p.filters:
        spec["filter_side"] = _base(spec) if not spec["filters"] else spec["filter_side"]
        spec["filters"] += [f for f in p.filters if f not in spec["filters"]]
        spec["filter_asked"] = True
        out.append(f"Only trades when {S.say_rule([p.filters], i)}.")
    if p.direction:
        spec["direction"] = p.direction
        out.append({"both": "Buys and shorts.", "long": "Only buys.", "short": "Only shorts."}[p.direction])
    if p.opposite:
        spec["exit_mode"] = "opposite"
        for s in spec["sides"].values():
            s["exit"] = None
        out.append("Gets out on the opposite signal.")
    if p.stop:
        if not 0.1 <= p.stop["v"] <= (50 if p.stop["kind"] == "pct" else 20):
            p.unclear.append(f"a stop of {p.stop['v']:g}: please use between 0.1% and 50%, or up to 20 ATR")
        else:
            spec["stop"] = p.stop
            out.append(f"Stop-loss {S.say_stop(p.stop)}.")
    if p.target:
        if p.target["kind"] != "none" and not 0.1 <= p.target["v"] <= 500:
            p.unclear.append(f"a target of {p.target['v']:g}")
        else:
            spec["target"] = p.target
            out.append(f"Profit target: {S.say_target(p.target)}.")
    if p.max_bars and p.max_bars["n"] > 0:
        spec["max_bars"] = p.max_bars
        out.append(f"Gets out after {S.say_length_of(p.max_bars, i)} at the latest.")
    elif p.stop_only:
        spec["max_bars"] = spec["max_bars"] or {"n": 20, "u": None}
        out.append(f"Leaves at the stop-loss or the target. A trade that reaches neither is closed after {S.say_length_of(spec['max_bars'], i)}, so it cannot stay open for ever.")
    if p.flat is not None:
        spec["flat_at_close"] = p.flat
        out.append("Closes everything at the end of each day." if p.flat else "May hold overnight.")
    for what in p.remove:
        if what == "filter":
            spec["filters"], spec["filter_asked"] = [], True
            out.append("No extra filter.")
        elif what == "time limit":
            spec["max_bars"] = None
            out.append("No time limit.")
    if p.swap:
        old, new = p.swap
        hit = False
        for c in S.conditions(spec):
            for o in S.operands(c) + ([c] if c["op"] == "streak" else []):
                for f in ("v", "n", "m"):
                    if o.get(f) == old and (f != "n" or new >= 1):
                        o[f], hit = int(new) if f == "n" else new, True
        for f in ("stop", "target"):
            if spec[f] and spec[f].get("v") == old and new >= 0.1:
                spec[f], hit = {**spec[f], "v": new}, True
        if spec["max_bars"] and spec["max_bars"]["n"] == old and new >= 1:
            spec["max_bars"], hit = {**spec["max_bars"], "n": int(new)}, True
        if hit:
            out.append(f"Changed {old:g} to {new:g}.")
        else:
            p.unclear.append(f"changing {old:g} to {new:g}: I found no {old:g} in the rules")
    if p.loose:
        c = p.loose[0][0]
        places = [alt for s in spec["sides"].values() for r in (s["entry"], s["exit"]) for alt in r or []] + [spec["filters"]]
        way = lambda x: x["op"].split("_")[-1]
        same = [(alt, n) for alt in places for n, x in enumerate(alt) if len(p.loose) == 1 and len(p.loose[0]) == 1 and "left" in x and x["left"] == c.get("left") and way(x) == way(c)]
        if len(same) == 1:
            alt, n = same[0]
            out.append(f"Changed \"{S.say_condition(alt[n], i)}\" to \"{S.say_condition(c, i)}\".")
            alt[n] = c
        else:
            spec["loose"] = p.loose
    if spec["name"] and not spec.get("own_name") and out:
        spec["name"] = S.auto_name(spec) if spec["interval"] and spec["symbols"] else None
    return out


def _intro(changes, p):
    parts = []
    if changes:
        parts.append("Here is what I understood:\n" + "\n".join(f"- {c}" for c in changes))
    if p.notes:
        parts.append(" ".join(p.notes))
    if p.unclear:
        parts.append("I could not use this part, so it is NOT in the strategy: " + "; ".join(p.unclear) + ".")
    return "\n\n".join(parts)


# ------------------------------------------------------------------ building and testing

def _build(state, intro=""):
    spec = state["spec"]
    bad = S.problems(spec)
    if bad:
        return _stuck(state, bad, intro)
    code, pine, meta = render.python_code(spec), render.pine_code(spec), render.meta(spec)
    problems = safety.check_code(code)
    run = safety.run_isolated(code, timeout=120) if not problems else {"ok": False, "error": "; ".join(problems), "result": None, "lookahead": {"ok": False, "detail": "Not checked"}}
    if not run["ok"] and not problems:
        problems = [run["error"] or "The test failed"]
    if run["ok"] and not run["lookahead"]["ok"]:
        problems = ["The strategy looks at prices from the future: " + str(run["lookahead"].get("detail", ""))]
    state["draft"] = {"name": meta["name"], "code": code, "pine": pine, "meta": meta, "rules": meta["rules"], "result": run["result"], "lookahead": run["lookahead"], "problems": problems}
    state["title"] = meta["name"]
    spec["pending"] = "ready"
    if problems:
        state["stage"] = "error"
        return say(state, (intro + "\n\n" if intro else "") + "I wrote the strategy, but the test did not work: " + " ".join(problems) + " You can change something and I will try again.",
                   ["Change something", "Start over"])
    state["stage"] = "ready"
    text = result_text(run["result"])
    if run["result"]["metrics"]["num_trades"]:
        text += "\n\nWould you like to save it, or change something first?"
    say(state, (intro + "\n\n" if intro else "") + text, AFTER_DRAFT)


def result_text(r) -> str:
    """The test result in plain sentences."""
    m, b = r["metrics"], r.get("benchmark_metrics") or {}
    n, where = m["num_trades"], S.say_symbols(r["symbols"])
    period = f"{str(r['start'])[:10]} to {str(r['end'])[:10]}"
    if not n:
        return (f"I tested it on {where}, {S.bar_size(r['interval'])} bars, {period}. It made no trades at all, so there is nothing to judge. The rules may be too strict together: "
                "try a milder number, one condition less, or more symbols.")

    def pct(v):
        return "an unknown amount" if v is None else f"{v * 100:+.1f}%"
    text = (f"Tested on {where}, {S.bar_size(r['interval'])} bars, {period}: {n:,} trade{'' if n == 1 else 's'}. "
            f"${r['settings']['initial_cash']:,.0f} became ${m['final_equity']:,.0f} ({pct(m['total_return'])}) after fees. The deepest fall on the way was {abs(m['max_drawdown'] or 0) * 100:.1f}%"
            + (f", and {m['win_rate'] * 100:.0f}% of the trades made money." if m.get("win_rate") is not None else "."))
    if b.get("total_return") is not None:
        text += f" Simply buying and holding the same thing made {pct(b['total_return'])}."
    if n < config.MIN_TRADES:
        text += f" With only {n} trade{'' if n == 1 else 's'} this is too few to judge: at least {config.MIN_TRADES} is better."
    return text + " This is a test on past prices, not a promise. After saving, run the real-life check on it."


# ------------------------------------------------------------------ one message from the user

def reply(state, text):
    """Handle one message. Returns ("save", name or None) when the user asks to save, otherwise None."""
    spec, low = state["spec"], re.sub(r"\s+", " ", text.strip().lower())
    pending = spec["pending"]
    if START_OVER.fullmatch(low):
        return start(state)
    m = SAVE.fullmatch(text.strip())
    if m:
        if state["draft"] and state["stage"] in ("ready", "saved"):
            return "save", m.group(1)
        return _ask(state, "There is no tested strategy to save yet, so let us finish it first.")
    if re.fullmatch(r"(?:help|what can you do|what can i (?:say|do)|\?)[?.! ]*", low):
        info = f"I can build rules from {CAN_TEST}. Join them with \"and\" or \"or\", and add a stop, a target, the bar size and what to trade."
        return say(state, info, AFTER_DRAFT) if pending == "ready" else _ask(state, info)
    if re.fullmatch(r"change (?:something|it)|edit|change|something else|no, change something", low):
        return say(state, "What would you like to change? Say it in your own words, for example \"make the stop 2%\", \"use 15 minute bars\", \"add Tesla\", \"only long\", "
                          "\"change 30 to 25\", \"sell when RSI is above 60\" or \"only when the price is above the 200 bar average\".",
                   ["Make the stop 2%", "Use 1 hour bars" if spec["interval"] != "60m" else "Use 1 day bars", "Only long" if spec["direction"] != "long" else "Both buy and short", "Remove the target"])
    if pending == "confirm" and (YES.fullmatch(low) or BUILD.fullmatch(low)) or pending == "ready" and re.fullmatch(r"(?:build|test|run)(?: it)?(?: again| and test it)?[.! ]*", low):
        return _build(state)
    if pending == "loose" and spec.get("loose"):
        return _place(state, low)

    # a button, or a plain "ok" to the suggestion
    missing = _missing(spec)
    if pending == missing and missing not in (None, "entry"):
        _, options = _question(spec, missing)
        chosen = next((change for label, change in options if label.lower() == low.rstrip(".")), None)
        if chosen is None and YES.fullmatch(low):
            chosen = options[0][1]
        if chosen is None and missing == "filter" and NO.fullmatch(low):
            chosen = {"filter_asked": True}
        if chosen is None and missing == "overnight" and re.match(r"(yes|no|nope|yeah)\b", low):
            chosen = {"flat_at_close": low.startswith("y")}
        if chosen is not None:
            _change(spec, chosen)
            if spec.pop("stop_only", None):
                return _ask(state, "Fine. A trade that reaches neither the stop nor the target is closed after 20 bars, so it cannot stay open for ever.")
            return _ask(state)
        if low.rstrip(".") in (REST.lower(), "use your suggestions", "use suggestions", "defaults", "use defaults", "use the defaults", "suggest everything"):
            while (key := _missing(spec)) not in (None, "entry"):
                _change(spec, _question(spec, key)[1][0][1])
            spec.pop("stop_only", None)
            return _ask(state, "I filled in the rest with my suggestions.")
        if missing == "name" and not re.match(r"(?:make|use|change|remove|set|add)\b", low):
            name = S.clean_name(re.sub(r"^(?:call it|name it|the name is)\s+", "", text.strip(), flags=re.I))
            if not re.search(r"[A-Za-z0-9]", name):
                return _ask(state, "Please use letters or numbers in the name.")
            spec["name"], spec["own_name"] = name, True
            return _ask(state)

    p = parse(text, pending if pending in ("entry", "exit", "direction", "symbols", "interval", "stop", "target", "filter") else None, spec)
    if pending == "symbols" and not p.found() and len(low) < 60:             # lower-case tickers such as "amd, nflx"
        p.maybe_symbols = [w.upper() for w in re.findall(r"\b[a-z]{1,5}\b", low) if w.upper() not in ("AND", "OR", "THE", "JUST", "ONLY", "ON", "I", "A", "NO", "YES", "TRADE")][:10]
        p.unclear = [] if p.maybe_symbols else p.unclear
    before = copy.deepcopy(spec)
    changes = _merge(spec, p)
    spec["unclear"] = list(dict.fromkeys(spec["unclear"] + (p.unclear if changes else [])))[-6:]
    intro = _intro(changes, p)
    if spec.get("loose"):
        spec["pending"], spec["before_loose"] = "loose", pending
        return say(state, (intro + "\n\n" if intro else "") + f"Where should I use \"{S.say_rule(spec['loose'], spec['interval'])}\"?", ["To get into a trade", "To get out of a trade", "As an extra filter"])
    if not changes:
        intro = intro or "I did not understand that."
        if pending in ("ready", "confirm", "fix"):
            return say(state, intro + " You can say things like \"make the stop 2%\", \"use 15 minute bars\", \"add Tesla\" or \"sell when RSI is above 60\".",
                       AFTER_DRAFT if pending == "ready" and state["stage"] != "error" else ["Build and test it", "Change something", "Start over"] if pending == "confirm" else ["Start over"])
        if missing == "entry":
            intro += f" I can use {CAN_TEST}."
        return _ask(state, intro)
    if pending == "ready":
        bad = S.problems(spec)
        if bad:
            state["spec"] = before
            return say(state, intro + "\n\nI did not make that change, because it cannot be built: " + " ".join(bad), AFTER_DRAFT)
        return _build(state, intro) if _missing(spec) is None else _ask(state, intro)
    return _ask(state, intro)


def _place(state, low):
    """The user said where a loose condition belongs."""
    spec = state["spec"]
    rule, base, back = spec["loose"], _base(spec), spec.pop("before_loose", None)
    if "filter" in low or "extra" in low:
        if len(rule) > 1:
            spec.pop("loose")
            spec["pending"] = back
            return _ask(state, "A filter cannot contain \"or\", so I left it out.")
        spec["filter_side"] = spec["filter_side"] if spec["filters"] else base
        spec["filters"] += rule[0]
        spec["filter_asked"] = True
    elif "out" in low or "exit" in low or "sell" in low:
        spec["sides"][base]["exit"], spec["exit_mode"] = rule, None
    elif "into" in low or "in" in low.split() or "enter" in low or "buy" in low or "entry" in low:
        spec["sides"][base]["entry"] = rule
    else:
        spec["before_loose"] = back
        return say(state, "Should I use it to get into a trade, to get out, or as an extra filter?", ["To get into a trade", "To get out of a trade", "As an extra filter", "Start over"])
    spec.pop("loose")
    spec["pending"] = back
    return _build(state) if back == "ready" else _ask(state)
