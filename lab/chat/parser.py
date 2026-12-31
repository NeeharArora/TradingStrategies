"""Reads plain English about a trading idea and turns it into pieces of a spec.

How it works: each recogniser takes the words it understood out of the text. Indicators become single marker characters,
so the last step only has to read short patterns such as "<marker> crosses above <marker>". Whatever is left over and is not
a filler word is reported back to the user in `unclear`, so nothing they typed is dropped without saying so.
"""
import copy
import re
from dataclasses import dataclass, field

from .. import config
from . import spec as S

COMPANIES = [s for s in config.DEFAULT_SYMBOLS if s not in config.FUNDS]
NAMES = [
    (r"s\s?&\s?p(?:\s*-?\s*500)?(?: index)?|s and p(?: 500)?|sp\s?500|spx|spy|standard (?:and|&) poor'?s(?: 500)?", "SPY"),
    (r"nasdaq(?:[- ]*100)?(?: index)?|ndx|qqq|nas\s?100", "QQQ"), (r"gold|gld|xau\s?/?usd|xau", "GLD"), (r"apple|aapl", "AAPL"),
    (r"google|alphabet|googl|goog", "GOOGL"), (r"microsoft|msft", "MSFT"), (r"nvidia|nvda", "NVDA"), (r"amazon|amzn", "AMZN"),
    (r"broadcom|avgo", "AVGO"), (r"facebook|meta platforms|meta", "META"), (r"tesla|tsla", "TSLA"),
    (r"berkshire(?: hathaway)?|brk[.\- ]?b", "BRK-B"), (r"eli lilly|lilly|lly", "LLY"),
    (r"netflix|nflx", "NFLX"), (r"amd", "AMD"), (r"intel|intc", "INTC"), (r"coca[- ]?cola", "KO"), (r"disney", "DIS"), (r"walmart|wmt", "WMT"),
    (r"jp ?morgan(?: chase)?|jpm", "JPM"), (r"costco", "COST"), (r"palantir|pltr", "PLTR"), (r"micron", "MU"), (r"boeing", "BA"), (r"uber", "UBER"),
    (r"exxon(?: mobil)?", "XOM"), (r"oracle|orcl", "ORCL"), (r"silver|slv", "SLV"), (r"russell(?: 2000)?|iwm", "IWM"),
    (r"dow jones|the dow", "DIA"), (r"crude oil|oil", "USO")]
FUND_NOTE = {"SLV": "silver", "IWM": "the Russell 2000", "DIA": "the Dow Jones", "USO": "oil"}
NOT_TICKERS = set("""RSI EMA SMA MA MACD VWAP ADX ATR ROC BB ORB AND OR THE BUY SELL SHORT LONG STOP IF WHEN US ET EST NY AM PM OK TP SL EOD HOD LOD DMA WMA HMA
NOT ALL ON IN AT TO IS IT BY FOR OF BE GO MY NO YES UP DOWN LOSS EXIT ENTER ONLY ABOVE BELOW CROSS OVER UNDER BAR BARS DAY DAYS HOUR MIN RR PRICE HIGH LOW OPEN CLOSE CLOSES
THEN WITH FROM TREND AN AS DO SO WE ME HI HELLO USD ETF VWMA USE MAKE ADD BOTH TARGET CCI OBV SAR MFI""".split())

UNIT = r"(bars?|periods?|candles?|days?|weeks?|months?|hours?|hrs?|minutes?|mins?|min)"
UNITS = UNIT[1:-1]
P = r"(\d+(?:\.\d+)?|\.\d+)"
CAN_TEST = "moving averages, RSI, MACD, Bollinger Bands, Stochastic, VWAP, the opening range, recent highs and lows, price change, ADX, volume, bars in a row and the time of day"
UNSUPPORTED = [
    (r"supertrend|super trend", "Supertrend"), (r"ichimoku(?: cloud)?", "Ichimoku"), (r"fib(?:onacci)?(?: \w*(?:retracements?|levels?))?", "Fibonacci levels"),
    (r"(?:support|resistance)(?: and (?:support|resistance))?(?: levels?| lines?)?", "support and resistance lines"), (r"trend ?lines?", "trend lines"),
    (r"pivot(?: points?)?", "pivot points"), (r"head and shoulders|double (?:top|bottom)|cup and handle|(?:bull|bear) flags?|triangles?|wedges?", "chart patterns"),
    (r"doji|hammer|engulfing(?: candles?)?|morning star|shooting star|pin ?bars?", "candle shapes"), (r"news|earnings(?: report)?|sentiment|tweets?|dividends?", "news or earnings"),
    (r"parabolic sar|sar", "Parabolic SAR"), (r"cci", "CCI"), (r"obv", "on-balance volume"), (r"mfi", "MFI"), (r"williams ?%?r", "Williams %R"),
    (r"stoch(?:astic)? ?rsi", "Stochastic RSI"), (r"(?:\d+[- ]?\w*[- ])?(?:hma|wma|vwma|hull(?: moving average)?|weighted moving average)", "that type of moving average"),
    (r"keltner(?: channels?)?", "Keltner Channels"), (r"heikin[- ]?ashi", "Heikin-Ashi candles"), (r"order ?blocks?|fair value gaps?|fvg|liquidity(?: \w+)?|smart money", "smart-money ideas"),
    (r"all[- ]time highs?", "all-time highs"), (r"gaps? (?:up|down)(?: by)?|gap (?:fill|and go)", "opening gaps"), (r"options? (?:contracts?|trading)|calls|puts", "options"),
    (r"leverage\w*|margin", "borrowing money (leverage)"), (r"grid|martingale|averag(?:e|ing) down|pyramid\w*|scale in|double down", "adding to a position"),
    (r"high of (?:the|this) day|low of (?:the|this) day|day'?s (?:high|low)|[hl]od", "the high or low of the current day"),
    (r"divergences?", "divergence"), (r"squeeze", "a Bollinger squeeze")]

FILLER = set("""a an the when if and or but then while whenever once of on in for at to by with my i i'm i'd i'll it it's its is are be this that these those want like would
please can could you me we let let's lets do does make build create set up start new strategy strategies idea rule rules trade trades trading position positions stock stocks shares share company
companies chart charts bar bars candle candles timeframe time frame use using also so just only as from each every per some any there there's have has get gets go goes going test try hey hi hello
signal signals enter entry entries exit exits simple basic based around about after before until condition conditions indicator price prices market level value line maybe ok okay yes yeah sure
which where will should must been thanks thank too same both all more than or into out change changed keep instead now again back single one well under s etf fund index filter
take taking hold money kind type something thing style method system works work apply applied add include plus them they their swing scalp default suggested suggestion
always first else otherwise happens happen happened occurs appears plan looks look see find open opens opened closes close closed closing here end finally next""".split())


@dataclass
class Parsed:
    symbols: list = field(default_factory=list)
    symbols_op: str = "set"                       # set, add or remove
    maybe_symbols: list = field(default_factory=list)   # tickers outside the built-in list, to be checked against the price source
    interval: str | None = None
    bad_interval: str | None = None
    direction: str | None = None
    rules: dict = field(default_factory=dict)     # {("long", "entry"): rule}
    loose: list | None = None                     # a condition without "buy", "sell" and so on
    filters: list = field(default_factory=list)
    stop: dict | None = None
    target: dict | None = None
    max_bars: dict | None = None
    flat: bool | None = None
    opposite: bool = False
    stop_only: bool = False
    swap: tuple | None = None                     # (old number, new number)
    remove: list = field(default_factory=list)    # "filter", "target", "time limit"
    suggest_exit: list | None = None
    style: str | None = None
    notes: list = field(default_factory=list)
    unclear: list = field(default_factory=list)

    def found(self) -> bool:
        return bool(self.symbols or self.maybe_symbols or self.interval or self.bad_interval or self.direction or self.rules or self.loose or self.filters or self.stop
                    or self.target or self.max_bars or self.flat is not None or self.opposite or self.stop_only or self.swap or self.remove)


OPERAND, COND, SYM = "[\ue000-\ue7ff]", "[\uf000-\uf7ff]", "§"
_MOVE = (r"(?:(?:is|are|was|be|stays?|remains?|trades?|trading|close[sd]?|closing|goes|go|going|went|moves?|moving|rises?|rising|climbs?|gets?|drops?|dropping|falls?|falling|dips?|"
         r"pushes|push|jumps?|slips?|comes?|turns?|sits?|holds?|returns?|pulls?|finishes|ends?|has|have|been|currently|then)\s+)*(?:(?:back|down|up|still|again|well|just)\s+)*")
