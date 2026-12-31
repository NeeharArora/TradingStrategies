"""Guided chat without any AI: understands common trading phrases, asks for what is missing, then builds the strategy."""
import re

from .. import config
from . import render, spec as S

NAMES = {"s&p 500": "SPY", "s&p500": "SPY", "s&p": "SPY", "sp500": "SPY", "nasdaq 100": "QQQ", "nasdaq": "QQQ", "gold": "GLD", "apple": "AAPL",
         "alphabet": "GOOGL", "google": "GOOGL", "microsoft": "MSFT", "nvidia": "NVDA", "amazon": "AMZN", "broadcom": "AVGO", "meta": "META",
         "facebook": "META", "tesla": "TSLA", "berkshire hathaway": "BRK-B", "berkshire": "BRK-B", "eli lilly": "LLY", "lilly": "LLY"}
N = r"(\d+(?:\.\d+)?)"
UNIT = r"(?:[- ]?(bar|day|week|hour|minute|period)s?)?"
OPERANDS = [
    (rf"{N}{UNIT}\s*(?:ema|exponential moving average)\b|\bema\s*\(?{N}\)?", "ema"),
    (rf"{N}{UNIT}\s*(?:sma|simple moving average|moving average|ma|average)\b|\b(?:sma|ma)\s*\(?{N}\)?", "sma"),
    (rf"{N}{UNIT}\s*rsi\b|\brsi\s*\({N}\)|\brsi\b", "rsi"),
    (rf"{N}{UNIT}\s*stochastic\b|\bstochastic\b", "stoch"), (rf"{N}{UNIT}\s*adx\b|\badx\b", "adx"),
    (rf"(?:previous |last )?{N}{UNIT}\s*high\b", "highest"), (rf"(?:previous |last )?{N}{UNIT}\s*low\b", "lowest"),
    (r"\bupper (?:bollinger )?band\b", "bb_upper"), (r"\blower (?:bollinger )?band\b", "bb_lower"), (r"\bmiddle (?:bollinger )?band\b", "bb_mid"),
    (r"\bmacd signal(?: line)?\b|\bsignal line\b", "macd_signal"), (r"\bmacd(?: line)?\b", "macd"), (r"\bvwap\b", "vwap"),
    (r"\bopening range high\b|\bopening high\b", "or_high"), (r"\bopening range low\b|\bopening low\b", "or_low"),
    (r"\b(?:its )?average volume\b|\bvolume average\b", "vol_avg"), (r"\bvolume\b", "volume"),
    (r"\bprice\b|\bclose\b|\bit\b|\bcandle\b", "price"), (rf"\$?{N}%?", "num")]
OPS = [(r"cross(?:es|ed)?\s+(?:back\s+)?(?:above|over)|(?:breaks?|goes|rises|moves|climbs|closes|gets)\s+(?:back\s+)?(?:above|over|past)|breaks? out (?:above|of)", "crosses_above"),
       (r"cross(?:es|ed)?\s+(?:back\s+)?(?:below|under)|(?:breaks?|goes|falls|drops|moves|dips|closes|gets)\s+(?:back\s+)?(?:below|under)", "crosses_below"),
       (r"(?:is |stays |are )?(?:above|over|greater than|higher than|bigger than|>)", "above"), (r"(?:is |stays |are )?(?:below|under|less than|lower than|<)", "below")]
IDEAS = {"RSI dip": "buy when rsi drops below 30 and sell when rsi goes above 60", "EMA crossover": "buy when the 9 ema crosses above the 21 ema",
         "Break above the 20-day high": "buy when price breaks above the 20 day high and sell when price drops below the 10 day low",
         "Bollinger bounce": "buy when price crosses above lower bollinger band and sell when price goes above middle bollinger band",
         "VWAP scalp": "buy when price crosses above vwap and sell when price crosses below vwap",
         "MACD crossover": "buy when macd crosses above signal line and sell when macd crosses below signal line"}
VERB = r"\b(buy|go long|enter long|long when|sell short|go short|short|sell|exit|get out|close the trade|cover)\b"


class NotUnderstood(ValueError):
    pass


def operand(text, last=None):
    for pattern, k in OPERANDS:
        m = re.search(pattern, text)
        if not m:
            continue
        if k == "price" and re.fullmatch(r"it", m.group(0)) and last:
            return dict(last)
        if k == "num":
            return {"k": "num", "v": float(next(g for g in m.groups() if g))}
        out = {"k": k}
        for g in m.groups():
            if g and re.fullmatch(r"[\d.]+", g):
                out["n"] = int(float(g))
            elif g:
                out["u"] = "bar" if g == "period" else g
        return out
    return dict(last) if last and not text.strip(" ,.") else None


