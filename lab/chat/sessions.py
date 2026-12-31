"""Chat sessions, stored as one JSON file each, and the choice of who answers.

Two providers share one interface, start(state) and reply(state, text): `guided` needs no key, `claude_provider` uses the Claude API.
"""
import json
import os
import re
import secrets
import threading
from datetime import datetime

from .. import config, publish, safety
from ..strategy import save_user_strategy
from . import guided, render
from . import spec as S

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def _claude():
    """The Claude provider when a key is set, otherwise None."""
    try:
        from . import claude_provider
    except ImportError:
        return None
    return claude_provider if claude_provider.available() else None


def chat_mode() -> str:
    return "claude" if _claude() else "guided"


# ---------------------------------------------------------------- storage

def _path(chat_id):
    if not re.fullmatch(r"[a-f0-9]{16}", str(chat_id)):
        raise KeyError(chat_id)
    return config.CHATS_DIR / f"{chat_id}.json"


def _lock(chat_id):
    with _guard:
        return _locks.setdefault(str(chat_id), threading.Lock())


def _load(chat_id):
    path = _path(chat_id)
    if not path.exists():
        raise KeyError(chat_id)
    return json.loads(path.read_text(encoding="utf-8"))


def _store(state):
    state["updated"] = datetime.now().isoformat(timespec="seconds")
    path = _path(state["chat_id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state, allow_nan=False), encoding="utf-8")
    os.replace(temp, path)


def _public(state):
    id = state["saved_strategy_id"]                                   # read fresh, because a failed upload may have been sent since
    return {**{k: v for k, v in state.items() if not k.startswith("_")}, "github": publish.status(id) if id else None}


# ---------------------------------------------------------------- the chat

def start_chat(mode: str | None = None) -> dict:
    """mode="guided" starts the guided chat even when Claude is connected."""
    claude = None if mode == "guided" else _claude()
    state = {"chat_id": secrets.token_hex(8), "mode": "claude" if claude else "guided", "title": "New strategy", "stage": "asking", "messages": [], "spec": {}, "draft": None,
             "saved_strategy_id": None, "updated": ""}
    (claude or guided).start(state)
    _store(state)
    return _public(state)


def get_chat(chat_id: str) -> dict:
    return _public(_load(chat_id))


def list_chats() -> list[dict]:
    out = []
    for p in config.CHATS_DIR.glob("*.json") if config.CHATS_DIR.exists() else []:
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
            if any(m["role"] == "user" for m in s["messages"]):        # an opened but unused chat is not worth listing
                out.append({"chat_id": s["chat_id"], "title": s["title"], "stage": s["stage"], "updated": s.get("updated", "")})
        except (ValueError, KeyError, OSError):
            continue
    return sorted(out, key=lambda c: c["updated"], reverse=True)


def send_message(chat_id: str, text: str) -> dict:
    text = str(text).strip()[:4000]
    if not text:
        raise ValueError("Please type a message")
    with _lock(chat_id):
        state = _load(chat_id)
        if state["title"] == "New strategy":
            state["title"] = text[:60]
        state["messages"].append({"role": "user", "text": text, "options": [], "multi": False})
        provider = (_claude() or guided) if state["mode"] == "claude" else guided
        if provider is guided and state["mode"] == "claude":           # the key was removed since this chat began
            state["mode"] = "guided"
            guided.say(state, "Claude is not available any more, so I continue in guided mode. Please describe the strategy once more.")
            guided.start(state)
        else:
            before = state["draft"]
            action = provider.reply(state, text)
            if state["draft"] is not before:                           # a new draft is not the one that was saved
                state["saved_strategy_id"] = None
            if action and action[0] == "save":
                try:
                    _save(state, action[1])
                except ValueError as e:
                    guided.say(state, str(e), ["Change something", "Start over"])
        _store(state)
        return _public(state)


def _save(state, name=None) -> str:
    """Save the draft as a strategy. Refuses anything that was not tested or that looks into the future."""
    draft = state["draft"]
    if not draft or not draft.get("code"):
        raise ValueError("There is no tested strategy to save yet")
    if draft["problems"] or not draft["result"]:
        raise ValueError("This strategy has not passed its test, so it cannot be saved: " + "; ".join(draft["problems"] or ["no test result"]))
    if not (draft.get("lookahead") or {}).get("ok"):
        raise ValueError("This strategy uses prices from the future, so its result is not real and it cannot be saved")
    name = S.clean_name(name or "") or draft["name"]
    if name != draft["name"]:
        draft["code"], draft["pine"] = render.rename(draft["code"], draft["pine"], name)
        draft["name"] = draft["meta"]["name"] = name
        state["spec"].update(name=name, own_name=True)
    config.USER_DIR.mkdir(parents=True, exist_ok=True)
    strategy = save_user_strategy(draft["code"], name, draft["pine"])
    config.RESULTS_DIR.mkdir(parents=True, exist_ok=True)              # so the strategy page can show the result straight away
    (config.RESULTS_DIR / f"{strategy.id}.json").write_text(json.dumps({**draft["result"], "strategy_id": strategy.id, "name": name}, allow_nan=False), encoding="utf-8")
    sent = publish.publish(strategy.id)
    state.update(stage="saved", saved_strategy_id=strategy.id, title=name)
    where = "" if not sent else " It is also on GitHub as a pull request for you to merge." if sent["state"] == "sent" else " It is not on GitHub yet: " + sent["message"]
    guided.say(state, f"Saved as \"{name}\". You find it with your strategies, where you can run the real-life check, start practice trading with fake money, "
                      f"or copy the Pine Script to TradingView.{where} If you change something here, saving again makes a new strategy and keeps this one.", ["Change something", "Start over"])
    return strategy.id


def save_chat_strategy(chat_id: str, name: str | None = None) -> dict:
    with _lock(chat_id):
        state = _load(chat_id)
        strategy_id = _save(state, name)
        _store(state)
        return {"strategy_id": strategy_id, "chat": _public(state)}