_OPS = [
    ("between", _MOVE + rf"between\s+(?P<b1>{OPERAND}|\d+(?:\.\d+)?)\s*(?:and|to|-)\s*(?P<b2>{OPERAND}|\d+(?:\.\d+)?)"),
    ("crosses_above", r"(?:(?:cross(?:es|ed|ing)?|breaks?|broke|breaking)\s+(?:(?:back|out|up|and closes?)\s+)*(?:above|over|through|past|upwards?(?: through)?|up(?: through)?)|reclaims?)"),
    ("crosses_below", r"(?:(?:cross(?:es|ed|ing)?|breaks?|broke|breaking)\s+(?:(?:back|down|and closes?)\s+)*(?:below|under|beneath|down(?: through)?|downwards?)|loses)"),
    ("cross", r"(?:cross(?:es|ed|ing)?|breaks?(?: out(?: of)?)?|broke)"),
    ("oversold", _MOVE + "oversold"), ("overbought", _MOVE + "overbought"), ("positive", _MOVE + "positive"), ("negative", _MOVE + "negative"),
    ("above", _MOVE + r"(?:above|over|greater than|higher than|bigger than|more than|at least|exceeds?|past|>=?|≥)(?:\s+or equal to)?"),
    ("below", _MOVE + r"(?:below|under|beneath|less than|lower than|smaller than|at most|<=?|≤)(?:\s+or equal to)?"),
    ("touch", _MOVE + r"(?:touch(?:es|ed|ing)?|hits?|reach(?:es|ed)?|tags?|gets? to|goes to|returns? to|back to|to|at)")]
_AFTER = r"\s*(?:(?:the|its|a|an|level|of|value|both)\s+)*"
COND_RE = re.compile(
    rf"(?P<left>{OPERAND}|{SYM}|\b(?:it|they|that)\b)?(?:\s|,|'s|\b(?:the|value|level|indicator|line|has|also|then|again|first|and)\b)*?(?P<neg>\b(?:is\s+|are\s+)?(?:not|isn't|aren't|doesn't|does not)\s+)?(?:"
    + "|".join(f"(?P<{n}>(?<![a-z]){r}(?![a-z]))" for n, r in _OPS)
    + rf")(?:{_AFTER}\$?(?P<right>{OPERAND}|-?\d+(?:\.\d+)?)\s*%?)?|(?P<cond>{COND})")
VERB_RE = re.compile(r"\b(?:" + "|".join([
    r"(?P<filter>(?:but\s+|and\s+)?only\s+(?:(?:ever|buy|short|trade|trades?|enter|take(?: trades?| it| them)?|go long|go short|do (?:it|this|that))\s+)*(?:if|when|while|with|in)|(?:as|so) long as|provided(?: that)?|"
    r"(?:add|use|with|put)\s+(?:a |an |the |another |extra )*(?:filter|condition)(?: that| of| when| where)?|filter(?:ed)?(?: by| with| that| when)?)",
    r"(?P<cover>(?:buy(?: it)? (?:back|to cover))|cover(?:ing|s)?(?: (?:the |my )?shorts?)?|(?:exit|close|get out of|leave)\s+(?:the |a |my )?shorts?(?: trades?| positions?)?)",
    r"(?P<exitlong>(?:exit|close|sell|get out of|leave)\s+(?:the |a |my )?(?:longs?|buys?)(?: trades?| positions?)?)",
    r"(?P<short>(?:go(?:ing)?\s+|enter\s+(?:a\s+)?|sell\s+|open\s+(?:a\s+)?)?short(?:\s*sell(?:ing)?|ing|s)?|sell to open|bet against)",
    r"(?P<exit>sell(?:ing|s)?(?: it)?|exit(?:ing|s)?|get(?:ting)? out(?: of (?:it|the trade|the position))?|close (?:the trade|the position|my position|it|out|trades?|positions?|everything)|take (?:the )?profits?|leave)",
    r"(?P<buy>buy(?:ing|s)?(?: it)?|go(?:ing)? long|enter(?:ing)?(?: a)? long|longs?|purchase|get(?:ting)? in)", r"(?P<trade>scalp(?:ing)?|swing trade|trade|enter)"]) + r")\b")


