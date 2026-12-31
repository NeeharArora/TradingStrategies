"""Strategy Lab web server. Runs on this PC only: python server.py, then open http://127.0.0.1:8010"""
import json
import math
import os
import threading
import webbrowser

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from lab import auth, config
from lab import chat as chatlab
from lab import data, engine, indicators, paper, publish, reality
from lab import signals as siglab
from lab.strategy import list_strategies, load_strategy, remove_user_strategy, saved_result

for d in (config.PRICES_DIR, config.RESULTS_DIR, config.PAPER_DIR, config.CHATS_DIR, config.USER_DIR):
    d.mkdir(parents=True, exist_ok=True)

COOKIE = "lab_session"
PORT = int(os.environ.get("LAB_PORT", config.PORT))
OPEN_PATHS = {"/api/auth", "/api/setup", "/api/login"}
app = FastAPI(title="Strategy Lab", docs_url=None, redoc_url=None, openapi_url=None)


def clean(x):
    """JSON has no NaN or Infinity: send null instead."""
    if isinstance(x, dict):
        return {str(k): clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if hasattr(x, "item") and not isinstance(x, (str, bytes)):
        x = x.item()
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def ok(x):
    return JSONResponse(clean(x))


def fail(status: int, message: str):
    return JSONResponse({"detail": message}, status_code=status)


@app.middleware("http")
async def guard(request: Request, call_next):
    # Only this PC's own page may talk to the server: blocks other sites and DNS rebinding.
    allowed = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
    if request.headers.get("host") not in allowed:
        return fail(403, "Open the app at http://127.0.0.1:%d" % PORT)
    origin = request.headers.get("origin")
    if request.method != "GET" and origin and origin.split("://")[-1] not in allowed:
        return fail(403, "Requests from other websites are blocked.")
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS and not auth.valid(request.cookies.get(COOKIE)):
        return fail(401, "Please log in.")
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store" if path.startswith("/api/") else "no-cache"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'")
    return response


@app.exception_handler(KeyError)
async def not_found(_, e):
    return fail(404, "That item was not found.")


@app.exception_handler(ValueError)
async def bad_value(_, e):
    return fail(400, str(e))


@app.exception_handler(Exception)
async def crashed(_, e):
    return fail(500, f"Something went wrong: {type(e).__name__}. The details are in the server window.")


# ---- login
class Password(BaseModel):
    password: str


def with_session(token: str):
    r = JSONResponse({"ok": True})
    r.set_cookie(COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True, samesite="strict")
    return r


@app.get("/api/auth")
def auth_state(request: Request):
    return ok({"setup_needed": auth.setup_needed(), "logged_in": auth.valid(request.cookies.get(COOKIE))})


@app.post("/api/setup")
def auth_setup(body: Password):
    return with_session(auth.setup(body.password))


@app.post("/api/login")
def auth_login(body: Password):
    return with_session(auth.login(body.password))


