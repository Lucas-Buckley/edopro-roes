"""Serverless Friends-Only Private Art Vault sync, invite codes, and blob fetch."""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from pathlib import Path
from typing import Any

from studio.core.crypto_tofu import b64url_to_bytes, bytes_to_b64url
from studio.publish.github_auth import (
    GITHUB_API_BASE,
    HttpFn,
    github_api_headers,
    github_http_json,
    github_http_request,
)

VAULT_INVITE_PREFIX = "EDOPRO-VAULT-"
VAULT_MANIFEST_PATH = "vault-manifest.json"
_ART_SUFFIXES = (".png", ".jpg", ".jpeg")


class ArtVaultError(RuntimeError):
    """Raised when private art vault sync, invite decoding, or fetch fails."""

    def __init__(self, message: str, status: int = 0, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _git_blob_sha1(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _safe_rel_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Art filename must be a non-empty string")
    cleaned = filename.strip().replace("\\", "/")
    if cleaned.startswith("/") or any(ch in cleaned for ch in ("\r", "\n", "\0")):
        raise ValueError(f"Invalid art filename: {filename!r}")
    parts = [p for p in cleaned.split("/") if p]
    if not parts or ".." in parts or "." in parts:
        raise ValueError(f"Unsafe art filename path: {filename!r}")
    return "/".join(parts)


def _ensure_private_vault_repo(
    token: str,
    owner: str,
    vault_repo: str,
    http_fn: HttpFn | None,
) -> dict[str, Any]:
    repo_url = f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(vault_repo)}"
    status, _, payload = github_http_json(
        repo_url,
        method="GET",
        headers=github_api_headers(token),
        http_fn=http_fn,
    )
    if status == 200 and isinstance(payload, dict):
        if payload.get("private") is False:
            raise ArtVaultError(
                f"Vault repository {owner}/{vault_repo} is public; refusing to upload private art",
                status=400,
                payload=payload,
            )
        return payload

    if status != 404:
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise ArtVaultError(
            f"Failed to inspect private vault repo {owner}/{vault_repo} ({status}): {msg}",
            status=status,
            payload=payload,
        )

    create_body = {
        "name": vault_repo,
        "private": True,
        "auto_init": True,
        "description": "EDOPro Custom Studio Private Art Vault",
    }
    c_status, _, c_payload = github_http_json(
        f"{GITHUB_API_BASE}/user/repos",
        method="POST",
        headers=github_api_headers(token),
        json_body=create_body,
        http_fn=http_fn,
    )
    if c_status in (200, 201) and isinstance(c_payload, dict):
        return c_payload

    o_status, _, o_payload = github_http_json(
        f"{GITHUB_API_BASE}/orgs/{urllib.parse.quote(owner)}/repos",
        method="POST",
        headers=github_api_headers(token),
        json_body=create_body,
        http_fn=http_fn,
    )
    if o_status in (200, 201) and isinstance(o_payload, dict):
        return o_payload

    msg = c_payload.get("message") if isinstance(c_payload, dict) else str(c_payload)
    raise ArtVaultError(
        f"Failed to create private vault repo {owner}/{vault_repo} ({c_status}): {msg}",
        status=c_status,
        payload=c_payload,
    )


def _fetch_remote_tree(
    token: str,
    owner: str,
    vault_repo: str,
    branch: str,
    http_fn: HttpFn | None,
) -> dict[str, str]:
    tree_url = (
        f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(vault_repo)}"
        f"/git/trees/{urllib.parse.quote(branch)}?recursive=1"
    )
    status, _, payload = github_http_json(
        tree_url,
        method="GET",
        headers=github_api_headers(token),
        http_fn=http_fn,
    )
    if status in (404, 409):
        return {}
    if status >= 400 or not isinstance(payload, dict):
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise ArtVaultError(f"Failed to fetch remote vault tree ({status}): {msg}", status, payload)

    blobs: dict[str, str] = {}
    for entry in payload.get("tree") or []:
        if not isinstance(entry, dict):
            continue
        path = entry.get("path")
        sha = entry.get("sha")
        etype = entry.get("type", "blob")
        if path and sha and etype == "blob":
            blobs[str(path)] = str(sha)
    return blobs


def _decode_contents_payload(status: int, raw: bytes) -> bytes:
    if status >= 400:
        raise ArtVaultError(f"Failed to fetch vault content ({status})", status=status)
    stripped = raw.lstrip()
    if stripped.startswith(b"{"):
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return raw
        if isinstance(obj, dict) and obj.get("encoding") == "base64" and isinstance(obj.get("content"), str):
            return base64.b64decode(obj["content"].encode("ascii"))
    return raw