class _Reader:
    def __init__(self, text, pending=None, spec=None):
        self.out, self.pending, self.spec = Parsed(), pending, spec or S.new_spec()
        self.operands, self.conds = [], []
        self.w = self._symbols(" " + text.replace("’", "'").replace("“", '"').replace("”", '"').replace("–", "-") + " ")

    # -------------------------------------------------------------- helpers
    def take(self, pattern, do=None, count=0):
        """Remove every match. `do(match)` may return the text to leave in its place."""
        def swap(m):
            r = do(m) if do else None
            return f" {r} " if r else "  "
        self.w = re.sub(pattern, swap, self.w, count=count)

    def op(self, k, **more):
        self.operands.append({"k": k, **{a: b for a, b in more.items() if b is not None}})
        return chr(0xE000 + len(self.operands) - 1)

    def cond(self, op, left, right, by_side=True, **more):
        """A ready-made condition written for a buy. by_side: turn it around when used for a short."""
        c = {"op": op, "left": left, "right": right, **more} if left else {"op": op, **more}
        self.conds.append((c, by_side))
        return chr(0xF000 + len(self.conds) - 1)

    @staticmethod
    def unit(text):
        t = (text or "bar").lower()
        return "day" if t.startswith("d") else "week" if t.startswith("w") else "month" if t.startswith("mo") else "hour" if t.startswith("h") else \
            "minute" if t.startswith("m") else None

    # -------------------------------------------------------------- steps
    def _symbols(self, text):
        found, out = [], self.out

        def add(sym):
            if sym not in found:
                found.append(sym)
            return f" {SYM} "

        def group(symbols):
            for s in symbols:
                add(s)
            return f" {SYM} "

        text = re.sub(r"(?i)\b(?:the )?(?:top|largest|biggest)\s*(?:10|ten)?\s*(?:us )?(?:companies|stocks)\b|\ball (?:the |10 |ten )*(?:companies|stocks)\b", lambda m: group(COMPANIES), text)
        text = re.sub(r"(?i)\b(?:magnificent (?:7|seven)|mag 7|big tech)\b", lambda m: group(["AAPL", "GOOGL", "MSFT", "NVDA", "AMZN", "META", "TSLA"]), text)
        text = re.sub(r"(?i)\ball (?:the |13 |of the )*(?:symbols|markets)\b|\beverything on (?:the|your) list\b", lambda m: group(config.DEFAULT_SYMBOLS), text)
        if self.pending == "symbols":
            text = re.sub(r"(?i)\b(?:all(?: of (?:them|these))?|everything|all 13)\b", lambda m: group(config.DEFAULT_SYMBOLS), text)

        def crypto(m):
            out.unclear.append(f"\"{m.group(0).strip()}\": crypto and currencies are not in the price data yet, only US stocks and funds")
            return " "
        text = re.sub(r"(?i)\b(?:bitcoin|btc(?:usd)?|ethereum|eth(?:usd)?|crypto|dogecoin|solana|forex|(?:eur|gbp|aud|usd)\s?/?\s?(?:usd|jpy|cad|inr))\b", crypto, text)
        text = re.sub(r"(?i)\b(?:nifty|sensex|bank ?nifty|dax|ftse|nikkei)(?: ?50)?\b", lambda m: out.unclear.append(f"\"{m.group(0)}\": only US stocks and funds are in the price data for now") or " ", text)
        everything = "|".join(f"(?P<n{i}>{p})" for i, (p, _) in enumerate(NAMES))

        def named(m):
            sym = NAMES[int(m.lastgroup[1:])][1]
            if sym in config.DEFAULT_SYMBOLS:
                return add(sym)
            if sym not in out.maybe_symbols:
                out.maybe_symbols.append(sym)
                if sym in FUND_NOTE:
                    out.notes.append(f"For {FUND_NOTE[sym]} I use the fund {sym}.")
            return f" {SYM} "
        text = re.sub(rf"(?i)(?<![\w$])\$?(?:{everything})(?:'s)?(?![\w])", named, text)
        letters = re.findall(r"[A-Za-z]", text)
        shouting = len(letters) > 12 and sum(c.isupper() for c in letters) / len(letters) > 0.6

        def ticker(m):
            s = m.group(1).upper().replace(".", "-")
            if s in NOT_TICKERS:
                return m.group(0)
            if s not in out.maybe_symbols:
                out.maybe_symbols.append(s)
            return f" {SYM} "
        text = re.sub(r"\$([A-Za-z]{1,5}(?:[.-][A-Za-z])?)\b", ticker, text)
        if not shouting:
            text = re.sub(r"\b([A-Z]{2,5}(?:[.-][A-Z])?)\b", ticker, text)
        out.symbols = found
        return text.lower()

    def tidy(self):
        w = self.w
        w = re.sub(r"\s*per\s?cent\b", "%", w)
        w = re.sub(r"(?<=\d),(?=\d{3}\b)", "", w)
        words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twenty": 20, "fifty": 50}
        w = re.sub(rf"\b({'|'.join(words)})(?=[- ]+(?:{UNITS}|consecutive|straight|green|red|up|down|bullish|bearish|rising|falling|higher|lower|times|%))", lambda m: str(words[m.group(1)]), w)
        w = re.sub(r"\ban? (?=(?:hour|minute) (?:bar|chart|candle))", "1 ", w)
        w = re.sub(r"\b(\d+)\s*(?:st|nd|rd|th)\b", r"\1", w)
        self.w = w.replace("moving-average", "moving average")

    def edits(self):
        def swap(m):
            self.out.swap = (float(m.group("a")), float(m.group("b")))
        self.take(r"\b(?:use|make it|put|set)\s+(?P<b>\d+(?:\.\d+)?)\s*%?\s*instead of\s+(?P<a>\d+(?:\.\d+)?)\s*%?", swap)
        if not self.out.swap:
            self.take(r"\b(?:change|replace|swap|move|raise|lower|increase|decrease)\s+(?:the\s+)?(?:[a-z]+\s+){0,3}(?:from\s+)?(?P<a>\d+(?:\.\d+)?)\s*%?\s*(?:[a-z]+\s+){0,2}?(?:to|with|by|for)\s+(?P<b>\d+(?:\.\d+)?)(?!\s*-?\s*(?:min|hour|day|h\b|m\b))\s*%?", swap)
        for what, pat in (("filter", r"(?:extra\s+)?(?:trend\s+)?filters?"), ("target", r"(?:profit\s+)?target|take[- ]?profit"), ("time limit", r"time limit|max(?:imum)? (?:hold|holding time|bars)")):
            self.take(rf"\b(?:remove|delete|drop|no|without|skip|take out|clear)\s+(?:the\s+|any\s+|a\s+|extra\s+)*(?:{pat})\b", lambda m, what=what: self.out.remove.append(what))

    def bar_size(self):
        out = self.out
        name = r"(minutes?|mins?|m|hours?|hrs?|hr|h|days?|d|weeks?|w|months?)"
        not_more = r"(?!\s*-?\s*(?:highs?|lows?|ema|sma|ma\b|dma|average|avg|moving|rsi|simple|exponential|opening|range|trend|roc|adx|stoch|breakout|break|volume|vwap|rate|momentum|in a row|straight))"

        def set_(n, u):
            minutes = float(n) * (1440 * 21 if u.startswith("mo") else {"m": 1, "h": 60, "d": 1440, "w": 1440 * 5}[u[0]])
            for k, v in S.MINUTES.items():
                if v == minutes:
                    out.interval = k
                    return
            near = sorted(S.MINUTES, key=lambda k: abs(S.MINUTES[k] - minutes) / max(S.MINUTES[k], minutes))[:2]
            out.bad_interval = f"{n:g} {u}".strip()
            out.unclear.append(f"\"{out.bad_interval}\" bars: the free data comes in " + ", ".join(S.label(k) for k in S.MINUTES) + f". The nearest are {S.label(near[0])} and {S.label(near[1])}")

        def num(m):
            set_(float(m.group(1)), m.group(2))
        lead = r"(?:\b(?:on|using|use|with|at|in)\s+)?(?:\b(?:the|a|an)\s+)?"
        self.take(rf"(?<!first )(?<!opening )(?<!last ){lead}\b(\d+)\s*-?\s*{name}\s*-?\s*(?:bars?|candles?|candlesticks?|charts?|time\s?frames?|intervals?|tf)\b(?!\s*(?:high|low|in a row))", num)
        words = {"hourly": (1.0, "h"), "daily": (1.0, "d"), "weekly": (1.0, "w"), "monthly": (1.0, "mo")}
        self.take(rf"{lead}\b(hourly|daily|weekly|monthly)\b{not_more}(?:\s*(?:bars?|candles?|charts?|time\s?frames?|intervals?))?", lambda m: set_(*words[m.group(1)]))
        self.take(rf"\b(?:on|using|use)\s+(?:the\s+|a\s+)?(\d+)\s*-?\s*{name}\b{not_more}", num)
        self.take(rf"\b(\d+)(m|min|h|hr)\b{not_more}", num)
        if self.pending == "interval":
            self.take(rf"\b(\d+)\s*-?\s*{name}\b{not_more}", num)
            self.take(r"\b(?:an |one |1 )?(hour|day|minute)s?\b", lambda m: set_(1.0, m.group(1)))
        if out.interval:
            out.bad_interval = None
        out.style = "scalp" if re.search(r"\bscalp", self.w) else "swing" if re.search(r"\bswing", self.w) else None

    def direction(self):
        after = r"(?!\s+(?:when|if|while|in\b|above|below|with|at\b|after))"

        def d(v):
            return lambda m: setattr(self.out, "direction", v)
        self.take(r"\b(?:and\s+)?(?:do\s+)?(?:the\s+)?(?:opposite|reverse|mirror(?: image)?|same)\s+(?:for|on|to)\s+(?:the\s+)?(?:shorts?|short side|shorting|sells?)\b|\bvice[- ]versa\b", d("both"))
        self.take(r"\b(?:in\s+)?both\s+(?:directions?|ways|sides|long and short|longs and shorts|buy(?:ing)? and (?:short|sell)(?:ing)?)(?:\s*\([^)]*\))?|\blongs? (?:and|or|&|\+) shorts?\b|\bbuy(?:ing)? (?:and|or|&) short(?:ing)?\b(?! when| if)|\beither (?:way|direction)\b|"
                  rf"\bmirror(?:ed)?(?: (?:it|the rules?))?(?: for shorts?)?\b|\b(?:also|and also) (?:go )?short\b{after}|\bshort (?:it )?(?:too|as well)\b", d("both"))
        self.take(rf"\bonly (?:go |take |do |want )?(?:longs?|buys?|buying)\b{after}|\b(?:longs?|buys?|buying)[- ]only\b|\b(?:no|without|don'?t|do not|never)(?: (?:go|do|any))? short(?:s|ing)?\b|\blong side only\b", d("long"))
        self.take(rf"\bonly (?:go |take |do |want )?(?:shorts?|shorting)\b{after}|\b(?:shorts?|shorting)[- ]only\b|\b(?:no|without|don'?t|do not|never)(?: (?:go|do|any))? (?:longs?|buy(?:s|ing)?)\b{after}", d("short"))
        if self.pending == "direction" and len(self.w.split()) <= 5:
            self.take(r"\bboth\b", d("both"))
            if not self.out.direction:
                self.take(rf"\b(?:just |only )?(?:long|buy(?:ing)?)\b{after}", d("long"))
            if not self.out.direction:
                self.take(rf"\b(?:just |only )?short(?:ing)?\b{after}", d("short"))

    def exits(self):
        """Stop, target, time limit and end-of-day closing."""
        out = self.out
        conn = r"(?:\s*(?:loss|is|to|of|at|=|:|be|set|with|around|should|distance|a|in|level|target|the)(?![a-z]))*\s*"
        stop, target = r"\b(?:stop(?:[- ]?loss)?|sl|cut (?:my |the )?loss(?:es)?)\b", r"\b(?:(?:profit )?targets?|take[- ]?profits?|tp|(?:book|lock in) profits?|profit)\b"

        def risk(m):
            v = float(m.group(1))
            text = f"Every trade risks {config.RISK_PER_TRADE * 100:g}% of the account. That is a setting of the app, not of one strategy"
            out.notes.append(text + ("." if v == config.RISK_PER_TRADE * 100 else f", so I left out \"risk {v:g}%\"."))
        self.take(rf"\brisk(?:ing)?\s*(?:only\s*)?{P}\s*%\s*(?:(?:per|of|a|each|on)\b(?:\s*(?:my|the|a|each|every|account|trade|equity|capital|money|per)\b)*)?", risk)
        self.take(rf"(?:{P}\s*%\s*)?\btrailing[- ]?(?:stop(?:[- ]?loss)?)?(?:{conn}{P}\s*(?:%|x?\s*atr))?", lambda m: out.unclear.append("\"trailing stop\": a stop that follows the price is not supported yet, so I use a fixed stop"))
        self.take(r"\b(?:no|without(?: a| any)?)\s+stop(?:[- ]?loss)?(?:es)?\b", lambda m: out.unclear.append("\"no stop\": every trade needs a stop-loss, because the trade size comes from it"))
        self.take(rf"{stop}{conn}\$\s*{P}|\$\s*{P}\s*{stop}|{stop}\s*(?:below|under|above|at)\s+(?:the\s+)?(?:previous|last|recent|swing|day)[\w' ]*?(?:low|high)\b",
                  lambda m: out.unclear.append(f"\"{' '.join(m.group(0).split())}\": the stop can be a percentage or a number of ATRs, not a price level"))
        self.take(r"\b(?:just\s+|only\s+|with\s+)?(?:the\s+)?stop(?:[- ]?loss)?\s*(?:and|&|/|or)\s*(?:the\s+)?(?:profit\s+)?target(?:\s+only)?\b(?!\s*(?:of|at|:)?\s*\d)|\bjust the stop\b", lambda m: setattr(out, "stop_only", True))

        def s(kind):
            return lambda m: setattr(out, "stop", {"kind": kind, "v": float(m.group(1))})
        x_atr = rf"{P}\s*(?:x|times|\*)?\s*(?:the\s+)?atrs?\b"
        number = rf"{P}\s*%"
        for pat, kind in ((rf"{x_atr}\s*{stop}", "atr"), (rf"{stop}{conn}{x_atr}", "atr"), (rf"{stop}{conn}{number}(?!\s*{target})", "pct"),
                          (rf"{number}\s*(?:hard\s*|fixed\s*)?{stop}", "pct"), (rf"{stop}{conn}{number}", "pct"), (rf"{stop}{conn}{P}(?!\s*(?:{UNITS}|x|r\b|%|\.?\d))", "pct")):
            if not out.stop:
                self.take(pat, s(kind), 1)

        def t(kind, value=None):
            return lambda m: setattr(out, "target", {"kind": kind, "v": value or float(next(g for g in m.groups() if g))})
        self.take(r"\blet (?:it|winners|profits?|them|my winners) run\b", lambda m: out.remove.append("target"))
        if "target" in out.remove:
            out.target = {"kind": "none"}
            out.remove = [r for r in out.remove if r != "target"]
        self.take(rf"{target}{conn}{x_atr}|{x_atr}\s*{target}", lambda m: out.unclear.append("a profit target in ATRs: use a percentage or a multiple of the stop, such as \"2 times the stop\""))
        of_stop = r"(?:\s*(?:the\s+)?(?:stop|risk)\b(?:[- ]?loss)?(?:\s+distance)?)"
        for pat, make in ((rf"(?:{target}{conn})?\b(?:twice|double)\s+(?:the|my)\s+(?:stop|risk)\b(?:\s+distance)?(?:\s*{target})?", t("r", 2.0)),
                          (rf"{target}{conn}{P}\s*(?:r\b|x\b|times\b){of_stop}?", t("r")), (rf"\b{P}\s*(?:r\b|x\b|times\b){of_stop}?\s*(?:as\s+)?(?:{target}|reward)", t("r")),
                          (rf"\b{P}\s*(?:x|times)\s*(?:the\s+)?(?:stop|risk)\b(?:[- ]?loss)?(?:\s+distance)?", t("r")),
                          (rf"\b(?:risk\s*(?:[:/-]|to|and)?\s*reward|reward\s*(?:[:/-]|to)?\s*risk|r\s*[:/]\s*r|rr)\b(?:\s*(?:ratio|of|is|=|at))*\s*(?:1\s*(?::|to)\s*)?{P}(?:\s*(?::|to)\s*1\b)?", t("r")),
                          (rf"\b{P}\s*(?::|to)\s*1\b\s*(?:reward|risk|rr|r)?(?:\s*(?:to|/|:)\s*(?:risk|reward))?", t("r")), (rf"\b1\s*(?::|to)\s*{P}\b\s*(?:risk|reward)?(?:\s*(?:to|/|:)?\s*(?:risk|reward))?", t("r")),
                          (rf"{target}{conn}\+?{number}(?:\s*(?:profit|gain))?", t("pct")), (rf"\+?{number}\s*(?:{target}|gains?\b)", t("pct")),
                          (rf"\b(?:sell|exit|close|get out|cover)\s+(?:it\s+)?(?:(?:when|at|after|once|if|it|it's|its|i'm|i|the|price|is|am|we're|goes|by|a|has|made|in)\s+)*(?:up|gains?|makes?|gained|rises?)\s+(?:by\s+)?{number}(?!\s*(?:in|over|within)\b)", t("pct"))):
            if not out.target:
                self.take(pat, make, 1)
        if self.pending == "stop" and not out.stop:
            self.take(x_atr, s("atr"), 1)
            if not out.stop:
                self.take(rf"\b{P}\s*%?(?![\w.])", s("pct"), 1)
        if self.pending == "target" and not out.target:
            self.take(rf"\b{P}\s*(?:r|x|times)\b{of_stop}?", t("r"), 1)
            if not out.target:
                self.take(rf"\b{P}\s*%?(?![\w.])", t("pct"), 1)
            if not out.target:
                self.take(r"^\s*(?:none|no|nope|no thanks)\b", lambda m: setattr(out, "target", {"kind": "none"}))

        self.take(r"\b(?:(?:on|at|when|until|wait for|with)\s+)?(?:the\s+|an?\s+)?(?:opposite|opposing|reverse)\b(?:\s+(?:signals?|rule|condition|cross(?:over)?|way|direction|side)\b)*(?:\s+(?:appears|occurs|happens|comes|shows up|triggers)\b)?", lambda m: setattr(out, "opposite", True))
        close = r"(?:exit|close|sell|get out|be out|be flat|flat|finish|cover)(?:\s+(?:it|all|everything|the trade|the position|the day|trades|positions|all trades|any open trades|out|of everything|and be flat))*"
        self.take(rf"\b{close}\s*(?:at|by|before|on)?\s*(?:the\s+)?(?:end of (?:the |each |every )?(?:trading )?day|eod\b|market close|close of (?:the )?(?:day|market)|day'?s? end|each day|every day|bell)|\b(?:no|don'?t|do not|never|not|without)\s+(?:hold(?:ing)?|keep(?:ing)?|stay(?:ing)?)?[\w ]{{0,15}}?overnight\b(?: holds?)?|\bintraday only\b|\bday[- ]?trad(?:e|es|ing)(?: only)?\b|\bat the end of (?:the |each )?day\b|\bbefore the close\b", lambda m: setattr(out, "flat", True))
        self.take(r"\b(?:can |ok to |okay to |may |yes )?(?:hold|holding|keep|keep it|stay in)[\w ]{0,15}?overnight\b(?: is (?:ok|fine|okay))?|\bovernight is (?:ok|fine|okay)\b", lambda m: setattr(out, "flat", False))

        def limit(m):
            out.max_bars = {"n": int(m.group(1)), "u": self.unit(m.group(2))}
        not_row = r"(?!\s*-?\s*(?:in a row|of\b|highs?\b|lows?\b|straight|\w*\s*average|ema|sma|ma\b|moving|rsi))"
        self.take(rf"\b(?:hold|keep|stay in)(?:\s+(?:it|the trade|the position|for|at most|up to|max|maximum|a|of|no more than|no longer than|each|trades?|only|about))*\s+(\d+)\s*-?{UNIT}\b{not_row}(?:\s*(?:max(?:imum)?|at most|at the latest|or so))?", limit)
        self.take(rf"\b(?:or\s+)?(?:(?:sell|exit|close|get out|out|cover)\s+)?(?:(?:it|the trade|the position|everything)\s+)?(?:at\s+)?\b(?:after|within|time limit(?: of)?|at most|max(?:imum)?(?: of| hold(?: of)?)?|for up to|no longer than)\s+(?:at most\s+)?(\d+)\s*{UNIT}\b{not_row}(?:\s*(?:max(?:imum)?|at most|at the latest|later|in the trade))?", limit)
        if self.pending == "exit" and not out.max_bars:
            self.take(rf"\b(\d+)\s*{UNIT}\b{not_row}(?!\s*-?\s*(?:simple|exponential|trend|breakout))", limit)

    def clock(self):
        t = r"(\d{1,2})(?::(\d{2}))?\s*(am\b|pm\b|a\.m\.?|p\.m\.?)?"
        zone = r"(?:\s*(?:et|est|edt|eastern|new york)\b(?:\s+time)?)?"

        def minute(h, m, ap, later=None):
            h, m = int(h), int(m or 0)
            ap = (ap or later or "")[:1]
            if ap == "p" and h < 12 or not ap and h < 8:
                h += 12
            return h * 60 + m

        def between(m):
            if not (m.group(2) or m.group(3) or m.group(5) or m.group(6)):
                return m.group(0)
            return self.cond("time", None, None, False, **{"from": minute(m.group(1), m.group(2), m.group(3)), "to": minute(*m.group(4, 5, 6))})
        self.take(rf"\b(?:between|from)\s+{t}{zone}\s*(?:and|to|-|until|till)\s*{t}{zone}", between)

        def one(m):
            if not (m.group(3) or m.group(4)):
                return m.group(0)
            v = minute(*m.group(2, 3, 4))
            return self.cond("time", None, None, False, **({"to": v} if m.group(1) in ("before", "until", "by") else {"from": v}))
        self.take(rf"\b(before|after|until|by|at|from)\s+{t}{zone}(?![\d%])", one)
        day = r"(?:\s+of (?:the |each )?(?:trading )?(?:day|session)| after the open)?"
        self.take(rf"\b(?:in|during|within) the first\s+(?:(\d+|half an|half)\s*-?\s*)?(hours?|minutes?|mins?)\b{day}(?!\s*(?:high|low|range))",
                  lambda m: self.cond("time", None, None, False, to=570 + (30 if (m.group(1) or "").startswith("half") else int(m.group(1) or 1) * (60 if m.group(2)[0] == "h" else 1))))
        self.take(rf"\b(?:in|during) the last hour\b{day}", lambda m: self.cond("time", None, None, False, **{"from": 900}))
        self.take(r"\b(?:in|during) the (morning|afternoon)s?\b", lambda m: self.cond("time", None, None, False, **({"to": 720} if m.group(1) == "morning" else {"from": 720})))

    def setups(self):
        """Well-known setups by name, streaks, price changes and volume: each is a complete condition."""
        num = lambda v: {"k": "num", "v": float(v)}
        price, u = {"k": "price"}, self.unit
        for pat, name in UNSUPPORTED:
            self.take(rf"\b(?:{pat})\b", lambda m, name=name: self.out.unclear.append(f"\"{m.group(0).strip()}\": I cannot test {name} yet. I can use {CAN_TEST}"))
        ma = lambda k, n, unit=None: {"k": k, "n": int(n), **({"u": unit} if unit else {})}
        self.take(r"\b(?:a )?golden cross(?:over)?\b", lambda m: self.cond("crosses_above", ma("sma", 50), ma("sma", 200), False))
        self.take(r"\b(?:a )?death cross(?:over)?\b", lambda m: self.cond("crosses_below", ma("sma", 50), ma("sma", 200), False))
        not_op = r"(?!\s*(?:above|below|over|under|the|its|back|up|down|through|zero|0|signal))"
        macd, sig = {"k": "macd"}, {"k": "macd_signal"}
        self.take(r"\b(?:bullish macd cross(?:over)?|macd (?:bullish cross(?:over)?|(?:is |turns? |goes )?bullish))\b", lambda m: self.cond("crosses_above", macd, sig, False))
        self.take(r"\b(?:bearish macd cross(?:over)?|macd (?:bearish cross(?:over)?|(?:is |turns? |goes )?bearish))\b", lambda m: self.cond("crosses_below", macd, sig, False))
        self.take(rf"\bmacd(?: line| signal)?\s+cross(?:over|es|ing)?s?\b{not_op}(?:\s+strategy)?", lambda m: self.cond("crosses_above", macd, sig))
        kind = r"(emas?|smas?|mas?|dmas?|exponential moving averages?|simple moving averages?|moving averages?)"
        which = lambda t: "ema" if t.startswith("e") else "sma"

        def pair(a, b, k):
            a, b = sorted((int(a), int(b)))
            return self.cond("crosses_above", ma(which(k), a), ma(which(k), b))
        self.take(rf"\b(\d+)\s*(?:/|and|,|-|x|vs\.?|&)\s*(?:the\s+)?(\d+)[- ]*(?:day|bar|period)?s?[- ]*{kind}\s*cross(?:over|es|ing)?s?\b{not_op}", lambda m: pair(m.group(1), m.group(2), m.group(3)))
        self.take(rf"\b{kind}\s*cross(?:over|ing)?s?\s*(?:of\s*|with\s*|\(\s*)?(\d+)\s*(?:/|and|,|-|x|vs\.?|&)\s*(\d+)\s*\)?", lambda m: pair(m.group(2), m.group(3), m.group(1)))
        self.take(r"\b(\d+)\s*(?:/|and|x)\s*(\d+)\s*cross(?:over)?\b", lambda m: pair(m.group(1), m.group(2), "ema"))

        def plain_cross(m):
            self.out.notes.append("You gave no lengths for the averages, so I start with the common 9 and 21. You can change them.")
            return pair(9, 21, "sma" if m.group(1).startswith("s") else "ema")
        self.take(rf"(?<!\d )(?<!\d-)\b{kind}\s*cross(?:over|ing)s?\b", plain_cross)

        def bounce(m):
            self.out.suggest_exit = [[{"op": "above", "left": price, "right": {"k": "bb_mid"}}]]
            return self.cond("crosses_above", price, {"k": "bb_lower"})
        self.take(r"\b(?:bollinger(?: bands?)?|lower band)\s*(?:bounces?|reversals?|mean reversion)\b|\bbounces?\s*(?:off|from|at)\s*(?:the\s+)?(?:lower\s+)?(?:bollinger\s+)?(?:lower\s+)?bands?\b", bounce)
        self.take(r"\bbollinger(?: bands?)?\s*break\s?outs?\b", lambda m: self.cond("crosses_above", price, {"k": "bb_upper"}))
        self.take(rf"\bvwap\s*(?:bounces?|reclaims?|break\s?outs?|cross(?:over|es)?)\b{not_op}", lambda m: self.cond("crosses_above", price, {"k": "vwap"}))
        self.take(r"\b(?:(\d+)\s*-?(?:minutes?|mins?|m)\s*-?\s*)?(?:opening range break(?:\s?outs?|s)?|orb)\b(?:\s*\(?(\d+)\s*-?(?:minutes?|mins?|m)\b\)?)?", lambda m: self.cond("above", price, {"k": "or_high", "n": int(m.group(1) or m.group(2) or 30)}))
        self.take(rf"\b(\d+)[- ]*{UNIT}[- ]*(?:high\s*)?break\s?outs?\b", lambda m: self.cond("above", price, ma("highest", m.group(1), u(m.group(2)))))
        self.take(r"\b(?:donchian(?: channels?)?|turtle)(?:\s*(?:break\s?outs?|trading|strategy))*\s*(?:\(?(\d+)\)?)?", lambda m: self.cond("above", price, ma("highest", m.group(1) or 20)))

        def plain_breakout(m):
            self.out.notes.append("I read \"breakout\" as the price going above its highest point of the previous 20 bars. You can change the 20.")
            return self.cond("above", price, ma("highest", 20))
        self.take(r"\b(?:price\s+)?break\s?outs?\b(?!\s*(?:above|below|over|of|from|through))", plain_breakout)

        def dip(m):
            self.out.notes.append("I read \"dip\" as RSI below 30, a common way to spot a price that fell a lot.")
            self.out.suggest_exit = [[{"op": "above", "left": {"k": "rsi", "n": 14}, "right": num(50)}]]
            return ("buy when " if m.group(1) else "") + self.cond("below", {"k": "rsi", "n": 14}, num(30))
        self.take(r"\b(buy(?:ing|s)?\s+)(?:the |a |on )*dips?\b|\b(?:the |a |on )dips?\b(?!\s*(?:above|below|under|to|back))()", dip)
        self.take(r"\brsi\s*(?:bounce|reversal|mean reversion|strategy)\b", lambda m: self.cond("below", {"k": "rsi", "n": 14}, num(30)))
        self.take(r"\b(?:(?:with|follow(?:ing)?|in the direction of|along)\s+)?(?:the\s+|a\s+)?(\d+)[- ]*(bar|day|period)s?[- ]*(?:long[- ]term\s+)?trend\b", lambda m: self.cond("above", price, ma("sma", m.group(1), u(m.group(2)))))
        lead = r"\b(?:market |price )?(?:is |are )?(?:in |with |during )?(?:an? |the )?(?:strong )?"
        self.take(rf"{lead}(?:up[- ]?trend(?:ing)?|(?:long[- ]term|main|overall|bigger) trend)\b(?: is up)?", lambda m: self.cond("above", price, ma("sma", 200)))
        self.take(rf"{lead}down[- ]?trend(?:ing)?\b", lambda m: self.cond("below", price, ma("sma", 200), False))
        self.take(r"\b(?:the\s+)?(?:trend is strong|strong trends?|(?:a |the )?real trend|trending market)\b", lambda m: self.cond("above", {"k": "adx", "n": 14}, num(25), False))

        def streak(word, n):
            up = word in ("green", "up", "bullish", "rising", "higher")
            return self.cond("streak", None, None, False, dir="up" if up else "down", n=int(n), by="open" if word in ("green", "red", "bullish", "bearish") else "prev")
        colours = r"(green|red|up|down|bullish|bearish|rising|falling|higher|lower)"
        self.take(rf"\b(?:after\s+|there (?:are|is|have been)\s+|we (?:get|see|have)\s+)?(\d+)\s*(?:consecutive\s+|straight\s+)?{colours}\s*(?:bars?|candles?|days?|closes?|hours?|minutes?)\b(?:\s*(?:in a row|straight|consecutively|running)\b)?", lambda m: streak(m.group(2), m.group(1)))
        self.take(rf"(?:\b(?:price|it)\s+|{SYM}\s*)?\b(?:(?:closes?|goes|is|has)\s+)?(up|down|higher|lower|falls?|drops?|rises?|climbs?|gains?|declines?)\s*(?:for\s+)?(\d+)\s*(?:bars?|candles?|days?|closes?|hours?|times?)\s*(?:in a row|straight|running|consecutively)\b",
                  lambda m: streak("up" if re.match("up|high|ris|climb|gain", m.group(1)) else "down", m.group(2)))

        down, up = r"drops?|falls?|loses?|declines?|dips?|is down|down|goes down|dumps?|crash(?:es)?", r"rises?|gains?|jumps?|climbs?|is up|up|goes up|moves up|rall(?:y|ies)|pumps?"

        def change(m):
            v, n, unit = float(m.group(3)), int(m.group(4) or 1), u(m.group(5))
            left = {"k": "roc", "n": n, **({"u": unit} if unit else {})}
            return self.cond("below" if m.group(1) else "above", left, num(-v if m.group(1) else v), False)
        size = rf"\s*(?:by\s*)?(?:more than\s*|at least\s*|over\s*)?{P}\s*%\s*(?:or more\s*)?"
        self.take(rf"(?:{SYM}\s*|\b(?:it|the price|price)\s+)?\b(?:({down})|({up})){size}(?:in|over|within|during|for|on)\s*(?:the\s*)?(?:(?:last|past|a|an|one|single|previous)\s+)*(\d+)?\s*{UNIT}\b", change)
        self.take(rf"\b(?:{down}|{up}){size}", lambda m: self.out.unclear.append(f"\"{' '.join(m.group(0).split())}\": over how many bars or days? For example \"drops 3% in 5 days\""))

        self.take(rf"\b{P}\s*%\s*(?=(?:above|below|under|over|away from|from)\b)", lambda m: self.out.unclear.append(f"\"{m.group(1)}% above or below\": I cannot measure a distance from a line yet, so I only check which side the price is on"))

        avg = rf"(?:(?:the|its|it's|normal|usual)\s+)*(?:(\d+)[- ]*{UNIT}[- ]*)?(?:moving\s+)?(?:average|avg|normal|usual|mean)\b(?:\s+volume)?"

        def vol(op):
            def make(m):
                times, n, unit = m.groups()
                return self.cond(op, {"k": "volume"}, {"k": "vol_avg", "n": int(n or 20), **({"u": u(unit)} if n and u(unit) else {}), "m": float(times or 1)}, False)
            return make
        self.take(rf"\b(?:the\s+)?volume\s*(?:is\s+)?(?:below|under|less than|lower than|<)\s*(?:{P}\s*(?:x|times)\s*)?{avg}", vol("below"))
        self.take(rf"\b(?:the\s+)?volume\s*(?:is\s+|are\s+|gets\s+|goes\s+|rises\s+)?(?:above|over|higher than|greater than|more than|at least|exceeds|>|at)?\s*(?:{P}\s*(?:x|times)\s*)?(?:than\s+)?{avg}", vol("above"))
        self.take(r"\b(?:above[- ]average|good)\s+volume\b", lambda m: self.cond("above", {"k": "volume"}, {"k": "vol_avg", "n": 20, "m": 1.0}, False))
        self.take(r"\b(?:high|heavy|big|strong|increased|unusual)\s+volume\b|\bvolume\s+(?:is\s+)?(?:spikes?|surges?|high|strong)\b", lambda m: self.cond("above", {"k": "volume"}, {"k": "vol_avg", "n": 20, "m": 1.5}, False))

    def find_operands(self):
        u, op, out = self.unit, self.op, self.out
        first = lambda *g: next((int(x) for x in g if x), None)
        band = {"u": "bb_upper", "t": "bb_upper", "l": "bb_lower", "b": "bb_lower", "m": "bb_mid", "c": "bb_mid"}
        size = rf"(?:\s*\(?\s*(\d+)\s*,\s*{P}\s*\)?)?"
        width = lambda x: float(x) if x else None
        self.take(rf"\b(?:the\s+)?(upper|top|lower|bottom|middle|mid|center|centre)\s*(?:bollinger\s*)?bands?\b{size}", lambda m: op(band[m.group(1)[0]], n=first(m.group(2)), m=width(m.group(3))))
        self.take(rf"\bbollinger(?: bands?)?{size}\s*(upper|lower|middle|mid)\b(?:\s*bands?)?", lambda m: op(band[m.group(3)[0]], n=first(m.group(1)), m=width(m.group(2))))
        self.take(rf"\b(?:the\s+)?bollinger(?: bands?)?\b{size}|\bthe bands?\b", lambda m: op("bb_any", n=first(m.group(1)), m=width(m.group(2))))
        self.take(r"\b(?:the\s+)?(high|low|top|bottom)\s*(?:of|from|in)\s*(?:the\s+)?(?:first|opening)\s*(?:(\d+)\s*-?\s*(?:minutes?|mins?)|hour)\b(?:\s*(?:range|candle|bar))?(?:\s*of (?:the |each )?day)?",
                  lambda m: op("or_high" if m.group(1) in ("high", "top") else "or_low", n=int(m.group(2) or 60)))
        side = lambda w: {"h": "or_high", "t": "or_high", "l": "or_low", "b": "or_low"}.get((w or " ")[0], "or_any")
        self.take(r"\b(?:the\s+)?(?:first\s+|opening\s+)?(\d+)\s*-?(?:minutes?|mins?)\s*(?:opening\s+range\b(?:\s*(high|low)\b)?|(?:first\s+)?range\s+(high|low)\b)", lambda m: op(side(m.group(2) or m.group(3)), n=int(m.group(1))))
        self.take(r"\b(?:the\s+)?opening range\b(?:\s*(?:of\s*)?(\d+)\s*min\w*)?(?:\s*(high|low|top|bottom)\b)?", lambda m: op(side(m.group(2)), n=int(m.group(1) or 30)))
        self.take(r"\b(?:the\s+)?(?:vwap|volume[- ]weighted average price)\b(?: line)?", lambda m: op("vwap"))
        self.take(r"\b(?:the\s+)?(?:macd\s+)?histogram\b|\bmacd hist\b", lambda m: op("macd_hist"))
        if "macd" in self.w:
            self.take(r"\b(?:(?:the|its|macd)\s+)*signal(?: line)?\b(?!s)", lambda m: op("macd_signal"))
        self.take(r"\b(?:the\s+)?macd\b(?: line)?(?:\s*\(?\s*12\s*[,/]\s*26\s*[,/]\s*9\s*\)?)?", lambda m: op("macd"))
        self.take(r"\b(?:the\s+)?(?:zero|0)(?: line| level)\b|\bzero\b", lambda m: "0")
        any_len = r"(?:(\d+)[- ]*(?:bars?|periods?|days?|candles?)?[- ]*)?"
        verb_next = r"(?=\s*(?:is|goes|go|drops?|falls?|rises?|cross\w*|below|above|under|over|<|>|dips?|gets?|moves?|closes?|climbs?|hits?|reach\w*|breaks?|between))"
        self.take(rf"\b(?:the\s+)?{any_len}(?:rsi|relative strength(?: index)?)\b(?:\s*\(\s*(\d+)\s*\)|\s*-?(\d+){verb_next})?(?:\s+(?:value|level|indicator)\b)?", lambda m: op("rsi", n=first(*m.groups()) or 14))
        self.take(rf"\b(?:the\s+)?{any_len}(?:stochastics?|stoch)\b(?:\s*(?:oscillator|%?k)\b)?(?:\s*\(\s*(\d+)\s*\)|\s*(\d+){verb_next})?", lambda m: op("stoch", n=first(*m.groups()) or 14))
        self.take(rf"\b(?:the\s+)?{any_len}adx\b(?:\s*\(\s*(\d+)\s*\)|\s*(\d+){verb_next})?", lambda m: op("adx", n=first(*m.groups()) or 14))
        self.take(rf"\b(?:the\s+)?(?:(\d+)[- ]*{UNIT}[- ]*)?(?:rate of change|roc|momentum|price change)\b(?:\s*\(\s*(\d+)\s*\))?", lambda m: op("roc", n=first(m.group(1), m.group(3)) or 10, u=u(m.group(2)) if m.group(1) else None))

        kind = r"(ema|sma|ma|dma|(?:simple |exponential )?moving average|exponential average|simple average|average|avg|mean)"

        def average(n, unit, word, before=""):
            return op("ema" if "ex" in word + before or word.startswith("ema") else "sma", n=int(n), u="day" if word == "dma" else u(unit) if unit else None)
        self.take(rf"\b(?:the\s+)?(simple |exponential )?(\d+)[- ]*{UNIT}?[- ]*(simple |exponential )?{kind}s?\b(?:\s+line\b)?", lambda m: average(m.group(2), m.group(3), m.group(5), (m.group(1) or "") + (m.group(4) or "")))
        self.take(r"\b(?:the\s+)?(ema|sma|ma|moving average)\s*\(?\s*(\d+)\s*\)?", lambda m: average(m.group(2), None, m.group(1)))

        def bare(m):
            ema = m.group(1).startswith("e")
            out.notes.append(f"You gave no length for the average, so I start with {20 if ema else 50} bars. You can change it.")
            return op("ema" if ema else "sma", n=20 if ema else 50)
        self.take(r"\b(?:the\s+|its\s+|an?\s+)?((?:exponential |simple )?moving average|ema|sma)\b", bare)

        hl = lambda word, n, unit: op("highest" if word[0] in "hp" else "lowest", n=int(n), u=u(unit))
        self.take(rf"\b(?:the\s+)?(highest|high|lowest|low)\s*(?:high|low|close|price|point|level)?\s*(?:of|in|over|for|from)\s*(?:the\s*)?(?:last|past|previous|prior)?\s*(\d+)\s*{UNIT}\b", lambda m: hl(m.group(1), m.group(2), m.group(3)))
        self.take(rf"\b(?:the\s+|a\s+|its\s+)?(?:new\s+|previous\s+|last\s+|past\s+)?(\d+)[- ]*{UNIT}[- ]*(?:price\s+)?(highs?|lows?|peak)\b", lambda m: hl(m.group(3), m.group(1), m.group(2)))
        self.take(r"\b(?:the\s+)?(?:previous|prior|last|yesterday)(?:'s)?\s*(day|bar|candle|week)?(?:'s)?\s+(high|low)\b", lambda m: hl(m.group(2), 1, m.group(1) or "day"))

        def recent(m):
            out.notes.append(f"I read \"{' '.join(m.group(0).split())}\" as the {'highest' if m.group(1)[0] == 'h' else 'lowest'} price of the previous 20 bars. You can change the 20.")
            return hl(m.group(1), 20, "bar")
        self.take(r"\b(?:a\s+|the\s+)?(?:new|recent|swing)\s+(highs?|lows?)\b", recent)
        self.take(r"\b(?:the\s+)?volume\b", lambda m: op("volume"))
        self.take(r"\b(?:the\s+)?opening price\b|\bthe open\b", lambda m: op("open"))
        self.take(r"\b(?:the\s+|its\s+)?(?:closing price|stock price|share price|market price|price|the close|stock|candle|bar)(?=\s*(?:is|are|closes?|closed|goes|go|drops?|falls?|rises?|cross\w*|breaks?|moves?|trades?|gets?|dips?|climbs?|touch\w*|hits?|reach\w*|above|below|under|over|returns?|comes?|jumps?|stays?|pulls?|between|reclaims?|loses|has|then|pushes)\b|\s*[<>])", lambda m: op("price"))

    # -------------------------------------------------------------- clauses
    def clauses(self):
        """Cut the text at buy / sell / short / cover / only when, and read the conditions of each piece."""
        out = self.out
        # "don't buy when ..." and "unless ..." would turn the meaning around, so refuse that piece
        for m in list(re.finditer(r"\b(?:don'?t|do not|never|avoid|unless|except(?: when| if)?)\b[^.;]*", self.w)):
            out.unclear.append(f"\"{self.words(m.group(0))}\": please say it the other way round, for example \"only when the price is above the 200 day average\"")
            self.w = self.w[:m.start()] + " " * (m.end() - m.start()) + self.w[m.end():]
        w = self.w
        cuts = [(m.lastgroup, m.start(), m.end()) for m in VERB_RE.finditer(w)]
        if not cuts:
            pieces = [("none", w)]
        else:
            seg = [w[:cuts[0][1]]] + [w[c[2]:(cuts[i + 1][1] if i + 1 < len(cuts) else len(w))] for i, c in enumerate(cuts)]
            if self.has_condition(seg[0]):            # "when RSI is below 30 buy, when it is above 70 sell"
                kinds = [c[0] for c in cuts]
                pieces = [(k, seg[i]) for i, k in enumerate(kinds)]
                if kinds[-1] == "filter":
                    pieces[-1] = ("rest", seg[-2])
                    pieces.append(("filter", seg[-1]))
                elif self.has_condition(seg[-1]):
                    pieces[-1] = (kinds[-1], seg[-2] + " and " + seg[-1])
                else:
                    pieces.append(("rest", seg[-1]))
            else:
                pieces = [("rest", seg[0])] + [(c[0], s) for c, s in zip(cuts, seg[1:])]
        sides = self.spec["sides"]
        base = "short" if sides["short"]["entry"] and not sides["long"]["entry"] else "long"
        had_entry = bool(sides["long"]["entry"] or sides["short"]["entry"])
        verbs = [v for v, _ in pieces]
        last, self.last_left, self.last_right = None, None, None
        for verb, text in pieces:
            if verb in ("buy", "trade"):
                side, part, last = "long", "entry", "long"
            elif verb == "short":
                side, part, last = "short", "entry", "short"
            elif verb in ("cover", "exitlong"):
                side, part = "short" if verb == "cover" else "long", "exit"
            elif verb == "exit":
                side, part = last or base, "exit"
                if ("long", "entry") in out.rules and ("short", "entry") in out.rules and ("long", "exit") not in out.rules:
                    side = "long"
            elif verb == "filter":
                side, part = last or base, "filter"
            elif verb == "none":
                side, part = base, self.pending if self.pending in ("exit", "filter") else "entry"
            else:
                side, part = base, "rest"
            rule = self.conditions(text, side, "entry" if part in ("filter", "rest") else part)
            if not rule:
                continue
            if part == "filter":
                if len(rule) > 1:
                    out.unclear.append(f"\"{S.say_rule(rule)}\": a filter cannot contain \"or\", only conditions that must all be true")
                else:
                    out.filters += rule[0]
            elif part == "rest" or verb == "none" and had_entry and self.pending not in ("entry", "exit"):
                out.loose = (out.loose or []) + rule
            else:                                    # "buy when A ... buy when B" means either
                out.rules[side, part] = out.rules.get((side, part), []) + rule
        if ("long", "exit") in out.rules and not had_entry and re.search(r"\bsell", w) and not any(p == "entry" for _, p in out.rules):
            out.notes.append("I read \"sell\" as closing a trade you bought. To earn when the price falls, say \"short\".")
        del verbs

    def has_condition(self, text):
        return any(m.group("cond") or m.group("right") or m.group("oversold") or m.group("overbought") or m.group("left") and m.group("left") not in ("it", "they", "that", SYM)
                   for m in COND_RE.finditer(text))

    def conditions(self, text, side, part):
        """Read one piece into a rule: a list of alternatives, each a list of conditions."""
        rule, end, left_over = [], 0, []
        grows = (side == "long") == (part != "exit")          # does this piece expect the price to rise?
        for m in COND_RE.finditer(text):
            made = self.one_condition(m, side, part, grows)
            if made is None:
                continue
            between = text[end:m.start()]
            left_over.append(between)
            end = m.end()
            if rule and not re.search(r"\bor\b", between):
                rule[-1] += made
            else:
                rule.append(list(made))
        left_over.append(text[end:])
        self.leftovers(left_over)
        return rule

    def one_condition(self, m, side, part, grows):
        if m.group("cond"):
            c, by_side = self.conds[ord(m.group("cond")) - 0xF000]
            c = S.mirror_condition(c) if by_side and not grows else copy.deepcopy(c)
            if c.get("left"):
                self.last_left, self.last_right = c["left"], c["right"]
            return [c]
        name = next(n for n, _ in _OPS if m.group(n))
        raw_left, raw_right = m.group("left"), m.group("right")

        def value(r):
            return None if r is None else copy.deepcopy(self.operands[ord(r) - 0xE000]) if re.fullmatch(OPERAND, r) else {"k": "num", "v": float(r)}
        right = value(raw_right)
        left = value(raw_left) if raw_left and re.fullmatch(OPERAND, raw_left) else {"k": "price"} if raw_left == SYM and right and S.SCALE.get(right["k"], "price") == "price" else None
        if name == "touch" and (right is None or right["k"] == "num" and left is None and self.last_left is None):
            return None
        for o in (left, right):                                # "the bands" and "the opening range" without saying which side
            if o and o["k"] in ("bb_any", "or_any"):
                high = grows if name == "cross" else not grows if name == "touch" else name in ("crosses_above", "above", "overbought")
                o["k"] = {"bb_any": ("bb_lower", "bb_upper"), "or_any": ("or_low", "or_high")}[o["k"]][high]
        if name in ("oversold", "overbought"):
            left = left if left and left["k"] in ("rsi", "stoch") else self.last_left if self.last_left and self.last_left["k"] in ("rsi", "stoch") else {"k": "rsi", "n": 14}
            low, high = (20.0, 80.0) if left["k"] == "stoch" else (30.0, 70.0)
            name, right = ("below", {"k": "num", "v": low}) if name == "oversold" else ("above", {"k": "num", "v": high})
        elif name in ("positive", "negative"):
            if not left:
                return None
            name, right = ("above" if name == "positive" else "below"), {"k": "num", "v": 0.0}
        if name == "between":
            left = left or self.last_left
            lo, hi = value(m.group("b1")), value(m.group("b2"))
            if not left:
                return None
            self.last_left, self.last_right = left, hi
            return [{"op": "above", "left": left, "right": lo}, {"op": "below", "left": copy.deepcopy(left), "right": hi}]
        if left is None:                                       # "it", or nothing: work out what is meant
            prev = self.last_left
            if right is None:
                left, right = prev, copy.deepcopy(self.last_right)
            elif right["k"] == "num":
                left = prev or ({"k": "price"} if raw_left else None)
            else:
                same = prev and S.SCALE.get(prev["k"]) == S.SCALE.get(right["k"]) and prev != right
                left = prev if same else {"k": "price"} if S.SCALE[right["k"]] == "price" else None
        elif right is None:
            if left["k"] == "macd":
                right = {"k": "macd_signal"}
            elif self.last_right and self.last_left and S.SCALE[self.last_left["k"]] == S.SCALE[left["k"]] and self.last_right != left:
                right = copy.deepcopy(self.last_right)
        if left is None or right is None:
            return None
        a, b = S.SCALE[left["k"]], S.SCALE[right["k"]]
        if b != "num" and a != b:
            self.out.unclear.append(f"\"{S.say_operand(left)} compared with {S.say_operand(right)}\": these two are measured on different scales")
            return None
        if name in ("cross", "touch"):
            if right["k"] in ("highest", "or_high", "bb_upper"):
                up = True
            elif right["k"] in ("lowest", "or_low", "bb_lower"):
                up = False
            elif name == "cross":
                up = grows
            elif right["k"] == "num" and a in ("osc", "strength") and right["v"] != 50:
                up = right["v"] > 50
            else:                                              # coming back to an average: from below when leaving a buy, from above when buying
                up = (part == "exit") == (side == "long")
            name = {"cross": ("crosses_below", "crosses_above"), "touch": ("below", "above")}[name][up]
        if right["k"] in ("or_high", "or_low"):                # these lines start again each day, so a crossing on the first bar would be missed
            name = name.replace("crosses_", "")
        if m.group("neg"):
            name = S.FLIP[name].replace("crosses_", "")
        self.last_left, self.last_right = left, right
        return [{"op": name, "left": copy.deepcopy(left), "right": copy.deepcopy(right)}]

    # -------------------------------------------------------------- what was not understood
    def words(self, text):
        def back(m):
            c = m.group(0)
            if re.fullmatch(COND, c):
                return S.say_condition(self.conds[ord(c) - 0xF000][0])
            o = self.operands[ord(c) - 0xE000]
            return {"bb_any": "the Bollinger Bands", "or_any": "the opening range"}.get(o["k"]) or S.say_operand(o)
        return re.sub(r"\s+", " ", re.sub(f"{OPERAND}|{COND}", back, text.replace(SYM, " "))).strip(" ,.;:!?-")

    def leftovers(self, pieces):
        for piece in pieces:
            for part in re.split(r"[,.;:!?\n]+(?=\s|$)|\b(?:and|or|then|but)\b", piece):
                tokens = re.findall(rf"{OPERAND}|{COND}|[^\s,;:!?()\"]+", part.replace(SYM, " "))
                if any(re.fullmatch(f"{OPERAND}|{COND}", t) or t.strip(".'-/&") not in FILLER and re.search(r"\w", t) for t in tokens):
                    text = self.words(part)
                    if text and not any(f'"{text}"' in u for u in self.out.unclear):
                        self.out.unclear.append(f'"{text}"')

    def run(self) -> Parsed:
        self.tidy()
        self.edits()
        if re.search(rf"\b(?:remove|drop|delete|exclude|take out|without|not)\s+(?:the\s+)?{SYM}", self.w):
            self.out.symbols_op = "remove"
            self.take(rf"\b(?:remove|drop|delete|exclude|take out|without|not)\s+(?:the\s+)?(?={SYM})")
        elif re.search(rf"\b(?:add|include|plus|also(?: on| with| test| try| use| trade)?)\s+(?:the\s+)?{SYM}|{SYM}\s*(?:too|as well)\b", self.w):
            self.out.symbols_op = "add"
            self.take(r"\b(?:too|as well)\b")
        self.bar_size()
        self.direction()
        self.exits()
        self.clock()
        self.setups()
        self.find_operands()
        self.clauses()
        self.out.unclear = list(dict.fromkeys(self.out.unclear))
        self.out.notes = list(dict.fromkeys(self.out.notes))
        return self.out


def parse(text: str, pending: str | None = None, spec: dict | None = None) -> Parsed:
    """Read one message. `pending` is the question it answers, `spec` is what is known so far."""
    return _Reader(str(text)[:2000], pending, spec).run()
