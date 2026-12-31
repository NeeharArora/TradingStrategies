"""Send each saved strategy to GitHub as a pull request, so nothing reaches the main branch without the owner merging it.

The commit is built in a temporary index on top of GitHub's main branch: the files and branch you have open here are not touched.
A strategy is always saved on this PC first. If the upload fails, the reason is kept and it is tried again at the next save or start.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from . import config
from .strategy import load_strategy, saved_result

ENABLED = False        # server.py turns this on for the real app, so tests and copies never open pull requests
_lock = threading.Lock()
PRIVATE = [("an email address", r"[\w.+-]+@[\w-]+\.[a-z]{2,}"), ("a key or token", r"sk-ant-|sk-[A-Za-z0-9_-]{20}|gh[pousr]_[A-Za-z0-9]{20}|github_pat_|AKIA[0-9A-Z]{16}|-----BEGIN"),
           ("a folder on this PC", r"[A-Z]:[\\/]+Users[\\/]"), ("a long number, such as a phone or card number", r"(?<![\d.])\+?\d(?:[ -]?\d){9,}(?![\d.])")]


class PublishError(Exception):
    """The message is shown to the user."""


def _file() -> Path:
    return config.DATA / "github.json"


def _all() -> dict:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember(id: str, entry: dict) -> dict:
    everything = {**_all(), id: entry}
    temp = _file().with_suffix(".tmp")
    temp.write_text(json.dumps(everything, indent=1), encoding="utf-8")
    os.replace(temp, _file())
    return entry


def status(id: str) -> dict | None:
    """{"state": "sent"|"failed", "url", "message"} or None when it was never sent."""
    e = _all().get(id)
    return e and {k: e.get(k) for k in ("state", "url", "message")}


def _run(args, env=None, stdin=None, timeout=30, problem="GitHub could not be reached. Check that you are online.") -> str:
    try:
        r = subprocess.run(args, cwd=config.ROOT, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", **(env or {})}, timeout=timeout,
                           input=stdin if stdin is not None else "", capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise PublishError(problem) from None
    except OSError:
        raise PublishError(f"The program {args[0]} was not found on this PC.") from None
    if r.returncode:
        print(f"[github] {' '.join(args[:3])} failed: {r.stderr.strip()[:300]}")
        raise PublishError(problem)
    return r.stdout.strip()


def _token() -> dict:
    """The sign-in of the repository's owner, whichever GitHub account is active on this PC. Only handed to the programs started here."""
    owner = config.GITHUB_REPO.split("/")[0]
    if not shutil.which("gh"):
        raise PublishError("The GitHub program (gh) is not installed on this PC.")
    return {"GH_TOKEN": _run(["gh", "auth", "token", "--hostname", "github.com", "--user", owner], problem=f"This PC is not signed in to GitHub as {owner}.")}


def _git(*args, env=None, **more) -> str:
    return _run(["git", "-c", "credential.helper=", "-c", "credential.https://github.com.helper=", "-c", "credential.https://github.com.helper=!gh auth git-credential", *args], env, **more)


def _files(id: str) -> dict[str, Path]:
    """Path in the repository -> file on this PC. Only ever these three."""
    found = {f"lab/strategies/user/{id}.py": config.USER_DIR / f"{id}.py", f"lab/strategies/user/{id}.pine": config.USER_DIR / f"{id}.pine",
             f"data/results/{id}.json": config.RESULTS_DIR / f"{id}.json"}
    return {k: p for k, p in found.items() if p.exists()}


def _check_private(files) -> None:
    for path, p in files.items():
        if path.endswith(".json"):                       # numbers made by the engine; its only free text is the name, which is also in the .py file
            continue
        text = p.read_text(encoding="utf-8")
        for what, pattern in PRIVATE:
            if re.search(pattern, text, re.I if what.startswith("an email") else 0):
                raise PublishError(f"It was not uploaded because the text seems to contain {what}, and the repository is public.")


