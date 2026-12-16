"""Zero-upkeep room reachability discovery, invite codes, and host lifecycle."""

from __future__ import annotations

import base64
import copy
import ipaddress
import json
import os
import re
import shutil
import socket
try:
    import ssl
except ImportError:  # pragma: no cover - Pyodide omits unvendored ssl
    ssl = None  # type: ignore[assignment]
import subprocess
import threading
import time
import zlib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from studio.net import p2p_tunnel, upnp, ws_room_bridge

ROOM_CODE_PREFIX = "EDOPRO-ROOM-"
_ROOM_CODE_VERSION = 1
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_TRYCLOUDFLARE_RE = re.compile(r"https?://([a-z0-9-]+\.trycloudflare\.com)", re.IGNORECASE)
_TAILSCALE_CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
_MAX_DECOMPRESSED_BYTES = 1024 * 1024


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_port(port: Any) -> int:
    if not _is_strict_int(port) or not (1 <= port <= 65535):
        raise ValueError(f"port must be an integer in 1..65535, got {port!r}")
    return port


def _is_tailscale_ipv4(addr: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(addr)
    except ipaddress.AddressValueError:
        return False
    return ip in _TAILSCALE_CGNAT


def _is_usable_lan_ipv4(addr: str) -> bool:
    try:
        ip = ipaddress.IPv4Address(addr)
    except ipaddress.AddressValueError:
        return False
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return ip not in _TAILSCALE_CGNAT


def _hostname_ipv4_candidates() -> list[str]:
    candidates: list[str] = []
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return candidates
    for info in infos:
        addr = info[4][0]
        if addr not in candidates:
            candidates.append(addr)
    return candidates


def _udp_probe_local_ip(target_host: str, target_port: int) -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((target_host, target_port))
            return str(sock.getsockname()[0])
    except OSError:
        return None


def _find_tailscale_binary() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    system_app = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
    if os.path.isfile(system_app) and os.access(system_app, os.X_OK):
        return system_app
    return None


def _detect_tailscale_ipv4() -> tuple[str | None, str | None]:
    """Detect Tailscale CGNAT IPv4 (100.64.0.0/10) via CLI or local route/interface."""
    ts_bin = _find_tailscale_binary()
    if ts_bin:
        try:
            proc = subprocess.run(
                [ts_bin, "ip", "-4"],
                capture_output=True,
                text=True,
                timeout=0.8,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    candidate = line.strip()
                    if _is_tailscale_ipv4(candidate):
                        return candidate, ts_bin
        except (OSError, subprocess.SubprocessError):
            pass

    # Probe Tailscale's MagicDNS CGNAT address to query the kernel route without traffic.
    routed = _udp_probe_local_ip("100.100.100.100", 53)
    if routed and _is_tailscale_ipv4(routed):
        return routed, ts_bin

    for candidate in _hostname_ipv4_candidates():
        if _is_tailscale_ipv4(candidate):
            return candidate, ts_bin

    return None, ts_bin


def _detect_lan_ipv4() -> str:
    """Detect best local LAN IPv4 without requiring live internet packets."""
    for probe_ip in ("8.8.8.8", "192.0.2.1", "10.255.255.254"):
        candidate = _udp_probe_local_ip(probe_ip, 80)
        if candidate and _is_usable_lan_ipv4(candidate):
            return candidate

    for candidate in _hostname_ipv4_candidates():
        if _is_usable_lan_ipv4(candidate):
            return candidate

    return "127.0.0.1"


def _detect_cloudflared_status() -> dict[str, Any]:
    binary = shutil.which("cloudflared")
    return {
        "available": bool(binary),
        "binary": binary,
        "tunnel_url": None,
        "status": "available" if binary else "unavailable",
    }


def _build_guidance(
    *,
    tailscale_ip: str | None,
    upnp_res: dict[str, Any],
    cloudflared_info: dict[str, Any],
    p2p_info: dict[str, Any] | None = None,
) -> tuple[str, list[str], str]:
    upnp_ok = bool(upnp_res.get("ok"))
    upnp_method = upnp_res.get("method")
    p2p_available = bool(isinstance(p2p_info, dict) and p2p_info.get("available"))
    p2p_mode = str(p2p_info.get("mode") if isinstance(p2p_info, dict) else "auto")
    p2p_enabled = p2p_available and p2p_mode != "off"
    p2p_primary = p2p_enabled and (p2p_mode == "always" or not upnp_ok)
    notes: list[str] = []

    if p2p_primary:
        badge = "Built-in P2P Ready"
        custom_relays = (
            list(p2p_info.get("custom_relays") or [])
            if isinstance(p2p_info, dict)
            else []
        )
        relay_desc = (
            f"custom relay(s): {', '.join(custom_relays)}"
            if custom_relays
            else "automatic hole punching with default multi-region public relay fallback"
        )
        notes.append(
            f"Built-in Encrypted P2P Ready ({relay_desc}): friends can join from any network with zero router or VPN setup."
        )

    if upnp_ok and upnp_res.get("external_ip"):
        upnp_label = "UPnP Mapped" if upnp_method == "upnp" else "NAT-PMP Mapped"
        if not p2p_primary:
            badge = upnp_label
        notes.append(
            f"{upnp_label}: {upnp_res['external_ip']}:{upnp_res['external_port']} "
            "is directly reachable by internet friends."
        )
    elif upnp_ok:
        upnp_label = "UPnP Mapped" if upnp_method == "upnp" else "NAT-PMP Mapped"
        if not p2p_primary:
            badge = upnp_label
        notes.append(f"{upnp_label} (router did not report external IP).")
    elif not p2p_primary:
        if tailscale_ip:
            badge = "Tailscale Ready"
        else:
            badge = "LAN Only"

    if tailscale_ip:
        notes.append(
            f"Tailscale Ready ({tailscale_ip}): friends on your Tailnet can join without port forwarding."
        )

    if p2p_available and p2p_mode == "off":
        notes.append(
            "Built-in P2P Tunnel is disabled in Studio Settings; enable Auto or Always for zero-setup internet play."
        )
    elif not p2p_primary and not upnp_ok and not tailscale_ip:
        if cloudflared_info.get("available"):
            notes.append(
                "LAN Only — enable Built-in P2P, Tailscale, or Quick Tunnel (cloudflared detected) for internet friends."
            )
        else:
            notes.append(
                "LAN Only — enable Built-in P2P, Tailscale, or Quick Tunnel for internet friends."
            )
    elif not p2p_primary and not upnp_ok and tailscale_ip:
        notes.append(
            "For friends outside your Tailnet, enable Built-in P2P, UPnP on your router, or start a Quick Tunnel."
        )

    if p2p_primary:
        primary_note = "Built-in Encrypted P2P Ready — zero router/VPN setup needed for friends"
    elif upnp_ok and tailscale_ip:
        primary_note = f"{badge} & Tailscale Ready"
    elif upnp_ok:
        primary_note = badge
    elif tailscale_ip:
        primary_note = "Tailscale Ready"
    else:
        primary_note = "LAN Only — enable Tailscale or Quick Tunnel for internet friends"

    return badge, notes, primary_note


def discover_best_endpoints(
    port: int = 7911,
    try_upnp: bool = True,
    *,
    p2p_tunnel_mode: str = "auto",
    p2p_relay_urls: list[str] | None = None,
) -> dict[str, Any]:
    """Discover ordered friend-reachable endpoints and guidance notes for a room port."""
    valid_port = _validate_port(port)

    tailscale_ip, tailscale_bin = _detect_tailscale_ipv4()
    cloudflared_info = _detect_cloudflared_status()
    lan_ip = _detect_lan_ipv4()
    p2p_info = p2p_tunnel.detect_p2p_tunnel_status(
        custom_relays=p2p_relay_urls,
        p2p_tunnel_mode=p2p_tunnel_mode,
    )

    if try_upnp:
        upnp_res = upnp.try_forward_port(
            valid_port,
            protocol="TCP",
            description="EDOPro Custom Studio",
        )
    else:
        upnp_res = {
            "ok": False,
            "method": "none",
            "external_ip": None,
            "external_port": None,
            "error": "UPnP discovery skipped",
        }

    endpoints: list[dict[str, Any]] = []
    p2p_primary = bool(
        p2p_info.get("available")
        and (
            p2p_info.get("mode") == "always"
            or (p2p_info.get("mode") == "auto" and not upnp_res.get("ok"))
        )
    )
    direct_fallback_host = str(
        (upnp_res.get("external_ip") if upnp_res.get("ok") else None)
        or tailscale_ip
        or (lan_ip if lan_ip != "127.0.0.1" else "127.0.0.1")
    )
    if p2p_primary:
        endpoints.append(
            {
                "kind": "p2p_iroh",
                "host": direct_fallback_host,
                "port": valid_port,
                "transport_hint": "p2p_iroh",
                "scope": "internet",
                "label": "Built-in P2P Ready",
                "reachable_by": "Any internet friend (built-in encrypted P2P)",
            }
        )

    if upnp_res.get("ok") and upnp_res.get("external_ip"):
        method = str(upnp_res.get("method") or "upnp")
        endpoints.append(
            {
                "kind": method,
                "host": str(upnp_res["external_ip"]),
                "port": int(upnp_res.get("external_port") or valid_port),
                "transport_hint": method,
                "scope": "internet",
                "label": "UPnP Mapped" if method == "upnp" else "NAT-PMP Mapped",
                "reachable_by": "Any internet friend",
            }
        )

    if tailscale_ip:
        endpoints.append(
            {
                "kind": "tailscale",
                "host": tailscale_ip,
                "port": valid_port,
                "transport_hint": "tailscale",
                "scope": "overlay",
                "label": "Tailscale Ready",
                "reachable_by": "Friends on your Tailnet",
            }
        )

    if lan_ip != "127.0.0.1":
        endpoints.append(
            {
                "kind": "lan",
                "host": lan_ip,
                "port": valid_port,
                "transport_hint": "lan",
                "scope": "lan",
                "label": "LAN",
                "reachable_by": "Same local network",
            }
        )
    else:
        endpoints.append(
            {
                "kind": "loopback",
                "host": "127.0.0.1",
                "port": valid_port,
                "transport_hint": "loopback",
                "scope": "local",
                "label": "Localhost",
                "reachable_by": "This machine only",
            }
        )

    badge, guidance, guidance_note = _build_guidance(
        tailscale_ip=tailscale_ip,
        upnp_res=upnp_res,
        cloudflared_info=cloudflared_info,
        p2p_info=p2p_info,
    )

    return {
        "port": valid_port,
        "endpoints": endpoints,
        "primary_endpoint": endpoints[0],
        "p2p_tunnel": p2p_info,
        "tailscale": {
            "available": bool(tailscale_ip),
            "ip": tailscale_ip,
            "binary": tailscale_bin,
        },
        "cloudflared": cloudflared_info,
        "upnp": upnp_res,
        "lan_ip": lan_ip,
        "status_badge": badge,
        "guidance": guidance,
        "guidance_note": guidance_note,
    }


def _validate_str_field(payload: dict[str, Any], key: str, default: str = "") -> str:
    if key not in payload or payload[key] is None:
        return default
    val = payload[key]
    if not isinstance(val, str):
        raise ValueError(f"{key} must be a string")
    return val


def _validate_required_packs(raw_packs: Any) -> list[dict[str, str]]:
    if raw_packs is None:
        return []
    if not isinstance(raw_packs, list):
        raise ValueError("required_packs must be a list")
    validated: list[dict[str, str]] = []
    for idx, item in enumerate(raw_packs):
        if not isinstance(item, dict):
            raise ValueError(f"required_packs[{idx}] must be a dictionary")
        pack_key = item.get("pack_key")
        if not isinstance(pack_key, str) or not pack_key.strip():
            raise ValueError(f"required_packs[{idx}].pack_key must be a non-empty string")
        entry = {
            "pack_key": pack_key,
            "source_url": _validate_str_field(item, "source_url"),
            "compat_sha256": _validate_str_field(item, "compat_sha256"),
            "public_key": _validate_str_field(item, "public_key"),
        }
        if any(ch in entry["source_url"] for ch in ("\r", "\n")):
            raise ValueError(f"required_packs[{idx}].source_url contains invalid control characters")
        validated.append(entry)
    return validated


def _validate_web_relay(raw_web_relay: Any) -> dict[str, str]:
    if not isinstance(raw_web_relay, dict):
        raise ValueError("web_relay must be a dictionary")
    relay_url = _validate_str_field(raw_web_relay, "relay_url").strip()
    room_id = _validate_str_field(raw_web_relay, "room_id").strip()
    if not relay_url:
        raise ValueError("web_relay.relay_url must be a non-empty string")
    if any(ch.isspace() or ch in ("\r", "\n") for ch in relay_url):
        raise ValueError("web_relay.relay_url contains invalid control characters")
    if not ws_room_bridge.validate_room_id(room_id):
        raise ValueError("web_relay.room_id must match ^[A-Za-z0-9_-]{4,64}$")
    return {
        "relay_url": ws_room_bridge.normalize_relay_base_url(relay_url),
        "room_id": room_id,
    }


def _normalize_room_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("Room payload must be a dictionary")

    host = payload.get("host")
    if not isinstance(host, str) or not host.strip() or any(ch.isspace() for ch in host):
        raise ValueError("host must be a non-empty hostname or IP without whitespace")

    port = _validate_port(payload.get("port"))

    normalized: dict[str, Any] = {
        "host": host,
        "port": port,
        "room_name": _validate_str_field(payload, "room_name"),
        "room_password": _validate_str_field(payload, "room_password"),
        "host_creator_id": _validate_str_field(payload, "host_creator_id"),
        "host_display_name": _validate_str_field(payload, "host_display_name"),
        "transport_hint": _validate_str_field(payload, "transport_hint", default="lan"),
        "required_packs": _validate_required_packs(payload.get("required_packs")),
    }
    p2p_ticket = _validate_str_field(payload, "p2p_ticket").strip()
    if p2p_ticket:
        normalized["p2p_ticket"] = p2p_ticket
    if payload.get("web_relay") is not None:
        normalized["web_relay"] = _validate_web_relay(payload.get("web_relay"))
    return normalized


def encode_room_code(payload: dict[str, Any]) -> str:
    """Validate, zlib-compress, and base64url-encode a room invite payload."""
    normalized = _normalize_room_payload(payload)
    wire: dict[str, Any] = {
        "v": _ROOM_CODE_VERSION,
        "h": normalized["host"],
        "p": normalized["port"],
        "n": normalized["room_name"],
        "pw": normalized["room_password"],
        "cid": normalized["host_creator_id"],
        "dn": normalized["host_display_name"],
        "th": normalized["transport_hint"],
        "rp": [
            [
                pack["pack_key"],
                pack["source_url"],
                pack["compat_sha256"],
                pack["public_key"],
            ]
            for pack in normalized["required_packs"]
        ],
    }
    if normalized.get("p2p_ticket"):
        wire["pt"] = normalized["p2p_ticket"]
    if normalized.get("web_relay"):
        wr = normalized["web_relay"]
        wire["wr"] = [wr["relay_url"], wr["room_id"]]
    raw_json = json.dumps(wire, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw_json, level=9)
    encoded = base64.urlsafe_b64encode(compressed).rstrip(b"=").decode("ascii")
    return f"{ROOM_CODE_PREFIX}{encoded}"


def _decompress_bounded(raw_bytes: bytes) -> bytes:
    decompressor = zlib.decompressobj()
    out = decompressor.decompress(raw_bytes, _MAX_DECOMPRESSED_BYTES + 1)
    if len(out) > _MAX_DECOMPRESSED_BYTES or decompressor.unconsumed_tail:
        raise ValueError("Room code payload exceeds maximum allowed size")
    tail = decompressor.flush()
    if len(out) + len(tail) > _MAX_DECOMPRESSED_BYTES:
        raise ValueError("Room code payload exceeds maximum allowed size")
    if not decompressor.eof:
        raise ValueError("Truncated zlib stream in room code")
    return out + tail


def decode_room_code(code: str) -> dict[str, Any]:
    """Decode and validate an EDOPRO-ROOM- invite code into a readable dictionary."""
    if not isinstance(code, str):
        raise ValueError("Room code must be a string")

    cleaned = code.strip()
    if not cleaned.startswith(ROOM_CODE_PREFIX):
        raise ValueError(f"Room code must start with {ROOM_CODE_PREFIX!r}")

    body = cleaned[len(ROOM_CODE_PREFIX) :]
    if not body or not _B64URL_RE.match(body):
        raise ValueError("Malformed base64url payload in room code")

    padding = "=" * ((-len(body)) % 4)
    try:
        compressed = base64.urlsafe_b64decode(body + padding)
    except Exception as exc:
        raise ValueError("Invalid base64url encoding in room code") from exc

    # Reject non-canonical trailing bits so altered end characters fail cleanly.
    if base64.urlsafe_b64encode(compressed).rstrip(b"=").decode("ascii") != body:
        raise ValueError("Corrupt base64url padding bits in room code")

    try:
        raw_json = _decompress_bounded(compressed)
        wire = json.loads(raw_json.decode("utf-8"))
    except (zlib.error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Corrupt room code payload: {exc}") from exc

    if not isinstance(wire, dict) or wire.get("v") != _ROOM_CODE_VERSION:
        raise ValueError("Unsupported or invalid room code schema version")

    raw_packs = wire.get("rp")
    if not isinstance(raw_packs, list):
        raise ValueError("Invalid required_packs field in room code")

    required_packs: list[dict[str, str]] = []
    for idx, entry in enumerate(raw_packs):
        if not isinstance(entry, list) or len(entry) != 4:
            raise ValueError(f"Malformed pack descriptor at index {idx}")
        required_packs.append(
            {
                "pack_key": entry[0],
                "source_url": entry[1],
                "compat_sha256": entry[2],
                "public_key": entry[3],
            }
        )

    reconstructed: dict[str, Any] = {
        "host": wire.get("h"),
        "port": wire.get("p"),
        "room_name": wire.get("n"),
        "room_password": wire.get("pw"),
        "host_creator_id": wire.get("cid"),
        "host_display_name": wire.get("dn"),
        "transport_hint": wire.get("th"),
        "required_packs": required_packs,
    }
    if wire.get("pt"):
        reconstructed["p2p_ticket"] = wire.get("pt")
    if "wr" in wire and wire["wr"] is not None:
        raw_wr = wire["wr"]
        if isinstance(raw_wr, list) and len(raw_wr) == 2:
            reconstructed["web_relay"] = {
                "relay_url": raw_wr[0],
                "room_id": raw_wr[1],
            }
        elif isinstance(raw_wr, dict):
            reconstructed["web_relay"] = raw_wr
        else:
            raise ValueError("Malformed web_relay descriptor in room code")
    return _normalize_room_payload(reconstructed)


_terminate_process = p2p_tunnel.terminate_process


def _start_cloudflared_tunnel(
    port: int,
    binary: str,
    timeout: float,
) -> tuple[subprocess.Popen[str] | None, str | None]:
    """Spawn a cloudflared quick tunnel and wait briefly for its trycloudflare.com host."""
    proc = subprocess.Popen(
        [binary, "tunnel", "--url", f"tcp://127.0.0.1:{port}"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    found_host: list[str] = []
    ready = threading.Event()

    def _reader() -> None:
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                match = _TRYCLOUDFLARE_RE.search(line)
                if match and not found_host:
                    found_host.append(match.group(1))
                    ready.set()
        except OSError:
            pass

    thread = threading.Thread(target=_reader, daemon=True)
    thread.start()
    if ready.wait(timeout=max(0.2, timeout)):
        return proc, found_host[0]

    _terminate_process(proc, wait_timeout=1.0)
    return None, None


def _disabled_web_crossplay() -> dict[str, Any]:
    return {
        "enabled": False,
        "status": "disabled",
        "room_id": None,
        "relay_url": None,
        "error": None,
    }


class RoomHostManager:
    """Manages an active hosted room, its invite code, UPnP lease, and child process."""

    def __init__(self) -> None:
        self.active: bool = False
        self.room_code: str | None = None
        self.port: int = 7911
        self.endpoints: list[dict[str, Any]] = []
        self.primary_endpoint: dict[str, Any] | None = None
        self.required_packs: list[dict[str, str]] = []
        self.started_at: float | None = None
        self.discovery: dict[str, Any] | None = None
        self.upnp_mapping: dict[str, Any] | None = None
        self.room_info: dict[str, Any] | None = None
        self.process: subprocess.Popen[Any] | None = None
        self.tunnel_process: subprocess.Popen[Any] | None = None
        self.tunnel_url: str | None = None
        self.p2p_process: subprocess.Popen[Any] | None = None
        self.p2p_ticket: str | None = None
        self.p2p_endpoint_id: str | None = None
        self.p2p_relays: list[str] = []
        self.p2p_custom_relays: list[str] = []
        self.p2p_error: str | None = None
        self.ws_host_bridge: ws_room_bridge.DesktopWsHostBridge | None = None
        self.web_relay_url: str | None = None
        self.web_room_id: str | None = None
        self.web_crossplay: dict[str, Any] = _disabled_web_crossplay()

    def __enter__(self) -> RoomHostManager:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.stop()

    def start(
        self,
        port: int = 7911,
        *,
        room_name: str = "EDOPro Custom Room",
        room_password: str = "",
        host_creator_id: str = "",
        host_display_name: str = "",
        required_packs: list[dict[str, Any]] | None = None,
        try_upnp: bool = True,
        host_override: str | None = None,
        transport_hint_override: str | None = None,
        edopro_binary: str | Path | None = None,
        edopro_args: Sequence[str] | None = None,
        edopro_cwd: str | Path | None = None,
        use_quick_tunnel: bool = False,
        tunnel_timeout: float = 5.0,
        use_p2p_tunnel: bool | None = None,
        p2p_tunnel_mode: str = "auto",
        p2p_relay_urls: list[str] | None = None,
        p2p_no_default_relay: bool = False,
        p2p_timeout: float = 10.0,
        web_relay_url: str | None = None,
        web_room_id: str | None = None,
        use_web_relay: bool = False,
        web_relay_timeout: float = 5.0,
        on_control_message: Callable[[dict[str, Any]], None] | None = None,
        web_ssl_context: ssl.SSLContext | None = None,
    ) -> dict[str, Any]:
        """Start hosting a room, discovering endpoints and generating an invite code."""
        if self.active:
            self.stop()

        valid_port = _validate_port(port)
        validated_packs = _validate_required_packs(required_packs)
        effective_p2p_mode = (
            p2p_tunnel_mode
            if use_p2p_tunnel is None
            else ("always" if use_p2p_tunnel else "off")
        )
        discovery = discover_best_endpoints(
            port=valid_port,
            try_upnp=try_upnp,
            p2p_tunnel_mode=effective_p2p_mode,
            p2p_relay_urls=p2p_relay_urls,
        )

        # Strip tentative pre-start P2P placeholder until the live tunnel succeeds.
        endpoints = [ep for ep in copy.deepcopy(discovery["endpoints"]) if ep.get("kind") != "p2p_iroh"]
        upnp_res = discovery.get("upnp")
        upnp_mapping = upnp_res if isinstance(upnp_res, dict) and upnp_res.get("ok") else None

        p2p_proc: subprocess.Popen[Any] | None = None
        p2p_ticket: str | None = None
        p2p_endpoint_id: str | None = None
        p2p_relays: list[str] = []
        p2p_custom_relays: list[str] = list(p2p_relay_urls or [])
        p2p_error: str | None = None

        p2p_info = discovery.get("p2p_tunnel") or {}
        should_run_p2p = bool(
            p2p_info.get("available")
            and (
                effective_p2p_mode == "always"
                or (effective_p2p_mode == "auto" and not upnp_mapping)
            )
        )
        if should_run_p2p:
            p2p_res = p2p_tunnel.start_p2p_host_tunnel(
                valid_port,
                relay_urls=p2p_relay_urls,
                no_default_relay=p2p_no_default_relay,
                timeout_sec=p2p_timeout,
            )
            if p2p_res.get("ok") and p2p_res.get("ticket"):
                p2p_proc = p2p_res.get("process")
                p2p_ticket = str(p2p_res["ticket"])
                p2p_endpoint_id = str(p2p_res.get("endpoint_id") or "")
                p2p_relays = list(p2p_res.get("relays") or [])
                p2p_custom_relays = list(p2p_res.get("custom_relays") or p2p_custom_relays)
                direct_fallback = str(
                    (upnp_res.get("external_ip") if isinstance(upnp_res, dict) and upnp_res.get("ok") else None)
                    or ((discovery.get("tailscale") or {}).get("ip"))
                    or discovery.get("lan_ip")
                    or "127.0.0.1"
                )
                endpoints.insert(
                    0,
                    {
                        "kind": "p2p_iroh",
                        "host": direct_fallback,
                        "port": valid_port,
                        "transport_hint": "p2p_iroh",
                        "scope": "internet",
                        "label": "Built-in P2P Ready",
                        "reachable_by": "Any internet friend (built-in encrypted P2P)",
                    },
                )
            else:
                p2p_error = str(p2p_res.get("error") or "Built-in P2P tunnel failed to start")
                discovery["endpoints"] = copy.deepcopy(endpoints)
                if endpoints:
                    discovery["primary_endpoint"] = endpoints[0]

        tunnel_proc: subprocess.Popen[Any] | None = None
        tunnel_host: str | None = None
        if use_quick_tunnel and discovery["cloudflared"].get("available"):
            cf_bin = discovery["cloudflared"]["binary"]
            if cf_bin:
                tunnel_proc, tunnel_host = _start_cloudflared_tunnel(
                    valid_port, cf_bin, tunnel_timeout
                )
                if tunnel_host:
                    endpoints.insert(
                        0,
                        {
                            "kind": "cloudflared",
                            "host": tunnel_host,
                            "port": valid_port,
                            "transport_hint": "cloudflared",
                            "scope": "internet",
                            "label": "Cloudflare Quick Tunnel",
                            "reachable_by": "Any internet friend (cloudflared TCP)",
                        },
                    )
                    discovery["cloudflared"]["tunnel_url"] = tunnel_host
                    discovery["cloudflared"]["status"] = "active"

        if not endpoints:
            endpoints.append(
                {
                    "kind": "loopback",
                    "host": "127.0.0.1",
                    "port": valid_port,
                    "transport_hint": "loopback",
                    "scope": "local",
                    "label": "Localhost",
                    "reachable_by": "This machine only",
                }
            )

        ws_bridge: ws_room_bridge.DesktopWsHostBridge | None = None
        web_crossplay = _disabled_web_crossplay()
        raw_relay_url = (web_relay_url or "").strip()
        if not raw_relay_url and use_web_relay:
            raw_relay_url = str(os.environ.get("EDOPRO_WEB_RELAY_URL") or "").strip()

        if use_web_relay or raw_relay_url:
            candidate_room_id = (web_room_id or "").strip() or ws_room_bridge.generate_room_id()
            if not raw_relay_url:
                web_crossplay = {
                    "enabled": True,
                    "status": "unavailable",
                    "room_id": candidate_room_id,
                    "relay_url": None,
                    "error": "web_relay_url is not configured",
                }
            else:
                normalized_relay_url: str | None = raw_relay_url
                try:
                    normalized_relay_url = ws_room_bridge.normalize_relay_base_url(raw_relay_url)
                    if not ws_room_bridge.validate_room_id(candidate_room_id):
                        raise ValueError("web_room_id must match ^[A-Za-z0-9_-]{4,64}$")
                    candidate_bridge = ws_room_bridge.DesktopWsHostBridge(
                        normalized_relay_url,
                        candidate_room_id,
                        valid_port,
                        on_control_message=on_control_message,
                        connect_timeout=web_relay_timeout,
                        ssl_context=web_ssl_context,
                    )
                    candidate_bridge.start()
                    ws_bridge = candidate_bridge
                    web_crossplay = {
                        "enabled": True,
                        "status": "connected",
                        "room_id": candidate_room_id,
                        "relay_url": normalized_relay_url,
                        "error": None,
                    }
                except Exception as exc:
                    web_crossplay = {
                        "enabled": True,
                        "status": "error",
                        "room_id": candidate_room_id,
                        "relay_url": normalized_relay_url,
                        "error": str(exc),
                    }

        proc: subprocess.Popen[Any] | None = None
        if edopro_binary is not None:
            resolved = self._resolve_binary(edopro_binary)
            try:
                proc = subprocess.Popen(
                    [resolved, *(str(arg) for arg in (edopro_args or ()))],
                    cwd=str(edopro_cwd) if edopro_cwd is not None else None,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                if ws_bridge is not None:
                    ws_bridge.stop()
                _terminate_process(tunnel_proc)
                _terminate_process(p2p_proc)
                if upnp_mapping:
                    upnp.close_port_mapping(upnp_mapping)
                raise

        primary = endpoints[0]
        chosen_host = host_override if host_override else str(primary["host"])
        chosen_port = valid_port if host_override else int(primary["port"])
        chosen_hint = (
            transport_hint_override
            if transport_hint_override
            else ("custom" if host_override else str(primary["transport_hint"]))
        )

        room_payload: dict[str, Any] = {
            "host": chosen_host,
            "port": chosen_port,
            "room_name": room_name,
            "room_password": room_password,
            "host_creator_id": host_creator_id,
            "host_display_name": host_display_name,
            "transport_hint": chosen_hint,
            "required_packs": validated_packs,
        }
        if p2p_ticket:
            room_payload["p2p_ticket"] = p2p_ticket
        if ws_bridge is not None and web_crossplay.get("status") == "connected":
            room_payload["web_relay"] = {
                "relay_url": str(web_crossplay["relay_url"]),
                "room_id": str(web_crossplay["room_id"]),
            }
        try:
            code = encode_room_code(room_payload)
        except Exception:
            if ws_bridge is not None:
                ws_bridge.stop()
            _terminate_process(proc)
            _terminate_process(tunnel_proc)
            _terminate_process(p2p_proc)
            if upnp_mapping:
                upnp.close_port_mapping(upnp_mapping)
            raise

        self.active = True
        self.port = valid_port
        self.endpoints = endpoints
        self.primary_endpoint = primary
        self.required_packs = validated_packs
        self.started_at = time.time()
        self.discovery = discovery
        self.upnp_mapping = upnp_mapping
        self.room_info = room_payload
        self.room_code = code
        self.process = proc
        self.tunnel_process = tunnel_proc
        self.tunnel_url = tunnel_host
        self.p2p_process = p2p_proc
        self.p2p_ticket = p2p_ticket
        self.p2p_endpoint_id = p2p_endpoint_id
        self.p2p_relays = p2p_relays
        self.p2p_custom_relays = p2p_custom_relays
        self.p2p_error = p2p_error
        self.ws_host_bridge = ws_bridge
        self.web_relay_url = web_crossplay.get("relay_url")
        self.web_room_id = web_crossplay.get("room_id")
        self.web_crossplay = web_crossplay

        return self.status()

    @staticmethod
    def _resolve_binary(edopro_binary: str | Path) -> str:
        raw = str(edopro_binary)
        candidate = Path(raw)
        if candidate.exists():
            return str(candidate)
        found = shutil.which(raw)
        if found:
            return found
        raise FileNotFoundError(f"EDOPro binary not found: {raw}")

    def poll_process(self) -> int | None:
        """Return child process exit code if exited, or None if running/absent."""
        if self.process is None:
            return None
        return self.process.poll()

    def is_process_running(self) -> bool:
        """Return True if a spawned room process is still running."""
        return self.process is not None and self.process.poll() is None

    def status(self) -> dict[str, Any]:
        """Return a snapshot dictionary of the hosted room state."""
        guidance_note = (
            self.discovery.get("guidance_note") if isinstance(self.discovery, dict) else None
        )
        p2p_running = self.p2p_process is not None and self.p2p_process.poll() is None
        web_crossplay = copy.deepcopy(self.web_crossplay)
        if (
            self.ws_host_bridge is not None
            and web_crossplay.get("status") == "connected"
            and not self.ws_host_bridge.is_running()
        ):
            web_crossplay["status"] = "disconnected"
            if self.ws_host_bridge.last_error and not web_crossplay.get("error"):
                web_crossplay["error"] = self.ws_host_bridge.last_error
        return {
            "active": self.active,
            "room_code": self.room_code,
            "port": self.port,
            "endpoints": copy.deepcopy(self.endpoints),
            "primary_endpoint": copy.deepcopy(self.primary_endpoint),
            "required_packs": copy.deepcopy(self.required_packs),
            "started_at": self.started_at,
            "upnp_mapping": copy.deepcopy(self.upnp_mapping),
            "process_pid": self.process.pid if self.process is not None else None,
            "process_running": self.is_process_running(),
            "tunnel_url": self.tunnel_url,
            "p2p_ticket": self.p2p_ticket,
            "p2p_tunnel": {
                "active": bool(self.p2p_ticket and p2p_running),
                "running": p2p_running,
                "pid": self.p2p_process.pid if (self.p2p_process is not None and p2p_running) else None,
                "ticket": self.p2p_ticket,
                "endpoint_id": self.p2p_endpoint_id,
                "relays": copy.deepcopy(self.p2p_relays),
                "custom_relays": copy.deepcopy(self.p2p_custom_relays),
                "error": self.p2p_error,
                "backend": "iroh",
            },
            "web_crossplay": web_crossplay,
            "guidance_note": guidance_note,
            "room_info": copy.deepcopy(self.room_info),
        }

    def stop(self) -> dict[str, Any]:
        """Stop the hosted room, release UPnP/NAT-PMP lease, and terminate child processes."""
        was_active = self.active
        upnp_closed = False
        if self.upnp_mapping and self.upnp_mapping.get("ok"):
            upnp_closed = upnp.close_port_mapping(self.upnp_mapping)

        proc_stopped = _terminate_process(self.process)
        tunnel_stopped = _terminate_process(self.tunnel_process)
        p2p_stopped = _terminate_process(self.p2p_process)
        ws_bridge_stopped = False
        if self.ws_host_bridge is not None:
            ws_bridge_stopped = bool(self.ws_host_bridge.stop().get("was_active"))

        self.active = False
        self.room_code = None
        self.endpoints = []
        self.primary_endpoint = None
        self.required_packs = []
        self.started_at = None
        self.discovery = None
        self.upnp_mapping = None
        self.room_info = None
        self.process = None
        self.tunnel_process = None
        self.tunnel_url = None
        self.p2p_process = None
        self.p2p_ticket = None
        self.p2p_endpoint_id = None
        self.p2p_relays = []
        self.p2p_custom_relays = []
        self.p2p_error = None
        self.ws_host_bridge = None
        self.web_relay_url = None
        self.web_room_id = None
        self.web_crossplay = _disabled_web_crossplay()

        return {
            "ok": True,
            "was_active": was_active,
            "upnp_closed": upnp_closed,
            "process_stopped": proc_stopped,
            "tunnel_stopped": tunnel_stopped,
            "p2p_stopped": p2p_stopped,
            "ws_bridge_stopped": ws_bridge_stopped,
        }


def host_room(
    port: int = 7911,
    *,
    manager: RoomHostManager | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Start hosting a room via ``RoomHostManager`` and return status plus active handles."""
    mgr = manager if manager is not None else RoomHostManager()
    status = mgr.start(port=port, **kwargs)
    return {
        **status,
        "manager": mgr,
        "ws_host_bridge": mgr.ws_host_bridge,
    }


def join_crossplay_room(
    room_code: str | dict[str, Any],
    *,
    listen_host: str = "127.0.0.1",
    listen_port: int = 0,
    on_control_message: Callable[[dict[str, Any]], None] | None = None,
    connect_timeout: float = 10.0,
    ssl_context: ssl.SSLContext | None = None,
) -> dict[str, Any]:
    """Connect Desktop EDOPro as a guest to a cross-play WebSocket-relayed room."""
    payload = decode_room_code(room_code) if isinstance(room_code, str) else _normalize_room_payload(room_code)
    web_relay = payload.get("web_relay")
    if not isinstance(web_relay, dict):
        raise ValueError("Room invite does not contain web_relay cross-play metadata")

    bridge = ws_room_bridge.DesktopWsGuestBridge(
        relay_base_url=str(web_relay["relay_url"]),
        room_id=str(web_relay["room_id"]),
        listen_host=listen_host,
        listen_port=listen_port,
        on_control_message=on_control_message,
        connect_timeout=connect_timeout,
        ssl_context=ssl_context,
    )
    bridge.start()
    return {
        "ok": True,
        "host": bridge.listen_host,
        "port": bridge.listen_port,
        "listen": f"{bridge.listen_host}:{bridge.listen_port}",
        "relay_url": bridge.relay_base_url,
        "room_id": bridge.room_id,
        "room_info": payload,
        "bridge": bridge,
    }


__all__ = [
    "ROOM_CODE_PREFIX",
    "RoomHostManager",
    "decode_room_code",
    "discover_best_endpoints",
    "encode_room_code",
    "host_room",
    "join_crossplay_room",
]
