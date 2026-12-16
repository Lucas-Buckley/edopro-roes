"""Managed lifecycle and discovery for the bundled Rust `edopro-tunnel` P2P binary."""

from __future__ import annotations

import atexit
import collections
import copy
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from studio.core.paths import REPO_ROOT

_TUNNEL_SUBPROC_TERMINATE_TIMEOUT = 2.0
_ACTIVE_PROCS_LOCK = threading.Lock()
_ACTIVE_PROCS: set[subprocess.Popen[Any]] = set()


def _cleanup_all_active_procs() -> None:
    """Terminate any tracked tunnel subprocesses that remain active on exit."""
    with _ACTIVE_PROCS_LOCK:
        procs = list(_ACTIVE_PROCS)
    for proc in procs:
        try:
            terminate_process(proc, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
        except Exception:
            pass


atexit.register(_cleanup_all_active_procs)


def terminate_process(proc: subprocess.Popen[Any] | None, wait_timeout: float = 2.0) -> bool:
    """Terminate a child process cleanly, escalating to kill on timeout."""
    if proc is None:
        return False
    try:
        if proc.poll() is not None:
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
            return True
        try:
            proc.terminate()
            proc.wait(timeout=wait_timeout)
            res = True
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=wait_timeout)
            res = True
        except OSError:
            res = False
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        return res
    finally:
        with _ACTIVE_PROCS_LOCK:
            _ACTIVE_PROCS.discard(proc)


def _tunnel_binary_name() -> str:
    return "edopro-tunnel.exe" if os.name == "nt" or sys.platform == "win32" else "edopro-tunnel"


def find_tunnel_binary() -> Path | None:
    """Locate the bundled or compiled `edopro-tunnel` executable across dev and packaged layouts."""
    env_override = str(os.environ.get("EDOPRO_TUNNEL_BIN") or "").strip()
    if env_override:
        cand = Path(env_override).expanduser()
        if cand.is_file():
            return cand.resolve()

    exe_name = _tunnel_binary_name()
    module_dir = Path(__file__).resolve()
    candidates: list[Path] = [
        REPO_ROOT / "studio" / "tunnel" / "target" / "release" / exe_name,
        REPO_ROOT / "studio" / "tunnel" / "target" / "debug" / exe_name,
        REPO_ROOT / "studio" / "tunnel" / "bin" / exe_name,
    ]
    if len(module_dir.parents) >= 3:
        candidates.append(module_dir.parents[2] / "tunnel" / exe_name)
    if len(module_dir.parents) >= 4:
        candidates.append(module_dir.parents[3] / "tunnel" / exe_name)

    py_exe = Path(sys.executable).resolve()
    candidates.append(py_exe.parent / "tunnel" / exe_name)
    if len(py_exe.parents) >= 2:
        candidates.append(py_exe.parents[1] / "Resources" / "studio_runtime" / "tunnel" / exe_name)

    for cand in candidates:
        if cand.is_file():
            return cand.resolve()

    which_hit = shutil.which(exe_name) or shutil.which("edopro-tunnel")
    if which_hit:
        cand = Path(which_hit)
        if cand.is_file():
            return cand.resolve()
    return None


