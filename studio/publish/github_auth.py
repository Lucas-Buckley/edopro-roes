"""GitHub OAuth Device Flow authentication and credential storage (stdlib only)."""

from __future__ import annotations

import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from studio.core.paths import DEFAULT_PROFILE, ensure_safe_profile

DEFAULT_GITHUB_OAUTH_CLIENT_ID = "Ov23liEDOProStudio01"
GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"
KEYCHAIN_SERVICE_NAME = "edopro-custom-studio-github"
_USER_AGENT = "EDOPro-Custom-Studio/1.0"

HttpFn = Callable[..., Any]


class GitHubAuthError(RuntimeError):
    """Raised when GitHub authentication or API lookup fails."""

    def __init__(self, message: str, status: int = 0, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


def _accepts_timeout(fn: Callable[..., Any]) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == "timeout":
            return True
    return False


def github_http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    http_fn: HttpFn | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], bytes]:
    """Execute an HTTP request via an injectable http_fn (defaults to urllib.request.urlopen)."""
    req_headers = {"User-Agent": _USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method.upper())

    fn = http_fn or urllib.request.urlopen
    try:
        resp = fn(req, timeout=timeout) if _accepts_timeout(fn) else fn(req)
    except urllib.error.HTTPError as exc:
        raw_err = exc.read() if hasattr(exc, "read") else b""
        err_headers = dict(getattr(exc, "headers", {}) or {})
        return int(getattr(exc, "code", 500)), err_headers, raw_err
    except urllib.error.URLError as exc:
        raise GitHubAuthError(f"Network error contacting {url}: {exc.reason}") from exc

    if hasattr(resp, "__enter__"):
        with resp as handle:
            status = getattr(handle, "status", None)
            if status is None and callable(getattr(handle, "getcode", None)):
                status = handle.getcode()
            resp_headers = dict(getattr(handle, "headers", {}) or {})
            raw = handle.read()
    else:
        status = getattr(resp, "status", None)
        if status is None and callable(getattr(resp, "getcode", None)):
            status = resp.getcode()
        resp_headers = dict(getattr(resp, "headers", {}) or {})
        raw = resp.read()

    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return int(status or 200), resp_headers, raw


