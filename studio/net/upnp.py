"""Pure-stdlib UPnP IGD (SSDP + SOAP) and NAT-PMP port-forwarding helpers."""

from __future__ import annotations

import ipaddress
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any
from xml.sax.saxutils import escape as xml_escape

SSDP_MULTICAST_ADDR = ("239.255.255.250", 1900)
SSDP_SEARCH_TARGETS = (
    "urn:schemas-upnp-org:device:InternetGatewayDevice:1",
    "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
    "urn:schemas-upnp-org:service:WANIPConnection:1",
    "urn:schemas-upnp-org:service:WANPPPConnection:1",
)
_WAN_SERVICE_PREFIXES = (
    "urn:schemas-upnp-org:service:WANIPConnection:",
    "urn:schemas-upnp-org:service:WANPPPConnection:",
)

NATPMP_PORT = 5351
_NATPMP_VERSION = 0
_NATPMP_OP_EXTERNAL_IP = 0
_NATPMP_OP_UDP = 1
_NATPMP_OP_TCP = 2
_NATPMP_DEFAULT_LIFETIME = 3600
_MAX_DESCRIPTION_BYTES = 256 * 1024


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_port_protocol(port: Any, protocol: str) -> tuple[int, str]:
    if not _is_strict_int(port) or not (1 <= port <= 65535):
        raise ValueError(f"Invalid port: {port!r}")
    proto = str(protocol).strip().upper()
    if proto not in ("TCP", "UDP"):
        raise ValueError(f"Invalid protocol: {protocol!r}")
    return port, proto


