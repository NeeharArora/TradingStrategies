"""End to end over real HTTP: a separate copy of the server on port 8031 with throwaway data folders."""
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
PORT = 8031
URL = f"http://127.0.0.1:{PORT}"


def start(env):
    p = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env)
    for _ in range(100):
        try:
            httpx.get(URL + "/api/auth", timeout=1)
            return p
        except httpx.TransportError:
            time.sleep(0.2)
    p.kill()
    raise RuntimeError("server did not start")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("lab")
    shutil.copytree(ROOT / "data" / "prices", d / "data" / "prices")
    (d / "user").mkdir()
    return {**os.environ, "LAB_DATA_DIR": str(d / "data"), "LAB_USER_DIR": str(d / "user"),
            "LAB_PORT": str(PORT), "LAB_NO_BROWSER": "1", "LAB_CHAT": "guided"}


@pytest.fixture(scope="module")
def api(env):
    p = start(env)
    c = httpx.Client(base_url=URL, timeout=90)
    c.server = p
    yield c
    c.server.kill()


def test_login_is_required_then_works(api):
    assert api.get("/api/strategies").status_code == 401
    assert api.get("/api/auth").json() == {"setup_needed": True, "logged_in": False}
    assert api.post("/api/setup", json={"password": "short"}).status_code == 400
    assert api.post("/api/setup", json={"password": "test-only-pw"}).status_code == 200
    assert api.post("/api/setup", json={"password": "another-one"}).status_code == 400
    assert httpx.post(URL + "/api/login", json={"password": "wrong-one"}).status_code == 400
    assert api.get("/api/health").json()["ok"] is True


def test_other_websites_are_blocked(api):
    assert api.post("/api/data/refresh", headers={"Origin": "http://evil.example"}).status_code == 403
    assert api.get("/api/auth", headers={"Host": "evil.example"}).status_code == 403


def test_presets_have_real_results(api):
    cards = api.get("/api/strategies").json()
    presets = [c for c in cards if c["kind"] == "preset"]
    assert len(presets) == 3
    for c in presets:
        assert c["summary"]["num_trades"] > 0 and c["period_text"] and len(c["spark"]) > 10 and c["has_pine"]
        full = api.get(f"/api/strategies/{c['id']}").json()
        assert "def generate" in full["code"] and "strategy(" in full["pine"]
        assert full["result"]["metrics"]["final_equity"] > 0


def test_backtest_changes_with_settings_and_rejects_bad_input(api):
    body = {"strategy_id": "ema_cross", "symbols": ["AAPL"]}
    a = api.post("/api/backtest", json=body).json()
    b = api.post("/api/backtest", json={**body, "settings": {"cost_bps": 0}}).json()
    assert b["metrics"]["final_equity"] > a["metrics"]["final_equity"]
    assert api.post("/api/backtest", json={**body, "interval": "3s"}).status_code == 400
    assert api.post("/api/backtest", json={**body, "symbols": ["../../x"]}).status_code == 400
    assert api.post("/api/backtest", json={"strategy_id": "../server"}).status_code == 404
    assert api.post("/api/backtest", json={**body, "settings": {"risk_per_trade": 0.05}}).status_code == 400


def test_reality_check(api):
    r = api.post("/api/reality-check", json={"strategy_id": "ema_cross"}).json()
    assert r["verdict"] in {"passed", "mixed", "failed", "not_enough_data"} and len(r["checks"]) >= 6


def test_practice_account_and_signals(api):
    p = api.post("/api/paper", json={"strategy_id": "ema_cross"}).json()
    assert p["equity"] == p["cash"] == 1000 and p["status"] == "active" and p["next_action"]
    assert "signals" in api.get("/api/signals").json()
    assert api.post(f"/api/paper/{p['id']}/stop").json()["status"] == "stopped"


def test_chat_builds_saves_and_survives_restart(api, env):
    if api.get("/api/auth").json()["setup_needed"]:          # so this test also works on its own
        api.post("/api/setup", json={"password": "test-only-pw"})
    s = api.post("/api/chat").json()
    cid = s["chat_id"]
    s = api.post(f"/api/chat/{cid}/message", json={
        "text": "Buy Apple when RSI drops below 30 and sell when RSI goes above 60, daily bars, long only, 3% stop, no target"}).json()
    for _ in range(15):
        if s["draft"]:
            break
        last = s["messages"][-1]
        s = api.post(f"/api/chat/{cid}/message", json={"text": (last.get("options") or ["yes"])[0]}).json()
    assert s["stage"] == "ready", s["messages"][-1]
    d = s["draft"]
    assert d["result"]["metrics"]["num_trades"] > 0 and d["lookahead"]["ok"] and "strategy(" in d["pine"]
    assert d["result"]["symbols"] == ["AAPL"] and d["result"]["metrics"]["short_trades"] == 0
    saved = api.post(f"/api/chat/{cid}/save", json={"name": "My RSI dip"}).json()["strategy_id"]
    api.server.kill()
    api.server.wait()
    api.server = start(env)
    mine = [c for c in api.get("/api/strategies").json() if c["kind"] == "user"]
    assert [c["id"] for c in mine] == [saved] and mine[0]["summary"]["num_trades"] > 0
    assert api.delete(f"/api/strategies/{saved}").status_code == 200
    assert api.delete("/api/strategies/ema_cross").status_code == 400
