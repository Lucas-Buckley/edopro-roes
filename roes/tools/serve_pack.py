#!/usr/bin/env python3
"""Lightweight HTTP server for private EDOPro packs and card artwork."""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import socket
import sys
import tarfile
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

_PIC_FILE_RE = re.compile(r"\A\d+\.(png|jpg|jpeg)\Z")
_PIC_TOKEN_RE = re.compile(r"\A(\d{1,12})(?:\.(png|jpg|jpeg))?\Z")


def _build_deterministic_tar_gz(source_dir: Path) -> bytes:
    """Build an in-memory deterministic USTAR .tar.gz from source_dir, excluding pics/."""
    base_resolved = source_dir.resolve()
    entries: list[tuple[str, bytes]] = []
    for path in source_dir.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(source_dir)
        if rel.parts and rel.parts[0] == "pics":
            continue
        if not path.resolve().is_relative_to(base_resolved):
            continue
        entries.append((rel.as_posix(), path.read_bytes()))

    entries.sort(key=lambda item: item[0])

    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for arcname, payload in entries:
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(payload)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(payload))

    gz_bytes = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_bytes, mtime=0) as gf:
        gf.write(raw_tar.getvalue())
    return gz_bytes.getvalue()


def _count_pic_files(pics_dir: Path | None) -> int:
    if pics_dir is None or not pics_dir.is_dir():
        return 0
    return sum(
        1
        for entry in pics_dir.iterdir()
        if entry.is_file() and _PIC_FILE_RE.fullmatch(entry.name) is not None
    )


def _format_base_url(host: str, port: int, advertise_host: str | None) -> str:
    adv = advertise_host or ("127.0.0.1" if host in ("0.0.0.0", "::", "") else host)
    adv_host = f"[{adv}]" if ":" in adv and not adv.startswith("[") else adv
    return f"http://{adv_host}:{port}"


class PackRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving pack metadata, archive, health, and card artwork."""

    server: PackHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        if getattr(self.server, "quiet", False):
            return
        super().log_message(format, *args)

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        payload: bytes,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _send_json(
        self,
        status: int,
        data: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(data).encode("utf-8")
        self._send_bytes(status, "application/json", body, extra_headers=extra_headers)

    def _send_error_json(
        self,
        status: int,
        message: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self._send_json(status, {"ok": False, "error": message}, extra_headers=extra_headers)

    def _method_not_allowed(self) -> None:
        self._send_error_json(
            HTTPStatus.METHOD_NOT_ALLOWED,
            "method not allowed",
            extra_headers={"Allow": "GET"},
        )

    def do_HEAD(self) -> None:
        self._method_not_allowed()

    def do_POST(self) -> None:
        self._method_not_allowed()

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path

        if ".." in raw_path or "\\" in raw_path or "\x00" in raw_path:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid path")
            return

        if raw_path == "/health":
            self._send_json(HTTPStatus.OK, self.server.health_payload())
            return

        if raw_path == "/pack.json":
            self._send_json(HTTPStatus.OK, self.server.pack_json_payload())
            return

        if raw_path == "/pack.tar.gz":
            self._send_bytes(HTTPStatus.OK, "application/gzip", self.server.archive_bytes)
            return

        if raw_path.startswith("/pics/"):
            self._handle_pic_request(raw_path[len("/pics/"):])
            return

        self._send_error_json(HTTPStatus.NOT_FOUND, "not found")

    def _handle_pic_request(self, raw_token: str) -> None:
        token = urllib.parse.unquote(raw_token)
        for value in (raw_token, token):
            if "/" in value or "\\" in value or ".." in value or "\x00" in value:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "invalid pic token")
                return

        match = _PIC_TOKEN_RE.fullmatch(token)
        if match is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "pic not found")
            return

        code, ext = match.group(1), match.group(2)
        pic_path = self.server.resolve_pic_file(code, ext)
        if pic_path is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "pic not found")
            return

        content_type = "image/png" if pic_path.suffix == ".png" else "image/jpeg"
        self._send_bytes(HTTPStatus.OK, content_type, pic_path.read_bytes())


class PackHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server holding in-memory pack archive and artwork metadata."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        pack_meta: dict[str, Any],
        archive_bytes: bytes,
        resolved_pics_dir: Path | None,
        pics_dir_explicit: bool,
        pic_count: int,
        advertise_host: str | None = None,
        quiet: bool = False,
    ) -> None:
        self.pack_meta = pack_meta
        self.archive_bytes = archive_bytes
        self.resolved_pics_dir = resolved_pics_dir
        self.pics_dir_explicit = pics_dir_explicit
        self.pic_count = pic_count
        self.quiet = quiet
        super().__init__(server_address, PackRequestHandler)
        actual_port = int(self.server_address[1])
        self.base_url = _format_base_url(server_address[0], actual_port, advertise_host)

    def health_payload(self) -> dict[str, Any]:
        creator = self.pack_meta.get("creator")
        creator_obj = creator if isinstance(creator, dict) else {}
        return {
            "ok": True,
            "creator_id": self.pack_meta.get("creator_id") or creator_obj.get("creator_id") or "",
            "pack_id": self.pack_meta.get("pack_id") or creator_obj.get("pack_id") or "",
            "compat_sha256": self.pack_meta.get("compat_sha256") or "",
            "pic_count": self.pic_count,
        }

    def pack_json_payload(self) -> dict[str, Any]:
        payload = dict(self.pack_meta)
        payload["archive_url"] = f"{self.base_url}/pack.tar.gz"
        if self.pic_count > 0 or self.pics_dir_explicit:
            payload["pic_url_template"] = f"{self.base_url}/pics/{{}}.png"
        return payload

    def startup_info(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "pack_json_url": f"{self.base_url}/pack.json",
            "pic_url_template": (
                f"{self.base_url}/pics/{{}}.png"
                if (self.pic_count > 0 or self.pics_dir_explicit)
                else None
            ),
            "compat_sha256": self.health_payload()["compat_sha256"],
            "pic_count": self.pic_count,
        }

    def resolve_pic_file(self, code: str, ext: str | None) -> Path | None:
        if self.resolved_pics_dir is None or not self.resolved_pics_dir.is_dir():
            return None
        if ext in ("jpg", "jpeg"):
            candidates = (f"{code}.{ext}",)
        else:
            # EDOPro requests {code}.png and sniffs magic bytes, so fall back to jpg/jpeg.
            candidates = (f"{code}.png", f"{code}.jpg", f"{code}.jpeg")
        for filename in candidates:
            candidate = self.resolved_pics_dir / filename
            if candidate.is_file():
                return candidate
        return None


class _PackHTTPServerV6(PackHTTPServer):
    address_family = socket.AF_INET6


def create_pack_server(
    pack_dir: Path,
    pics_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 0,
    advertise_host: str | None = None,
    archive_path: Path | None = None,
    quiet: bool = False,
) -> ThreadingHTTPServer:
    """Create a configured PackHTTPServer serving an unpacked or packaged pack."""
    base_dir = Path(pack_dir).resolve()
    resolved_archive: Path | None = Path(archive_path).resolve() if archive_path is not None else None

    if (base_dir / "pack").is_dir() and not (base_dir / "pack.json").is_file():
        unpacked = base_dir / "pack"
        if resolved_archive is None:
            archives = sorted(base_dir.glob("*-pack.tar.gz"))
            if archives:
                resolved_archive = archives[0]
    else:
        unpacked = base_dir

    pack_json_path = unpacked / "pack.json"
    if not pack_json_path.is_file() and (base_dir / "pack.json").is_file():
        pack_json_path = base_dir / "pack.json"
    if not pack_json_path.is_file():
        raise FileNotFoundError(f"pack.json not found under {base_dir}")

    pack_meta = json.loads(pack_json_path.read_text(encoding="utf-8"))
    if not isinstance(pack_meta, dict):
        raise ValueError(f"pack.json must be a JSON object: {pack_json_path}")

    if resolved_archive is not None:
        if not resolved_archive.is_file():
            raise FileNotFoundError(f"Pack archive not found: {resolved_archive}")
        archive_bytes = resolved_archive.read_bytes()
    else:
        archive_bytes = _build_deterministic_tar_gz(unpacked)

    pics_dir_explicit = pics_dir is not None
    if pics_dir is not None:
        resolved_pics_dir: Path | None = Path(pics_dir).resolve()
    elif (unpacked / "pics").is_dir():
        resolved_pics_dir = (unpacked / "pics").resolve()
    else:
        resolved_pics_dir = None

    pic_count = _count_pic_files(resolved_pics_dir)
    server_cls = _PackHTTPServerV6 if ":" in host else PackHTTPServer

    return server_cls(
        (host, port),
        pack_meta=pack_meta,
        archive_bytes=archive_bytes,
        resolved_pics_dir=resolved_pics_dir,
        pics_dir_explicit=pics_dir_explicit,
        pic_count=pic_count,
        advertise_host=advertise_host,
        quiet=quiet,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Serve a private EDOPro pack and card artwork over HTTP."
    )
    parser.add_argument(
        "--pack-dir",
        type=Path,
        default=ROOT / "build" / "dist",
        help="Path to unpacked pack directory or output directory containing pack/",
    )
    parser.add_argument(
        "--pics-dir",
        type=Path,
        default=None,
        help="Optional directory containing numeric passcode artwork (.png/.jpg/.jpeg)",
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument(
        "--advertise-host",
        default=None,
        help="Hostname or IP advertised in pack.json URLs",
    )
    parser.add_argument(
        "--archive-path",
        type=Path,
        default=None,
        help="Optional prebuilt .tar.gz archive path",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress HTTP request logging to stderr",
    )
    args = parser.parse_args(argv)

    server = create_pack_server(
        pack_dir=args.pack_dir,
        pics_dir=args.pics_dir,
        host=args.host,
        port=args.port,
        advertise_host=args.advertise_host,
        archive_path=args.archive_path,
        quiet=args.quiet,
    )
    print(json.dumps(server.startup_info(), indent=2), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
