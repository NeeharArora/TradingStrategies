"""Safety check for strategy code, and a separate process to run drafts in.

check_code() is an ALLOWLIST: every kind of statement, every name and every attribute must be on a list below.
Anything not listed is refused, so new pandas or numpy features are refused until somebody adds them here.
"""
import ast
import builtins
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config

MAX_SOURCE = 60_000

INDICATOR_NAMES = {
    "sma", "ema", "rsi", "atr", "roc", "highest", "lowest", "zscore", "volatility", "macd", "bollinger", "stochastic",
    "adx", "vwap", "opening_range", "bar_of_day", "crosses_above", "crosses_below", "signal_frame", "hold_between"}

SAFE_BUILTINS = {
    "abs", "all", "any", "bool", "dict", "enumerate", "filter", "float", "int", "isinstance", "iter", "len", "list", "map",
    "max", "min", "next", "range", "reversed", "round", "set", "slice", "sorted", "str", "sum", "tuple", "zip",
    "ValueError", "KeyError", "True", "False", "None"}

PANDAS_NAMES = {"Series", "DataFrame", "Index", "DatetimeIndex", "Timestamp", "Timedelta", "NA", "NaT", "concat", "isna", "isnull",
                "notna", "notnull", "date_range", "to_datetime", "to_timedelta", "to_numeric", "cut", "qcut"}

NUMPY_NAMES = {
    "abs", "absolute", "all", "any", "arange", "arctan", "argmax", "argmin", "argsort", "array", "asarray", "average", "bool_", "ceil", "clip",
    "column_stack", "concatenate", "convolve", "corrcoef", "cos", "cumprod", "cumsum", "diff", "divide", "dot", "e", "empty", "empty_like",
    "exp", "expm1", "float64", "floor", "full", "full_like", "greater", "greater_equal", "hstack", "inf", "int64", "isfinite", "isinf", "isnan",
    "less", "less_equal", "linspace", "log", "log10", "log1p", "log2", "logical_and", "logical_not", "logical_or", "logical_xor", "max",
    "maximum", "mean", "median", "min", "minimum", "nan", "nan_to_num", "nanmax", "nanmean", "nanmedian", "nanmin", "nanstd", "nansum",
    "ones", "ones_like", "percentile", "pi", "polyfit", "power", "prod", "quantile", "round", "select", "sign", "sin", "sort", "sqrt",
    "square", "std", "sum", "tanh", "unique", "var", "vstack", "where", "zeros", "zeros_like"}

MATH_NAMES = {"ceil", "floor", "sqrt", "exp", "log", "log10", "log2", "log1p", "pi", "e", "inf", "nan", "isnan", "isinf", "isfinite", "fabs",
              "pow", "sin", "cos", "tan", "atan", "copysign", "fsum", "tanh"}

# Methods and properties of DataFrames, Series, groupings, windows, arrays, dicts, lists and strings.
METHOD_NAMES = {
    # price columns
    "open", "high", "low", "close", "volume", "signal", "stop_pct", "target_pct",
    # shape and labels
    "index", "columns", "values", "name", "shape", "size", "empty", "loc", "iloc", "at", "iat", "dt", "date", "time", "hour", "minute",
    "day", "month", "year", "dayofweek", "weekday", "day_of_week", "dayofyear", "quarter", "normalize", "T", "ndim", "dtype",
    # maths
    "abs", "add", "sub", "mul", "div", "truediv", "floordiv", "mod", "pow", "neg", "round", "clip", "sum", "mean", "median", "min", "max", "std",
    "var", "sem", "skew", "kurt", "prod", "quantile", "rank", "corr", "cov", "count", "nunique", "all", "any", "diff", "pct_change",
    "cumsum", "cumprod", "cummax", "cummin", "idxmax", "idxmin", "argmax", "argmin", "accumulate",
    # comparing
    "gt", "lt", "ge", "le", "eq", "ne", "between", "isin", "isna", "isnull", "notna", "notnull", "equals",
    # moving data around
    "shift", "rolling", "ewm", "expanding", "groupby", "resample", "ffill", "bfill", "fillna", "dropna", "where", "mask", "replace", "astype",
    "copy", "reindex", "rename", "assign", "join", "merge", "drop", "drop_duplicates", "duplicated", "sort_index", "sort_values", "head", "tail",
    "first", "last", "nth", "cumcount", "ngroup", "nlargest", "nsmallest", "transform", "agg", "apply", "map", "to_numpy", "to_list", "tolist",
    "to_frame", "to_dict", "reset_index", "set_index", "squeeze", "unique", "value_counts", "interpolate", "item", "ravel", "flatten",
    "reshape", "combine_first", "floor", "ceil", "total_seconds", "days", "seconds",
    # dicts, lists, strings
    "items", "keys", "get", "append", "extend", "insert", "pop", "update", "setdefault", "remove", "sort", "reverse", "lower", "upper",
    "strip", "split", "startswith", "endswith"}

