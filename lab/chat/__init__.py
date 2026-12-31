"""Chat sessions, stored as one JSON file each. The provider that answers is swappable."""
import json
import os
import re
import secrets
import threading
from datetime import datetime

from .. import config
from ..safety import check_code, run_isolated
from ..strategy import save_user_strategy
from . import guided_basic, render, spec as S

_lock = threading.RLock()


def chat_mode() -> str:
    return "guided"


def _path(id):
    if not re.fullmatch(r"[a-f0-9]{16}", id):
        raise KeyError(id)
    return config.CHATS_DIR / f"{id}.json"


def _save(chat):
    chat["updated"] = datetime.now().isoformat(timespec="seconds")
    config.CHATS_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(chat["chat_id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(chat), encoding="utf-8")
    os.replace(tmp, p)
    return chat


def get_chat(chat_id) -> dict:
    p = _path(chat_id)
    if not p.exists():
        raise KeyError(chat_id)
    return json.loads(p.read_text(encoding="utf-8"))


def list_chats() -> list:
    chats = [json.loads(p.read_text(encoding="utf-8")) for p in config.CHATS_DIR.glob("*.json")]
    keep = ("chat_id", "title", "stage", "updated")
    return [{k: c[k] for k in keep} for c in sorted(chats, key=lambda c: c["updated"], reverse=True) if len(c["messages"]) > 1]


def start_chat() -> dict:
    spec = S.new_spec()
    text, options = guided_basic.question(spec)
    return _save({"chat_id": secrets.token_hex(8), "mode": chat_mode(), "title": "New strategy", "stage": "asking", "spec": spec, "draft": None,
                  "saved_strategy_id": None, "messages": [{"role": "assistant", "text": "Describe your strategy in plain English. " + text,
                                                          "options": options, "multi": False}]})


def send_message(chat_id, text) -> dict:
    with _lock:
        chat = get_chat(chat_id)
        chat["messages"].append({"role": "user", "text": text})

        def build(name, code, pine, meta, rules):
            problems = check_code(code)
            r = {"ok": False, "error": None, "result": None, "lookahead": None} if problems else run_isolated(code)
            if r["error"]:
                problems = [r["error"]]
            elif r["lookahead"] and not r["lookahead"]["ok"]:
                problems = [r["lookahead"]["detail"]]
            chat["draft"] = {"name": name, "code": code, "pine": pine, "meta": meta, "rules": rules, "result": r["result"], "lookahead": r["lookahead"],
                             "problems": problems}
            chat["stage"], chat["saved_strategy_id"] = "error" if problems else "ready", None
            return chat["draft"]

        guided_basic.handle(chat, text, build)
        return _save(chat)


def save_chat_strategy(chat_id, name=None) -> dict:
    with _lock:
        chat = get_chat(chat_id)
        d = chat["draft"]
        if not d or d["problems"] or not d["result"] or not (d["lookahead"] or {}).get("ok"):
            raise ValueError("There is no tested strategy to save yet.")
        name = S.clean_name(name or d["name"]) or d["name"]
        code, pine = render.rename(d["code"], d["pine"], name)
        s = save_user_strategy(code, name, pine)
        chat.update(saved_strategy_id=s.id, stage="saved", title=name)
        chat["messages"].append({"role": "assistant", "text": f'Saved as "{name}". You can find it under My strategies.', "options": [], "multi": False})
        return {"strategy_id": s.id, "chat": _save(chat)}
