import json
import logging
import os
import selectors
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable
from uuid import uuid4

from app.config import get_settings

logger = logging.getLogger("nexus.sandbox")

# Container startup is allowed on top of the code timeout.
STARTUP_GRACE_SECONDS = 15
MAX_STREAM_BYTES = 256_000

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
import contextlib, json, sys, builtins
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
# stdout carries the JSON result, so user prints go to stderr.
with contextlib.redirect_stdout(sys.stderr):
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
_APPARMOR_CACHE: dict[str, str] = {}


def _run(command: list[str], timeout: int = 8) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(command, capture_output=True, check=False, timeout=timeout)


def _is_rootless(runtime: str) -> bool:
    name = os.path.basename(runtime)
    try:
        if name == "podman":
            probe = _run([runtime, "info", "--format", "{{.Host.Security.Rootless}}"])
            return probe.returncode == 0 and probe.stdout.decode().strip().lower() == "true"
        if name == "docker":
            probe = _run([runtime, "info", "--format", "{{json .SecurityOptions}}"])
            if probe.returncode != 0:
                return False
            options = probe.stdout.decode().lower()
            return "rootless" in options
    except subprocess.TimeoutExpired:
        return False
    return False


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
            probe = _run([path, "info"])
        except subprocess.TimeoutExpired:
            continue
        if probe.returncode == 0 and _is_rootless(path):
            _RUNTIME_CACHE[preferred] = path
            return path
    _RUNTIME_CACHE[preferred] = None
    return None


def _apparmor_status(runtime: str | None) -> str:
    if not runtime:
        return "not verified; no rootless runtime"
    if runtime in _APPARMOR_CACHE:
        return _APPARMOR_CACHE[runtime]
    settings = get_settings()
    try:
        probe = _run(
            [
                runtime,
                "run",
                "--rm",
                "--network",
                "none",
                "--security-opt",
                "no-new-privileges",
                settings.nexus_code_image,
                "cat",
                "/proc/self/attr/current",
            ],
            timeout=20,
        )
        value = (probe.stdout or b"").decode().strip() or "unavailable"
    except Exception:
        value = "unavailable"
    if value in {"", "unavailable", "kernel"} or value.startswith("unconfined"):
        status = f"not enforced; container reported {value or 'unavailable'}"
    else:
        status = f"profile reported: {value}"
    _APPARMOR_CACHE[runtime] = status
    return status


def isolation_capabilities() -> dict[str, Any]:
    runtime = _runtime()
    rootless = bool(runtime)
    return {
        "containerRuntime": os.path.basename(runtime) if runtime else None,
        "rootless": rootless,
        "networkDisabled": rootless,
        "readOnlyFilesystem": rootless,
        "seccomp": rootless,
        "apparmor": _apparmor_status(runtime),
        "subprocessFallback": False,
        "boundary": (
            "User code runs only after the runtime is verified rootless. "
            "The container has no network, a read-only root filesystem, dropped capabilities, "
            "no-new-privileges, and CPU, memory, and process limits. "
            "A rootful Docker or Podman daemon is rejected. "
            "The previous restricted Python subprocess is not used and is not a secure sandbox. "
            "Container isolation is not VM or gVisor isolation."
        ),
    }


def _remove_container(runtime: str, name: str, env: dict[str, str]) -> None:
    """Killing the client does not stop the container, so stop it by name."""
    for arguments in (["kill", name], ["rm", "--force", name]):
        try:
            subprocess.run([runtime, *arguments], capture_output=True, check=False, timeout=20, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("Could not %s sandbox container %s: %s", arguments[0], name, type(exc).__name__)


def _communicate(
    process: subprocess.Popen,
    payload: bytes,
    deadline: float,
    check_interrupt: Callable[[], None] | None,
) -> tuple[bytes, bytes]:
    """Stream process output with a size cap instead of buffering it in full."""
    captured = {process.stdout: bytearray(), process.stderr: bytearray()}
    remaining = memoryview(payload)
    next_check = 0.0
    with selectors.DefaultSelector() as selector:
        for stream, event in (
            (process.stdin, selectors.EVENT_WRITE),
            (process.stdout, selectors.EVENT_READ),
            (process.stderr, selectors.EVENT_READ),
        ):
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, event)
        while selector.get_map() or process.poll() is None:
            now = time.monotonic()
            if now >= deadline:
                raise SandboxError("Code execution timed out")
            if check_interrupt and now >= next_check:
                check_interrupt()
                next_check = now + 1
            if not selector.get_map():
                time.sleep(0.05)
                continue
            for key, _ in selector.select(timeout=min(0.5, deadline - now)):
                stream = key.fileobj
                if stream is process.stdin:
                    try:
                        remaining = remaining[os.write(stream.fileno(), remaining[:65536]):]
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        remaining = remaining[:0]
                    if not remaining:
                        selector.unregister(stream)
                        try:
                            stream.close()
                        except BrokenPipeError:
                            pass
                    continue
                chunk = os.read(stream.fileno(), 65536)
                if not chunk:
                    selector.unregister(stream)
                    continue
                if len(captured[stream]) + len(chunk) > MAX_STREAM_BYTES:
                    raise SandboxError("Code node output exceeds the size limit")
                captured[stream] += chunk
    return bytes(captured[process.stdout]), bytes(captured[process.stderr])


def run_python(
    code: str,
    items: list[dict[str, Any]],
    timeout: int | None = None,
    check_interrupt: Callable[[], None] | None = None,
) -> list[dict[str, Any]]:
    """Run user code in a container. check_interrupt raises to stop the run early."""
    settings = get_settings()
    timeout = timeout or settings.code_timeout_seconds
    if len(code) > 20_000:
        raise SandboxError("Code exceeds the 20KB limit")
    runtime = _runtime()
    if runtime is None:
        raise SandboxError("User code execution requires a verified rootless container runtime")
    image = settings.nexus_code_image
    name = f"nexus-code-{uuid4().hex}"
    limit = timeout + STARTUP_GRACE_SECONDS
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
            "--name",
            name,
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
            # Stops runaway code even if this process dies before it can clean up.
            "--ulimit",
            f"cpu={limit}:{limit}",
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
        body = json.dumps({"code": code, "items": items}).encode()
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, bufsize=0)
        finished = False
        try:
            stdout, stderr = _communicate(process, body, time.monotonic() + limit, check_interrupt)
            finished = True
        finally:
            if not finished:
                process.kill()
                process.wait()
                _remove_container(runtime, name, env)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()
    if process.returncode != 0:
        err = (stderr or stdout).decode(errors="replace")[-2000:]
        raise SandboxError(err or "Code execution failed")
    try:
        payload = json.loads(stdout.decode() or "{}")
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