def _fetch_remote_manifest(
    token: str,
    owner: str,
    vault_repo: str,
    branch: str,
    http_fn: HttpFn | None,
) -> dict[str, str]:
    url = (
        f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(vault_repo)}"
        f"/contents/{VAULT_MANIFEST_PATH}?ref={urllib.parse.quote(branch)}"
    )
    status, _, raw = github_http_request(
        url,
        method="GET",
        headers=github_api_headers(token, accept="application/vnd.github.raw+json"),
        http_fn=http_fn,
    )
    if status == 404:
        return {}
    if status >= 400:
        return {}
    try:
        decoded = _decode_contents_payload(status, raw)
        obj = json.loads(decoded.decode("utf-8"))
    except Exception:
        return {}
    if isinstance(obj, dict) and isinstance(obj.get("files"), dict):
        return {str(k): str(v) for k, v in obj["files"].items()}
    return {}


def _put_repo_file(
    token: str,
    owner: str,
    vault_repo: str,
    rel_path: str,
    data: bytes,
    branch: str,
    message: str,
    existing_sha: str | None,
    http_fn: HttpFn | None,
) -> dict[str, Any]:
    encoded_path = "/".join(urllib.parse.quote(seg) for seg in rel_path.split("/"))
    url = (
        f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(vault_repo)}"
        f"/contents/{encoded_path}"
    )
    body: dict[str, Any] = {
        "message": message,
        "content": base64.b64encode(data).decode("ascii"),
        "branch": branch,
    }
    if existing_sha:
        body["sha"] = existing_sha

    status, _, payload = github_http_json(
        url,
        method="PUT",
        headers=github_api_headers(token),
        json_body=body,
        http_fn=http_fn,
    )
    if status not in (200, 201):
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise ArtVaultError(f"Failed to upload {rel_path} to vault ({status}): {msg}", status, payload)
    return payload if isinstance(payload, dict) else {}