def _failure_result(error: str) -> dict[str, Any]:
    return {
        "ok": False,
        "method": "none",
        "external_ip": None,
        "external_port": None,
        "error": error,
    }


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _local_ip_for_target(target_ip: str) -> str | None:
    """Resolve the local interface IPv4 used to reach target_ip without sending packets."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((target_ip, 80))
            local_ip = sock.getsockname()[0]
            if local_ip and not local_ip.startswith("127."):
                return local_ip
    except OSError:
        return None
    return None


def _parse_ssdp_headers(raw_packet: bytes) -> dict[str, str]:
    text = raw_packet.decode("utf-8", errors="replace")
    headers: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    return headers


def _discover_ssdp_locations(timeout: float) -> list[str]:
    """Broadcast SSDP M-SEARCH probes and collect unique device description URLs."""
    deadline = time.monotonic() + max(0.05, timeout)
    locations: list[str] = []
    seen: set[str] = set()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            mx = max(1, min(3, int(round(timeout)) or 1))
            for st in SSDP_SEARCH_TARGETS:
                msg = (
                    "M-SEARCH * HTTP/1.1\r\n"
                    f"HOST: {SSDP_MULTICAST_ADDR[0]}:{SSDP_MULTICAST_ADDR[1]}\r\n"
                    'MAN: "ssdp:discover"\r\n'
                    f"MX: {mx}\r\n"
                    f"ST: {st}\r\n"
                    "\r\n"
                ).encode("ascii")
                try:
                    sock.sendto(msg, SSDP_MULTICAST_ADDR)
                except OSError:
                    return locations

            while True:
                rem = _remaining(deadline)
                if rem <= 0.005:
                    break
                sock.settimeout(rem)
                try:
                    data, _ = sock.recvfrom(4096)
                except (TimeoutError, OSError):
                    break
                headers = _parse_ssdp_headers(data)
                loc = headers.get("location", "")
                if not loc or loc in seen:
                    continue
                parsed = urllib.parse.urlparse(loc)
                if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
                    seen.add(loc)
                    locations.append(loc)
                    # Stop early once a gateway description URL is found so discovery stays fast.
                    break
    except OSError:
        return locations

    return locations


def _extract_wan_services(xml_bytes: bytes, base_url: str) -> list[tuple[str, str]]:
    """Extract (service_type, control_url) pairs from an IGD XML description."""
    root = ET.fromstring(xml_bytes)
    services: list[tuple[str, str]] = []
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "service":
            continue
        service_type = ""
        control_url = ""
        for child in elem:
            name = child.tag.rsplit("}", 1)[-1]
            text = (child.text or "").strip()
            if name == "serviceType":
                service_type = text
            elif name == "controlURL":
                control_url = text
        if service_type.startswith(_WAN_SERVICE_PREFIXES) and control_url:
            services.append((service_type, urllib.parse.urljoin(base_url, control_url)))
    return services


def _fetch_igd_services(location: str, timeout: float) -> list[tuple[str, str]]:
    req = urllib.request.Request(location, method="GET")
    with urllib.request.urlopen(req, timeout=max(0.05, timeout)) as resp:
        xml_bytes = resp.read(_MAX_DESCRIPTION_BYTES)
    return _extract_wan_services(xml_bytes, location)


def _soap_call(
    control_url: str,
    service_type: str,
    action: str,
    arguments: dict[str, str],
    timeout: float,
) -> dict[str, str]:
    """Execute a UPnP SOAP 1.1 action and return child response element texts."""
    arg_xml = "".join(
        f"<{key}>{xml_escape(str(value))}</{key}>" for key, value in arguments.items()
    )
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
        "<s:Body>"
        f'<u:{action} xmlns:u="{xml_escape(service_type)}">'
        f"{arg_xml}"
        f"</u:{action}>"
        "</s:Body>"
        "</s:Envelope>"
    ).encode("utf-8")

    headers = {
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPAction": f'"{service_type}#{action}"',
    }
    req = urllib.request.Request(control_url, data=envelope, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=max(0.05, timeout)) as resp:
            body = resp.read(_MAX_DESCRIPTION_BYTES)
    except urllib.error.HTTPError as exc:
        fault_body = exc.read(_MAX_DESCRIPTION_BYTES)
        fault_detail = _parse_soap_fault(fault_body)
        raise RuntimeError(
            f"UPnP SOAP {action} failed (HTTP {exc.code}): {fault_detail}"
        ) from exc

    root = ET.fromstring(body)
    result: dict[str, str] = {}
    expected_resp = f"{action}Response"
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == expected_resp:
            for child in elem:
                result[child.tag.rsplit("}", 1)[-1]] = (child.text or "").strip()
            break
    return result


def _parse_soap_fault(xml_bytes: bytes) -> str:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return "invalid SOAP fault XML"
    code = ""
    desc = ""
    for elem in root.iter():
        name = elem.tag.rsplit("}", 1)[-1]
        if name == "errorCode" and elem.text:
            code = elem.text.strip()
        elif name == "errorDescription" and elem.text:
            desc = elem.text.strip()
    if code or desc:
        return f"{code} {desc}".strip()
    return "SOAP fault"


def _try_upnp_forward(
    port: int,
    protocol: str,
    description: str,
    deadline: float,
) -> dict[str, Any]:
    """Attempt UPnP IGD discovery and port mapping before deadline."""
    rem = _remaining(deadline)
    if rem <= 0.01:
        return _failure_result("UPnP discovery timed out")

    # Reserve part of the budget for SOAP calls if an SSDP responder replies quickly.
    ssdp_budget = min(rem, max(0.05, rem * 0.65))
    locations = _discover_ssdp_locations(ssdp_budget)
    if not locations:
        return _failure_result("No UPnP IGD router responded")

    last_error = "No compatible WANIPConnection/WANPPPConnection service found"
    for location in locations:
        rem = _remaining(deadline)
        if rem <= 0.02:
            return _failure_result("UPnP timed out before completing mapping")

        parsed = urllib.parse.urlparse(location)
        router_host = parsed.hostname or ""
        try:
            services = _fetch_igd_services(location, rem)
        except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError) as exc:
            last_error = str(exc)
            continue

        internal_ip = _local_ip_for_target(router_host) if router_host else None
        if not internal_ip:
            internal_ip = _local_ip_for_target("192.0.2.1")
        if not internal_ip:
            last_error = "Could not determine local LAN IP for UPnP mapping"
            continue

        for service_type, control_url in services:
            rem = _remaining(deadline)
            if rem <= 0.02:
                return _failure_result("UPnP SOAP calls timed out")

            lease_candidates = ("0", "3600")
            mapped = False
            for lease in lease_candidates:
                rem = _remaining(deadline)
                if rem <= 0.02:
                    break
                try:
                    _soap_call(
                        control_url,
                        service_type,
                        "AddPortMapping",
                        {
                            "NewRemoteHost": "",
                            "NewExternalPort": str(port),
                            "NewProtocol": protocol,
                            "NewInternalPort": str(port),
                            "NewInternalClient": internal_ip,
                            "NewEnabled": "1",
                            "NewPortMappingDescription": description,
                            "NewLeaseDuration": lease,
                        },
                        rem,
                    )
                    mapped = True
                    break
                except (RuntimeError, urllib.error.URLError, TimeoutError, OSError, ET.ParseError) as exc:
                    last_error = str(exc)
            if not mapped:
                continue

            external_ip: str | None = None
            rem = _remaining(deadline)
            if rem > 0.02:
                try:
                    ext_resp = _soap_call(
                        control_url,
                        service_type,
                        "GetExternalIPAddress",
                        {},
                        rem,
                    )
                    candidate = ext_resp.get("NewExternalIPAddress", "").strip()
                    if candidate:
                        ipaddress.IPv4Address(candidate)
                        external_ip = candidate
                except (
                    RuntimeError,
                    urllib.error.URLError,
                    TimeoutError,
                    OSError,
                    ET.ParseError,
                    ipaddress.AddressValueError,
                ):
                    external_ip = None

            return {
                "ok": True,
                "method": "upnp",
                "external_ip": external_ip,
                "external_port": port,
                "error": None,
                "protocol": protocol,
                "internal_port": port,
                "internal_ip": internal_ip,
                "control_url": control_url,
                "service_type": service_type,
            }

    return _failure_result(last_error)


def _get_default_gateway(timeout: float) -> str | None:
    """Best-effort default IPv4 gateway lookup bounded by timeout."""
    if timeout <= 0.02:
        return None

    if sys.platform.startswith("linux"):
        try:
            with open("/proc/net/route", "r", encoding="utf-8") as fh:
                for line in fh.readlines()[1:]:
                    parts = line.strip().split()
                    if len(parts) >= 3 and parts[1] == "00000000":
                        gw_hex = parts[2]
                        if len(gw_hex) == 8:
                            gw_bytes = bytes.fromhex(gw_hex)
                            # /proc/net/route encodes IPv4 addresses in host byte order (little-endian on x86/arm64).
                            ip_str = socket.inet_ntoa(gw_bytes[::-1])
                            ipaddress.IPv4Address(ip_str)
                            return ip_str
        except (OSError, ValueError):
            pass

    if sys.platform == "darwin" or "bsd" in sys.platform:
        try:
            proc = subprocess.run(
                ["route", "-n", "get", "default"],
                capture_output=True,
                text=True,
                timeout=min(0.2, timeout),
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines():
                    stripped = line.strip()
                    if stripped.startswith("gateway:"):
                        candidate = stripped.split(":", 1)[1].strip()
                        try:
                            ipaddress.IPv4Address(candidate)
                            return candidate
                        except ipaddress.AddressValueError:
                            continue
        except (OSError, subprocess.SubprocessError):
            pass

    return None


def _natpmp_exchange(gateway_ip: str, request: bytes, timeout: float) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(max(0.01, timeout))
        sock.connect((gateway_ip, NATPMP_PORT))
        sock.send(request)
        return sock.recv(64)


def _try_natpmp_forward(port: int, protocol: str, deadline: float) -> dict[str, Any]:
    """Attempt RFC 6886 NAT-PMP port mapping on UDP 5351 before deadline."""
    rem = _remaining(deadline)
    if rem <= 0.02:
        return _failure_result("NAT-PMP timed out")

    gateway_ip = _get_default_gateway(min(0.15, rem * 0.5))
    if not gateway_ip:
        return _failure_result("No default gateway found for NAT-PMP")

    opcode = _NATPMP_OP_TCP if protocol == "TCP" else _NATPMP_OP_UDP
    map_req = struct.pack(
        "!BBHHHI",
        _NATPMP_VERSION,
        opcode,
        0,
        port,
        port,
        _NATPMP_DEFAULT_LIFETIME,
    )

    rem = _remaining(deadline)
    if rem <= 0.01:
        return _failure_result("NAT-PMP timed out")

    try:
        map_resp = _natpmp_exchange(gateway_ip, map_req, rem)
    except (TimeoutError, OSError) as exc:
        return _failure_result(f"NAT-PMP mapping failed: {exc}")

    if len(map_resp) < 16:
        return _failure_result("NAT-PMP returned truncated mapping response")
    ver, resp_op, result_code, _epoch, _int_port, ext_port, _lifetime = struct.unpack(
        "!BBHIHHI", map_resp[:16]
    )
    if ver != _NATPMP_VERSION or resp_op != (128 + opcode) or result_code != 0:
        return _failure_result(f"NAT-PMP mapping rejected (result={result_code})")

    external_ip: str | None = None
    rem = _remaining(deadline)
    if rem > 0.01:
        try:
            ext_req = struct.pack("!BB", _NATPMP_VERSION, _NATPMP_OP_EXTERNAL_IP)
            ext_resp = _natpmp_exchange(gateway_ip, ext_req, rem)
            if len(ext_resp) >= 12:
                e_ver, e_op, e_res, _e_epoch, addr_bytes = struct.unpack(
                    "!BBHI4s", ext_resp[:12]
                )
                if e_ver == _NATPMP_VERSION and e_op == 128 and e_res == 0:
                    external_ip = socket.inet_ntoa(addr_bytes)
        except (TimeoutError, OSError):
            external_ip = None

    return {
        "ok": True,
        "method": "natpmp",
        "external_ip": external_ip,
        "external_port": ext_port,
        "error": None,
        "protocol": protocol,
        "internal_port": port,
        "gateway_ip": gateway_ip,
    }


def try_forward_port(
    port: int,
    protocol: str = "TCP",
    description: str = "EDOPro Custom Studio",
    timeout: float = 1.2,
) -> dict[str, Any]:
    """Try UPnP IGD then NAT-PMP port mapping within a strict total timeout."""
    try:
        valid_port, valid_proto = _validate_port_protocol(port, protocol)
    except ValueError as exc:
        return _failure_result(str(exc))

    total_timeout = max(0.05, float(timeout))
    deadline = time.monotonic() + total_timeout

    # Keep part of total_timeout for NAT-PMP fallback when no UPnP IGD responds.
    upnp_deadline = time.monotonic() + total_timeout * 0.65
    upnp_res = _try_upnp_forward(valid_port, valid_proto, description, upnp_deadline)
    if upnp_res["ok"]:
        return upnp_res

    natpmp_res = _try_natpmp_forward(valid_port, valid_proto, deadline)
    if natpmp_res["ok"]:
        return natpmp_res

    return _failure_result(
        f"UPnP: {upnp_res['error']}; NAT-PMP: {natpmp_res['error']}"
    )


def close_port_mapping(mapping: dict[str, Any], timeout: float = 1.2) -> bool:
    """Release an active UPnP or NAT-PMP port mapping created by try_forward_port."""
    if not isinstance(mapping, dict) or not mapping.get("ok"):
        return False

    method = mapping.get("method")
    protocol = str(mapping.get("protocol", "TCP")).strip().upper()
    if protocol not in ("TCP", "UDP"):
        return False

    if method == "upnp":
        control_url = mapping.get("control_url")
        service_type = mapping.get("service_type")
        ext_port = mapping.get("external_port") or mapping.get("internal_port")
        if not control_url or not service_type or not _is_strict_int(ext_port):
            return False
        try:
            _soap_call(
                str(control_url),
                str(service_type),
                "DeletePortMapping",
                {
                    "NewRemoteHost": "",
                    "NewExternalPort": str(ext_port),
                    "NewProtocol": protocol,
                },
                max(0.05, float(timeout)),
            )
            return True
        except (RuntimeError, urllib.error.URLError, TimeoutError, OSError, ET.ParseError):
            return False

    if method == "natpmp":
        gateway_ip = mapping.get("gateway_ip")
        int_port = mapping.get("internal_port") or mapping.get("external_port")
        if not gateway_ip or not _is_strict_int(int_port):
            return False
        opcode = _NATPMP_OP_TCP if protocol == "TCP" else _NATPMP_OP_UDP
        req = struct.pack("!BBHHHI", _NATPMP_VERSION, opcode, 0, int_port, 0, 0)
        try:
            resp = _natpmp_exchange(str(gateway_ip), req, max(0.05, float(timeout)))
            if len(resp) < 16:
                return False
            ver, resp_op, result_code, *_ = struct.unpack("!BBHIHHI", resp[:16])
            return ver == _NATPMP_VERSION and resp_op == (128 + opcode) and result_code == 0
        except (TimeoutError, OSError):
            return False

    return False


__all__ = ["close_port_mapping", "try_forward_port"]