def condition(text, last):
    for pattern, op in OPS:
        m = re.search(pattern, text)
        if m:
            left, right = operand(text[:m.start()], last), operand(text[m.end():])
            if left and right and left["k"] != "num":
                return {"op": op, "left": left, "right": right}
    raise NotUnderstood(text.strip(" ,."))


def rule(text, last=None):
    out = []
    for part in re.split(r"\bor\b", text):
        alt = []
        for piece in re.split(r"\band\b|,", part):
            if piece.strip(" ,.") in ("", "when", "if", "then", "the"):
                continue
            c = condition(piece, last)
            last = c["left"]
            alt.append(c)
        if alt:
            out.append(alt)
    return out or None, last


def read(spec, text) -> list[str]:
    """Fill the spec from free text. Returns the pieces that were not understood."""
    t, unclear = " " + text.lower().replace("’", "'") + " ", []

    def take(pattern):
        nonlocal t
        m = re.search(pattern, t)
        if m:
            t = t[:m.start()] + " , " + t[m.end():]
        return m

    if m := take(rf"(?:no|without(?: a)?) (?:profit )?target"):
        spec["target"] = {"kind": "none"}
    if m := take(rf"(?:(?:profit )?target\s*(?:of|at|is)?\s*)?{N}\s*(?:x|times)\s*(?:the )?(?:stop|risk)(?: distance)?(?: as)?(?: (?:profit )?target)?"):
        spec["target"] = {"kind": "r", "v": float(m[1])}
    for what in ("stop", "target"):
        word = r"(?:stop[- ]?loss|stop)" if what == "stop" else r"(?:profit target|take[- ]profit|target)"
        m = take(rf"(?:(?:with|and|use)\s+)?(?:a |an |the )?{N}\s*(%|percent|atr)\s*{word}") or take(rf"(?:make |set |use )?(?:a |the )?{word}\s*(?:at|of|to|:|is)?\s*{N}\s*(%|percent|atr)")
        if m:
            spec[what] = {"kind": "atr" if m[2] == "atr" else "pct", "v": float(m[1])}
    if m := take(r"\b(1|5|15|30|60)[- ]?(?:min|mins|minute|minutes|m)\b(?: bars?| candles?| chart)?"):
        spec["interval"] = m[1] + "m"
    elif take(r"\b(?:1[- ]?h(?:our)?|hourly|one hour)\b(?: bars?| candles?| chart)?"):
        spec["interval"] = "60m"
    elif take(r"\bdaily\b(?: bars?| candles?| chart)?|\b1[- ]day\b (?:bars?|candles?|chart)"):
        spec["interval"] = "1d"
    if take(r"\bonly (?:go )?long\b|\blong[- ]only\b|\bbuy only\b|\bonly buy\b|\bno shorts?\b"):
        spec["direction"] = "long"
    elif take(r"\bonly (?:go )?short\b|\bshort[- ]only\b"):
        spec["direction"] = "short"
    elif take(r"\bboth(?: ways| directions| buy and short)?\b|\blong and short\b|\bbuy and short\b"):
        spec["direction"] = "both"
    found = []
    for name in sorted(NAMES, key=len, reverse=True):
        if take(rf"(?:\b(?:on|for|in|add)\s+)?(?<![a-z]){re.escape(name)}(?![a-z])"):
            found.append(NAMES[name])
    for m in re.finditer(r"\b[A-Z]{2,5}(?:[-.][A-Z])?\b", text):
        if m[0].replace(".", "-") in config.DEFAULT_SYMBOLS:
            found.append(m[0].replace(".", "-"))
            t = re.sub(rf"(?:\b(?:on|for|in|add)\s+)?\b{re.escape(m[0].lower())}\b", " , ", t)
    if found:
        spec["symbols"] = list(dict.fromkeys((spec["symbols"] if re.search(r"\badd\b", text.lower()) else []) + found))
    if not re.search(VERB, t):
        for words, idea in ((r"macd cross(?:over|es)?", "MACD crossover"), (r"bollinger bounce", "Bollinger bounce"), (r"vwap scalp", "VWAP scalp")):
            if re.fullmatch(rf"[\s,.]*{words}[\s,.]*", t):
                t = " " + IDEAS[idea] + " "
        if not re.search(VERB, t) and re.search(r"\bwhen\b", t):      # "scalp Nvidia when ..." means buy
            t = " buy when " + t.split("when", 1)[1]
    verbs = list(re.finditer(VERB, t))
    side, last = "long", None
    for i, v in enumerate(verbs):
        body = re.sub(r"\b(and|or|then|,|\s)+$", "", t[v.end():verbs[i + 1].start() if i + 1 < len(verbs) else len(t)].strip(" ,."))
        body = re.sub(r"^(?:[\s,]|\b(?:it when|when|if|once|as soon as|the trade|whenever)\b)+", "", body).strip(" ,.")
        word = v[1]
        if word in ("buy", "go long", "enter long", "long when"):
            side, part = "long", "entry"
        elif word in ("short", "go short", "sell short"):
            side, part = "short", "entry"
        else:
            side, part = ("short" if word == "cover" else side), "exit"
        if not body:
            continue
        try:
            r, last = rule(body, last)
            if r:
                spec["sides"][side][part] = r
        except NotUnderstood as e:
            unclear.append(str(e))
    return unclear