@app.post("/api/logout")
def auth_logout(request: Request):
    auth.logout(request.cookies.get(COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE)
    return r


# ---- general
@app.get("/api/health")
def health():
    return ok({"ok": True, "chat_mode": chatlab.chat_mode(), "data": data.data_status(), "metric_info": engine.METRIC_INFO,
               "config": {"cost_bps": config.COST_BPS, "initial_cash": config.INITIAL_CASH,
                          "risk_per_trade": config.RISK_PER_TRADE, "max_open_risk": config.MAX_OPEN_RISK,
                          "allow_short": config.ALLOW_SHORT,
                          "symbols": [{"symbol": s, "name": config.SYMBOL_NAMES.get(s, s)} for s in config.DEFAULT_SYMBOLS],
                          "intervals": [{"id": k, "label": v["label"]} for k, v in config.INTERVALS.items()]}})


@app.get("/api/indicators")
def get_indicators():
    return ok(indicators.INDICATORS)


@app.get("/api/data/status")
def get_data_status():
    return ok(data.data_status())


@app.post("/api/data/refresh")
def refresh_data():
    return ok(data.refresh_all())


# ---- strategies and tests
_result_lock = threading.Lock()


def result_for(s) -> dict | None:
    """The saved default test, made once if it is missing."""
    r = saved_result(s.id)
    if r is None:
        with _result_lock:
            r = saved_result(s.id)
            if r is None:
                try:
                    r = clean(engine.backtest_strategy(s))
                except Exception as e:
                    print(f"[server] could not test {s.id}: {e}")
                    return None
                (config.RESULTS_DIR / f"{s.id}.json").write_text(json.dumps(r, allow_nan=False), encoding="utf-8")
    return r


def card(s, r) -> dict:
    eq = r["series"]["equity"] if r else []
    step = max(1, len(eq) // 60)
    return {**s.public(), "summary": r and r["metrics"], "benchmark_summary": r and r["benchmark_metrics"],
            "period_text": r and r.get("period_text"), "spark": eq[::step] + eq[-1:] if eq else []}


@app.get("/api/strategies")
def strategies():
    return ok([card(s, result_for(s)) for s in list_strategies()])


@app.get("/api/strategies/{id}")
def strategy(id: str):
    s = load_strategy(id)
    r = result_for(s)
    return ok({**card(s, r), "code": s.source, "pine": s.pine, "result": r, "github": publish.status(id)})


@app.delete("/api/strategies/{id}")
def delete_strategy(id: str):
    remove_user_strategy(id)
    publish.forget(id)
    return ok({"ok": True})


@app.post("/api/strategies/{id}/github")
def send_to_github(id: str):
    if load_strategy(id).kind != "user":
        raise ValueError("Built-in strategies are already on GitHub.")
    return ok(publish.publish(id))


class RunBody(BaseModel):
    strategy_id: str
    params: dict | None = None
    symbols: list[str] | None = None
    interval: str | None = None
    start: str | None = None
    end: str | None = None
    settings: dict | None = None
    cash: float | None = None

    def common(self) -> dict:
        if self.interval and self.interval not in config.INTERVALS:
            raise ValueError("That bar size is not supported.")
        if self.symbols is not None and not 1 <= len(self.symbols) <= 20:
            raise ValueError("Choose between 1 and 20 symbols.")
        for key, limit in (("risk_per_trade", config.RISK_PER_TRADE), ("max_open_risk", config.MAX_OPEN_RISK)):
            if float((self.settings or {}).get(key) or 0) > limit + 1e-9:
                raise ValueError(f"Your limit is {limit:.0%} of the account. You can change it in lab/config.py.")
        return {"params": self.params, "symbols": self.symbols, "interval": self.interval}


@app.post("/api/backtest")
def backtest(b: RunBody):
    return ok(engine.backtest_strategy(load_strategy(b.strategy_id), start=b.start or None, end=b.end or None,
                                       settings=b.settings, **b.common()))


@app.post("/api/reality-check")
def reality_check(b: RunBody):
    return ok(reality.check_strategy(load_strategy(b.strategy_id), **b.common()))


# ---- practice trading and alerts
@app.get("/api/paper")
def paper_all():
    return ok(paper.list_paper())


@app.post("/api/paper")
def paper_start(b: RunBody):
    return ok(paper.start_paper(load_strategy(b.strategy_id), cash=b.cash, **b.common()))


@app.get("/api/paper/{id}")
def paper_one(id: str):
    return ok(paper.get_paper(id))


@app.post("/api/paper/{id}/stop")
def paper_stop(id: str):
    return ok(paper.stop_paper(id))


@app.get("/api/signals")
def signals():
    return ok(siglab.current_signals())


# ---- chat
class Text(BaseModel):
    text: str


class Name(BaseModel):
    name: str | None = None


@app.get("/api/chats")
def chats():
    return ok(chatlab.list_chats())


class NewChat(BaseModel):
    mode: str | None = None


@app.post("/api/chat")
def chat_new(b: NewChat | None = None):
    return ok(chatlab.start_chat(b.mode if b else None))


@app.get("/api/chat/{id}")
def chat_one(id: str):
    return ok(chatlab.get_chat(id))


@app.post("/api/chat/{id}/message")
def chat_message(id: str, b: Text):
    if not b.text.strip():
        raise ValueError("Type a message first.")
    return ok(chatlab.send_message(id, b.text[:4000]))


@app.post("/api/chat/{id}/save")
def chat_save(id: str, b: Name):
    return ok(chatlab.save_chat_strategy(id, b.name))


# ---- the page
@app.get("/")
def index():
    return FileResponse(config.WEB_DIR / "index.html")


app.mount("/web", StaticFiles(directory=config.WEB_DIR), name="web")

if __name__ == "__main__":
    import uvicorn
    url = f"http://127.0.0.1:{PORT}"
    print(f"\n  Strategy Lab is running at {url}\n  Close this window to stop it.\n")
    if not os.environ.get("LAB_NO_BROWSER"):
        threading.Timer(1.5, webbrowser.open, [url]).start()
    if not any(k.startswith("LAB_") for k in os.environ):        # the real app, not a test or a copy
        publish.ENABLED = True
        threading.Thread(target=publish.publish_waiting, daemon=True).start()
    uvicorn.run(app, host=config.HOST, port=PORT, log_level="warning")