def _commit(id: str, name: str, files: dict[str, Path], env: dict) -> str | None:
    """A commit with only these files on top of GitHub's main branch, or None when main already has them."""
    _git("fetch", "--quiet", "origin", "main", env=env)
    base = _git("rev-parse", "FETCH_HEAD", problem="The GitHub copy could not be read.")
    broken = "The commit for GitHub could not be made."
    with tempfile.TemporaryDirectory(prefix="lab_git_", ignore_cleanup_errors=True) as tmp:
        env = {**env, "GIT_INDEX_FILE": str(Path(tmp) / "index"),
               **{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in (("NAME", config.GITHUB_NAME), ("EMAIL", config.GITHUB_EMAIL))}}
        _git("read-tree", base, env=env, problem=broken)
        for path, p in files.items():
            blob = _git("hash-object", "-w", "--path", path, str(p), env=env, problem=broken)
            _git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env, problem=broken)
        tree = _git("write-tree", env=env, problem=broken)
        if tree == _git("rev-parse", f"{base}^{{tree}}", problem=broken):
            return None
        return _git("commit-tree", tree, "-p", base, "-m", f"Add strategy: {name}", env=env, problem=broken)


def _body(s, result) -> str:
    lines = [f"Saved from Strategy Lab. {s.meta['description']}", "", "**Rules**", *(f"- {r}" for r in s.meta["rules"])]
    if result:
        m, b = result["metrics"], result.get("benchmark_metrics") or {}
        lines += ["", f"**Test on past prices** ({', '.join(result['symbols'])}, {result['period_text']})",
                  f"- Return after fees: {m['total_return']:+.1%}" + (f" (buy and hold: {b['total_return']:+.1%})" if b.get("total_return") is not None else ""),
                  f"- Largest drop: {m['max_drawdown']:.1%}"]
    lines += ["", "A test on past prices is not a promise about the future. Merging this only stores the strategy; it does not trade."]
    return "\n".join(lines).replace("@", "(at)")          # never notify a GitHub user by accident


def _send(id: str) -> dict:
    s, files = load_strategy(id), _files(id)
    if s.kind != "user":
        raise PublishError("Built-in strategies are already on GitHub.")
    _check_private(files)
    env, repo = _token(), config.GITHUB_REPO
    branch = (_all().get(id) or {}).get("branch")          # set when an earlier try got as far as the upload
    if not branch:
        commit = _commit(id, s.meta["name"], files, env)
        if not commit:
            return {"state": "sent", "url": f"https://github.com/{repo}/blob/main/lab/strategies/user/{id}.py", "message": "Already in the main branch."}
        branch = f"strategy/{id}-{datetime.now():%Y%m%d%H%M%S}"
        _git("push", "--quiet", "origin", f"{commit}:refs/heads/{branch}", env=env, timeout=60)
        _remember(id, {"state": "failed", "url": None, "message": "The pull request was not opened yet.", "branch": branch})
    problem = "The files are on GitHub, but the pull request could not be opened."
    url = _run(["gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "all", "--json", "url", "--jq", ".[0].url // \"\""], env, problem=problem)
    if not url:
        url = _run(["gh", "pr", "create", "--repo", repo, "--base", "main", "--head", branch, "--title", f"Add strategy: {s.meta['name']}", "--body-file", "-"],
                   env, stdin=_body(s, saved_result(id)), problem=problem).splitlines()[-1]
    return {"state": "sent", "url": url, "message": "Sent to GitHub.", "branch": branch}


def publish(id: str) -> dict | None:
    """Send one saved strategy. Never raises: a failed upload must not look like a failed save. None when uploading is switched off."""
    if not ENABLED:
        return None
    with _lock:
        if (_all().get(id) or {}).get("state") == "sent":
            return status(id)
        try:
            _remember(id, _send(id))
        except Exception as e:
            if not isinstance(e, PublishError):
                print(f"[github] {type(e).__name__}: {e}")
            text = str(e) if isinstance(e, PublishError) else "Something went wrong while sending it to GitHub."
            _remember(id, {**(_all().get(id) or {}), "state": "failed", "url": None, "message": text})
        return status(id)


def publish_waiting() -> None:
    """Send every saved strategy that is not on GitHub yet."""
    for p in sorted(config.USER_DIR.glob("*.py")):
        if ENABLED and not p.stem.startswith("_") and (status(p.stem) or {}).get("state") != "sent":
            publish(p.stem)


def forget(id: str) -> None:
    """A removed strategy's name can be used again, and must then be sent again."""
    with _lock:
        everything = _all()
        if everything.pop(id, None):
            _file().write_text(json.dumps(everything, indent=1), encoding="utf-8")
