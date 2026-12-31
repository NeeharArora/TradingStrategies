"""Chat answered by Claude. On when .env has an API key; the guided chat stays available without one.

Every request is built from the plain text of the chat plus the current draft, so nothing here depends on one model's internals.
Claude only writes code and words. The same safety check, isolated test and look-ahead check as in the guided chat decide what can be saved,
and the numbers in a reply always come from the test, never from Claude.
"""
import ast
import inspect
import os
import time

import anthropic

from .. import config, indicators, safety
from . import guided
from . import spec as S

MODEL = "claude-opus-5-6"          # CHAT_MODEL in .env overrides it
TRIES = 3                          # one draft and up to two repairs, for errors only and never to improve a result
TIME_LIMIT = 240                   # seconds after which no new try is started
SAY_AGAIN = "Please try again, or start a new chat in guided mode, which needs no key."

TOOLS = [
    {"name": "ask_question", "description": "Ask the user one question about the strategy, with short answers they can click.", "eager_input_streaming": True,
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["question", "options"], "properties": {
         "question": {"type": "string", "description": "One plain question, with a few words on why it matters if that is not obvious."},
         "options": {"type": "array", "items": {"type": "string"}, "description": "Two to five short answers, the one you suggest first."},
         "multi": {"type": "boolean", "description": "True when several answers can be picked together."}}}},
    {"name": "propose_strategy", "description": "Hand the finished strategy to the app, which checks it, tests it on past prices and shows the result to the user.", "eager_input_streaming": True,
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["code", "pine", "note"], "properties": {
         "code": {"type": "string", "description": "The complete Python strategy file."},
         "pine": {"type": "string", "description": "The same strategy as a complete Pine Script v6 strategy."},
         "note": {"type": "string", "description": "One to three plain sentences: what you built and every choice you made for the user. No performance numbers."}}}}]


# ---------------------------------------------------------------- settings

def settings() -> dict:
    """The .env file, read each time so a new key works without a restart. Values are never logged or sent to the page."""
    try:
        lines = config.ENV_FILE.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip().strip("\"'") for k, v in pairs}


def available() -> bool:
    env = settings()
    choice = os.environ.get("LAB_CHAT") or env.get("CHAT_PROVIDER")            # "guided" keeps Claude off even with a key
    return bool(env.get("ANTHROPIC_API_KEY")) and choice != "guided"


# ---------------------------------------------------------------- what Claude is told

def _system() -> str:
    tools = "\n".join(f"- {n}{inspect.signature(getattr(indicators, n))}: {(inspect.getdoc(getattr(indicators, n)) or n).splitlines()[0]}" for n in sorted(safety.INDICATOR_NAMES))
    example = config.PRESETS_DIR / "rsi_reversal.py"
    markets = ", ".join(f"{s} = {config.SYMBOL_NAMES.get(s, s)}" for s in config.DEFAULT_SYMBOLS)
    return f"""You are the strategy builder inside Strategy Lab, an app on the user's own PC. The user describes a trading idea in plain English. You turn it into a strategy the app can test on past prices. All trading in the app is with fake money.

# Conversation
- The user is not a programmer. Write short, plain sentences and explain any trading word you need.
- If something that changes the strategy is unclear, call ask_question: what makes it buy or short, when it gets out, which market, which bar size, how far away the stop-loss is. Ask one thing at a time and only what matters, four questions at most. If the idea is already clear enough, or the user says to choose for them, pick sensible defaults, build it, and name those choices in the note.
- When you know enough, call propose_strategy straight away. Do not paste code into a message. The app shows the code, the rules and the results.
- To change a strategy, call propose_strategy with the complete new files. Keep everything the user did not ask to change.
- The app tells the user the test numbers. Never state, guess or promise performance numbers yourself.
- If the user wants better results, change the idea for a reason you can explain, and say that adjusting rules until the past looks good usually makes them worse in real life.
- You cannot save. When the user wants to save, tell them to press Save next to the name.
- Do not give personal investment advice, such as what to buy with real money. Stay with building and explaining strategies.

# Python file
One META dictionary of plain values and one function generate(prices, params). `prices` maps each symbol to a DataFrame with a date index and the float columns open, high, low, close, volume. Return, for each symbol, signal_frame(signal, stop_pct, target_pct) on the same index:
- signal: the position wanted after this bar closes: 1 long, -1 short, 0 none. Bars where an indicator is not ready yet must be 0.
- stop_pct: distance from entry to stop-loss as a fraction above 0. target_pct: distance to the profit target, or None.
Rules the app enforces:
- Decide each bar only from that bar and earlier ones. The app fills at the next open, so do not shift signals yourself. Never use shift with a negative number, whole-series statistics such as close.max(), centred windows or backfilling. The app compares results on shortened data and refuses a strategy that sees the future.
- Import only from lab.indicators, pandas, numpy and math. No files, network, classes, try, with, global, double-underscore names or getattr. Only plain values at the top level.
- The app sizes positions: a stopped trade loses {config.RISK_PER_TRADE:.0%} of the account, all open trades together at most {config.MAX_OPEN_RISK:.0%}, with no borrowing. Never size positions in the strategy.
- META needs id, name, category, style ("Scalping" or "Swing"), description, rules, symbols, symbols_editable, interval, intervals, direction ("both", "long" or "short"), flat_at_close (True closes everything at the end of each day) and params. rules are the exact rules in plain English, including the stop and the target. Every number a user may want to change is a param with default, min, max, step and label. Give it a short, clear name.
Functions in lab.indicators:
{tools}

# Data
Yahoo Finance prices, regular US hours. Bar sizes: 1d ({config.TEST_YEARS} years are tested), 60m (about 2 years), 30m, 15m, 5m (60 days) and 1m (about 8 days). Short histories say little, so mention that when the user wants bars of 30 minutes or less. Usual markets: {markets}. Other Yahoo symbols work too, up to 20.

# Pine Script
Give the same rules, settings and defaults in Pine Script v6, in the form of the example: the same strategy() settings, the same position sizing and orders filled at the next open. It must not repaint: no lookahead_on and no request.security.

# Example
<python>
{example.read_text(encoding="utf-8")}</python>
<pine>
{example.with_suffix(".pine").read_text(encoding="utf-8")}</pine>"""


