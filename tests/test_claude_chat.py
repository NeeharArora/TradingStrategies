"""The Claude version of the chat with a stand-in for the API: no key, no network, no cost. The strategy tests themselves are real."""
import json
from types import SimpleNamespace as Obj

import anthropic
import httpx2
import pytest

from lab import chat, config
from lab.chat import claude_provider as cp

GOOD = (config.PRESETS_DIR / "rsi_reversal.py").read_text(encoding="utf-8")
PINE = (config.PRESETS_DIR / "rsi_reversal.pine").read_text(encoding="utf-8")
PEEK = GOOD.replace('close = df["close"]', 'close = df["close"].shift(-1).ffill()')
UNSAFE = "import os\n" + GOOD


def answer(*blocks, stop="tool_use"):
    return Obj(content=list(blocks), stop_reason=stop, usage=Obj(input_tokens=10, output_tokens=5, cache_read_input_tokens=0, cache_creation_input_tokens=None))


def words(t):
    return Obj(type="text", text=t)


def tool(name, **x):
    return Obj(type="tool_use", id="t1", name=name, input=x)


def strategy(code, note="I built it."):
    return answer(tool("propose_strategy", code=code, pine=PINE, note=note))


def api_error(kind, status, message="no"):
    r = httpx2.Response(status, request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    return kind(message, response=r, body=None)


@pytest.fixture
def claude(tmp_path, monkeypatch):
    for name in ("CHATS_DIR", "USER_DIR", "RESULTS_DIR"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
        (tmp_path / name.lower()).mkdir()
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("LAB_CHAT", raising=False)
    config.ENV_FILE.write_bytes(b"\xef\xbb\xbfANTHROPIC_API_KEY=sk-test-not-real\r\nCHAT_MODEL=\r\n")      # as Notepad may save it
    script, sent = [], []

    class Stream:
        def __init__(self, **request):
            sent.append(json.loads(json.dumps(request)))
            self.next = script.pop(0)

        def __enter__(self):
            if isinstance(self.next, Exception):
                raise self.next
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return self.next

    monkeypatch.setattr(cp.anthropic, "Anthropic", lambda **k: Obj(beta=Obj(messages=Obj(stream=Stream)), key=k["api_key"]))
    return Obj(script=script, sent=sent)


def test_question_then_strategy_then_save(claude):
    s = chat.start_chat()
    assert s["mode"] == "claude" and not claude.sent                                         # opening a chat costs nothing
    claude.script += [answer(words("Nice idea."), tool("ask_question", question="Which market?", options=["Nasdaq 100", "Gold"])), strategy(GOOD)]
    s = chat.send_message(s["chat_id"], "buy dips")
    assert s["messages"][-1]["text"] == "Nice idea.\n\nWhich market?" and s["messages"][-1]["options"] == ["Nasdaq 100", "Gold"]
    s = chat.send_message(s["chat_id"], "Nasdaq 100")
    assert s["stage"] == "ready" and s["draft"]["name"] == "RSI Reversal" and s["draft"]["lookahead"]["ok"]
    assert f"{s['draft']['result']['metrics']['num_trades']:,} trades" in s["messages"][-1]["text"]   # numbers come from the test
    r = claude.sent[1]
    assert [m["role"] for m in r["messages"]] == ["user", "assistant", "user"] and "Which market?" in r["messages"][1]["content"]
    assert r["model"] == cp.MODEL and "sk-test" not in json.dumps(claude.sent) and "sk-test" not in json.dumps(s) and "_usage" not in s
    s = chat.send_message(s["chat_id"], "Save it")
    assert s["stage"] == "saved" and (config.USER_DIR / f"{s['saved_strategy_id']}.pine").exists() and len(claude.sent) == 2
    claude.script.append(strategy(GOOD.replace('"stop_atr": {"default": 2.5', '"stop_atr": {"default": 3.0')))
    s = chat.send_message(s["chat_id"], "make the stop wider")
    assert s["stage"] == "ready" and s["saved_strategy_id"] is None and "<current_strategy>" in claude.sent[2]["messages"][-1]["content"]


def test_a_broken_draft_is_repaired_with_the_reason(claude):
    s = chat.start_chat()
    claude.script += [strategy(UNSAFE), strategy(GOOD)]
    s = chat.send_message(s["chat_id"], "buy dips")
    assert s["stage"] == "ready" and "os" in claude.sent[1]["messages"][-1]["content"].split("Problem:")[1]


def test_looking_ahead_is_never_accepted(claude):
    s = chat.start_chat()
    claude.script += [strategy(PEEK)] * cp.TRIES
    s = chat.send_message(s["chat_id"], "buy dips")
    assert s["stage"] == "error" and "future" in s["draft"]["problems"][0] and len(claude.sent) == cp.TRIES
    with pytest.raises(ValueError):
        chat.save_chat_strategy(s["chat_id"])


@pytest.mark.parametrize("problem, says", [
    (api_error(anthropic.AuthenticationError, 401), "API key"), (api_error(anthropic.RateLimitError, 429), "Wait a minute"),
    (api_error(anthropic.BadRequestError, 400, "Your credit balance is too low to access the Anthropic API"), "no API credit left"),
    (api_error(anthropic.NotFoundError, 404), "CHAT_MODEL"), (api_error(anthropic.InternalServerError, 500), "error 500"),
    (anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")), "online"),
    (answer(stop="refusal"), "declined"), (answer(words("half"), stop="max_tokens"), "cut off")])
def test_api_problems_are_explained_and_the_message_is_not_kept(claude, problem, says):
    s = chat.start_chat()
    claude.script.append(problem)
    with pytest.raises(ValueError, match=says) as e:
        chat.send_message(s["chat_id"], "buy dips")
    assert "sk-test" not in str(e.value) and len(chat.get_chat(s["chat_id"])["messages"]) == 1


def test_unusable_tool_calls_are_asked_again(claude):
    s = chat.start_chat()
    claude.script += [answer(tool("propose_strategy", code=GOOD)), answer(words("What should it buy?"), stop="end_turn")]
    assert chat.send_message(s["chat_id"], "hi")["messages"][-1]["text"] == "What should it buy?"


def test_guided_stays_available(claude, monkeypatch):
    assert chat.chat_mode() == "claude" and chat.start_chat("guided")["mode"] == "guided"
    monkeypatch.setenv("LAB_CHAT", "guided")
    assert chat.chat_mode() == "guided"
    monkeypatch.delenv("LAB_CHAT")
    config.ENV_FILE.write_text("ANTHROPIC_API_KEY=\n")
    assert chat.chat_mode() == "guided"


def test_the_request_fits_the_real_library():
    """Every argument exists in the installed SDK, so a rename there fails here and not in front of the user."""
    import inspect
    known = inspect.signature(anthropic.Anthropic(api_key="x").beta.messages.stream).parameters
    assert {"model", "max_tokens", "system", "messages", "tools", "tool_choice", "thinking", "output_config", "betas", "fallbacks"} <= set(known)


@pytest.mark.parametrize("cut", [True, False])
def test_the_real_library_reads_a_streamed_answer_and_reports_a_lost_connection(tmp_path, monkeypatch, cut):
    """The real SDK, fed a recorded-style stream instead of the network."""
    call = json.dumps({"question": "Which market?", "options": ["Gold"]})
    events = [("message_start", {"message": {"id": "m", "type": "message", "role": "assistant", "model": cp.MODEL, "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 9, "output_tokens": 1}}}),
              ("content_block_start", {"index": 0, "content_block": {"type": "tool_use", "id": "t", "name": "ask_question", "input": {}}}),
              ("content_block_delta", {"index": 0, "delta": {"type": "input_json_delta", "partial_json": call[:20]}}),
              ("content_block_delta", {"index": 0, "delta": {"type": "input_json_delta", "partial_json": call[20:]}}),
              ("content_block_stop", {"index": 0}), ("message_delta", {"delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 20}}), ("message_stop", {})]

    class Body(httpx2.SyncByteStream):
        def __iter__(self):
            for n, (kind, data) in enumerate(events):
                if cut and n == 3:
                    raise httpx2.ReadError("connection lost")
                yield f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()

    transport = httpx2.MockTransport(lambda request: httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=Body()))
    client = anthropic.Anthropic(api_key="sk-test-not-real", http_client=httpx2.Client(transport=transport), max_retries=0)
    ask = lambda: cp._call(client, cp.MODEL, "system", [{"role": "user", "content": "hi"}], {})
    if cut:
        with pytest.raises(ValueError, match="online"):
            ask()
    else:
        assert cp._read(ask()) == ("question", {"question": "Which market?", "options": ["Gold"], "multi": False})