def create_or_sync_private_vault(
    token: str,
    owner: str,
    vault_repo: str,
    pics_dir: Path | str,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Ensure a private vault repo exists and incrementally upload modified PNG/JPG art."""
    cleaned_token = str(token or "").strip()
    if not cleaned_token:
        raise ArtVaultError("GitHub token is required for private vault sync")
    if not owner or not vault_repo:
        raise ArtVaultError("owner and vault_repo must be non-empty")

    pics_path = Path(pics_dir).resolve()
    if not pics_path.is_dir():
        raise ArtVaultError(f"Artwork directory does not exist: {pics_path}")

    repo_info = _ensure_private_vault_repo(cleaned_token, owner, vault_repo, http_fn)
    branch = str(repo_info.get("default_branch") or "main")

    remote_blobs = _fetch_remote_tree(cleaned_token, owner, vault_repo, branch, http_fn)
    remote_sha256s: dict[str, str] = {}
    if VAULT_MANIFEST_PATH in remote_blobs:
        remote_sha256s = _fetch_remote_manifest(cleaned_token, owner, vault_repo, branch, http_fn)

    local_files = sorted(
        p for p in pics_path.iterdir() if p.is_file() and p.suffix.lower() in _ART_SUFFIXES
    )

    uploaded: list[str] = []
    skipped: list[str] = []
    local_hashes: dict[str, str] = {}

    for pic in local_files:
        rel_path = f"pics/{pic.name}"
        raw = pic.read_bytes()
        sha256_hex = _sha256_bytes(raw)
        local_hashes[rel_path] = sha256_hex

        remote_blob_sha = remote_blobs.get(rel_path)
        manifest_sha256 = remote_sha256s.get(rel_path)
        unchanged_via_manifest = manifest_sha256 == sha256_hex and remote_blob_sha is not None
        unchanged_via_git_blob = remote_blob_sha == _git_blob_sha1(raw)

        if unchanged_via_manifest or unchanged_via_git_blob:
            skipped.append(rel_path)
            continue

        _put_repo_file(
            cleaned_token,
            owner,
            vault_repo,
            rel_path,
            raw,
            branch,
            f"Sync private art {pic.name} ({sha256_hex[:12]})",
            remote_blob_sha,
            http_fn,
        )
        uploaded.append(rel_path)

    if uploaded or (local_hashes and remote_sha256s != local_hashes):
        manifest_bytes = (
            json.dumps({"version": 1, "files": local_hashes}, indent=2, sort_keys=True) + "\n"
        ).encode("utf-8")
        _put_repo_file(
            cleaned_token,
            owner,
            vault_repo,
            VAULT_MANIFEST_PATH,
            manifest_bytes,
            branch,
            "Update private art vault manifest",
            remote_blobs.get(VAULT_MANIFEST_PATH),
            http_fn,
        )

    return {
        "owner": owner,
        "vault_repo": vault_repo,
        "private": True,
        "branch": branch,
        "uploaded": uploaded,
        "skipped": skipped,
        "total_files": len(local_files),
        "hashes": local_hashes,
    }


def encode_vault_invite(
    owner: str,
    vault_repo: str,
    read_token: str | None = None,
    pack_key: str = "",
) -> str:
    """Encode a compact `EDOPRO-VAULT-<base64url>` invite code for 1-click friend access."""
    clean_owner = str(owner or "").strip()
    clean_repo = str(vault_repo or "").strip()
    if not clean_owner or not clean_repo:
        raise ValueError("owner and vault_repo must be non-empty")

    payload: dict[str, Any] = {
        "v": 1,
        "o": clean_owner,
        "r": clean_repo,
    }
    if isinstance(read_token, str) and read_token.strip():
        payload["t"] = read_token.strip()
    if isinstance(pack_key, str) and pack_key.strip():
        payload["p"] = pack_key.strip()

    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return f"{VAULT_INVITE_PREFIX}{bytes_to_b64url(raw)}"


def decode_vault_invite(invite_code: str) -> dict[str, Any]:
    """Decode and validate an `EDOPRO-VAULT-<base64url>` invite code."""
    if not isinstance(invite_code, str):
        raise ValueError("invite_code must be a string")
    stripped = invite_code.strip()
    if not stripped.startswith(VAULT_INVITE_PREFIX):
        raise ValueError(f"Invite code must start with {VAULT_INVITE_PREFIX!r}")

    encoded = stripped[len(VAULT_INVITE_PREFIX) :]
    if not encoded:
        raise ValueError("Invite code payload is empty")

    try:
        raw = b64url_to_bytes(encoded)
        payload = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Malformed vault invite code: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("Vault invite payload must be a JSON object")

    owner = str(payload.get("o", "")).strip()
    vault_repo = str(payload.get("r", "")).strip()
    if not owner or not vault_repo:
        raise ValueError("Vault invite payload missing owner or vault_repo")

    raw_token = payload.get("t")
    read_token = str(raw_token).strip() if isinstance(raw_token, str) and raw_token.strip() else None
    pack_key = str(payload.get("p", "")).strip()

    return {
        "version": int(payload.get("v", 1)),
        "owner": owner,
        "vault_repo": vault_repo,
        "read_token": read_token,
        "pack_key": pack_key,
    }


def fetch_vault_art_file(
    vault_cfg: dict[str, Any],
    filename: str,
    token: str | None = None,
    http_fn: HttpFn | None = None,
) -> bytes:
    """Download a single artwork file from a private GitHub vault or direct HTTPS URL."""
    if not isinstance(vault_cfg, dict):
        raise ValueError("vault_cfg must be a dictionary")

    cfg = dict(vault_cfg)
    if "invite_code" in cfg and ("owner" not in cfg or "vault_repo" not in cfg):
        cfg.update(decode_vault_invite(str(cfg["invite_code"])))

    rel = _safe_rel_filename(filename)
    auth_token = (
        str(token or cfg.get("read_token") or cfg.get("token") or "").strip() or None
    )

    direct_template = cfg.get("url_template")
    direct_base = cfg.get("base_url") or cfg.get("art_base_url")
    if direct_template or direct_base:
        if direct_template:
            url = str(direct_template).format(rel)
        else:
            url = f"{str(direct_base).rstrip('/')}/{rel}"
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme.lower() not in ("https", "http"):
            raise ArtVaultError(f"Unsupported art URL scheme: {parsed.scheme!r}")
        headers: dict[str, str] = {}
        if auth_token:
            headers["Authorization"] = f"Bearer {auth_token}"
        status, _, raw = github_http_request(url, method="GET", headers=headers, http_fn=http_fn)
        if status >= 400:
            raise ArtVaultError(f"Failed to download art from {url} ({status})", status=status)
        return raw

    owner = str(cfg.get("owner", "")).strip()
    vault_repo = str(cfg.get("vault_repo", "")).strip()
    if not owner or not vault_repo:
        raise ArtVaultError("vault_cfg must provide owner/vault_repo or base_url/url_template")

    branch = str(cfg.get("branch", "main")).strip() or "main"
    if "/" not in rel:
        subdir = str(cfg.get("subdir", "pics")).strip("/")
        rel = f"{subdir}/{rel}" if subdir else rel

    encoded_rel = "/".join(urllib.parse.quote(seg) for seg in rel.split("/"))
    api_url = (
        f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(vault_repo)}"
        f"/contents/{encoded_rel}?ref={urllib.parse.quote(branch)}"
    )
    headers = github_api_headers(auth_token, accept="application/vnd.github.raw+json")
    status, _, raw = github_http_request(api_url, method="GET", headers=headers, http_fn=http_fn)
    if status >= 400:
        raise ArtVaultError(
            f"Failed to fetch vault file {owner}/{vault_repo}/{rel} ({status})",
            status=status,
        )
    return _decode_contents_payload(status, raw)
