"""Zero-dependency portable EDOPro Studio profile bundle (.edopro-profile.zip).

Provides export, integrity-verified inspection/preview, and merge/replace import
of complete user profiles using 100% Python standard library modules.

Encrypted creator key format (``keys/creator_key.enc.json``):
    - KDF: PBKDF2-HMAC-SHA256 (``hashlib.pbkdf2_hmac``) with 16-byte random salt
      and 200,000 iterations producing a 64-byte key split into ``enc_key`` (32B)
      and ``mac_key`` (32B).
    - Stream Cipher: Deterministic counter-mode SHA-256 stream using 16-byte random
      nonce; keystream block ``i`` is ``SHA256(enc_key || nonce || uint64_be(i))``.
    - Integrity / Auth (Encrypt-then-MAC): HMAC-SHA256 (``hmac.new``) over
      ``domain_tag || salt || nonce || uint32_be(iterations) || ciphertext`` keyed
      with ``mac_key`` and verified in constant time before decryption.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio.core.crypto_tofu import _validate_keypair_data
from studio.core.paths import (
    LOCAL_WORKSPACE_REL,
    STUDIO_STATE_REL,
    ensure_safe_profile,
)
from studio.core.schemas import normalize_id, validate_id
from studio.core.sync_engine import (
    _STATE_LOCK,
    _atomic_write_bytes,
    _atomic_write_json,
    _normalize_loaded_state,
    load_state,
    save_state,
)

PROFILE_BUNDLE_VERSION = 1
PROFILE_BUNDLE_FILENAME = "profile_bundle.json"

_KEY_ENC_VERSION = 1
_KEY_KDF_NAME = "pbkdf2_hmac_sha256"
_KEY_CIPHER_NAME = "sha256_ctr_etm_hmac_sha256"
_KEY_KDF_ITERATIONS = 200_000
_KEY_DOMAIN_TAG = b"edopro-studio-profile-key-v1"

_MAX_BUNDLE_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
_IGNORED_FILE_NAMES = {".DS_Store", "__pycache__", ".git"}
_TRANSIENT_STATE_KEYS = {"tmp_dir", "temp_dir", "stage_dir", "cache_dir", "local_temp_path"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _xor_sha256_ctr(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Apply deterministic counter-mode SHA-256 keystream XOR to data."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(8, "big")).digest()
        chunk_len = min(32, len(data) - offset)
        for idx in range(chunk_len):
            out[offset + idx] = data[offset + idx] ^ block[idx]
        offset += chunk_len
        counter += 1
    return bytes(out)


def _encrypt_secret_payload(payload: dict[str, Any], passphrase: str) -> dict[str, Any]:
    """Encrypt a JSON-serializable secret payload using PBKDF2 + SHA256-CTR + EtM HMAC-SHA256."""
    if not isinstance(passphrase, str) or not passphrase:
        raise ValueError("Passphrase must be a non-empty string")
    plaintext = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        passphrase.encode("utf-8"),
        salt,
        _KEY_KDF_ITERATIONS,
        dklen=64,
    )
    enc_key, mac_key = dk[:32], dk[32:]
    ciphertext = _xor_sha256_ctr(enc_key, nonce, plaintext)
    mac_input = (
        _KEY_DOMAIN_TAG
        + salt
        + nonce
        + _KEY_KDF_ITERATIONS.to_bytes(4, "big")
        + ciphertext
    )
    tag = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    return {
        "version": _KEY_ENC_VERSION,
        "kdf": _KEY_KDF_NAME,
        "iterations": _KEY_KDF_ITERATIONS,
        "cipher": _KEY_CIPHER_NAME,
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "nonce_b64": base64.b64encode(nonce).decode("ascii"),
        "ciphertext_b64": base64.b64encode(ciphertext).decode("ascii"),
        "hmac_sha256": tag.hex(),
    }


def _decrypt_secret_payload(envelope: Any, passphrase: str) -> dict[str, Any]:
    """Verify Encrypt-then-MAC HMAC-SHA256 and decrypt a key envelope."""
    if not isinstance(passphrase, str) or not passphrase:
        raise ValueError("Passphrase is required to decrypt encrypted creator keys")
    if not isinstance(envelope, dict):
        raise ValueError("Invalid encrypted key envelope: expected JSON object")
    if envelope.get("version") != _KEY_ENC_VERSION:
        raise ValueError(f"Unsupported encrypted key version: {envelope.get('version')!r}")
    if envelope.get("kdf") != _KEY_KDF_NAME:
        raise ValueError(f"Unsupported key KDF: {envelope.get('kdf')!r}")
    if envelope.get("cipher") != _KEY_CIPHER_NAME:
        raise ValueError(f"Unsupported key cipher: {envelope.get('cipher')!r}")

    iterations = envelope.get("iterations")
    if not isinstance(iterations, int) or isinstance(iterations, bool) or not (10_000 <= iterations <= 10_000_000):
        raise ValueError(f"Invalid PBKDF2 iteration count: {iterations!r}")

    try:
        salt = base64.b64decode(str(envelope.get("salt_b64") or ""), validate=True)
        nonce = base64.b64decode(str(envelope.get("nonce_b64") or ""), validate=True)
        ciphertext = base64.b64decode(str(envelope.get("ciphertext_b64") or ""), validate=True)
        mac_bytes = bytes.fromhex(str(envelope.get("hmac_sha256") or "").strip())
    except Exception as exc:
        raise ValueError("Malformed encrypted key envelope encoding") from exc

    if len(salt) != 16 or len(nonce) != 16 or len(mac_bytes) != 32:
        raise ValueError("Invalid salt, nonce, or HMAC length in encrypted key envelope")

    dk = hashlib.pbkdf2_hmac(
        "sha256",
        passphrase.encode("utf-8"),
        salt,
        iterations,
        dklen=64,
    )
    enc_key, mac_key = dk[:32], dk[32:]
    mac_input = (
        _KEY_DOMAIN_TAG
        + salt
        + nonce
        + iterations.to_bytes(4, "big")
        + ciphertext
    )
    expected_mac = hmac.new(mac_key, mac_input, hashlib.sha256).digest()
    if not hmac.compare_digest(expected_mac, mac_bytes):
        raise ValueError("Invalid passphrase or corrupted encrypted creator key")

    plaintext = _xor_sha256_ctr(enc_key, nonce, ciphertext)
    try:
        loaded = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Decrypted creator key payload is not valid JSON") from exc
    if not isinstance(loaded, dict):
        raise ValueError("Decrypted creator key payload must be a JSON object")
    return loaded


def _sanitize_value(value: Any, profile_prefix: str) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if k in _TRANSIENT_STATE_KEYS:
                continue
            cleaned[k] = _sanitize_value(v, profile_prefix)
        return cleaned
    if isinstance(value, list):
        return [_sanitize_value(item, profile_prefix) for item in value]
    if isinstance(value, str) and profile_prefix:
        if value == profile_prefix:
            return ""
        if value.startswith(profile_prefix + "/"):
            return value[len(profile_prefix) + 1 :]
        if value.startswith(profile_prefix + "\\"):
            return value[len(profile_prefix) + 1 :]
    return value


def _sanitize_state_for_export(
    state: dict[str, Any],
    safe_profile: Path,
    *,
    include_auth_token: bool = False,
) -> dict[str, Any]:
    """Remove machine-local backup paths and ephemeral auth tokens from state.json."""
    out = copy.deepcopy(state)
    out["user_configs_backup"] = None

    gh_auth = out.get("github_auth")
    if isinstance(gh_auth, dict) and not include_auth_token:
        for secret_key in ("token", "access_token", "refresh_token"):
            gh_auth.pop(secret_key, None)

    prefix = str(safe_profile.resolve())
    sanitized = _sanitize_value(out, prefix)
    return _normalize_loaded_state(sanitized)


def _validate_arcname(raw_name: str) -> Path:
    if not isinstance(raw_name, str) or not raw_name:
        raise ValueError(f"Empty ZIP archive member name: {raw_name!r}")
    if raw_name.startswith(("/", "\\")) or "\\" in raw_name or "\x00" in raw_name:
        raise ValueError(f"Unsafe ZIP archive member path: {raw_name!r}")
    if len(raw_name) >= 2 and raw_name[1] == ":" and raw_name[0].isalpha():
        raise ValueError(f"Unsafe drive-letter path in ZIP archive: {raw_name!r}")
    parts = raw_name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Unsafe relative path in ZIP archive: {raw_name!r}")
    return Path(*parts)


def _collect_regular_files(root_dir: Path, *, suffix_filter: tuple[str, ...] | None = None) -> list[tuple[str, bytes]]:
    if not root_dir.is_dir():
        return []
    resolved_root = root_dir.resolve()
    items: list[tuple[str, bytes]] = []
    for current_root, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in _IGNORED_FILE_NAMES
            and not d.startswith(".")
            and not (Path(current_root) / d).is_symlink()
        )
        rel_parent = Path(current_root).relative_to(resolved_root)
        for fname in sorted(filenames):
            if fname in _IGNORED_FILE_NAMES or fname.startswith("."):
                continue
            if suffix_filter and not fname.lower().endswith(suffix_filter):
                continue
            fpath = Path(current_root) / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel_posix = (rel_parent / fname).as_posix()
            items.append((rel_posix, fpath.read_bytes()))
    return items


def _collect_creator_keys(safe_profile: Path) -> dict[str, dict[str, str]]:
    key_dir = safe_profile / "config" / "keys"
    if not key_dir.is_dir():
        return {}
    keys: dict[str, dict[str, str]] = {}
    for path in sorted(key_dir.glob("*.ed25519.json")):
        if path.is_symlink() or not path.is_file():
            continue
        cid = path.name[: -len(".ed25519.json")]
        norm_cid = normalize_id(cid)
        if not norm_cid or validate_id(norm_cid, "creator_id"):
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        validated = _validate_keypair_data(raw, norm_cid, source_label=str(path))
        keys[norm_cid] = validated
    return keys


def _parse_key_bundle_payload(
    key_obj: Any,
    *,
    passphrase: str | None = None,
    encrypted: bool = False,
) -> dict[str, dict[str, str]]:
    """Decode and validate creator keypairs from keys/creator_key(.enc).json."""
    if encrypted:
        if passphrase is None:
            raise ValueError("Passphrase is required to decrypt creator keys")
        payload = _decrypt_secret_payload(key_obj, passphrase)
    else:
        if not isinstance(key_obj, dict):
            raise ValueError("Invalid creator_key.json: expected JSON object")
        payload = key_obj

    parsed: dict[str, dict[str, str]] = {}
    if isinstance(payload.get("keys"), dict):
        for raw_cid, entry in payload["keys"].items():
            norm_cid = normalize_id(str(raw_cid or ""))
            if not norm_cid or validate_id(norm_cid, "creator_id"):
                raise ValueError(f"Invalid creator_id in bundled keys: {raw_cid!r}")
            parsed[norm_cid] = _validate_keypair_data(
                entry,
                norm_cid,
                source_label=f"keys[{norm_cid!r}]",
                allow_missing_public=True,
            )
    elif "private_key" in payload:
        raw_cid = str(payload.get("creator_id") or "")
        norm_cid = normalize_id(raw_cid)
        if not norm_cid or validate_id(norm_cid, "creator_id"):
            raise ValueError(f"Invalid creator_id in bundled creator_key.json: {raw_cid!r}")
        parsed[norm_cid] = _validate_keypair_data(
            payload,
            norm_cid,
            source_label="creator_key.json",
            allow_missing_public=True,
        )
    else:
        raise ValueError("Bundled creator key payload does not contain valid Ed25519 keypairs")
    return parsed


def _write_deterministic_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for arcname in sorted(entries):
            zi = zipfile.ZipInfo(filename=arcname, date_time=(1980, 1, 1, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o644 << 16
            zf.writestr(zi, entries[arcname])
    return buf.getvalue()


def _read_and_verify_zip(bundle_bytes: bytes) -> tuple[dict[str, Any], dict[str, bytes]]:
    if not isinstance(bundle_bytes, (bytes, bytearray)) or not bundle_bytes:
        raise ValueError("Profile bundle payload must be non-empty bytes")

    try:
        zf = zipfile.ZipFile(io.BytesIO(bytes(bundle_bytes)), mode="r")
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid profile bundle ZIP archive") from exc

    entries: dict[str, bytes] = {}
    total_bytes = 0
    with zf:
        for info in zf.infolist():
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"Symlinks are forbidden in profile bundle: {info.filename!r}")
            if info.is_dir():
                continue
            _validate_arcname(info.filename)
            if info.filename in entries:
                raise ValueError(f"Duplicate entry in profile bundle: {info.filename!r}")
            if info.file_size > _MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise ValueError(f"Archive entry exceeds size limit: {info.filename!r}")
            with zf.open(info, "r") as member_handle:
                remaining = _MAX_BUNDLE_UNCOMPRESSED_BYTES - total_bytes
                data = member_handle.read(remaining + 1)
            total_bytes += len(data)
            if total_bytes > _MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise ValueError("Profile bundle exceeds maximum uncompressed size limit")
            entries[info.filename] = data

    if PROFILE_BUNDLE_FILENAME not in entries:
        raise ValueError(f"Missing {PROFILE_BUNDLE_FILENAME} manifest in profile bundle")

    try:
        manifest = json.loads(entries[PROFILE_BUNDLE_FILENAME].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid {PROFILE_BUNDLE_FILENAME}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise ValueError(f"{PROFILE_BUNDLE_FILENAME} must be a JSON object")
    if manifest.get("version") != PROFILE_BUNDLE_VERSION:
        raise ValueError(
            f"Unsupported profile bundle version: {manifest.get('version')!r} (expected {PROFILE_BUNDLE_VERSION})"
        )

    file_sha256 = manifest.get("file_sha256")
    if not isinstance(file_sha256, dict) or not file_sha256:
        raise ValueError(f"{PROFILE_BUNDLE_FILENAME} missing valid file_sha256 map")

    content_files = {k for k in entries if k != PROFILE_BUNDLE_FILENAME}
    declared_files = set(file_sha256.keys())
    missing_from_zip = sorted(declared_files - content_files)
    undeclared_in_zip = sorted(content_files - declared_files)
    if missing_from_zip:
        raise ValueError(
            f"Profile bundle integrity check failed: missing files declared in manifest: {missing_from_zip}"
        )
    if undeclared_in_zip:
        raise ValueError(
            f"Profile bundle integrity check failed: unexpected undeclared files in archive: {undeclared_in_zip}"
        )

    for arcname in sorted(content_files):
        expected_hex = file_sha256[arcname]
        if not isinstance(expected_hex, str) or len(expected_hex) != 64:
            raise ValueError(f"Invalid SHA-256 digest entry for {arcname!r}")
        actual_hex = _sha256_hex(entries[arcname])
        if not hmac.compare_digest(actual_hex, expected_hex.strip().lower()):
            raise ValueError(
                f"Profile bundle integrity check failed for {arcname!r}: SHA-256 mismatch"
            )

    if "state.json" not in entries:
        raise ValueError("Profile bundle is missing required state.json")
    try:
        state_obj = json.loads(entries["state.json"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid state.json in profile bundle: {exc}") from exc
    if not isinstance(state_obj, dict):
        raise ValueError("state.json in profile bundle must be a JSON object")

    return manifest, entries


def export_profile_bundle(
    profile_dir: Path | str,
    *,
    include_keys: bool = True,
    include_workspaces: bool = True,
    include_decks: bool = True,
    include_replays: bool = True,
    passphrase: str | None = None,
    include_auth_token: bool = False,
) -> tuple[bytes, dict[str, Any]]:
    """Export a profile directory into a portable, integrity-checked .edopro-profile.zip bundle."""
    safe_profile = ensure_safe_profile(profile_dir)
    if passphrase is not None and not isinstance(passphrase, str):
        raise ValueError("passphrase must be a string or None")
    if passphrase is not None and passphrase == "":
        raise ValueError("passphrase cannot be empty when specified")

    with _STATE_LOCK:
        raw_state = load_state(safe_profile)
        sanitized_state = _sanitize_state_for_export(
            raw_state, safe_profile, include_auth_token=include_auth_token
        )

        entries: dict[str, bytes] = {}
        entries["state.json"] = (
            json.dumps(sanitized_state, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
        ).encode("utf-8")

        # 1. Creator Ed25519 keys (+ optional auth token only if explicitly requested)
        collected_keys = _collect_creator_keys(safe_profile) if include_keys else {}
        keys_included = bool(collected_keys)
        keys_encrypted = bool(keys_included and passphrase is not None)
        if collected_keys:
            primary_cid = sorted(collected_keys.keys())[0]
            key_payload = {
                "version": 1,
                "primary_creator_id": primary_cid,
                "keys": collected_keys,
            }
            if passphrase is not None:
                enc_envelope = _encrypt_secret_payload(key_payload, passphrase)
                entries["keys/creator_key.enc.json"] = (
                    json.dumps(enc_envelope, indent=2, sort_keys=True) + "\n"
                ).encode("utf-8")
            else:
                entries["keys/creator_key.json"] = (
                    json.dumps(key_payload, indent=2, sort_keys=True) + "\n"
                ).encode("utf-8")

        token_included = False
        if include_auth_token:
            token_path = safe_profile / "config" / "github_token.json"
            if token_path.is_file() and not token_path.is_symlink():
                token_data = json.loads(token_path.read_text(encoding="utf-8"))
                if isinstance(token_data, dict):
                    token_included = True
                    if passphrase is not None:
                        enc_tok = _encrypt_secret_payload(token_data, passphrase)
                        entries["keys/github_token.enc.json"] = (
                            json.dumps(enc_tok, indent=2, sort_keys=True) + "\n"
                        ).encode("utf-8")
                    else:
                        entries["keys/github_token.json"] = (
                            json.dumps(token_data, indent=2, sort_keys=True) + "\n"
                        ).encode("utf-8")

        # 2. Creator workspaces
        workspaces_meta: list[dict[str, Any]] = []
        if include_workspaces:
            ws_root = safe_profile / LOCAL_WORKSPACE_REL / "packs"
            if ws_root.is_dir():
                for child in sorted(ws_root.iterdir()):
                    if child.is_symlink() or not child.is_dir() or child.name.startswith("."):
                        continue
                    files = _collect_regular_files(child)
                    if not files:
                        continue
                    for rel_posix, data in files:
                        entries[f"workspaces/{child.name}/{rel_posix}"] = data
                    ws_info: dict[str, Any] = {
                        "dir_name": child.name,
                        "card_count": 0,
                    }
                    mpath = child / "manifest.json"
                    if mpath.is_file():
                        try:
                            mdata = json.loads(mpath.read_text(encoding="utf-8"))
                            if isinstance(mdata, dict):
                                ws_info.update(
                                    {
                                        "pack_key": str(
                                            mdata.get("pack_key")
                                            or f"{mdata.get('creator_id', '')}/{mdata.get('pack_id', child.name)}"
                                        ),
                                        "creator_id": str(mdata.get("creator_id") or ""),
                                        "pack_id": str(mdata.get("pack_id") or child.name),
                                        "display_name": str(mdata.get("display_name") or child.name),
                                        "pack_version": str(mdata.get("pack_version") or "1.0.0"),
                                        "card_count": len(mdata.get("cards") or []),
                                    }
                                )
                        except (OSError, json.JSONDecodeError):
                            pass
                    workspaces_meta.append(ws_info)

        # 3. Decks (<profile>/decks or <profile>/deck)
        decks_map: dict[str, bytes] = {}
        source_deck_dir = "deck"
        if include_decks:
            for dname in ("deck", "decks"):
                ddir = safe_profile / dname
                collected = _collect_regular_files(ddir, suffix_filter=(".ydk",))
                if collected:
                    source_deck_dir = dname
                    for rel_posix, data in collected:
                        decks_map[rel_posix] = data
            for rel_posix, data in sorted(decks_map.items()):
                entries[f"decks/{rel_posix}"] = data

        # 4. Replays (<profile>/replays or <profile>/replay)
        replays_map: dict[str, bytes] = {}
        source_replay_dir = "replay"
        if include_replays:
            for rname in ("replay", "replays"):
                rdir = safe_profile / rname
                collected = _collect_regular_files(rdir)
                if collected:
                    source_replay_dir = rname
                    for rel_posix, data in collected:
                        replays_map[rel_posix] = data
            for rel_posix, data in sorted(replays_map.items()):
                entries[f"replays/{rel_posix}"] = data

        # Build creator identity summary (never includes private keys or tokens)
        gh_auth = sanitized_state.get("github_auth") if isinstance(sanitized_state.get("github_auth"), dict) else {}
        gh_user = gh_auth.get("user") if isinstance(gh_auth.get("user"), dict) else {}
        gh_login = normalize_id(str(gh_user.get("login") or "")) if gh_user else ""
        draft_cid = str(sanitized_state.get("local_draft_creator_id") or "")
        primary_identity = gh_login or draft_cid or (sorted(collected_keys.keys())[0] if collected_keys else "")

        creator_identity_summary = {
            "creator_id": primary_identity,
            "verified": bool(gh_login),
            "local_draft_creator_id": draft_cid,
            "key_creator_ids": sorted(collected_keys.keys()),
            "public_keys": {
                cid: rec["public_key"] for cid, rec in sorted(collected_keys.items())
            },
        }

        file_sha256 = {arcname: _sha256_hex(payload) for arcname, payload in sorted(entries.items())}
        manifest: dict[str, Any] = {
            "version": PROFILE_BUNDLE_VERSION,
            "created_at": _utc_now_iso(),
            "creator_identity": creator_identity_summary,
            "includes_keys": keys_included,
            "keys_encrypted": keys_encrypted,
            "includes_auth_token": token_included,
            "workspaces": workspaces_meta,
            "subscribed_packs": len(sanitized_state.get("subscriptions") or {}),
            "friends_count": len(sanitized_state.get("friends") or {}),
            "trusted_creators_count": len(sanitized_state.get("trusted_creators") or {}),
            "decks_count": len(decks_map),
            "replays_count": len(replays_map),
            "source_deck_dir": source_deck_dir,
            "source_replay_dir": source_replay_dir,
            "file_sha256": file_sha256,
        }
        entries[PROFILE_BUNDLE_FILENAME] = (
            json.dumps(manifest, indent=2, sort_keys=False, ensure_ascii=False) + "\n"
        ).encode("utf-8")

    bundle_bytes = _write_deterministic_zip(entries)
    return bundle_bytes, manifest


def inspect_profile_bundle(
    bundle_bytes: bytes,
    *,
    passphrase: str | None = None,
) -> dict[str, Any]:
    """Verify ZIP structure, SHA-256 manifest, and optional encrypted key passphrase."""
    manifest, entries = _read_and_verify_zip(bundle_bytes)
    state_obj = _normalize_loaded_state(json.loads(entries["state.json"].decode("utf-8")))

    has_plain_keys = "keys/creator_key.json" in entries
    has_enc_keys = "keys/creator_key.enc.json" in entries
    if has_plain_keys and has_enc_keys:
        raise ValueError("Bundle contains both encrypted and plaintext creator key files")

    keys_encrypted = has_enc_keys
    includes_keys = has_plain_keys or has_enc_keys
    passphrase_required = has_enc_keys
    passphrase_valid: bool | None = None
    key_creator_ids: list[str] = []

    if has_plain_keys:
        plain_obj = json.loads(entries["keys/creator_key.json"].decode("utf-8"))
        parsed_keys = _parse_key_bundle_payload(plain_obj, encrypted=False)
        key_creator_ids = sorted(parsed_keys.keys())
    elif has_enc_keys:
        enc_obj = json.loads(entries["keys/creator_key.enc.json"].decode("utf-8"))
        if passphrase is not None:
            parsed_keys = _parse_key_bundle_payload(
                enc_obj, passphrase=passphrase, encrypted=True
            )
            key_creator_ids = sorted(parsed_keys.keys())
            passphrase_valid = True

    if "keys/github_token.enc.json" in entries and passphrase is not None:
        enc_tok = json.loads(entries["keys/github_token.enc.json"].decode("utf-8"))
        _decrypt_secret_payload(enc_tok, passphrase)

    return {
        "valid": True,
        "version": manifest["version"],
        "created_at": manifest.get("created_at"),
        "creator_identity": manifest.get("creator_identity"),
        "includes_keys": includes_keys,
        "keys_encrypted": keys_encrypted,
        "passphrase_required": passphrase_required,
        "passphrase_valid": passphrase_valid,
        "key_creator_ids": key_creator_ids,
        "includes_auth_token": bool(
            "keys/github_token.json" in entries or "keys/github_token.enc.json" in entries
        ),
        "workspaces": manifest.get("workspaces", []),
        "subscribed_packs": len(state_obj.get("subscriptions") or {}),
        "friends_count": len(state_obj.get("friends") or {}),
        "trusted_creators_count": len(state_obj.get("trusted_creators") or {}),
        "decks_count": int(manifest.get("decks_count", 0)),
        "replays_count": int(manifest.get("replays_count", 0)),
        "file_count": len(entries),
        "manifest": manifest,
    }


def _merge_states(
    existing: dict[str, Any],
    incoming: dict[str, Any],
    *,
    had_existing_state: bool,
) -> dict[str, Any]:
    """Merge incoming state into existing state without dropping local items."""
    if not had_existing_state:
        return copy.deepcopy(incoming)

    merged = copy.deepcopy(existing)
    for dict_key in (
        "friends",
        "subscriptions",
        "tofu_pins",
        "creator_pins",
        "trusted_creators",
        "vault_credentials",
        "manual_conflict_overrides",
    ):
        existing_map = dict(merged.get(dict_key) or {})
        incoming_map = dict(incoming.get(dict_key) or {})
        for k, v in incoming_map.items():
            if k not in existing_map:
                existing_map[k] = copy.deepcopy(v)
        merged[dict_key] = existing_map

    # Merge followed_creators and union known_packs
    existing_fc = dict(merged.get("followed_creators") or {})
    for cid, inc_entry in (incoming.get("followed_creators") or {}).items():
        if cid not in existing_fc:
            existing_fc[cid] = copy.deepcopy(inc_entry)
        else:
            ex_entry = dict(existing_fc[cid])
            ex_known = set(ex_entry.get("known_packs") or [])
            inc_known = set(inc_entry.get("known_packs") or [])
            ex_entry["known_packs"] = sorted(ex_known | inc_known)
            existing_fc[cid] = ex_entry
    merged["followed_creators"] = existing_fc

    if not merged.get("local_draft_creator_id") and incoming.get("local_draft_creator_id"):
        merged["local_draft_creator_id"] = incoming["local_draft_creator_id"]

    if not merged.get("github_auth") and incoming.get("github_auth"):
        merged["github_auth"] = copy.deepcopy(incoming["github_auth"])

    # Merge settings cleanly: preserve existing settings, union auto_subscribe_followed_creators
    ex_settings = dict(merged.get("settings") or {})
    inc_settings = dict(incoming.get("settings") or {})
    auto_union = sorted(
        set(ex_settings.get("auto_subscribe_followed_creators") or [])
        | set(inc_settings.get("auto_subscribe_followed_creators") or [])
    )
    for k, v in inc_settings.items():
        if k not in ex_settings or (ex_settings[k] in ("", []) and v not in ("", [])):
            ex_settings[k] = copy.deepcopy(v)
    ex_settings["auto_subscribe_followed_creators"] = auto_union
    merged["settings"] = ex_settings

    for list_key in ("managed_repo_paths", "managed_pic_urls"):
        seen: set[str] = set()
        combined: list[str] = []
        for item in list(merged.get(list_key) or []) + list(incoming.get(list_key) or []):
            s = str(item)
            if s and s not in seen:
                seen.add(s)
                combined.append(s)
        merged[list_key] = combined

    return _normalize_loaded_state(merged)


def _resolve_target_subdir(profile_dir: Path, preferred: str, candidates: tuple[str, str]) -> Path:
    for cand in candidates:
        if (profile_dir / cand).is_dir():
            return profile_dir / cand
    if preferred in candidates:
        return profile_dir / preferred
    return profile_dir / candidates[0]


def _write_secret_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _extract_bundle_contents(
    manifest: dict[str, Any],
    entries: dict[str, bytes],
    *,
    passphrase: str | None,
) -> dict[str, Any]:
    """Decode and validate all state, keys, workspaces, decks, and replays from verified entries."""
    incoming_state = _normalize_loaded_state(json.loads(entries["state.json"].decode("utf-8")))

    has_plain_keys = "keys/creator_key.json" in entries
    has_enc_keys = "keys/creator_key.enc.json" in entries
    if has_plain_keys and has_enc_keys:
        raise ValueError("Bundle contains both encrypted and plaintext creator key files")

    keys_map: dict[str, dict[str, str]] = {}
    if has_plain_keys:
        keys_map = _parse_key_bundle_payload(
            json.loads(entries["keys/creator_key.json"].decode("utf-8")),
            encrypted=False,
        )
    elif has_enc_keys:
        if passphrase is None:
            raise ValueError("Passphrase is required to import encrypted creator keys")
        keys_map = _parse_key_bundle_payload(
            json.loads(entries["keys/creator_key.enc.json"].decode("utf-8")),
            passphrase=passphrase,
            encrypted=True,
        )

    token_store: dict[str, Any] | None = None
    if "keys/github_token.enc.json" in entries:
        if passphrase is None:
            raise ValueError("Passphrase is required to decrypt bundled GitHub token")
        token_store = _decrypt_secret_payload(
            json.loads(entries["keys/github_token.enc.json"].decode("utf-8")),
            passphrase,
        )
    elif "keys/github_token.json" in entries:
        loaded_tok = json.loads(entries["keys/github_token.json"].decode("utf-8"))
        if isinstance(loaded_tok, dict):
            token_store = loaded_tok

    workspace_files: dict[str, dict[str, bytes]] = {}
    deck_files: dict[str, bytes] = {}
    replay_files: dict[str, bytes] = {}

    for arcname, payload in sorted(entries.items()):
        if arcname in (
            PROFILE_BUNDLE_FILENAME,
            "state.json",
            "keys/creator_key.json",
            "keys/creator_key.enc.json",
            "keys/github_token.json",
            "keys/github_token.enc.json",
        ):
            continue
        rel = _validate_arcname(arcname)
        parts = rel.parts
        top = parts[0]
        if top == "workspaces":
            if len(parts) < 3:
                raise ValueError(f"Invalid workspace entry path: {arcname!r}")
            ws_dir_name = parts[1]
            rel_inside = Path(*parts[2:]).as_posix()
            workspace_files.setdefault(ws_dir_name, {})[rel_inside] = payload
        elif top == "decks":
            if len(parts) < 2:
                raise ValueError(f"Invalid deck entry path: {arcname!r}")
            deck_files[Path(*parts[1:]).as_posix()] = payload
        elif top == "replays":
            if len(parts) < 2:
                raise ValueError(f"Invalid replay entry path: {arcname!r}")
            replay_files[Path(*parts[1:]).as_posix()] = payload

    return {
        "manifest": manifest,
        "state": incoming_state,
        "keys": keys_map,
        "token_store": token_store,
        "workspaces": workspace_files,
        "decks": deck_files,
        "replays": replay_files,
    }


def _import_merge(
    safe_profile: Path,
    decoded: dict[str, Any],
    *,
    overwrite_existing_keys: bool,
) -> dict[str, Any]:
    manifest = decoded["manifest"]
    safe_profile.mkdir(parents=True, exist_ok=True)
    had_state = (safe_profile / STUDIO_STATE_REL).is_file()
    current_state = load_state(safe_profile)
    merged_state = _merge_states(
        current_state, decoded["state"], had_existing_state=had_state
    )
    save_state(safe_profile, merged_state)

    # Keys: install only if none exists locally for that creator_id unless overwrite_existing_keys=True
    key_dir = safe_profile / "config" / "keys"
    keys_installed: list[str] = []
    keys_skipped: list[str] = []
    for cid, rec in sorted(decoded["keys"].items()):
        target_path = key_dir / f"{cid}.ed25519.json"
        if target_path.exists() and not overwrite_existing_keys:
            keys_skipped.append(cid)
            continue
        _write_secret_json_0600(target_path, rec)
        keys_installed.append(cid)

    # Optional auth token store
    if decoded["token_store"] is not None:
        tok_path = safe_profile / "config" / "github_token.json"
        if not tok_path.exists() or overwrite_existing_keys:
            _write_secret_json_0600(tok_path, decoded["token_store"])

    # Workspaces
    ws_root = (safe_profile / LOCAL_WORKSPACE_REL / "packs").resolve()
    workspaces_imported: list[str] = []
    files_written = 0
    for dir_name, rel_map in sorted(decoded["workspaces"].items()):
        target_ws = (ws_root / dir_name).resolve()
        if not target_ws.is_relative_to(ws_root) or target_ws == ws_root:
            raise ValueError(f"Unsafe workspace directory name in bundle: {dir_name!r}")
        for rel_posix, data in sorted(rel_map.items()):
            dest = (target_ws / rel_posix).resolve()
            if not dest.is_relative_to(target_ws):
                raise ValueError(f"Unsafe workspace file path in bundle: {rel_posix!r}")
            if not dest.exists():
                _atomic_write_bytes(dest, data)
                files_written += 1
        workspaces_imported.append(dir_name)

    # Decks
    decks_dir = _resolve_target_subdir(
        safe_profile, str(manifest.get("source_deck_dir") or "deck"), ("deck", "decks")
    ).resolve()
    decks_imported: list[str] = []
    for rel_posix, data in sorted(decoded["decks"].items()):
        dest = (decks_dir / rel_posix).resolve()
        if not dest.is_relative_to(decks_dir):
            raise ValueError(f"Unsafe deck path in bundle: {rel_posix!r}")
        if not dest.exists():
            _atomic_write_bytes(dest, data)
            files_written += 1
        decks_imported.append(rel_posix)

    # Replays
    replays_dir = _resolve_target_subdir(
        safe_profile, str(manifest.get("source_replay_dir") or "replay"), ("replay", "replays")
    ).resolve()
    replays_imported: list[str] = []
    for rel_posix, data in sorted(decoded["replays"].items()):
        dest = (replays_dir / rel_posix).resolve()
        if not dest.is_relative_to(replays_dir):
            raise ValueError(f"Unsafe replay path in bundle: {rel_posix!r}")
        if not dest.exists():
            _atomic_write_bytes(dest, data)
            files_written += 1
        replays_imported.append(rel_posix)

    return {
        "mode": "merge",
        "profile": str(safe_profile),
        "manifest": manifest,
        "keys_installed": keys_installed,
        "keys_skipped": keys_skipped,
        "workspaces_imported": workspaces_imported,
        "decks_imported": decks_imported,
        "replays_imported": replays_imported,
        "decks_dir": str(decks_dir),
        "replays_dir": str(replays_dir),
        "files_written": files_written,
        "backup_taken": False,
    }


def _import_replace(
    safe_profile: Path,
    decoded: dict[str, Any],
) -> dict[str, Any]:
    """Stage bundle in a temp directory, verify staged contents, take rollback backup, and swap."""
    manifest = decoded["manifest"]
    safe_profile.mkdir(parents=True, exist_ok=True)
    parent_dir = safe_profile.parent

    stage_dir = Path(tempfile.mkdtemp(prefix=".edopro_profile_stage_", dir=str(parent_dir))).resolve()
    backup_dir = Path(tempfile.mkdtemp(prefix=".edopro_profile_backup_", dir=str(parent_dir))).resolve()

    deck_subdir = str(manifest.get("source_deck_dir") or "deck")
    if deck_subdir not in ("deck", "decks"):
        deck_subdir = "deck"
    replay_subdir = str(manifest.get("source_replay_dir") or "replay")
    if replay_subdir not in ("replay", "replays"):
        replay_subdir = "replay"

    backed_up_rel_paths: list[Path] = []
    applied_rel_paths: list[Path] = []

    try:
        # 1. Stage everything in temp dir
        staged_state_path = stage_dir / STUDIO_STATE_REL
        staged_state_path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write_json(staged_state_path, decoded["state"])

        if decoded["keys"]:
            staged_key_dir = stage_dir / "config" / "keys"
            for cid, rec in sorted(decoded["keys"].items()):
                _write_secret_json_0600(staged_key_dir / f"{cid}.ed25519.json", rec)

        if decoded["token_store"] is not None:
            _write_secret_json_0600(stage_dir / "config" / "github_token.json", decoded["token_store"])

        staged_ws_root = (stage_dir / LOCAL_WORKSPACE_REL / "packs").resolve()
        for dir_name, rel_map in sorted(decoded["workspaces"].items()):
            target_ws = (staged_ws_root / dir_name).resolve()
            if not target_ws.is_relative_to(staged_ws_root) or target_ws == staged_ws_root:
                raise ValueError(f"Unsafe workspace directory name in bundle: {dir_name!r}")
            for rel_posix, data in sorted(rel_map.items()):
                dest = (target_ws / rel_posix).resolve()
                if not dest.is_relative_to(target_ws):
                    raise ValueError(f"Unsafe workspace file path in bundle: {rel_posix!r}")
                _atomic_write_bytes(dest, data)

        staged_decks_dir = (stage_dir / deck_subdir).resolve()
        for rel_posix, data in sorted(decoded["decks"].items()):
            dest = (staged_decks_dir / rel_posix).resolve()
            if not dest.is_relative_to(staged_decks_dir):
                raise ValueError(f"Unsafe deck path in bundle: {rel_posix!r}")
            _atomic_write_bytes(dest, data)

        staged_replays_dir = (stage_dir / replay_subdir).resolve()
        for rel_posix, data in sorted(decoded["replays"].items()):
            dest = (staged_replays_dir / rel_posix).resolve()
            if not dest.is_relative_to(staged_replays_dir):
                raise ValueError(f"Unsafe replay path in bundle: {rel_posix!r}")
            _atomic_write_bytes(dest, data)

        # Verify staged state is readable before touching target profile
        loaded_staged_state = json.loads(staged_state_path.read_text(encoding="utf-8"))
        if not isinstance(loaded_staged_state, dict):
            raise ValueError("Staged state.json failed verification")

        # 2. Take rollback backup of existing managed subtrees
        managed_rel_targets: list[Path] = [
            STUDIO_STATE_REL,
            Path("config") / "keys",
            LOCAL_WORKSPACE_REL / "packs",
            Path("deck"),
            Path("decks"),
            Path("replay"),
            Path("replays"),
        ]
        if decoded["token_store"] is not None:
            managed_rel_targets.append(Path("config") / "github_token.json")

        for rel in managed_rel_targets:
            src = safe_profile / rel
            if src.exists() or src.is_symlink():
                b_dest = backup_dir / rel
                b_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(b_dest))
                backed_up_rel_paths.append(rel)

        # 3. Move staged subtrees into safe_profile
        stage_rel_targets: list[Path] = [STUDIO_STATE_REL]
        if (stage_dir / "config" / "keys").exists():
            stage_rel_targets.append(Path("config") / "keys")
        if (stage_dir / "config" / "github_token.json").exists():
            stage_rel_targets.append(Path("config") / "github_token.json")
        if (stage_dir / LOCAL_WORKSPACE_REL / "packs").exists():
            stage_rel_targets.append(LOCAL_WORKSPACE_REL / "packs")
        if (stage_dir / deck_subdir).exists():
            stage_rel_targets.append(Path(deck_subdir))
        if (stage_dir / replay_subdir).exists():
            stage_rel_targets.append(Path(replay_subdir))

        for rel in stage_rel_targets:
            staged_src = stage_dir / rel
            dst = safe_profile / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(staged_src), str(dst))
            applied_rel_paths.append(rel)

    except Exception:
        # Roll back applied items and restore backup
        for rel in reversed(applied_rel_paths):
            dst = safe_profile / rel
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst, ignore_errors=True)
            elif dst.exists() or dst.is_symlink():
                dst.unlink(missing_ok=True)
        for rel in backed_up_rel_paths:
            b_src = backup_dir / rel
            dst = safe_profile / rel
            if b_src.exists() or b_src.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(b_src), str(dst))
        shutil.rmtree(stage_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
        raise

    shutil.rmtree(stage_dir, ignore_errors=True)
    shutil.rmtree(backup_dir, ignore_errors=True)

    return {
        "mode": "replace",
        "profile": str(safe_profile),
        "manifest": manifest,
        "keys_installed": sorted(decoded["keys"].keys()),
        "keys_skipped": [],
        "workspaces_imported": sorted(decoded["workspaces"].keys()),
        "decks_imported": sorted(decoded["decks"].keys()),
        "replays_imported": sorted(decoded["replays"].keys()),
        "decks_dir": str((safe_profile / deck_subdir).resolve()),
        "replays_dir": str((safe_profile / replay_subdir).resolve()),
        "backup_taken": True,
    }


def import_profile_bundle(
    profile_dir: Path | str,
    bundle_bytes: bytes,
    *,
    mode: str = "merge",
    passphrase: str | None = None,
    overwrite_existing_keys: bool = False,
) -> dict[str, Any]:
    """Verify and import a .edopro-profile.zip bundle into profile_dir in merge or replace mode."""
    safe_profile = ensure_safe_profile(profile_dir)
    norm_mode = str(mode or "").strip().lower()
    if norm_mode not in ("merge", "replace"):
        raise ValueError(f"import mode must be 'merge' or 'replace', got {mode!r}")

    manifest, entries = _read_and_verify_zip(bundle_bytes)
    decoded = _extract_bundle_contents(manifest, entries, passphrase=passphrase)

    with _STATE_LOCK:
        if norm_mode == "merge":
            return _import_merge(
                safe_profile,
                decoded,
                overwrite_existing_keys=overwrite_existing_keys,
            )
        return _import_replace(safe_profile, decoded)


__all__ = [
    "PROFILE_BUNDLE_FILENAME",
    "PROFILE_BUNDLE_VERSION",
    "export_profile_bundle",
    "import_profile_bundle",
    "inspect_profile_bundle",
]