MODULES = {"pandas": PANDAS_NAMES, "numpy": NUMPY_NAMES, "math": MATH_NAMES, "lab.indicators": INDICATOR_NAMES}

# These call a method by its NAME when given text (df.agg("to_csv")), so only a lambda or one of these words is allowed.
BY_NAME = {"apply", "agg", "transform", "map"}
SAFE_WORDS = {"mean", "sum", "max", "min", "first", "last", "std", "var", "median", "count", "size", "cumsum", "cummax", "cummin", "cumcount",
              "rank", "ffill", "prod"}

_ALLOWED_NODES = (
    ast.Module, ast.Expr, ast.Constant, ast.Import, ast.ImportFrom, ast.alias, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.FunctionDef,
    ast.arguments, ast.arg, ast.Return, ast.For, ast.While, ast.If, ast.Break, ast.Continue, ast.Pass, ast.Raise, ast.Assert, ast.Name, ast.Attribute,
    ast.Subscript, ast.Slice, ast.Call, ast.keyword, ast.Starred, ast.Lambda, ast.IfExp, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare,
    ast.List, ast.Tuple, ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension, ast.NamedExpr,
    ast.JoinedStr, ast.FormattedValue, ast.expr_context, ast.boolop, ast.operator, ast.unaryop, ast.cmpop)

_PLAIN = {ast.Try: "try/except", ast.With: "with", ast.ClassDef: "class", ast.Global: "global", ast.Nonlocal: "nonlocal",
          ast.AsyncFunctionDef: "async", ast.Yield: "yield", ast.Match: "match", ast.Delete: "del"}


def _is_literal(node) -> bool:
    try:
        ast.literal_eval(node)
        return True
    except Exception:
        return False


def _safe_by_name_arg(node) -> bool:
    if isinstance(node, ast.Lambda):
        return True
    if isinstance(node, ast.Constant):
        return node.value in SAFE_WORDS if isinstance(node.value, str) else False
    if isinstance(node, ast.Dict):
        return all(isinstance(v, ast.Constant) and isinstance(v.value, (str, int, float)) and
                   (not isinstance(v.value, str) or v.value in SAFE_WORDS) for v in node.values)
    return False