def _history(state) -> list[dict]:
    """The chat as plain messages, with the current draft beside the newest one."""
    out = []
    for m in state["messages"]:
        text = m["text"] + (f"\n(Answers offered: {' | '.join(m['options'])})" if m["options"] else "")
        if out or m["role"] == "user":                               # the API wants a user message first, so the greeting is left out
            out.append({"role": m["role"], "content": text})
    d = state["draft"]
    if d:
        trouble = f"\nIt does not work yet: {' '.join(d['problems'])}" if d["problems"] else ""
        out[-1]["content"] = f"<current_strategy>\n<python>\n{d['code']}\n</python>\n<pine>\n{d['pine']}\n</pine>{trouble}\n</current_strategy>\n\n{out[-1]['content']}"
    return out


# ---------------------------------------------------------------- calling Claude

def _call(client, model, system, messages, usage):
    """One answer from Claude. Raises ValueError with a sentence for the user."""
    for again in (True, False):
        try:
            with client.beta.messages.stream(
                    model=model, max_tokens=32000, system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=messages, tools=TOOLS, tool_choice={"type": "auto", "disable_parallel_tool_use": True},
                    thinking={"type": "adaptive"}, output_config={"effort": "medium"},
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default") as stream:       # another Claude model answers if this one declines by mistake
                answer = stream.get_final_message()
            break
        except anthropic.AuthenticationError:
            raise ValueError("Claude did not accept the API key in your .env file. Check that the whole key is there, then send your message again.") from None
        except anthropic.PermissionDeniedError:
            raise ValueError("Your API key is not allowed to use this Claude model. Check the key's workspace in the Claude Console.") from None
        except anthropic.NotFoundError:
            raise ValueError(f"The Claude model \"{model}\" was not found. Check CHAT_MODEL in your .env file.") from None
        except anthropic.RateLimitError:
            raise ValueError("Claude is getting too many requests from your account. Wait a minute and send your message again.") from None
        except anthropic.APIConnectionError:
            raise ValueError(f"Claude could not be reached. Check that you are online. {SAY_AGAIN}") from None
        except anthropic.APIStatusError as e:
            print(f"[claude] {e.status_code} {getattr(e, 'type', '')} request {getattr(e, 'request_id', '')}")
            if "credit balance" in str(e).lower():
                raise ValueError("Your Claude Console account has no API credit left. Add some at https://platform.claude.com/spending/billing, "
                                 "or start a new chat in guided mode, which is free.") from None
            raise ValueError(f"Claude had a problem (error {e.status_code}). {SAY_AGAIN}") from None
        except ValueError:                                           # an answer the SDK could not read: ask once more
            if not again:
                raise ValueError(f"Claude's answer could not be read. {SAY_AGAIN}") from None
    for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
        usage[k] = usage.get(k, 0) + (getattr(answer.usage, k, 0) or 0)
    if answer.stop_reason == "refusal":
        raise ValueError("Claude declined to answer that. Please describe the strategy in other words.")
    if answer.stop_reason not in ("end_turn", "tool_use"):
        raise ValueError(f"Claude's answer was cut off. {SAY_AGAIN}")
    return answer


def _read(answer):
    """("question", input), ("strategy", input) or ("text", text). A tool call with missing parts counts as unusable: ("bad", why)."""
    words = "\n\n".join(b.text.strip() for b in answer.content if b.type == "text" and b.text.strip())
    call = next((b for b in answer.content if b.type == "tool_use"), None) if answer.stop_reason == "tool_use" else None
    if not call:
        return ("text", words) if words else ("bad", "The answer was empty.")
    x = call.input if isinstance(call.input, dict) else {}
    if call.name == "ask_question" and isinstance(x.get("question"), str) and x["question"].strip():
        options = [o.strip()[:80] for o in x.get("options") or [] if isinstance(o, str) and o.strip()] if isinstance(x.get("options"), list) else []
        return "question", {"question": "\n\n".join(t for t in (words, x["question"].strip()) if t), "options": options[:6], "multi": x.get("multi") is True}
    if call.name == "propose_strategy" and all(isinstance(x.get(k), str) for k in ("code", "pine", "note")) and x["code"].strip():
        return "strategy", x
    return "bad", f"The call to {call.name} was incomplete."


# ---------------------------------------------------------------- testing a draft

def _meta(code) -> dict:
    for n in ast.parse(code).body:
        if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "META" for t in n.targets):
            return ast.literal_eval(n.value)
    raise ValueError("META is missing")


