"""The guided chat, the safety check and the isolated runner."""
import subprocess
import tempfile
import time

import pytest

from lab import config, safety
from lab import chat
from lab.chat import guided, render, sessions
from lab.chat import spec as S
from lab.chat.parser import parse


@pytest.fixture(autouse=True)
def folders(tmp_path, monkeypatch):
    for name in ("CHATS_DIR", "USER_DIR", "RESULTS_DIR"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(sessions, "_claude", lambda: None)


# ------------------------------------------------------------------ understanding English

def rule(p, side, part):
    return S.say_rule(p.rules[side, part])


SENTENCES = [
    ("buy when RSI drops below 30 and sell when it goes above 70 on Apple, 1 hour chart, 1% stop",
     dict(symbols=["AAPL"], interval="60m", stop={"kind": "pct", "v": 1.0}), {("long", "entry"): "the 14-bar RSI is below 30", ("long", "exit"): "the 14-bar RSI is above 70"}),
    ("short Tesla when the 9 EMA crosses under the 21 EMA", dict(symbols=["TSLA"]), {("short", "entry"): "the 9-bar EMA crosses below the 21-bar EMA"}),
    ("scalp Nvidia on 5 min bars when price breaks above the VWAP", dict(symbols=["NVDA"], interval="5m", style="scalp"),
     {("long", "entry"): "the price crosses above VWAP (today's average price)"}),
    ("buy gold when price closes above the 20 day high", dict(symbols=["GLD"]), {("long", "entry"): "the price is above the previous 20-day high"}),
    ("MACD crossover on Nasdaq", dict(symbols=["QQQ"]), {("long", "entry"): "the MACD line crosses above its signal line"}),
    ("Bollinger bounce", {}, {("long", "entry"): "the price crosses above the lower Bollinger Band (20-bar)"}),
    ("Buy S&P 500 when the 50 day moving average crosses above the 200 day moving average, sell when it crosses back below, daily chart, 2 ATR stop, target 3x the stop",
     dict(symbols=["SPY"], interval="1d", stop={"kind": "atr", "v": 2.0}, target={"kind": "r", "v": 3.0}),
     {("long", "entry"): "the 50-day simple average crosses above the 200-day simple average", ("long", "exit"): "the 50-day simple average crosses below the 200-day simple average"}),
    ("when RSI is below 30 buy Apple, when RSI is above 70 sell", dict(symbols=["AAPL"]), {("long", "entry"): "the 14-bar RSI is below 30", ("long", "exit"): "the 14-bar RSI is above 70"}),
    ("buy Amazon after 3 red days in a row and exit after 5 days", dict(symbols=["AMZN"], max_bars={"n": 5, "u": "day"}), {("long", "entry"): "there have been 3 red bars in a row"}),
    ("Buy Microsoft when RSI(2) is below 10 and price is above the 200 day SMA. Sell when price closes above the 5 day SMA. No target.",
     dict(symbols=["MSFT"], target={"kind": "none"}), {("long", "entry"): "the 2-bar RSI is below 10 and the price is above the 200-day simple average",
                                                       ("long", "exit"): "the price is above the 5-day simple average"}),
    ("go long when stochastic is under 20 or RSI under 25 on google and meta, 15m, stop loss 1.5%, take profit 3%",
     dict(symbols=["GOOGL", "META"], interval="15m", stop={"kind": "pct", "v": 1.5}, target={"kind": "pct", "v": 3.0}),
     {("long", "entry"): "the 14-bar Stochastic is below 20, or when the 14-bar RSI is below 25"}),
    ("buy apple when it drops 3% in 5 days", dict(symbols=["AAPL"]), {("long", "entry"): "the 5-day price change is below -3%"}),
    ("Buy when the 9/21 EMA crossover happens and ADX is above 25 on QQQ hourly. do the opposite for shorts", dict(symbols=["QQQ"], interval="60m", direction="both"),
     {("long", "entry"): "the 9-bar EMA crosses above the 21-bar EMA and the 14-bar ADX (trend strength) is above 25"}),
    ("opening range breakout on Tesla, 5 min chart, close at end of day", dict(symbols=["TSLA"], interval="5m", flat=True), {("long", "entry"): "the price is above the high of the first 30 minutes"}),
    ("short Tesla when RSI is overbought and cover when RSI hits 50, hourly", dict(symbols=["TSLA"], interval="60m"),
     {("short", "entry"): "the 14-bar RSI is above 70", ("short", "exit"): "the 14-bar RSI is below 50"}),
    ("buy nvidia between 10am and 3pm when the price crosses above the 20 EMA", dict(symbols=["NVDA"]),
     {("long", "entry"): "the time is between 10:00 am and 3:00 pm New York time and the price crosses above the 20-bar EMA"}),
]


@pytest.mark.parametrize("text,fields,rules", SENTENCES, ids=[s[0][:40] for s in SENTENCES])
def test_sentences(text, fields, rules):
    p = parse(text)
    for k, v in fields.items():
        assert getattr(p, k) == v, k
    assert {k: S.say_rule(r) for k, r in p.rules.items()} == rules
    assert p.unclear == []


def test_filter_and_bands():
    p = parse("buy when price touches the lower Bollinger band and sell at the middle band, only when volume is above average")
    assert rule(p, "long", "exit") == "the price is above the middle Bollinger Band (20-bar)"
    assert S.say_rule([p.filters]) == "the volume is above its 20-bar average"


@pytest.mark.parametrize("text,word", [
    ("buy when supertrend turns green", "Supertrend"), ("buy apple with a trailing stop of 2%", "trailing stop"), ("buy bitcoin when RSI is below 30", "crypto"),
    ("buy when RSI is below 30 on 4 hour bars", "4 hour"), ("don't buy when RSI is above 70", "other way round"), ("buy when RSI is below 30 and mercury is in retrograde", "mercury"),
    ("buy apple when it drops 5%", "over how many"), ("buy when the price is 2% below the 20 SMA", "distance"), ("buy when RSI is above the 50 EMA", "different scales")])
def test_nothing_is_dropped_silently(text, word):
    assert any(word.lower() in u.lower() for u in parse(text).unclear)


def spec(text, **more):
    s = S.new_spec()
    guided._merge(s, parse(text))
    s.update(name="Test", **more)
    return s


def test_shorts_are_the_mirror_image():
    s = spec("Buy Apple when RSI is below 30 and price is above the 200 SMA and volume is above average, sell when RSI is above 70, both directions, daily bars, 2% stop")
    short = S.effective(s)["short"]
    assert S.say_rule(short["entry"]) == "the 14-bar RSI is above 70 and the price is below the 200-bar simple average and the volume is above its 20-bar average"
    assert S.say_rule(short["exit"]) == "the 14-bar RSI is below 30"
    code = render.python_code(s)
    assert '100 - params["buy_rsi_level"]' in code and safety.check_code(code) == []


def test_breakout_looks_at_the_bars_before():
    s = spec("buy gold when price closes above the 20 day high, sell after 10 bars, only long, 1 hour bars, 2 atr stop, 2r target")
    assert ".shift(1)" in render.python_code(s) and "ta.highest(high, i_lookback)[1]" in render.pine_code(s)
    assert S.effective(s)["params"]["lookback"]["default"] == 140          # 20 days of 7 one-hour bars


def test_pine_has_the_account_rules():
    pine = render.pine_code(spec("buy gold when RSI is below 30, sell after 10 bars, only long, daily, 2% stop, 2r target"))
    assert pine.startswith("//@version=6") and "commission_value=0.1" in pine and "initial_capital=100000" in pine and "margin_long=0, margin_short=0" in pine and "whole shares" in pine
    assert "strategy.equity * 0.01" in pine and "strategy.exit(" in pine and "strategy.equity / close" in pine


# ------------------------------------------------------------------ whole conversations

def bot(s):
    return s["messages"][-1]


def finish(s):
    for _ in range(15):
        if s["draft"]:
            return s
        s = chat.send_message(s["chat_id"], bot(s)["options"][0])
    raise AssertionError(bot(s))


def test_guided_conversation_to_saved_strategy_and_edit():
    s = chat.start_chat()
    assert s["mode"] == "guided" and bot(s)["options"]
    cid = s["chat_id"]
    s = chat.send_message(cid, "buy Apple when RSI drops below 35")
    assert "RSI is below 35" in bot(s)["text"] and "also short" in bot(s)["text"]
    s = chat.send_message(cid, "only buy")
    s = chat.send_message(cid, "when RSI goes above 60")
    assert "above 60" in bot(s)["text"]
    s = chat.send_message(cid, "1 day")
    s = chat.send_message(cid, "3%")
    s = chat.send_message(cid, "no target")
    s = chat.send_message(cid, "Only with the 200-bar trend")
    s = chat.send_message(cid, "My dip buyer")
    assert "My dip buyer" in bot(s)["text"] and bot(s)["options"][0] == "Build and test it" and s["draft"] is None
    s = chat.send_message(cid, "Build and test it")
    d = s["draft"]
    assert s["stage"] == "ready" and d["problems"] == [] and d["lookahead"]["ok"] and d["result"]["metrics"]["num_trades"] > 0
    assert f"{d['result']['metrics']['num_trades']} trade" in bot(s)["text"]

    s = chat.send_message(cid, "make the stop 2%")
    assert s["draft"]["meta"]["params"]["stop_percent"]["default"] == 2.0 and s["stage"] == "ready"
    s = chat.send_message(cid, "add Tesla")
    assert s["draft"]["result"]["symbols"] == ["AAPL", "TSLA"]
    s = chat.send_message(cid, "change 35 to 40")
    assert s["draft"]["meta"]["params"]["buy_rsi_level"]["default"] == 40.0

    saved = chat.save_chat_strategy(cid, "Better \"dip\" buyer__")
    assert saved["chat"]["stage"] == "saved" and saved["strategy_id"] == "better_dip_buyer"
    text = (config.USER_DIR / "better_dip_buyer.py").read_text(encoding="utf-8")
    assert "Better dip buyer" in text and safety.check_code(text) == []
    assert 'strategy("Better dip buyer' in (config.USER_DIR / "better_dip_buyer.pine").read_text(encoding="utf-8")
    assert chat.list_chats()[0]["stage"] == "saved" and chat.get_chat(cid)["saved_strategy_id"] == "better_dip_buyer"


def test_suggestions_for_everything_and_vwap_on_daily_bars_refused():
    s = chat.start_chat()
    s = chat.send_message(s["chat_id"], "scalp Nvidia when price breaks above the VWAP")
    s = chat.send_message(s["chat_id"], guided.REST)
    s = finish(s)
    assert s["stage"] == "ready" and s["draft"]["meta"]["flat_at_close"] and s["draft"]["meta"]["interval"] == "5m"
    code = s["draft"]["code"]
    s = chat.send_message(s["chat_id"], "use daily bars")
    assert "did not make that change" in bot(s)["text"] and s["draft"]["code"] == code


def test_unclear_words_are_reported_and_not_saved_early():
    s = chat.start_chat()
    s = chat.send_message(s["chat_id"], "flibber the wobble")
    assert "flibber" in bot(s)["text"] and s["stage"] == "asking"
    with pytest.raises(ValueError):
        chat.save_chat_strategy(s["chat_id"])
    with pytest.raises(KeyError):
        chat.get_chat("../../etc/passwd")


HEAD = 'import pandas as pd\nimport numpy as np\nfrom lab.indicators import signal_frame, sma\nMETA = {"name": "x", "symbols": ["AAPL"], "interval": "1d"}\ndef generate(prices, params):\n    out = {}\n    for sym, df in prices.items():\n'
TAIL = "        out[sym] = signal_frame(s, stop_pct=0.02)\n    return out\n"


def test_lookahead_draft_cannot_be_saved():
    code = HEAD + '        s = (df["close"].shift(-1) > df["close"]).astype(int)\n' + TAIL
    assert safety.check_code(code) == []
    run = safety.run_isolated(code)
    assert run["ok"] and not run["lookahead"]["ok"]
    s = chat.start_chat()
    state = sessions._load(s["chat_id"])
    state["draft"] = {"name": "Cheat", "code": code, "pine": "", "meta": {"name": "Cheat"}, "rules": [], "result": run["result"], "lookahead": run["lookahead"], "problems": []}
    sessions._store(state)
    with pytest.raises(ValueError, match="future"):
        chat.save_chat_strategy(s["chat_id"])
    assert list(config.USER_DIR.glob("*.py")) == []


# ------------------------------------------------------------------ safety

ESCAPES = {
    "class chain": "().__class__.__bases__[0].__subclasses__()", "read_csv": 'pd.read_csv("C:/secret.txt")', "to_csv": 'df.to_csv("x.csv")', "fromfile": 'np.fromfile("x")',
    "pd.eval": 'pd.eval("1+1")', "query": 'df.query("close > 1")', "pipe": "df.pipe(print)", "apply by name": 'df.apply("to_csv")', "agg by variable": "k = 'to_' + 'csv'\n        df.agg(k)",
    "dunder text": 'k = "__globals__"', "getattr": 'getattr(df, "to_csv")("x")', "format": '"{0.a}".format(df)', "module alias": "q = pd\n        q.io", "submodule": 'pd.io.common.os.system("dir")',
    "open": 'open("x", "w")', "patch pandas": "pd.DataFrame = 1", "import inside": "import os", "eval": 'eval("1")', "aliased method": 'f = df.apply\n        f("to_csv")',
    "match": "match df:\n            case object(__class__=c):\n                pass", "class": "class A: pass", "save": 'np.save("x", df)', "globals": "globals()", "lambda globals": "(lambda: 0).__globals__"}


@pytest.mark.parametrize("body", ESCAPES.values(), ids=ESCAPES.keys())
def test_escapes_are_refused(body):
    assert safety.check_code(HEAD + "        s = sma(df['close'], 3)\n" + TAIL) == []
    assert safety.check_code(HEAD + "        s = sma(df['close'], 3)\n        " + body + "\n" + TAIL)


@pytest.mark.parametrize("top", ["import os", "from lab import config", "from lab.indicators import np", "from pandas.io import common", "x = [0] * 10 ** 9", "while True: pass", "print('hi')", "from math import *"])
def test_top_level_is_only_plain_values(top):
    assert safety.check_code(top + "\n" + HEAD + "        s = sma(df['close'], 3)\n" + TAIL)


def test_endless_loop_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))          # so only this test's own processes are counted
    code = HEAD + "        while True:\n            s = 1\n" + TAIL
    assert safety.check_code(code) == []
    t = time.time()
    run = safety.run_isolated(code, timeout=6)
    assert not run["ok"] and "longer than 6 seconds" in run["error"] and time.time() - t < 12
    # the venv's python.exe starts a second python: neither may keep running
    find = "@(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\" | Where-Object { $_.CommandLine -like '*lab.safety*" + tmp_path.name + "*' }).Count"
    time.sleep(1)
    left = subprocess.run(["powershell", "-NoProfile", "-Command", find], capture_output=True, text=True).stdout.strip()
    assert left == "0"


def test_the_test_process_never_sees_the_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert not any("ANTHROPIC" in k for k in safety._clean_env())