def check_code(source: str) -> list[str]:
    """Problems found in strategy code, as plain sentences. Empty list = fine."""
    if not isinstance(source, str) or not source.strip():
        return ["The code is empty"]
    if len(source) > MAX_SOURCE:
        return ["The code is too long"]
    try:
        tree = ast.parse(source)
        nodes = list(ast.walk(tree))
    except SyntaxError as e:
        return [f"The code has a syntax error on line {e.lineno}: {e.msg}"]
    except (ValueError, RecursionError, MemoryError):
        return ["The code could not be read"]

    problems: list[str] = []

    def bad(node, text):
        line = getattr(node, "lineno", None)
        msg = f"line {line}: {text}" if line else text
        if msg not in problems:
            problems.append(msg)

    # names the code itself defines, and which module each alias stands for
    defined, modules = set(), {}
    for n in nodes:
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            defined.add(n.id)
        elif isinstance(n, ast.arg):
            defined.add(n.arg)
        elif isinstance(n, ast.FunctionDef):
            defined.add(n.name)
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name in ("pandas", "numpy", "math"):
                    defined.add(a.asname or a.name)
                    modules[a.asname or a.name] = a.name
        elif isinstance(n, ast.ImportFrom):
            defined.update(a.asname or a.name for a in n.names)
    all_builtins = set(dir(builtins)) | {"exit", "quit", "help", "copyright", "credits", "license"}
    direct_calls = {id(n.func): n for n in nodes if isinstance(n, ast.Call)}

    def check_name(node, name):
        if name.startswith("__") or name.endswith("__"):
            bad(node, f"'{name}' is not allowed")
        elif name in all_builtins and name not in SAFE_BUILTINS:
            bad(node, f"'{name}' is not allowed in a strategy")

    for n in nodes:
        if not isinstance(n, _ALLOWED_NODES):
            bad(n, f"'{_PLAIN.get(type(n), type(n).__name__)}' is not allowed in a strategy")
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name not in ("pandas", "numpy", "math"):
                    bad(n, f"importing '{a.name}' is not allowed")
                check_name(n, a.asname or a.name)
        elif isinstance(n, ast.ImportFrom):
            allowed = MODULES.get(n.module or "") if not n.level else None
            if allowed is None:
                bad(n, f"importing from '{n.module or '.'}' is not allowed")
            for a in n.names:
                if allowed is not None and a.name not in allowed:
                    bad(n, f"importing '{a.name}' from '{n.module}' is not allowed")
                check_name(n, a.asname or a.name)
        elif isinstance(n, ast.Name):
            check_name(n, n.id)
            if isinstance(n.ctx, ast.Load) and n.id not in defined and n.id not in all_builtins:
                bad(n, f"'{n.id}' is not defined")
        elif isinstance(n, ast.arg):
            check_name(n, n.arg)
        elif isinstance(n, ast.FunctionDef):
            check_name(n, n.name)
            if n.decorator_list:
                bad(n, "decorators are not allowed")
        elif isinstance(n, ast.keyword):
            if n.arg and "__" in n.arg:
                bad(n.value, f"'{n.arg}' is not allowed")
        elif isinstance(n, ast.Constant):
            if isinstance(n.value, (str, bytes)) and ("__" in n.value if isinstance(n.value, str) else True):
                bad(n, "text with double underscores is not allowed" if isinstance(n.value, str) else "byte strings are not allowed")
        elif isinstance(n, ast.Attribute):
            if not isinstance(n.ctx, ast.Load):
                bad(n, f"assigning to '.{n.attr}' is not allowed; use square brackets")
            module = modules.get(n.value.id) if isinstance(n.value, ast.Name) else None
            allowed = MODULES[module] if module else METHOD_NAMES
            if n.attr not in allowed:
                bad(n, f"'.{n.attr}' is not allowed in a strategy")
            elif n.attr in BY_NAME and not module:
                call = direct_calls.get(id(n))
                if not (call and len(call.args) == 1 and _safe_by_name_arg(call.args[0]) and
                        all(k.arg in ("raw", "axis") for k in call.keywords)):
                    bad(n, f"'.{n.attr}' may only be given a lambda or a simple word such as 'max'")
        elif isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id in modules:
            bad(n, "a module cannot be indexed")

    # A module may only be used as module.name, never passed around or renamed.
    owners = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    for n in nodes:
        if isinstance(n, ast.Name) and n.id in modules and (id(n) not in owners or not isinstance(n.ctx, ast.Load)):
            bad(n, f"'{n.id}' may only be used like {n.id}.something")

    # The top level runs when the file is loaded, so it may only hold imports, plain values and functions.
    has_meta = has_generate = False
    for i, n in enumerate(tree.body):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(n, ast.FunctionDef):
            has_generate |= n.name == "generate"
            if not all(_is_literal(d) for d in n.args.defaults + [d for d in n.args.kw_defaults if d is not None]):
                bad(n, "default values of a function must be plain values")
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
            continue
        elif isinstance(n, ast.Assign) and _is_literal(n.value) and all(isinstance(t, ast.Name) for t in n.targets):
            has_meta |= any(t.id == "META" for t in n.targets)
        else:
            bad(n, "outside a function only imports and plain values are allowed")
    if not has_meta:
        problems.append("META is missing or is not a plain dictionary")
    if not has_generate:
        problems.append("the function generate(prices, params) is missing")
    return problems


