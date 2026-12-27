import json
import os
import resource
import shutil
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
import json, sys, builtins, os
ALLOWED = set(%r)
TMP = %r

_real_import = builtins.__import__
_real_open = builtins.open

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".")[0]
    if root not in ALLOWED:
        raise ImportError("Import not allowed: %%s" %% name)
    return _real_import(name, globals, locals, fromlist, level)

def _safe_open(file, mode="r", *args, **kwargs):
    path = os.path.abspath(str(file))
    if not path.startswith(os.path.abspath(TMP)):
        raise PermissionError("File access outside the sandbox directory is not allowed")
    if any(flag in mode for flag in ("w", "a", "+", "x")):
        raise PermissionError("Sandbox file writes are not allowed")
    return _real_open(file, mode, *args, **kwargs)

builtins.__import__ = _safe_import
builtins.open = _safe_open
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
    "Exception": Exception, "ValueError": ValueError, "PermissionError": PermissionError,
    "True": True, "False": False, "None": None, "open": _safe_open,
}}, local_vars)
result = local_vars.get("output_items", output_items)
json.dump({"items": result}, sys.stdout)
'''


class SandboxError(RuntimeError):
    pass


def isolation_capabilities() -> dict[str, Any]:
    unshare = shutil.which("unshare")
    network_namespace = False
    if unshare:
        probe = subprocess.run(
            [unshare, "--user", "--map-root-user", "--net", "--fork", "--", "true"],
            capture_output=True,
            check=False,
        )
        network_namespace = probe.returncode == 0
    return {
        "subprocess": True,
        "rlimits": True,
        "networkNamespace": network_namespace,
        "boundary": (
            "User code runs in a separate interpreter with CPU, memory, file-descriptor, and process limits. "
            "When the host allows user namespaces, the child also runs in a network namespace with no network. "
            "This is not a virtual machine or gVisor sandbox."
        ),
    }


def _limit_child(timeout: int) -> None:
    os.setsid()
    cpu = max(1, timeout)
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))
    memory = 256 * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    # Keep this high enough for unshare/fork on a busy host. The important
    # limits are CPU, memory, file descriptors, and file size.
    resource.setrlimit(resource.RLIMIT_NPROC, (256, 256))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, 1_000_000))


def _command(script: str) -> list[str]:
    caps = isolation_capabilities()
    if caps["networkNamespace"]:
        return ["unshare", "--user", "--map-root-user", "--net", "--fork", "--", sys.executable, script]
    return [sys.executable, script]


def run_python(code: str, items: list[dict[str, Any]], timeout: int | None = None) -> list[dict[str, Any]]:
    settings = get_settings()
    timeout = timeout or settings.code_timeout_seconds
    if len(code) > 20_000:
        raise SandboxError("Code exceeds the 20KB limit")
    with tempfile.TemporaryDirectory(prefix="nexus-code-") as tmp:
        wrapper = WRAPPER % (sorted(ALLOWED_IMPORTS), tmp)
        script = os.path.join(tmp, "runner.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(wrapper)
        env = {"PATH": os.environ.get("PATH", "/usr/bin"), "PYTHONHASHSEED": "0", "HOME": tmp, "TMPDIR": tmp}
        try:
            completed = subprocess.run(
                _command(script),
                input=json.dumps({"code": code, "items": items}).encode(),
                capture_output=True,
                timeout=timeout,
                env=env,
                cwd=tmp,
                check=False,
                preexec_fn=lambda: _limit_child(timeout),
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
    if len(json.dumps(result)) > 200_000:
        raise SandboxError("Code node output exceeds the size limit")
    normalized = []
    for item in result:
        if isinstance(item, dict) and "json" in item:
            normalized.append(item)
        elif isinstance(item, dict):
            normalized.append({"json": item})
        else:
            normalized.append({"json": {"value": item}})
    return normalized