def detect_p2p_tunnel_status(
    custom_relays: list[str] | None = None,
    *,
    p2p_tunnel_mode: str = "auto",
) -> dict[str, Any]:
    """Probe availability and version of the bundled `edopro-tunnel` binary."""
    mode = str(p2p_tunnel_mode or "auto").strip().lower()
    if mode not in ("auto", "always", "off"):
        mode = "auto"

    relays = [str(r).strip() for r in (custom_relays or []) if str(r).strip()]
    binary = find_tunnel_binary()
    if binary is None:
        return {
            "available": False,
            "installed": False,
            "path": None,
            "backend": "iroh",
            "version": None,
            "mode": mode,
            "custom_relays": relays,
            "relay_summary": (
                f"Custom relays ({len(relays)})"
                if relays
                else "Default multi-region public relays (n0)"
            ),
            "reason": "edopro-tunnel binary not found",
        }

    try:
        proc = subprocess.run(
            [str(binary), "probe"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "available": False,
                "installed": True,
                "path": str(binary),
                "backend": "iroh",
                "version": None,
                "mode": mode,
                "custom_relays": relays,
                "relay_summary": "",
                "reason": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
            }
        data = json.loads((proc.stdout or "{}").strip().splitlines()[0])
        return {
            "available": bool(data.get("ok", True)),
            "installed": True,
            "path": str(binary),
            "backend": str(data.get("backend") or "iroh"),
            "version": str(data.get("version") or ""),
            "mode": mode,
            "custom_relays": relays,
            "relay_summary": (
                f"Custom relays ({len(relays)} configured)"
                if relays
                else "Default multi-region public relays (n0, automatic failover)"
            ),
            "reason": None,
        }
    except Exception as exc:
        return {
            "available": False,
            "installed": True,
            "path": str(binary),
            "backend": "iroh",
            "version": None,
            "mode": mode,
            "custom_relays": relays,
            "relay_summary": "",
            "reason": str(exc),
        }


def _spawn_and_wait_ready(
    cmd: list[str],
    *,
    timeout_sec: float,
    env: dict[str, str] | None = None,
) -> tuple[subprocess.Popen[str], dict[str, Any]]:
    """Launch a tunnel subprocess, wait for its initial `ready` JSON line, and drain pipes."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env=env,
    )
    with _ACTIVE_PROCS_LOCK:
        _ACTIVE_PROCS.add(proc)
    line_queue: queue.Queue[str | None] = queue.Queue()
    stderr_lines: collections.deque[str] = collections.deque(maxlen=24)

    def _stdout_worker() -> None:
        assert proc.stdout is not None
        forwarded_ready_eof = False
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if not forwarded_ready_eof:
                    line_queue.put(line)
                    # Keep draining stdout after initial handshake without blocking pipe.
                    forwarded_ready_eof = True
        except OSError:
            pass
        finally:
            if not forwarded_ready_eof:
                line_queue.put(None)

    def _stderr_worker() -> None:
        assert proc.stderr is not None
        try:
            for raw_line in proc.stderr:
                line = raw_line.rstrip()
                if line:
                    stderr_lines.append(line)
        except OSError:
            pass

    threading.Thread(target=_stdout_worker, daemon=True).start()
    threading.Thread(target=_stderr_worker, daemon=True).start()

    try:
        raw_first = line_queue.get(timeout=max(0.5, timeout_sec))
    except queue.Empty as exc:
        terminate_process(proc, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
        stderr_detail = " | ".join(stderr_lines)
        raise RuntimeError(
            f"edopro-tunnel timed out after {timeout_sec:.1f}s"
            + (f": {stderr_detail}" if stderr_detail else "")
        ) from exc

    if raw_first is None:
        code = proc.poll()
        terminate_process(proc, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
        stderr_detail = " | ".join(stderr_lines)
        raise RuntimeError(
            f"edopro-tunnel exited before ready (code={code})"
            + (f": {stderr_detail}" if stderr_detail else "")
        )

    try:
        payload = json.loads(raw_first)
    except json.JSONDecodeError as exc:
        terminate_process(proc, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
        raise RuntimeError(f"edopro-tunnel emitted non-JSON startup output: {raw_first!r}") from exc

    if not isinstance(payload, dict) or payload.get("status") != "ready":
        terminate_process(proc, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
        raise RuntimeError(f"edopro-tunnel startup payload was not ready: {payload!r}")

    return proc, payload


def start_p2p_host_tunnel(
    target_port: int,
    *,
    target_host: str = "127.0.0.1",
    relay_urls: list[str] | None = None,
    no_default_relay: bool = False,
    online_timeout_ms: int = 2500,
    timeout_sec: float = 10.0,
) -> dict[str, Any]:
    """Start an `edopro-tunnel host` subprocess exposing `target_host:target_port` over P2P."""
    binary = find_tunnel_binary()
    if binary is None:
        return {"ok": False, "error": "Bundled edopro-tunnel binary was not found"}

    use_no_default = no_default_relay or (
        str(os.environ.get("EDOPRO_TUNNEL_NO_DEFAULT_RELAY") or "").strip() == "1"
    )
    cmd = [
        str(binary),
        "host",
        "--target",
        f"{target_host}:{int(target_port)}",
        "--online-timeout-ms",
        str(int(online_timeout_ms)),
    ]
    if use_no_default:
        cmd.append("--no-default-relay")
    else:
        for url in relay_urls or []:
            cleaned = str(url or "").strip()
            if cleaned:
                cmd.extend(["--relay-url", cleaned])

    try:
        proc, ready = _spawn_and_wait_ready(cmd, timeout_sec=timeout_sec)
        return {
            "ok": True,
            "process": proc,
            "ticket": str(ready.get("ticket") or ""),
            "endpoint_id": str(ready.get("endpoint_id") or ""),
            "relays": list(ready.get("relays") or []),
            "direct_addrs": list(ready.get("direct_addrs") or []),
            "custom_relays": list(ready.get("custom_relays") or []),
            "backend": "iroh",
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


class P2PTunnelJoinManager:
    """Manages an active client-side `edopro-tunnel join` proxy bound on 127.0.0.1."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.active: bool = False
        self.process: subprocess.Popen[str] | None = None
        self.host: str | None = None
        self.port: int | None = None
        self.listen: str | None = None
        self.remote_endpoint_id: str | None = None
        self.relays: list[str] = []
        self.started_at: float | None = None
        self.ticket_preview: str | None = None

    def start(
        self,
        ticket: str,
        *,
        relay_urls: list[str] | None = None,
        no_default_relay: bool = False,
        listen: str = "127.0.0.1:0",
        connect_timeout_ms: int = 12000,
        wait_timeout: float = 16.0,
    ) -> dict[str, Any]:
        """Connect to a host P2P tunnel ticket and return local 127.0.0.1 endpoint details."""
        cleaned_ticket = str(ticket or "").strip()
        if not cleaned_ticket:
            raise ValueError("p2p_ticket must be a non-empty tunnel ticket string")

        binary = find_tunnel_binary()
        if binary is None:
            raise RuntimeError("Bundled edopro-tunnel binary was not found")

        use_no_default = no_default_relay or (
            str(os.environ.get("EDOPRO_TUNNEL_NO_DEFAULT_RELAY") or "").strip() == "1"
        )
        cmd = [
            str(binary),
            "join",
            "--ticket",
            cleaned_ticket,
            "--listen",
            listen,
            "--connect-timeout-ms",
            str(int(connect_timeout_ms)),
        ]
        if use_no_default:
            cmd.append("--no-default-relay")
        else:
            for url in relay_urls or []:
                cleaned = str(url or "").strip()
                if cleaned:
                    cmd.extend(["--relay-url", cleaned])

        with self._lock:
            self.stop()
            proc, ready = _spawn_and_wait_ready(cmd, timeout_sec=wait_timeout)
            self.active = True
            self.process = proc
            self.host = str(ready.get("host") or "127.0.0.1")
            self.port = int(ready.get("port") or 0)
            self.listen = str(ready.get("listen") or f"{self.host}:{self.port}")
            self.remote_endpoint_id = str(ready.get("remote_endpoint_id") or "")
            self.relays = list(ready.get("relays") or [])
            self.started_at = time.time()
            self.ticket_preview = (
                cleaned_ticket[:18] + "..." if len(cleaned_ticket) > 21 else cleaned_ticket
            )
            return self.status()

    def status(self) -> dict[str, Any]:
        """Return the current join-tunnel proxy state."""
        with self._lock:
            running = self.process is not None and self.process.poll() is None
            if self.active and not running:
                self.active = False
                self.process = None
            return {
                "active": self.active and running,
                "running": running,
                "pid": self.process.pid if (self.process is not None and running) else None,
                "host": self.host if running else None,
                "port": self.port if running else None,
                "listen": self.listen if running else None,
                "remote_endpoint_id": self.remote_endpoint_id if running else None,
                "relays": copy.deepcopy(self.relays) if running else [],
                "started_at": self.started_at if running else None,
                "ticket_preview": self.ticket_preview if running else None,
                "backend": "iroh",
            }

    def stop(self) -> dict[str, Any]:
        """Terminate any active join tunnel subprocess and clear state."""
        with self._lock:
            was_active = self.active
            stopped = terminate_process(self.process, wait_timeout=_TUNNEL_SUBPROC_TERMINATE_TIMEOUT)
            self.active = False
            self.process = None
            self.host = None
            self.port = None
            self.listen = None
            self.remote_endpoint_id = None
            self.relays = []
            self.started_at = None
            self.ticket_preview = None
            return {
                "ok": True,
                "was_active": was_active,
                "stopped": stopped,
            }


__all__ = [
    "P2PTunnelJoinManager",
    "detect_p2p_tunnel_status",
    "find_tunnel_binary",
    "start_p2p_host_tunnel",
    "terminate_process",
]
