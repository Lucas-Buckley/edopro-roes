"""Dual GitHub authentication (OAuth App Device Flow, GitHub App Device Flow, PAT, and gh CLI)."""

from __future__ import annotations

import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Iterable

from studio.core.http_client import http_request
from studio.core.paths import DEFAULT_PROFILE, ensure_safe_profile

AUTH_MODE_OAUTH_APP = "oauth_app"
AUTH_MODE_GITHUB_APP = "github_app"
AUTH_MODE_PAT = "pat"
AUTH_MODE_GH_CLI = "gh_cli"

VALID_AUTH_MODES: tuple[str, ...] = (
    AUTH_MODE_OAUTH_APP,
    AUTH_MODE_GITHUB_APP,
    AUTH_MODE_PAT,
    AUTH_MODE_GH_CLI,
)
DEFAULT_AUTH_MODE = AUTH_MODE_OAUTH_APP

AUTH_MODE_LABELS: dict[str, str] = {
    AUTH_MODE_OAUTH_APP: "OAuth App Device Flow",
    AUTH_MODE_GITHUB_APP: "GitHub App (Per-Repo Scope)",
    AUTH_MODE_PAT: "Personal Access Token (PAT)",
    AUTH_MODE_GH_CLI: "GitHub CLI (gh)",
}

_AUTH_MODE_ALIASES: dict[str, str] = {
    "oauth": AUTH_MODE_OAUTH_APP,
    "oauth_app": AUTH_MODE_OAUTH_APP,
    "oauth-app": AUTH_MODE_OAUTH_APP,
    "device_flow": AUTH_MODE_OAUTH_APP,
    "github_app": AUTH_MODE_GITHUB_APP,
    "github-app": AUTH_MODE_GITHUB_APP,
    "app": AUTH_MODE_GITHUB_APP,
    "pat": AUTH_MODE_PAT,
    "personal_access_token": AUTH_MODE_PAT,
    "token": AUTH_MODE_PAT,
    "gh_cli": AUTH_MODE_GH_CLI,
    "gh-cli": AUTH_MODE_GH_CLI,
    "gh": AUTH_MODE_GH_CLI,
}

DEFAULT_GITHUB_OAUTH_CLIENT_ID = "Ov23liEDOProStudio01"
DEFAULT_OAUTH_CLIENT_ID = DEFAULT_GITHUB_OAUTH_CLIENT_ID
DEFAULT_GITHUB_APP_CLIENT_ID = ""
DEFAULT_GITHUB_APP_SLUG = ""

_OAUTH_ENV_KEYS: tuple[str, ...] = ("EDOPRO_STUDIO_GITHUB_CLIENT_ID", "GITHUB_OAUTH_CLIENT_ID")
_GITHUB_APP_ENV_KEYS: tuple[str, ...] = ("EDOPRO_STUDIO_GITHUB_APP_CLIENT_ID", "GITHUB_APP_CLIENT_ID")
_GITHUB_APP_SLUG_ENV_KEYS: tuple[str, ...] = ("EDOPRO_STUDIO_GITHUB_APP_SLUG", "GITHUB_APP_SLUG")

GITHUB_DEVICE_CODE_URL = "https://github.com/login/device/code"
GITHUB_ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_BASE = "https://api.github.com"
GITHUB_WEB_BASE = "https://github.com"
KEYCHAIN_SERVICE_NAME = "edopro-custom-studio-github"
_USER_AGENT = "EDOPro-Custom-Studio/1.0"
_APP_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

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
    """Execute an HTTP request via an injectable http_fn (defaults to studio.core.http_client.http_request)."""
    req_headers = {"User-Agent": _USER_AGENT}
    if headers:
        req_headers.update(headers)

    if http_fn is None:
        try:
            resp = http_request(
                url,
                method=method.upper(),
                headers=req_headers,
                body=body,
                timeout=timeout,
            )
        except urllib.error.HTTPError as exc:
            raw_err = exc.read() if hasattr(exc, "read") else b""
            err_headers = dict(getattr(exc, "headers", {}) or {})
            return int(getattr(exc, "code", 500)), err_headers, raw_err
        except urllib.error.URLError as exc:
            raise GitHubAuthError(f"Network error contacting {url}: {exc.reason}") from exc
        return int(resp.status), dict(resp.headers), bytes(resp.body)

    req = urllib.request.Request(url, data=body, headers=req_headers, method=method.upper())

    try:
        resp = http_fn(req, timeout=timeout) if _accepts_timeout(http_fn) else http_fn(req)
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


