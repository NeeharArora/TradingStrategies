"""Saving to GitHub, against a throwaway repository on this PC. Only the `gh` program is replaced."""
import subprocess

import pytest

from lab import config, publish
from lab.chat import sessions
from lab.strategy import load_strategy, save_user_strategy

SOURCE = '''from lab.indicators import signal_frame, sma

META = {"id": "x", "name": "My Trend", "category": "Trend", "style": "Swing", "description": "Buys above the average.", "rules": ["Buy above the 50-day average. @someone"],
        "symbols": ["SPY"], "symbols_editable": True, "interval": "1d", "intervals": ["1d"], "direction": "long", "flat_at_close": False, "params": {}}


def generate(prices, params):
    return {s: signal_frame((df["close"] > sma(df["close"], 50)).astype(int), stop_pct=0.02) for s, df in prices.items()}
'''


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=folder, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def lab(tmp_path, monkeypatch):
    remote, here = tmp_path / "remote.git", tmp_path / "here"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    git(tmp_path, "clone", "-q", str(remote), str(here))
    (here / "app.txt").write_text("the app\n")
    for name in (".gitattributes", ".gitignore"):
        (here / name).write_text((config.ROOT / name).read_text())
    git(here, "add", "."), git(here, "commit", "-qm", "start"), git(here, "push", "-q", "origin", "HEAD:main")
    user, results = here / "lab" / "strategies" / "user", here / "data" / "results"
    user.mkdir(parents=True), results.mkdir(parents=True)
    for k, v in (("ROOT", here), ("DATA", here / "data"), ("USER_DIR", user), ("RESULTS_DIR", results)):
        monkeypatch.setattr(config, k, v)
    calls, real = [], publish._run

    def run(args, env=None, stdin=None, **more):
        if args[0] != "gh":
            return real(args, env, stdin, **more)
        calls.append((args, stdin))
        if run.broken and args[1:3] == ["pr", "create"]:
            raise publish.PublishError("no")
        return {"auth": "test-token", "list": "", "create": "https://github.com/x/y/pull/7"}[args[1] if args[1] == "auth" else args[2]]
    run.broken = False
    monkeypatch.setattr(publish, "_run", run)
    monkeypatch.setattr(publish.shutil, "which", lambda name: name)
    monkeypatch.setattr(publish, "ENABLED", True)
    return type("Lab", (), {"remote": remote, "here": here, "user": user, "calls": calls, "run": run})


def add(lab, id="my_trend", source=SOURCE):
    (lab.user / f"{id}.py").write_text(source, encoding="utf-8")
    (lab.user / f"{id}.pine").write_text("//@version=6\n", encoding="utf-8")


def branches(lab):
    return [b for b in git(lab.remote, "branch", "--format=%(refname:short)").split() if b != "main"]


def test_a_saved_strategy_becomes_a_pull_request(lab):
    add(lab)
    before = git(lab.here, "rev-parse", "HEAD"), git(lab.here, "status", "--porcelain"), git(lab.remote, "rev-parse", "main")
    out = publish.publish("my_trend")
    assert out["state"] == "sent" and out["url"].endswith("/pull/7")
    [branch] = branches(lab)
    assert git(lab.remote, "diff", "--name-only", "main", branch).split() == ["lab/strategies/user/my_trend.pine", "lab/strategies/user/my_trend.py"]
    assert git(lab.remote, "log", "-1", "--format=%an <%ae> %cn <%ce>", branch) == " ".join([f"{config.GITHUB_NAME} <{config.GITHUB_EMAIL}>"] * 2)
    assert git(lab.remote, "rev-parse", "main") == before[2]                              # main only changes when the owner merges
    after = git(lab.here, "status", "--porcelain")
    assert git(lab.here, "rev-parse", "HEAD") == before[0] and "app.txt" not in after      # the open checkout is untouched
    create = next(c for c in lab.calls if c[0][1:3] == ["pr", "create"])
    assert "@" not in create[1] and "Buys above the average." in create[1]
    publish.publish("my_trend"), publish.publish_waiting()
    assert len(branches(lab)) == 1                                                        # never sent twice


def test_a_failed_pull_request_is_tried_again_without_a_second_branch(lab):
    add(lab)
    lab.run.broken = True
    assert publish.publish("my_trend")["state"] == "failed"
    lab.run.broken = False
    publish.publish_waiting()
    assert publish.status("my_trend")["state"] == "sent" and len(branches(lab)) == 1


def test_offline_keeps_the_strategy_and_says_why(lab):
    add(lab)
    git(lab.here, "remote", "set-url", "origin", str(lab.here / "nowhere"))
    out = publish.publish("my_trend")
    assert out["state"] == "failed" and "online" in out["message"] and load_strategy("my_trend")


@pytest.mark.parametrize("text", ["mail me at someone@example.com", "sk-ant-api03-abc", "C:\\\\Users\\\\someone\\\\file", "call 416 555 010 1234"])
def test_private_text_is_not_uploaded(lab, text):
    add(lab, source=SOURCE.replace("Buys above the average.", text))
    out = publish.publish("my_trend")
    assert out["state"] == "failed" and "public" in out["message"] and not branches(lab)


def test_removed_name_can_be_sent_again_and_switched_off_does_nothing(lab, monkeypatch):
    add(lab)
    publish.publish("my_trend"), publish.forget("my_trend")
    assert publish.status("my_trend") is None
    monkeypatch.setattr(publish, "ENABLED", False)
    assert publish.publish("my_trend") is None


def test_pulling_after_the_merge_works_when_the_file_is_already_here(lab):
    add(lab)
    publish.publish("my_trend")
    git(lab.remote, "update-ref", "refs/heads/main", branches(lab)[0])
    git(lab.here, "pull", "-q", "--ff-only", "origin", "main")
    assert git(lab.here, "status", "--porcelain", "lab") == ""


def test_a_changed_version_is_sent_as_its_own_strategy(lab):
    first = save_user_strategy(SOURCE, "My Trend", "//@version=6\n")
    publish.publish(first.id)
    second = save_user_strategy(SOURCE.replace("0.02", "0.03"), "My Trend", "//@version=6\n")
    assert second.id != first.id and publish.publish(second.id)["state"] == "sent"
    assert len(branches(lab)) == 2
    for id, stop in ((first.id, "0.02"), (second.id, "0.03")):
        [branch] = [b for b in branches(lab) if b.rsplit("-", 1)[0] == f"strategy/{id}"]
        assert stop in git(lab.remote, "show", f"{branch}:lab/strategies/user/{id}.py")


def test_the_chat_shows_a_later_successful_try(lab):
    add(lab)
    lab.run.broken = True
    publish.publish("my_trend")
    chat = {"saved_strategy_id": "my_trend", "_private": 1}
    assert sessions._public(chat)["github"]["state"] == "failed"
    lab.run.broken = False
    publish.publish_waiting()
    assert sessions._public(chat)["github"]["state"] == "sent" and "_private" not in sessions._public(chat)
