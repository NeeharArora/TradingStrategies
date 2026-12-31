"""Strategy file format, loader and registry. See CONTRACT.md."""
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import config


@dataclass
class Strategy:
    id: str
    kind: str          # "preset" or "user"
    meta: dict
    source: str
    path: Path | None
    _generate: object

    @property
    def default_params(self) -> dict:
        return {k: v["default"] for k, v in self.meta.get("params", {}).items()}

    @property
    def symbols(self) -> list[str]:
        return list(self.meta["symbols"])

    def params_with(self, overrides: dict | None) -> dict:
        p = self.default_params
        for k, v in (overrides or {}).items():
            if k not in p:
                raise ValueError(f"Unknown setting: {k}")
            spec = self.meta["params"][k]
            v = type(p[k])(float(v)) if isinstance(p[k], (int, float)) and not isinstance(p[k], bool) else v
            lo, hi = spec.get("min"), spec.get("max")
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                raise ValueError(f"{spec.get('label', k)} must be between {lo} and {hi}")
            p[k] = v
        return p

    @property
    def interval(self) -> str:
        return self.meta.get("interval", "1d")

    @property
    def flat_at_close(self) -> bool:
        return bool(self.meta.get("flat_at_close", False))

    @property
    def pine(self) -> str | None:
        """Pine Script for TradingView, stored beside the strategy as <id>.pine."""
        p = self.path.with_suffix(".pine") if self.path else None
        return p.read_text(encoding="utf-8") if p and p.exists() else None

    def signals(self, prices: dict, params: dict | None = None) -> dict:
        """Per symbol: signal, stop_pct, target_pct decided at each close. Not lagged: only the engine lags."""
        return self._generate({s: df.copy() for s, df in prices.items()}, self.params_with(params))

    def public(self) -> dict:
        m = self.meta
        return {"id": self.id, "kind": self.kind, "name": m["name"], "description": m.get("description", ""),
                "rules": m.get("rules", []), "category": m.get("category", "Other"), "symbols": self.symbols,
                "symbols_editable": bool(m.get("symbols_editable", True)), "params": m.get("params", {}),
                "interval": self.interval, "intervals": m.get("intervals", [self.interval]), "style": m.get("style", "Swing"),
                "direction": m.get("direction", "both"), "flat_at_close": self.flat_at_close, "has_pine": self.pine is not None}


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:50] or "strategy"


def strategy_from_source(source: str, id: str, kind: str = "user", path: Path | None = None) -> Strategy:
    """Compile strategy code. User code must pass the safety check first."""
    if kind == "user":
        from .safety import check_code
        problems = check_code(source)
        if problems:
            raise ValueError("Unsafe or invalid strategy code: " + "; ".join(problems))
    ns: dict = {"__name__": f"lab_strategy_{id}"}
    exec(compile(source, str(path or f"<{id}>"), "exec"), ns)
    if not isinstance(ns.get("META"), dict) or not callable(ns.get("generate")):
        raise ValueError("A strategy file needs META and generate(prices, params)")
    for key in ("name", "symbols"):
        if key not in ns["META"]:
            raise ValueError(f"META is missing '{key}'")
    return Strategy(id, kind, ns["META"], source, path, ns["generate"])


def _path(id: str) -> tuple[Path, str]:
    if not re.fullmatch(r"[a-z0-9_]{1,60}", id):
        raise KeyError(id)
    for folder, kind in ((config.PRESETS_DIR, "preset"), (config.USER_DIR, "user")):
        p = folder / f"{id}.py"
        if p.exists():
            return p, kind
    raise KeyError(id)


def load_strategy(id: str) -> Strategy:
    path, kind = _path(id)
    return strategy_from_source(path.read_text(encoding="utf-8"), id, kind, path)


def list_strategies() -> list[Strategy]:
    out = []
    for folder in (config.PRESETS_DIR, config.USER_DIR):
        for p in sorted(folder.glob("*.py")):
            if p.stem.startswith("_"):
                continue
            try:
                out.append(load_strategy(p.stem))
            except Exception as e:  # one broken file must not hide the others
                print(f"[strategy] skipped {p.name}: {e}")
    return out


def save_user_strategy(source: str, name: str, pine: str | None = None) -> Strategy:
    """Validate and store a user strategy. Never overwrites an existing one."""
    base = slugify(name)
    id, n = base, 2
    while (config.PRESETS_DIR / f"{id}.py").exists() or (config.USER_DIR / f"{id}.py").exists():
        id, n = f"{base}_{n}", n + 1
    strategy_from_source(source, id, "user")
    path = config.USER_DIR / f"{id}.py"
    path.write_text(source, encoding="utf-8")
    if pine:
        path.with_suffix(".pine").write_text(pine, encoding="utf-8")
    return load_strategy(id)


def remove_user_strategy(id: str) -> None:
    """Move a user strategy to user/_removed so it can be restored by hand."""
    path, kind = _path(id)
    if kind != "user":
        raise ValueError("Built-in strategies cannot be removed")
    bin_ = config.USER_DIR / "_removed"
    bin_.mkdir(exist_ok=True)
    stamp = f"{id}_{datetime.now():%Y%m%d%H%M%S}"
    for ext in (".py", ".pine"):
        if path.with_suffix(ext).exists():
            shutil.move(path.with_suffix(ext), bin_ / (stamp + ext))
    (config.RESULTS_DIR / f"{id}.json").unlink(missing_ok=True)


def saved_result(id: str) -> dict | None:
    p = config.RESULTS_DIR / f"{id}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