# ---------------------------------------------------------------- running a draft in its own process

def _clean_env() -> dict:
    secret = ("KEY", "TOKEN", "SECRET", "PASSWORD", "ANTHROPIC")
    env = {k: v for k, v in os.environ.items() if not any(s in k.upper() for s in secret)}
    env.update(LAB_DATA_DIR=str(config.DATA), LAB_USER_DIR=str(config.USER_DIR), PYTHONIOENCODING="utf-8")
    return env


def run_isolated(source: str, timeout: float = 60) -> dict:
    """Test a draft in a separate process that is killed after `timeout` seconds."""
    out = {"ok": False, "error": None, "result": None, "lookahead": {"ok": False, "detail": "Not checked"}}
    problems = check_code(source)
    if problems:
        return {**out, "error": "The code did not pass the safety check: " + "; ".join(problems[:6])}
    with tempfile.TemporaryDirectory(prefix="lab_draft_", ignore_cleanup_errors=True) as tmp:
        src, res = Path(tmp) / "draft.txt", Path(tmp) / "result.json"
        src.write_text(source, encoding="utf-8")
        try:
            subprocess.run([sys.executable, "-m", "lab.safety", str(src), str(res)], cwd=str(config.ROOT), env=_clean_env(), timeout=timeout,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return {**out, "error": f"The test took longer than {timeout:g} seconds and was stopped"}
        except OSError as e:
            return {**out, "error": f"The test could not be started ({type(e).__name__})"}
        if not res.exists():
            return {**out, "error": "The test stopped unexpectedly without a result"}
        return {**out, **json.loads(res.read_text(encoding="utf-8"))}


def _strict(o):
    """JSON without NaN or Infinity."""
    if isinstance(o, dict):
        return {str(k): _strict(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_strict(v) for v in o]
    if hasattr(o, "item") and not isinstance(o, (str, bytes)):
        o = o.item()
    return None if isinstance(o, float) and (o != o or o in (float("inf"), float("-inf"))) else o


def _worker(src: str, res: str) -> None:
    out = {"ok": False, "error": None, "result": None, "lookahead": {"ok": False, "detail": "Not checked"}}
    try:
        from .strategy import strategy_from_source
        strat = strategy_from_source(Path(src).read_text(encoding="utf-8"), "draft", "user")
        from .data import get_prices
        from .engine import backtest_strategy, lookahead_check
        prices = get_prices(strat.symbols, strat.interval)
        out["lookahead"] = lookahead_check(strat, prices)
        out["result"] = backtest_strategy(strat, prices=prices)
        out["ok"] = True
    except Exception as e:
        line = None
        tb = e.__traceback__
        while tb:
            if tb.tb_frame.f_code.co_filename == "<draft>":
                line = tb.tb_lineno
            tb = tb.tb_next
        where = f" (line {line} of the strategy)" if line else ""
        out["error"] = f"{type(e).__name__}: {str(e)[:400]}{where}"
    Path(res).write_text(json.dumps(_strict(out), allow_nan=False, default=str), encoding="utf-8")


if __name__ == "__main__":
    _worker(sys.argv[1], sys.argv[2])