def normalize_auth_mode(mode: str | None, *, default: str = AUTH_MODE_OAUTH_APP) -> str:
    """Normalize a GitHub authentication mode string to one of VALID_AUTH_MODES."""
    if mode is None:
        return default
    cleaned = str(mode).strip().lower()
    if not cleaned:
        return default
    resolved = _AUTH_MODE_ALIASES.get(cleaned)
    if resolved is None:
        raise ValueError(f"Unsupported GitHub auth mode: {mode!r}")
    return resolved


def _lookup_setting(settings: dict[str, Any] | None, keys: tuple[str, ...]) -> str:
    if not isinstance(settings, dict):
        return ""
    containers: list[dict[str, Any]] = [settings]
    for section in ("github", "publish"):
        nested = settings.get(section)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in keys:
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""


def _lookup_env(keys: tuple[str, ...]) -> str:
    for key in keys:
        val = os.environ.get(key, "").strip()
        if val:
            return val
    return ""


def inspect_client_id(
    mode: str = AUTH_MODE_OAUTH_APP,
    explicit_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve a Client ID for the given auth mode and report its configuration status."""
    norm_mode = normalize_auth_mode(mode)
    if norm_mode == AUTH_MODE_OAUTH_APP:
        env_keys = _OAUTH_ENV_KEYS
        setting_keys = ("github_oauth_client_id", "oauth_client_id")
        default_val = DEFAULT_OAUTH_CLIENT_ID
    elif norm_mode == AUTH_MODE_GITHUB_APP:
        env_keys = _GITHUB_APP_ENV_KEYS
        setting_keys = ("github_app_client_id",)
        default_val = DEFAULT_GITHUB_APP_CLIENT_ID
    else:
        return {
            "auth_mode": norm_mode,
            "client_id": "",
            "configured": True,
            "needs_setting": False,
            "source": "not_applicable",
            "env_vars": (),
            "settings_keys": (),
        }

    client_id = ""
    source = "unset"
    if isinstance(explicit_id, str) and explicit_id.strip():
        client_id = explicit_id.strip()
        source = "explicit"
    else:
        env_val = _lookup_env(env_keys)
        if env_val:
            client_id = env_val
            source = "env"
        else:
            cfg_val = _lookup_setting(settings, setting_keys)
            if cfg_val:
                client_id = cfg_val
                source = "settings"
            elif isinstance(default_val, str) and default_val.strip():
                client_id = default_val.strip()
                source = "default"

    return {
        "auth_mode": norm_mode,
        "client_id": client_id,
        "configured": bool(client_id),
        "needs_setting": not bool(client_id),
        "source": source,
        "env_vars": env_keys,
        "settings_keys": setting_keys,
    }


def resolve_client_id(
    mode: str = AUTH_MODE_OAUTH_APP,
    explicit_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> str:
    """Resolve the Device Flow Client ID for OAuth App or GitHub App from arg, env, settings, or default."""
    return str(inspect_client_id(mode, explicit_id=explicit_id, settings=settings)["client_id"])


def get_oauth_client_id(
    explicit_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> str:
    """Resolve the OAuth Device Flow client ID from arg, env, settings, or default."""
    return resolve_client_id(AUTH_MODE_OAUTH_APP, explicit_id=explicit_id, settings=settings)


def get_github_app_client_id(
    explicit_id: str | None = None,
    settings: dict[str, Any] | None = None,
) -> str:
    """Resolve the GitHub App Device Flow client ID from arg, env, settings, or default."""
    return resolve_client_id(AUTH_MODE_GITHUB_APP, explicit_id=explicit_id, settings=settings)


def classify_github_token(token: str | None) -> dict[str, str]:
    """Classify a GitHub token by prefix into token_kind and suggested auth_mode."""
    cleaned = str(token or "").strip()
    if cleaned.startswith("github_pat_"):
        return {"token_kind": "fine_grained_pat", "auth_mode": AUTH_MODE_PAT}
    if cleaned.startswith("ghp_"):
        return {"token_kind": "classic_pat", "auth_mode": AUTH_MODE_PAT}
    if cleaned.startswith("gho_"):
        return {"token_kind": "oauth_token", "auth_mode": AUTH_MODE_OAUTH_APP}
    if cleaned.startswith("ghu_"):
        return {"token_kind": "github_app_user_token", "auth_mode": AUTH_MODE_GITHUB_APP}
    if cleaned.startswith("ghs_"):
        return {"token_kind": "github_app_installation_token", "auth_mode": AUTH_MODE_GITHUB_APP}
    if cleaned.startswith("ghr_"):
        return {"token_kind": "github_app_refresh_token", "auth_mode": AUTH_MODE_GITHUB_APP}
    if cleaned:
        return {"token_kind": "pat_or_token", "auth_mode": AUTH_MODE_PAT}
    return {"token_kind": "unknown", "auth_mode": AUTH_MODE_OAUTH_APP}


def _header_case_insensitive(headers: dict[str, str], name: str) -> str:
    target = name.lower()
    for k, v in headers.items():
        if str(k).lower() == target:
            return str(v)
    return ""


def validate_pat(token: str, *, http_fn: HttpFn | None = None) -> dict[str, Any]:
    """Validate a classic or fine-grained GitHub PAT against `/user` and inspect granted scopes."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise GitHubAuthError("GitHub PAT must be non-empty")

    status, resp_headers, payload = github_http_json(
        f"{GITHUB_API_BASE}/user",
        method="GET",
        headers=github_api_headers(cleaned),
        http_fn=http_fn,
    )
    if status >= 400 or not isinstance(payload, dict) or not payload.get("login"):
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise GitHubAuthError(
            f"GitHub PAT validation failed ({status}): {msg}",
            status=status,
            payload=payload,
        )

    raw_scopes = _header_case_insensitive(resp_headers, "X-OAuth-Scopes")
    scopes = [s.strip() for s in raw_scopes.split(",") if s.strip()] if raw_scopes else []
    classified = classify_github_token(cleaned)
    user_info = {
        "login": str(payload["login"]),
        "name": payload.get("name") or str(payload["login"]),
        "id": int(payload.get("id", 0)),
        "html_url": str(payload.get("html_url", "")),
        "avatar_url": str(payload.get("avatar_url", "")),
    }
    return {
        "valid": True,
        "auth_mode": AUTH_MODE_PAT,
        "token_kind": classified["token_kind"],
        "scopes": scopes,
        "user": user_info,
    }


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


def _read_token_store(store_path: Path) -> dict[str, Any]:
    if not store_path.is_file():
        return {}
    try:
        loaded = json.loads(store_path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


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


def _normalize_granted_repos(granted_repos: Iterable[str] | None) -> list[str] | None:
    if granted_repos is None:
        return None
    if isinstance(granted_repos, str):
        items: Iterable[str] = [granted_repos]
    else:
        items = granted_repos
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        repo = str(item or "").strip()
        if repo and repo not in seen:
            seen.add(repo)
            cleaned.append(repo)
    return cleaned


def _normalize_user_info(user: dict[str, Any] | str | None) -> dict[str, Any] | None:
    if user is None:
        return None
    if isinstance(user, str):
        login = user.strip()
        return {"login": login} if login else None
    if isinstance(user, dict):
        out: dict[str, Any] = {}
        for key in ("login", "name", "id", "html_url", "avatar_url"):
            if key in user and user[key] is not None:
                out[key] = user[key]
        return out or None
    return None


def _keychain_label_for_mode(auth_mode: str, token_kind: str) -> str:
    mode_label = AUTH_MODE_LABELS.get(auth_mode, "GitHub")
    if auth_mode == AUTH_MODE_PAT and token_kind == "fine_grained_pat":
        mode_label = "Fine-Grained Personal Access Token"
    elif auth_mode == AUTH_MODE_PAT and token_kind == "classic_pat":
        mode_label = "Classic Personal Access Token"
    return f"EDOPro Custom Studio ({mode_label})"


def save_github_token(
    token: str,
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    auth_mode: str | None = None,
    granted_repos: Iterable[str] | None = None,
    user: dict[str, Any] | str | None = None,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str:
    """Persist a GitHub token and auth metadata in macOS Keychain or mode-0600 JSON store."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise ValueError("GitHub token must be non-empty")

    classified = classify_github_token(cleaned)
    eff_mode = normalize_auth_mode(auth_mode) if auth_mode is not None else classified["auth_mode"]
    token_kind = classified["token_kind"]
    auth_label = AUTH_MODE_LABELS.get(eff_mode, eff_mode)
    norm_repos = _normalize_granted_repos(granted_repos)
    norm_user = _normalize_user_info(user)
    now_ts = int(time.time())

    entry: dict[str, Any] = {
        "auth_mode": eff_mode,
        "auth_label": auth_label,
        "token_kind": token_kind,
        "updated_at": now_ts,
    }
    if norm_repos is not None:
        entry["granted_repos"] = norm_repos
    if norm_user is not None:
        entry["user"] = norm_user

    stored_location: str | None = None
    if _can_use_macos_keychain(profile_dir, use_keychain) or (
        use_keychain is True and runner_fn is not None
    ):
        run = runner_fn or subprocess.run
        kc_label = _keychain_label_for_mode(eff_mode, token_kind)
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
                    "-l",
                    kc_label,
                    "-w",
                    cleaned,
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode == 0:
                entry["storage"] = "keychain"
                stored_location = f"keychain:{KEYCHAIN_SERVICE_NAME}/{account}"
        except (OSError, subprocess.SubprocessError):
            pass

    store_path = _token_store_path(profile_dir)
    existing = _read_token_store(store_path)
    accounts = dict(existing.get("accounts") or {})
    if stored_location is None:
        entry["storage"] = "file"
        entry["token"] = cleaned
        stored_location = str(store_path)
    accounts[account] = entry
    _atomic_write_token_json(store_path, {"version": 1, "accounts": accounts})
    return stored_location


def save_pat_token(
    token: str,
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    validate: bool = True,
    granted_repos: Iterable[str] | None = None,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Validate (by default) and persist a GitHub Personal Access Token."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise ValueError("GitHub token must be non-empty")

    validation: dict[str, Any] | None = None
    user_info: dict[str, Any] | None = None
    if validate:
        validation = validate_pat(cleaned, http_fn=http_fn)
        user_info = validation["user"]

    location = save_github_token(
        cleaned,
        profile_dir=profile_dir,
        account=account,
        auth_mode=AUTH_MODE_PAT,
        granted_repos=granted_repos,
        user=user_info,
        use_keychain=use_keychain,
        runner_fn=runner_fn,
    )
    classified = classify_github_token(cleaned)
    return {
        "authenticated": True,
        "auth_mode": AUTH_MODE_PAT,
        "auth_label": AUTH_MODE_LABELS[AUTH_MODE_PAT],
        "token_kind": (validation or classified)["token_kind"],
        "scopes": validation["scopes"] if validation else [],
        "user": user_info,
        "token_store": location,
    }


def _read_keychain_token(
    account: str,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str | None:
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
    return None


def load_github_token_record(
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any] | None:
    """Load the persisted GitHub token along with auth_mode, granted_repos, and user metadata."""
    token: str | None = None
    storage: str | None = None
    if _can_use_macos_keychain(profile_dir, use_keychain) or (
        use_keychain is True and runner_fn is not None
    ):
        token = _read_keychain_token(account, runner_fn=runner_fn)
        if token:
            storage = "keychain"

    store_path = _token_store_path(profile_dir)
    data = _read_token_store(store_path)
    entry = (data.get("accounts") or {}).get(account)
    entry_dict = entry if isinstance(entry, dict) else {}

    if not token and entry_dict:
        raw_tok = str(entry_dict.get("token", "")).strip()
        if raw_tok:
            token = raw_tok
            storage = str(entry_dict.get("storage") or "file")

    if not token:
        return None

    classified = classify_github_token(token)
    raw_mode = entry_dict.get("auth_mode")
    try:
        auth_mode = normalize_auth_mode(raw_mode) if raw_mode else classified["auth_mode"]
    except ValueError:
        auth_mode = classified["auth_mode"]

    record: dict[str, Any] = {
        "account": account,
        "token": token,
        "auth_mode": auth_mode,
        "auth_label": str(entry_dict.get("auth_label") or AUTH_MODE_LABELS.get(auth_mode, auth_mode)),
        "token_kind": str(entry_dict.get("token_kind") or classified["token_kind"]),
        "storage": storage or str(entry_dict.get("storage") or "file"),
        "updated_at": entry_dict.get("updated_at"),
    }
    if "granted_repos" in entry_dict and entry_dict["granted_repos"] is not None:
        record["granted_repos"] = _normalize_granted_repos(entry_dict["granted_repos"])
    if isinstance(entry_dict.get("user"), dict):
        record["user"] = dict(entry_dict["user"])
    return record


def load_github_token(
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str | None:
    """Load a persisted GitHub token from macOS Keychain or mode-0600 JSON store."""
    record = load_github_token_record(
        profile_dir=profile_dir,
        account=account,
        use_keychain=use_keychain,
        runner_fn=runner_fn,
    )
    return str(record["token"]) if record and record.get("token") else None


def clear_github_token(
    profile_dir: Path | str | None = None,
    account: str = "github-oauth",
    *,
    use_keychain: bool | None = None,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> bool:
    """Delete a persisted GitHub token and its metadata from Keychain and/or JSON store."""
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


def resolve_github_auth(
    profile_dir: Path | str | None = None,
    explicit_token: str | None = None,
    *,
    account: str = "github-oauth",
    use_gh_cli: bool = True,
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Resolve an active GitHub token plus its auth_mode, source, and metadata."""
    if isinstance(explicit_token, str) and explicit_token.strip():
        cleaned = explicit_token.strip()
        classified = classify_github_token(cleaned)
        return {
            "authenticated": True,
            "token": cleaned,
            "auth_mode": classified["auth_mode"],
            "token_kind": classified["token_kind"],
            "source": "explicit",
            "granted_repos": None,
            "user": None,
        }

    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            classified = classify_github_token(val)
            return {
                "authenticated": True,
                "token": val,
                "auth_mode": classified["auth_mode"],
                "token_kind": classified["token_kind"],
                "source": f"env:{env_key}",
                "granted_repos": None,
                "user": None,
            }

    record = load_github_token_record(
        profile_dir=profile_dir, account=account, runner_fn=runner_fn
    )
    if record and record.get("token"):
        return {
            "authenticated": True,
            "token": record["token"],
            "auth_mode": record["auth_mode"],
            "token_kind": record["token_kind"],
            "source": f"store:{record['storage']}",
            "granted_repos": record.get("granted_repos"),
            "user": record.get("user"),
        }

    if use_gh_cli:
        gh_tok = get_gh_cli_token(runner_fn=runner_fn)
        if gh_tok:
            classified = classify_github_token(gh_tok)
            return {
                "authenticated": True,
                "token": gh_tok,
                "auth_mode": AUTH_MODE_GH_CLI,
                "token_kind": classified["token_kind"],
                "source": "gh_cli",
                "granted_repos": None,
                "user": None,
            }

    return {
        "authenticated": False,
        "token": None,
        "auth_mode": None,
        "token_kind": None,
        "source": None,
        "granted_repos": None,
        "user": None,
    }


def resolve_github_token(
    profile_dir: Path | str | None = None,
    explicit_token: str | None = None,
    *,
    account: str = "github-oauth",
    use_gh_cli: bool = True,
) -> str | None:
    """Resolve a GitHub token from explicit arg, env, credential store, or `gh auth token`."""
    resolved = resolve_github_auth(
        profile_dir=profile_dir,
        explicit_token=explicit_token,
        account=account,
        use_gh_cli=use_gh_cli,
    )
    tok = resolved.get("token")
    return str(tok) if tok else None


def get_github_app_install_url(
    app_slug_or_url: str | None = None,
    *,
    settings: dict[str, Any] | None = None,
) -> str:
    """Build the GitHub App installation URL from an app slug, apps URL, or settings/env."""
    raw = str(app_slug_or_url or "").strip()
    if not raw:
        raw = _lookup_env(_GITHUB_APP_SLUG_ENV_KEYS) or _lookup_setting(
            settings, ("github_app_install_url", "github_app_slug")
        ) or DEFAULT_GITHUB_APP_SLUG
    if not raw:
        raise ValueError("GitHub App slug or URL must be non-empty")

    if raw.startswith("http://") or raw.startswith("https://"):
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
            raise ValueError(f"GitHub App URL must target https://github.com, got: {raw!r}")
        path = parsed.path.rstrip("/")
        if "/installations/" in path:
            base = f"https://github.com{path}"
            return f"{base}?{parsed.query}" if parsed.query else base
        if not path.startswith("/apps/"):
            raise ValueError(f"GitHub App URL path must start with /apps/, got: {raw!r}")
        slug = path[len("/apps/") :].strip("/")
    else:
        slug = raw.strip("/")
        if slug.startswith("apps/"):
            slug = slug[len("apps/") :].strip("/")

    if not slug or not _APP_SLUG_RE.match(slug):
        raise ValueError(f"Invalid GitHub App slug: {slug!r}")
    return f"{GITHUB_WEB_BASE}/apps/{slug}/installations/new"


def get_auth_capabilities(
    profile_dir: Path | str | None = None,
    settings: dict[str, Any] | None = None,
    *,
    account: str = "github-oauth",
    runner_fn: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> dict[str, Any]:
    """Return available GitHub auth modes, client ID configuration state, and active session status."""
    oauth_info = inspect_client_id(AUTH_MODE_OAUTH_APP, settings=settings)
    app_info = inspect_client_id(AUTH_MODE_GITHUB_APP, settings=settings)

    app_install_url: str | None = None
    try:
        app_install_url = get_github_app_install_url(settings=settings)
    except ValueError:
        app_install_url = None

    gh_installed = runner_fn is not None or shutil.which("gh") is not None
    gh_token = get_gh_cli_token(timeout=2.0, runner_fn=runner_fn) if gh_installed else None
    gh_authenticated = bool(gh_token)

    oauth_method: dict[str, Any] = {
        "mode": AUTH_MODE_OAUTH_APP,
        "label": AUTH_MODE_LABELS[AUTH_MODE_OAUTH_APP],
        "badge": "Recommended / Default",
        "description": "1-click sign-in and repository creation via OAuth Device Flow (scope=repo).",
        "recommended": True,
        "default": True,
        "flow": "device_flow",
        "scopes": "repo",
        "can_create_repos": True,
        "repo_scope": "all_user_repos",
        "client_id": oauth_info["client_id"],
        "client_id_configured": oauth_info["configured"],
        "needs_client_id": oauth_info["needs_setting"],
        "client_id_source": oauth_info["source"],
        "env_vars": list(oauth_info["env_vars"]),
        "settings_key": "github_oauth_client_id",
        "available": oauth_info["configured"],
        "status": "ready" if oauth_info["configured"] else "needs_client_id",
    }

    github_app_method: dict[str, Any] = {
        "mode": AUTH_MODE_GITHUB_APP,
        "label": AUTH_MODE_LABELS[AUTH_MODE_GITHUB_APP],
        "badge": "Per-Repo Scope",
        "description": "Fine-grained per-repository installation permissions via GitHub App Device Flow.",
        "recommended": False,
        "default": False,
        "flow": "device_flow",
        "scopes": "",
        "can_create_repos": False,
        "repo_scope": "per_repo_installation",
        "client_id": app_info["client_id"],
        "client_id_configured": app_info["configured"],
        "needs_client_id": app_info["needs_setting"],
        "client_id_source": app_info["source"],
        "env_vars": list(app_info["env_vars"]),
        "settings_key": "github_app_client_id",
        "install_url": app_install_url,
        "available": app_info["configured"],
        "status": "ready" if app_info["configured"] else "needs_client_id",
    }

    pat_method: dict[str, Any] = {
        "mode": AUTH_MODE_PAT,
        "label": AUTH_MODE_LABELS[AUTH_MODE_PAT],
        "badge": "Manual Token",
        "description": "Validate and store a fine-grained or classic GitHub Personal Access Token.",
        "recommended": False,
        "default": False,
        "flow": "pat",
        "can_create_repos": True,
        "repo_scope": "token_configured",
        "client_id_configured": True,
        "needs_client_id": False,
        "env_vars": ["GITHUB_TOKEN", "GH_TOKEN"],
        "available": True,
        "status": "ready",
    }

    gh_cli_method: dict[str, Any] = {
        "mode": AUTH_MODE_GH_CLI,
        "label": AUTH_MODE_LABELS[AUTH_MODE_GH_CLI],
        "badge": "Developer Fallback",
        "description": "Automatic fallback using an active `gh auth token` CLI session.",
        "recommended": False,
        "default": False,
        "flow": "gh_cli",
        "can_create_repos": True,
        "repo_scope": "gh_cli_session",
        "cli_installed": gh_installed,
        "authenticated": gh_authenticated,
        "client_id_configured": True,
        "needs_client_id": False,
        "available": gh_installed and gh_authenticated,
        "status": (
            "ready"
            if (gh_installed and gh_authenticated)
            else ("not_signed_in" if gh_installed else "cli_not_installed")
        ),
    }

    active = resolve_github_auth(
        profile_dir=profile_dir,
        account=account,
        use_gh_cli=True,
        runner_fn=runner_fn,
    )
    active_summary = {
        "authenticated": bool(active["authenticated"]),
        "auth_mode": active["auth_mode"],
        "token_kind": active["token_kind"],
        "source": active["source"],
        "granted_repos": active["granted_repos"],
        "user": active["user"],
    }

    methods = [oauth_method, github_app_method, pat_method, gh_cli_method]
    modes = {m["mode"]: m for m in methods}
    return {
        "default_mode": DEFAULT_AUTH_MODE,
        "recommended_mode": AUTH_MODE_OAUTH_APP,
        "active_auth": active_summary,
        "methods": methods,
        "modes": modes,
    }


def start_device_flow(
    client_id: str | None = None,
    scopes: str = "repo",
    http_fn: HttpFn | None = None,
    *,
    auth_mode: str = AUTH_MODE_OAUTH_APP,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Initiate GitHub Device Flow (`POST /login/device/code`) for OAuth App or GitHub App."""
    mode = normalize_auth_mode(auth_mode)
    if mode not in (AUTH_MODE_OAUTH_APP, AUTH_MODE_GITHUB_APP):
        raise GitHubAuthError(f"Device flow is not supported for auth_mode={mode!r}")

    cid = resolve_client_id(mode, explicit_id=client_id, settings=settings)
    if not cid:
        raise GitHubAuthError(
            f"GitHub Client ID is not configured for {AUTH_MODE_LABELS.get(mode, mode)}"
        )

    form_body: dict[str, str] = {"client_id": cid}
    if mode == AUTH_MODE_OAUTH_APP and scopes:
        form_body["scope"] = scopes

    status, _, payload = github_http_json(
        GITHUB_DEVICE_CODE_URL,
        method="POST",
        form_body=form_body,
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
        "auth_mode": mode,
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
    *,
    auth_mode: str = AUTH_MODE_OAUTH_APP,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Poll GitHub Device Flow access token endpoint once for OAuth App or GitHub App."""
    mode = normalize_auth_mode(auth_mode)
    if mode not in (AUTH_MODE_OAUTH_APP, AUTH_MODE_GITHUB_APP):
        raise GitHubAuthError(f"Device flow is not supported for auth_mode={mode!r}")

    cid = resolve_client_id(mode, explicit_id=client_id, settings=settings)
    if not cid:
        raise GitHubAuthError(
            f"GitHub Client ID is not configured for {AUTH_MODE_LABELS.get(mode, mode)}"
        )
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
        return {"status": "error", "auth_mode": mode, "error": "invalid_response", "http_status": status}

    token = payload.get("access_token")
    if isinstance(token, str) and token.strip():
        cleaned = token.strip()
        user_info: dict[str, Any] | None = None
        try:
            user_info = get_authenticated_user(cleaned, http_fn=http_fn)
        except Exception:
            user_info = None
        out: dict[str, Any] = {
            "status": "authorized",
            "auth_mode": mode,
            "token": cleaned,
            "token_type": str(payload.get("token_type", "bearer")),
            "scope": str(payload.get("scope", "")),
            "user": user_info,
        }
        if payload.get("refresh_token"):
            out["refresh_token"] = str(payload["refresh_token"])
        if "expires_in" in payload and payload["expires_in"] is not None:
            out["expires_in"] = int(payload["expires_in"])
        if "refresh_token_expires_in" in payload and payload["refresh_token_expires_in"] is not None:
            out["refresh_token_expires_in"] = int(payload["refresh_token_expires_in"])
        return out

    err = str(payload.get("error", "")).strip()
    if err == "authorization_pending":
        return {"status": "pending", "auth_mode": mode, "error": err}
    if err == "slow_down":
        slow_out: dict[str, Any] = {
            "status": "pending",
            "auth_mode": mode,
            "error": err,
            "slow_down": True,
        }
        if "interval" in payload:
            slow_out["interval"] = int(payload["interval"])
        return slow_out
    if err == "expired_token":
        return {
            "status": "expired",
            "auth_mode": mode,
            "error": err,
            "error_description": str(payload.get("error_description", "")),
        }

    return {
        "status": "error",
        "auth_mode": mode,
        "error": err or f"http_{status}",
        "error_description": str(payload.get("error_description", "")),
        "http_status": status,
    }


def _fetch_paginated_github_items(
    token: str,
    base_url: str,
    list_key: str,
    *,
    http_fn: HttpFn | None = None,
    per_page: int = 100,
) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    page = 1
    while True:
        url = base_url if page == 1 else f"{base_url}?per_page={per_page}&page={page}"
        status, _, payload = github_http_json(
            url,
            method="GET",
            headers=github_api_headers(token),
            http_fn=http_fn,
        )
        if status >= 400 or not isinstance(payload, dict):
            msg = payload.get("message") if isinstance(payload, dict) else str(payload)
            raise GitHubAuthError(
                f"GitHub API request failed for {base_url} ({status}): {msg}",
                status=status,
                payload=payload,
            )
        items = payload.get(list_key)
        if not isinstance(items, list):
            break
        dict_items = [item for item in items if isinstance(item, dict)]
        collected.extend(dict_items)
        total_count = payload.get("total_count")
        if total_count is not None and len(collected) >= int(total_count):
            break
        if len(dict_items) < 30:
            break
        page += 1
    return collected


def _normalize_installation_repo(repo: dict[str, Any], installation_id: int) -> dict[str, Any]:
    owner_raw = repo.get("owner")
    owner_login = (
        str(owner_raw.get("login", ""))
        if isinstance(owner_raw, dict)
        else str(owner_raw or "")
    )
    name = str(repo.get("name", ""))
    full_name = str(repo.get("full_name") or (f"{owner_login}/{name}" if owner_login and name else name))
    return {
        "id": int(repo.get("id", 0)),
        "name": name,
        "full_name": full_name,
        "owner": owner_login,
        "private": bool(repo.get("private", False)),
        "default_branch": str(repo.get("default_branch", "")),
        "html_url": str(repo.get("html_url", "")),
        "permissions": dict(repo.get("permissions") or {}) if isinstance(repo.get("permissions"), dict) else {},
        "installation_id": installation_id,
    }


def list_user_installations(
    token: str,
    http_fn: HttpFn | None = None,
    *,
    per_page: int = 100,
) -> dict[str, Any]:
    """List GitHub App installations accessible to the user token and the repositories granted to each."""
    cleaned = str(token or "").strip()
    if not cleaned:
        raise GitHubAuthError("GitHub token is required")

    raw_installations = _fetch_paginated_github_items(
        cleaned,
        f"{GITHUB_API_BASE}/user/installations",
        "installations",
        http_fn=http_fn,
        per_page=per_page,
    )

    installations_out: list[dict[str, Any]] = []
    flat_repos: list[dict[str, Any]] = []
    granted_repos: list[str] = []
    seen_repo_names: set[str] = set()

    for inst in raw_installations:
        inst_id = int(inst.get("id", 0))
        raw_repos = _fetch_paginated_github_items(
            cleaned,
            f"{GITHUB_API_BASE}/user/installations/{inst_id}/repositories",
            "repositories",
            http_fn=http_fn,
            per_page=per_page,
        )
        norm_repos = [_normalize_installation_repo(r, inst_id) for r in raw_repos]
        for r in norm_repos:
            flat_repos.append(r)
            fn = r["full_name"]
            if fn and fn not in seen_repo_names:
                seen_repo_names.add(fn)
                granted_repos.append(fn)

        account_raw = inst.get("account")
        account_info = (
            {
                "login": str(account_raw.get("login", "")),
                "id": int(account_raw.get("id", 0)),
                "type": str(account_raw.get("type", "")),
            }
            if isinstance(account_raw, dict)
            else None
        )
        installations_out.append(
            {
                "id": inst_id,
                "app_id": int(inst.get("app_id", 0)),
                "app_slug": str(inst.get("app_slug", "")),
                "account": account_info,
                "repository_selection": str(inst.get("repository_selection", "")),
                "permissions": (
                    dict(inst.get("permissions") or {})
                    if isinstance(inst.get("permissions"), dict)
                    else {}
                ),
                "html_url": str(inst.get("html_url", "")),
                "repositories": norm_repos,
            }
        )

    return {
        "total_count": len(installations_out),
        "installations": installations_out,
        "repositories": flat_repos,
        "granted_repos": granted_repos,
    }