def question(spec):
    """The next thing to ask: (text, quick replies), or None when everything is known."""
    entry = spec["sides"]["long"]["entry"] or spec["sides"]["short"]["entry"]
    if not entry:
        return "When should it get into a trade? Say it in your own words, or start from one of these ideas.", list(IDEAS)
    if not (spec["sides"]["long"]["exit"] or spec["sides"]["short"]["exit"] or spec["exit_mode"]):
        return "When should it get out, besides the stop-loss?", ["When the opposite signal appears", "After 5 bars", "After 10 bars"]
    if not spec["direction"]:
        return "Should it only buy, only short, or do both? For the other direction I turn your rule around.", ["Both", "Only long", "Only short"]
    if not spec["symbols"]:
        return "Which markets should it trade?", ["S&P 500", "Nasdaq 100", "Gold", "S&P 500, Nasdaq 100 and gold", "Apple", "Nvidia", "Tesla"]
    if not spec["interval"]:
        day = S.needs_intraday(spec)
        return "Which bar size? Small bars suit scalping but have only 8 to 60 days of free history.", ["5 minutes", "15 minutes", "1 hour"] + ([] if day else ["Daily"])
    if not spec["stop"]:
        small = S.is_intraday(spec["interval"])
        return "Where should the stop-loss go? One trade never risks more than 1% of the account either way.", ["2 ATR stop", "0.5% stop" if small else "2% stop", "1% stop" if small else "5% stop"]
    if not spec["target"]:
        return "Do you want a profit target?", ["2 times the stop", "3 times the stop", "No target"]
    return None


def handle(chat, text, build):
    spec, low = chat["spec"], text.strip().lower()
    say = lambda t, options=(): chat["messages"].append({"role": "assistant", "text": t, "options": list(options), "multi": False})
    if low in ("start over", "new strategy"):
        chat["spec"], chat["draft"], chat["stage"] = S.new_spec(), None, "asking"
        return say(*question(chat["spec"]))
    text = next((v for k, v in IDEAS.items() if k.lower() == low), text)
    before = repr(spec)
    unclear = read(spec, text)
    if "opposite" in low:
        spec["exit_mode"] = "opposite"
    if m := re.search(r"after (\d+) (bar|day|hour|minute)s?", low):
        spec["max_bars"], spec["exit_mode"] = {"n": int(m[1]), "u": m[2]}, spec["exit_mode"] or "bars"
    if m := re.fullmatch(r"(?:call it|name it)\s+(.+)", text.strip(), re.I):
        spec["name"] = S.clean_name(m[1])
    if spec["interval"] and S.is_intraday(spec["interval"]) and S.needs_intraday(spec):
        spec["flat_at_close"] = True
    if unclear or repr(spec) == before:
        part = f'I did not understand this part: "{unclear[0]}". ' if unclear else "I did not catch a rule or a setting in that. "
        q = question(spec) or ("Tell me what to change.", ["Start over"])
        return say(part + "I understand RSI, moving averages, MACD, Bollinger Bands, Stochastic, ADX, VWAP, highs and lows, and volume, for example "
                   '"buy when the 9 EMA crosses above the 21 EMA". ' + q[0], q[1])
    q = question(spec)
    if q:
        return say("Got it. " + q[0], q[1])
    trouble = S.problems(spec)
    if trouble:
        return say(" ".join(trouble) + " What should I change?", ["5 minutes", "15 minutes", "Start over"])
    spec["name"] = spec["name"] or S.auto_name(spec)
    chat["title"] = spec["name"]
    rules = S.rules_in_english(spec)
    d = build(spec["name"], render.python_code(spec), render.pine_code(spec), render.meta(spec), rules)
    if d["problems"]:
        return say("I could not test it: " + " ".join(d["problems"]), ["Start over"])
    m, r = d["result"]["metrics"], d["result"]
    say("Here is what I built:\n" + "\n".join("• " + x for x in rules) +
        f"\n\nOver {r['period_text']}, $1,000 became ${m['final_equity']:,.2f}. The largest drop was {-m['max_drawdown']:.1%}. "
        f"Holding the same markets would have given ${r['benchmark_metrics']['final_equity']:,.2f}.\n\n"
        'Save it, or tell me what to change, for example "make the stop 3%" or "add Tesla".', ["Only long", "Both", "Start over"])
