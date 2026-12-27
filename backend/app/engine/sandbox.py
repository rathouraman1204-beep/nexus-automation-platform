import json
import os
import subprocess
import sys
import tempfile
from typing import Any

from app.config import get_settings

ALLOWED_IMPORTS = {
    "json",
    "math",
    "re",
    "datetime",
    "statistics",
    "decimal",
    "itertools",
    "functools",
    "collections",
    "hashlib",
    "base64",
    "uuid",
}

WRAPPER = r'''
import json, sys, builtins
ALLOWED = set(%r)

_real_import = builtins.__import__

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in ALLOWED:
        raise ImportError("Import not allowed: %%s" %% name)
    return _real_import(name, globals, locals, fromlist, level)

builtins.__import__ = _safe_import
payload = json.load(sys.stdin)
items = payload.get("items", [])
user_code = payload.get("code", "")
output_items = []
local_vars = {"items": items, "output_items": output_items, "json": json}
exec(compile(user_code, "<nexus-code>", "exec"), {"__builtins__": {
    "len": len, "range": range, "min": min, "max": max, "sum": sum,
    "sorted": sorted, "enumerate": enumerate, "zip": zip, "list": list,
    "dict": dict, "str": str, "int": int, "float": float, "bool": bool,
    "abs": abs, "round": round, "isinstance": isinstance, "print": print,
    "Exception": Exception, "ValueError": ValueError, "True": True,
    "False": False, "None": None,
}}, local_vars)
result = local_vars.get("output_items", output_items)
json.dump({"items": result}, sys.stdout)
'''


class SandboxError(RuntimeError):
    pass


def run_python(code: str, items: list[dict[str, Any]], timeout: int | None = None) -> list[dict[str, Any]]:
    settings = get_settings()
    timeout = timeout or settings.code_timeout_seconds
    if len(code) > 20_000:
        raise SandboxError("Code exceeds the 20KB limit")
    wrapper = WRAPPER % (sorted(ALLOWED_IMPORTS),)
    with tempfile.TemporaryDirectory(prefix="nexus-code-") as tmp:
        script = os.path.join(tmp, "runner.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(wrapper)
        env = {"PATH": os.environ.get("PATH", "/usr/bin"), "PYTHONHASHSEED": "0"}
        try:
            completed = subprocess.run(
                [sys.executable, script],
                input=json.dumps({"code": code, "items": items}).encode(),
                capture_output=True,
                timeout=timeout,
                env=env,
                cwd=tmp,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxError("Code execution timed out") from exc
    if completed.returncode != 0:
        err = completed.stderr.decode()[-2000:]
        raise SandboxError(err or "Code execution failed")
    try:
        payload = json.loads(completed.stdout.decode() or "{}")
    except json.JSONDecodeError as exc:
        raise SandboxError("Code node returned invalid JSON") from exc
    result = payload.get("items", [])
    if not isinstance(result, list):
        raise SandboxError("Code node must assign a list to output_items")
    normalized = []
    for item in result:
        if isinstance(item, dict) and "json" in item:
            normalized.append(item)
        elif isinstance(item, dict):
            normalized.append({"json": item})
        else:
            normalized.append({"json": {"value": item}})
    return normalized