def _test(x) -> dict:
    """Check and run one proposal: the draft the page shows, with what is wrong in `problems`."""
    draft = {"name": "New strategy", "code": x["code"], "pine": x["pine"], "meta": {}, "rules": [], "result": None, "lookahead": {"ok": False, "detail": "Not checked"}, "problems": []}
    draft["problems"] = safety.check_code(x["code"])
    if draft["problems"]:
        return draft
    try:
        meta = _meta(x["code"])
        name, rules, symbols = S.clean_name(str(meta["name"])), [str(r) for r in meta["rules"]], meta["symbols"]
        if not name or not rules or not 1 <= len(symbols) <= 20:
            raise ValueError("META needs a name, rules, and 1 to 20 symbols")
    except (ValueError, KeyError, TypeError, SyntaxError) as e:
        draft["problems"] = [f"META is not complete: {type(e).__name__} {e}"]
        return draft
    draft.update(name=name, meta=meta, rules=rules)
    run = safety.run_isolated(x["code"], timeout=120)
    draft.update(result=run["result"], lookahead=run["lookahead"])
    if not run["ok"]:
        draft["problems"] = [run["error"] or "The test failed"]
    elif not run["lookahead"]["ok"]:
        draft["problems"] = ["The strategy looks at prices from the future: " + str(run["lookahead"].get("detail", ""))]
    return draft


# ---------------------------------------------------------------- the provider interface

def start(state):
    state["spec"], state["draft"], state["stage"] = {}, None, "asking"
    guided.say(state, "Tell me your trading idea in your own words. I will ask about anything that is missing, write the strategy, and test it on past prices.", guided.EXAMPLES[:4])


def reply(state, text):
    """Handle one message. Returns ("save", name or None) when the user asks to save, otherwise None."""
    clean = text.strip()
    if guided.START_OVER.fullmatch(clean):
        return start(state)
    m = guided.SAVE.fullmatch(clean)
    if m and state["draft"] and state["stage"] in ("ready", "saved"):
        return "save", m.group(1)
    if clean.lower() == "change something":
        return guided.say(state, "What would you like to change? Say it in your own words.")

    env = settings()
    client = anthropic.Anthropic(api_key=env["ANTHROPIC_API_KEY"], timeout=180.0)
    model, system, messages, usage, began, draft = env.get("CHAT_MODEL") or MODEL, _system(), _history(state), state.setdefault("_usage", {}), time.monotonic(), None
    for attempt in range(TRIES):
        kind, x = _read(_call(client, model, system, messages, usage))
        if kind == "text":
            return guided.say(state, x, guided.AFTER_DRAFT if state["stage"] == "ready" else ())
        if kind == "question":
            return guided.say(state, x["question"], x["options"], x["multi"])
        if kind == "strategy":
            draft = _test(x)
            if not draft["problems"]:
                state.update(draft=draft, title=draft["name"], stage="ready")
                end = "\n\nWould you like to save it, or change something first?" if draft["result"]["metrics"]["num_trades"] else ""
                return guided.say(state, f"{x['note'].strip()}\n\n{guided.result_text(draft['result'])}{end}", guided.AFTER_DRAFT)
            wrong = f"The app could not use this strategy:\n<python>\n{x['code']}\n</python>\n<pine>\n{x['pine']}\n</pine>\nProblem: {' '.join(draft['problems'])[:2000]}\nFix only this problem and propose the complete files again."
        else:
            wrong = f"{x} Please answer again."
        if time.monotonic() - began > TIME_LIMIT:
            break
        messages = [*messages, {"role": "user", "content": wrong}]
    if not draft:
        raise ValueError(f"Claude's answer could not be used. {SAY_AGAIN}")
    state.update(draft=draft, title=draft["name"] if draft["meta"] else state["title"], stage="error")
    guided.say(state, "I wrote the strategy, but it did not pass its test, even after I corrected it. You can see the reason beside the chat. "
                      "Tell me what to change, or describe the idea in a simpler way.", ["Change something", "Start over"])
