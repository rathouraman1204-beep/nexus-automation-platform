import json
import os
import shutil
import subprocess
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
    "Exception": Exception, "ValueError": ValueError, "ImportError": ImportError,
    "True": True, "False": False, "None": None,
}}, local_vars)
result = local_vars.get("output_items", output_items)
json.dump({"items": result}, sys.stdout)
'''


class SandboxError(RuntimeError):
    pass


_RUNTIME_CACHE: dict[str, str | None] = {}


def _runtime() -> str | None:
    settings = get_settings()
    preferred = (settings.nexus_code_runtime or "auto").lower()
    if preferred in _RUNTIME_CACHE:
        return _RUNTIME_CACHE[preferred]
    candidates = []
    if preferred in {"auto", "podman"}:
        candidates.append("podman")
    if preferred in {"auto", "docker"}:
        candidates.append("docker")
    for name in candidates:
        path = shutil.which(name)
        if not path:
            continue
        try:
            probe = subprocess.run([path, "info"], capture_output=True, check=False, timeout=8)
        except subprocess.TimeoutExpired:
            continue
        if probe.returncode == 0:
            _RUNTIME_CACHE[preferred] = path
            return path
    _RUNTIME_CACHE[preferred] = None
    return None


def isolation_capabilities() -> dict[str, Any]:
    runtime = _runtime()
    return {
        "containerRuntime": os.path.basename(runtime) if runtime else None,
        "networkDisabled": bool(runtime),
        "readOnlyFilesystem": bool(runtime),
        "seccomp": bool(runtime),
        "apparmor": "not asserted; depends on the host profile",
        "subprocessFallback": False,
        "boundary": (
            "User code runs only in a rootless container with no network, a read-only root filesystem, "
            "dropped capabilities, no-new-privileges, and CPU, memory, and process limits. "
            "The previous restricted Python subprocess is not used and is not a secure sandbox. "
            "If no container runtime is available, code nodes fail closed."
        ),
    }


def run_python(code: str, items: list[dict[str, Any]], timeout: int | None = None) -> list[dict[str, Any]]:
    settings = get_settings()
    timeout = timeout or settings.code_timeout_seconds
    if len(code) > 20_000:
        raise SandboxError("Code exceeds the 20KB limit")
    runtime = _runtime()
    if runtime is None:
        raise SandboxError("User code execution requires a container runtime; the restricted Python subprocess is disabled")
    image = settings.nexus_code_image
    with tempfile.TemporaryDirectory(prefix="nexus-code-") as tmp:
        os.chmod(tmp, 0o755)
        script = os.path.join(tmp, "runner.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(WRAPPER % (sorted(ALLOWED_IMPORTS),))
        os.chmod(script, 0o444)
        command = [
            runtime,
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--memory",
            "128m",
            "--memory-swap",
            "128m",
            "--cpus",
            "0.50",
            "--pids-limit",
            "32",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--user",
            "65534:65534",
            "-v",
            f"{tmp}:/sandbox:ro",
            "-w",
            "/sandbox",
            image,
            "python",
            "/sandbox/runner.py",
        ]
        env = {"PATH": os.environ.get("PATH", "/usr/bin")}
        try:
            completed = subprocess.run(
                command,
                input=json.dumps({"code": code, "items": items}).encode(),
                capture_output=True,
                timeout=timeout + 15,
                env=env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SandboxError("Code execution timed out") from exc
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout).decode()[-2000:]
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