def github_http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    form_body: dict[str, str] | None = None,
    http_fn: HttpFn | None = None,
    timeout: float = 20.0,
) -> tuple[int, dict[str, str], Any]:
    """Execute an HTTP request and decode a JSON response body when present."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    raw_body: bytes | None = None
    if json_body is not None:
        raw_body = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif form_body is not None:
        raw_body = urllib.parse.urlencode(form_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    status, resp_headers, raw = github_http_request(
        url,
        method=method,
        headers=req_headers,
        body=raw_body,
        http_fn=http_fn,
        timeout=timeout,
    )
    if not raw:
        return status, resp_headers, {}
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return status, resp_headers, {"raw_text": raw.decode("utf-8", errors="replace"), "parse_error": str(exc)}
    return status, resp_headers, parsed


def github_api_headers(token: str | None = None, accept: str = "application/vnd.github+json") -> dict[str, str]:
    """Build standard GitHub REST API headers."""
    headers = {
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": _USER_AGENT,
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def get_oauth_client_id(
    explicit_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> str:
    """Resolve the OAuth Device Flow client ID from arg, env, settings, or default."""
    if isinstance(explicit_id, str) and explicit_id.strip():
        return explicit_id.strip()
    for env_key in ("EDOPRO_STUDIO_GITHUB_CLIENT_ID", "GITHUB_OAUTH_CLIENT_ID"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    if isinstance(settings, dict):
        cfg_val = str(settings.get("github_oauth_client_id", "")).strip()
        if cfg_val:
            return cfg_val
    return DEFAULT_GITHUB_OAUTH_CLIENT_ID


def get_gh_cli_token(
    timeout: float = 5.0,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str | None:
    """Return an active token from the `gh auth token` CLI if installed and signed in."""
    if runner_fn is None and shutil.which("gh") is None:
        return None
    run = runner_fn or subprocess.run
    try:
        proc = run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode == 0:
        tok = (proc.stdout or "").strip()
        if tok:
            return tok
    return None


def _token_store_path(profile_dir: Path | str | None) -> Path:
    base = ensure_safe_profile(profile_dir) if profile_dir is not None else DEFAULT_PROFILE
    return base / "config" / "github_token.json"


def _atomic_write_token_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _can_use_macos_keychain(profile_dir: Path | str | None, use_keychain: bool | None) -> bool:
    if use_keychain is False:
        return False
    if use_keychain is True:
        return sys.platform == "darwin" and shutil.which("security") is not None
    # When an explicit profile_dir is passed without use_keychain=True, keep
    # credentials isolated to the profile's mode-0600 store.
    if profile_dir is not None:
        return False
    return sys.platform == "darwin" and shutil.which("security") is not None


def save_github_token(
    token: str,
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str:
    """Persist a GitHub token in macOS Keychain (when active) or mode-0600 JSON store."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise ValueError("GitHub token must be non-empty")

    if _can_use_macos_keychain(profile_dir, use_keychain) or (
        use_keychain is True and runner_fn is not None
    ):
        run = runner_fn or subprocess.run
        try:
            proc = run(
                [
                    "security",
                    "add-generic-password",
                    "-U",
                    "-s",
                    KEYCHAIN_SERVICE_NAME,
                    "-a",
                    account,
                    "-w",
                    cleaned,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                return f"keychain:{KEYCHAIN_SERVICE_NAME}/{account}"
        except (OSError, subprocess.SubprocessError):
            pass

    store_path = _token_store_path(profile_dir)
    existing: dict[str, Any] = {}
    if store_path.is_file():
        try:
            loaded = json.loads(store_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}

    accounts = dict(existing.get("accounts") or {})
    accounts[account] = {
        "token": cleaned,
        "updated_at": int(time.time()),
    }
    _atomic_write_token_json(store_path, {"version": 1, "accounts": accounts})
    return str(store_path)


def load_github_token(
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str | None:
    """Load a persisted GitHub token from macOS Keychain or mode-0600 JSON store."""
    if _can_use_macos_keychain(profile_dir, use_keychain) or (
        use_keychain is True and runner_fn is not None
    ):
        run = runner_fn or subprocess.run
        try:
            proc = run(
                [
                    "security",
                    "find-generic-password",
                    "-s",
                    KEYCHAIN_SERVICE_NAME,
                    "-a",
                    account,
                    "-w",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                tok = (proc.stdout or "").strip()
                if tok:
                    return tok
        except (OSError, subprocess.SubprocessError):
            pass

    store_path = _token_store_path(profile_dir)
    if not store_path.is_file():
        return None
    try:
        data = json.loads(store_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    entry = (data.get("accounts") or {}).get(account)
    if isinstance(entry, dict):
        tok = str(entry.get("token", "")).strip()
        return tok or None
    return None


def clear_github_token(
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> bool:
    """Delete a persisted GitHub token from Keychain and/or mode-0600 JSON store."""
    removed = False
    if _can_use_macos_keychain(profile_dir, use_keychain) or (
        use_keychain is True and runner_fn is not None
    ):
        run = runner_fn or subprocess.run
        try:
            proc = run(
                [
                    "security",
                    "delete-generic-password",
                    "-s",
                    KEYCHAIN_SERVICE_NAME,
                    "-a",
                    account,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                removed = True
        except (OSError, subprocess.SubprocessError):
            pass

    store_path = _token_store_path(profile_dir)
    if store_path.is_file():
        try:
            data = json.loads(store_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            store_path.unlink(missing_ok=True)
            return True
        accounts = dict(data.get("accounts") or {}) if isinstance(data, dict) else {}
        if account in accounts:
            del accounts[account]
            removed = True
            if accounts:
                _atomic_write_token_json(store_path, {"version": 1, "accounts": accounts})
            else:
                store_path.unlink(missing_ok=True)
    return removed


def resolve_github_token(
    profile_dir: Path | str | None = None,
    explicit_token: str | None = None,
    *,
    account: str = "github-oauth",
    use_gh_cli: bool = True,
) -> str | None:
    """Resolve a GitHub token from explicit arg, env, credential store, or `gh auth token`."""
    if isinstance(explicit_token, str) and explicit_token.strip():
        return explicit_token.strip()
    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val
    stored = load_github_token(profile_dir=profile_dir, account=account)
    if stored:
        return stored
    if use_gh_cli:
        return get_gh_cli_token()
    return None


def start_device_flow(
    client_id: str | None = None,
    scopes: str = "repo",
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Initiate GitHub OAuth Device Flow (`POST /login/device/code`)."""
    cid = get_oauth_client_id(client_id)
    status, _, payload = github_http_json(
        GITHUB_DEVICE_CODE_URL,
        method="POST",
        form_body={"client_id": cid, "scope": scopes},
        http_fn=http_fn,
    )
    if status >= 400 or not isinstance(payload, dict) or payload.get("error"):
        err_msg = (
            payload.get("error_description") or payload.get("error")
            if isinstance(payload, dict)
            else str(payload)
        )
        raise GitHubAuthError(
            f"GitHub device flow start failed ({status}): {err_msg}",
            status=status,
            payload=payload,
        )

    required = ("device_code", "user_code", "verification_uri")
    missing = [key for key in required if not payload.get(key)]
    if missing:
        raise GitHubAuthError(
            f"GitHub device flow response missing fields: {', '.join(missing)}",
            status=status,
            payload=payload,
        )

    result: dict[str, Any] = {
        "client_id": cid,
        "device_code": str(payload["device_code"]),
        "user_code": str(payload["user_code"]),
        "verification_uri": str(payload["verification_uri"]),
        "expires_in": int(payload.get("expires_in", 900)),
        "interval": int(payload.get("interval", 5)),
    }
    if payload.get("verification_uri_complete"):
        result["verification_uri_complete"] = str(payload["verification_uri_complete"])
    return result


def get_authenticated_user(token: str, http_fn: HttpFn | None = None) -> dict[str, Any]:
    """Fetch authenticated GitHub user profile (`login`, `name`, `id`)."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise GitHubAuthError("GitHub token is required")

    status, _, payload = github_http_json(
        f"{GITHUB_API_BASE}/user",
        method="GET",
        headers=github_api_headers(cleaned),
        http_fn=http_fn,
    )
    if status >= 400 or not isinstance(payload, dict) or not payload.get("login"):
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise GitHubAuthError(
            f"Failed to fetch authenticated GitHub user ({status}): {msg}",
            status=status,
            payload=payload,
        )

    return {
        "login": str(payload["login"]),
        "name": payload.get("name") or str(payload["login"]),
        "id": int(payload.get("id", 0)),
        "html_url": str(payload.get("html_url", "")),
        "avatar_url": str(payload.get("avatar_url", "")),
    }


def poll_device_flow(
    client_id: str | None,
    device_code: str,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Poll GitHub OAuth Device Flow access token endpoint once."""
    cid = get_oauth_client_id(client_id)
    if not device_code:
        raise ValueError("device_code must be non-empty")

    status, _, payload = github_http_json(
        GITHUB_ACCESS_TOKEN_URL,
        method="POST",
        form_body={
            "client_id": cid,
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
        http_fn=http_fn,
    )
    if not isinstance(payload, dict):
        return {"status": "error", "error": "invalid_response", "http_status": status}

    token = payload.get("access_token")
    if isinstance(token, str) and token.strip():
        cleaned = token.strip()
        user_info: dict[str, Any] | None = None
        try:
            user_info = get_authenticated_user(cleaned, http_fn=http_fn)
        except Exception:
            user_info = None
        return {
            "status": "authorized",
            "token": cleaned,
            "token_type": str(payload.get("token_type", "bearer")),
            "scope": str(payload.get("scope", "")),
            "user": user_info,
        }

    err = str(payload.get("error", "")).strip()
    if err == "authorization_pending":
        return {"status": "pending", "error": err}
    if err == "slow_down":
        out: dict[str, Any] = {"status": "pending", "error": err, "slow_down": True}
        if "interval" in payload:
            out["interval"] = int(payload["interval"])
        return out
    if err == "expired_token":
        return {
            "status": "expired",
            "error": err,
            "error_description": str(payload.get("error_description", "")),
        }

    return {
        "status": "error",
        "error": err or f"http_{status}",
        "error_description": str(payload.get("error_description", "")),
        "http_status": status,
    }
