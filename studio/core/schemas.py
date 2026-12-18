"""Schema constants, validators, and canonical signing payload helpers."""

from __future__ import annotations

import json
import re
import urllib.parse
from typing import Any

PACK_SCHEMA_VERSION = 2
SUPPORTED_PACK_SCHEMA_VERSIONS = (1, 2)
CREATOR_CATALOG_SCHEMA_VERSION = 1
BLOCK_SCHEMA_VERSION = 1
MECHANICS_SCHEMA_VERSION = 1
REPLAY_SNAPSHOT_SCHEMA_VERSION = 1
STUDIO_STATE_SCHEMA_VERSION = 1

CONFLICT_POLICIES = ("auto_remap", "prefer_existing", "prefer_incoming", "prompt")
ART_PRIVACY_MODES = ("public", "private_vault")
ART_FALLBACK_MODES = ("procedural", "none")
P2P_TUNNEL_MODES = ("auto", "always", "off")

STUDIO_SETTINGS_DEFAULTS: dict[str, Any] = {
    "conflict_policy": "auto_remap",
    "allow_vanilla_lan_override": False,
    "debug_mode": False,
    "auto_subscribe_followed_creators": [],
    "github_oauth_client_id": "",
    "github_app_client_id": "",
    "p2p_tunnel_mode": "auto",
    "p2p_relay_urls": [],
}

BLOCK_CATEGORIES = (
    "trigger",
    "condition",
    "cost",
    "target",
    "action",
    "modifier",
    "branch",
    "custom_mechanic",
    "expression",
    "conjunction",
    "filter",
    "fallback",
    "psct_fallback",
)
BLOCK_SHAPES = (
    "linear_block",
    "branch_node",
    "condition_pill",
    "value_expr",
    "psct_fallback",
)

ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
CREATOR_ANCHOR_RE = re.compile(r"^[a-z0-9-]+:[A-Za-z0-9._/@:-]{1,128}$")

CUSTOM_PASSCODE_MIN = 990000000
CUSTOM_PASSCODE_MAX = 999999999
PASSCODE_BLOCK_SIZE = 1000
TOTAL_PASSCODE_BLOCKS = (
    CUSTOM_PASSCODE_MAX - CUSTOM_PASSCODE_MIN + 1
) // PASSCODE_BLOCK_SIZE
RESERVED_CREATOR_ID = "lucas-buckley"
RESERVED_PASSCODE_BLOCK = 400

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_SIG_RE = re.compile(r"^[0-9a-fA-F]{128}$")
_ALLOWED_URL_SCHEMES = {"http", "https", "file"}
_UNSIGNED_PACK_KEYS = frozenset({"signature", "archive_url"})
_UNSIGNED_CATALOG_KEYS = frozenset({"signature"})


def normalize_id(raw: str) -> str:
    """Normalize an identifier into lowercase slug form."""
    if not isinstance(raw, str):
        return ""
    text = raw.strip().lower()
    text = re.sub(r"[\s./\\]+", "-", text)
    text = re.sub(r"-{2,}", "-", text)
    return text.strip("_-")


def validate_id(value: str, field_name: str) -> list[str]:
    """Validate that a field is a non-empty string matching ID_RE."""
    if not isinstance(value, str) or not value:
        return [f"{field_name} must be a non-empty string"]
    if not ID_RE.match(value):
        return [f"{field_name} {value!r} must match {ID_RE.pattern}"]
    return []


def validate_creator_anchor(value: Any) -> list[str]:
    """Validate a persistent creator_anchor identifier such as 'github:123456'."""
    if not isinstance(value, str) or not value.strip():
        return ["creator_anchor must be a non-empty string"]
    if not CREATOR_ANCHOR_RE.match(value):
        return [f"creator_anchor {value!r} must match {CREATOR_ANCHOR_RE.pattern}"]
    return []


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_int_or_hex(value: Any) -> int | None:
    """Parse an integer or decimal/0x-prefixed hex string, rejecting booleans."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            if text.lower().startswith(("0x", "-0x")):
                return int(text, 16)
            return int(text, 10)
        except ValueError:
            return None
    return None


def _is_valid_source_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or any(ch in stripped for ch in ("\r", "\n")):
        return False
    if "://" in stripped:
        scheme, _, rest = stripped.partition("://")
        return scheme.lower() in _ALLOWED_URL_SCHEMES and bool(rest)
    return True


def _is_http_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped or any(ch.isspace() for ch in stripped):
        return False
    parsed = urllib.parse.urlsplit(stripped)
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc)


def _is_relative_path(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if value.startswith(("/", "\\")):
        return False
    # Reject Windows drive-letter paths or parent directory traversals.
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        return False
    normalized = value.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    return bool(parts) and ".." not in parts and "." not in parts


def _validate_file_digest_map(mapping: Any, field_name: str) -> list[str]:
    errors: list[str] = []
    if not isinstance(mapping, dict):
        return [f"{field_name} must be an object mapping relative paths to SHA-256 hex strings"]
    for rel_path, digest in mapping.items():
        if not _is_relative_path(rel_path):
            errors.append(
                f"{field_name} key must be a relative path without '..': {rel_path!r}"
            )
        if not isinstance(digest, str) or not _SHA256_RE.match(digest):
            errors.append(
                f"{field_name}[{rel_path!r}] must be a 64-character hex SHA-256 string"
            )
    return errors


def _validate_pack_key(value: Any, field_name: str) -> list[str]:
    if not isinstance(value, str) or "/" not in value:
        return [f"{field_name} must be in '<creator_id>/<pack_id>' format"]
    creator_id, sep, pack_id = value.partition("/")
    if not sep or "/" in pack_id:
        return [f"{field_name} must be in '<creator_id>/<pack_id>' format"]
    errors: list[str] = []
    errors.extend(validate_id(creator_id, f"{field_name}.creator_id"))
    errors.extend(validate_id(pack_id, f"{field_name}.pack_id"))
    return errors


def _validate_signature_block(sig: Any) -> list[str]:
    if not isinstance(sig, dict):
        return ["signature must be an object"]
    errors: list[str] = []
    if sig.get("alg") != "ed25519":
        errors.append(f"signature.alg must be 'ed25519', got {sig.get('alg')!r}")
    pub = sig.get("public_key")
    if not isinstance(pub, str) or not _SHA256_RE.match(pub):
        errors.append("signature.public_key must be a 64-character hex Ed25519 public key")
    raw_sig = sig.get("sig")
    if not isinstance(raw_sig, str) or not _HEX_SIG_RE.match(raw_sig):
        errors.append("signature.sig must be a 128-character hex Ed25519 signature")
    payload_sha = sig.get("signed_payload_sha256")
    if payload_sha is not None and (
        not isinstance(payload_sha, str) or not _SHA256_RE.match(payload_sha)
    ):
        errors.append(
            "signature.signed_payload_sha256 must be a 64-character hex SHA-256 string"
        )
    return errors


def _validate_creator_identity_fields(obj: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if "creator_anchor" in obj and obj["creator_anchor"] is not None:
        anchor = obj["creator_anchor"]
        if isinstance(anchor, str) and not anchor.strip():
            errors.append("creator_anchor must be a non-empty string when provided")
        else:
            errors.extend(validate_creator_anchor(anchor))

    if "creator_handle" in obj and obj["creator_handle"] is not None:
        handle = obj["creator_handle"]
        if not isinstance(handle, str) or not handle.strip():
            errors.append("creator_handle must be a non-empty string when provided")

    if "moved_to" in obj and obj["moved_to"] is not None:
        if not _is_http_url(obj["moved_to"]):
            errors.append(
                "moved_to must be a valid http:// or https:// URL when provided"
            )

    return errors


def validate_block_descriptor(block: dict[str, Any]) -> list[str]:
    """Validate a custom Studio block descriptor and return error messages."""
    if not isinstance(block, dict):
        return ["Block descriptor must be a JSON object"]

    errors: list[str] = []

    schema_version = block.get("schema_version")
    if not _is_strict_int(schema_version) or schema_version != BLOCK_SCHEMA_VERSION:
        errors.append(
            f"schema_version must equal {BLOCK_SCHEMA_VERSION}, got {schema_version!r}"
        )

    errors.extend(validate_id(block.get("block_id", ""), "block_id"))

    name = block.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("name must be a non-empty string")

    category = block.get("category")
    if category not in BLOCK_CATEGORIES:
        errors.append(
            f"category must be one of {BLOCK_CATEGORIES}, got {category!r}"
        )

    shape = block.get("shape")
    if shape not in BLOCK_SHAPES:
        errors.append(f"shape must be one of {BLOCK_SHAPES}, got {shape!r}")

    for list_field in ("inputs", "branches"):
        items = block.get(list_field)
        if not isinstance(items, list):
            errors.append(f"{list_field} must be a list")
            continue
        for idx, item in enumerate(items):
            if isinstance(item, dict):
                continue
            if isinstance(item, str) and item.strip():
                continue
            errors.append(
                f"{list_field}[{idx}] must be an object or non-empty string"
            )

    lua_template = block.get("lua_template")
    if not isinstance(lua_template, str) or not lua_template.strip():
        errors.append("lua_template must be a non-empty string")

    helper_module = block.get("helper_module")
    if helper_module is not None and (
        not isinstance(helper_module, str) or not helper_module.strip()
    ):
        errors.append("helper_module must be a non-empty string when provided")

    helper_lua = block.get("helper_lua")
    if helper_lua is not None and not isinstance(helper_lua, str):
        errors.append("helper_lua must be a string when provided")

    reverse_patterns = block.get("reverse_patterns")
    if reverse_patterns is not None:
        if not isinstance(reverse_patterns, list):
            errors.append("reverse_patterns must be a list when provided")
        else:
            for idx, pat in enumerate(reverse_patterns):
                if isinstance(pat, dict):
                    continue
                if isinstance(pat, str) and pat.strip():
                    continue
                errors.append(
                    f"reverse_patterns[{idx}] must be a non-empty string or object"
                )

    derived_from = block.get("derived_from")
    if derived_from is not None:
        valid_str = isinstance(derived_from, str) and bool(derived_from.strip())
        if not (valid_str or isinstance(derived_from, dict)):
            errors.append("derived_from must be a non-empty string or object")

    psct_template = block.get("psct_template")
    if psct_template is not None and (
        not isinstance(psct_template, str) or not psct_template.strip()
    ):
        errors.append("psct_template must be a non-empty string when provided")

    psct_patterns = block.get("psct_patterns")
    if psct_patterns is not None:
        if not isinstance(psct_patterns, list):
            errors.append("psct_patterns must be a list of regex strings when provided")
        else:
            for idx, pat in enumerate(psct_patterns):
                if not isinstance(pat, str) or not pat.strip():
                    errors.append(
                        f"psct_patterns[{idx}] must be a non-empty regex string"
                    )
                    continue
                try:
                    re.compile(pat)
                except re.error as exc:
                    errors.append(
                        f"psct_patterns[{idx}] is not a valid regex: {exc}"
                    )

    version = block.get("version")
    if version is not None and (not isinstance(version, str) or not version.strip()):
        errors.append("version must be a non-empty string when provided")

    sha256 = block.get("sha256")
    if sha256 is not None and (
        not isinstance(sha256, str) or not _SHA256_RE.match(sha256)
    ):
        errors.append("sha256 must be a 64-character hex SHA-256 string when provided")

    return errors


_MECHANICS_VOCAB_SECTION_KINDS: dict[str, str] = {
    "custom_types": "custom_type",
    "keywords": "keyword",
}


def _validate_mechanics_entry_dict(item: dict[str, Any], loc: str) -> list[str]:
    errors: list[str] = []
    if "name" in item and item["name"] is not None:
        if not isinstance(item["name"], str) or not item["name"].strip():
            errors.append(f"{loc}.name must be a non-empty string when provided")
    for text_field in ("rule_text", "summary", "kind", "source_pack"):
        if text_field in item and item[text_field] is not None:
            val = item[text_field]
            if not isinstance(val, str) or not val.strip():
                errors.append(
                    f"{loc}.{text_field} must be a non-empty string when provided"
                )
    for terms_field in ("match_terms", "trigger_terms"):
        if terms_field in item and item[terms_field] is not None:
            terms = item[terms_field]
            if not isinstance(terms, list):
                errors.append(
                    f"{loc}.{terms_field} must be a list of non-empty strings"
                )
            else:
                for tidx, term in enumerate(terms):
                    if not isinstance(term, str) or not term.strip():
                        errors.append(
                            f"{loc}.{terms_field}[{tidx}] must be a non-empty string"
                        )
    return errors


def extract_mechanics_vocab(mech: dict[str, Any]) -> list[dict[str, Any]]:
    """Return normalized {name, kind, trigger_terms, rule_text, source_pack} entries.

    Only entries from ``custom_types`` and ``keywords`` that define non-empty
    off-card rules (``rule_text`` or ``summary``) are included; standard
    custom Monster Types, counters, and archetype setcodes are excluded.
    """
    if not isinstance(mech, dict):
        return []
    cid = str(mech.get("creator_id") or "").strip()
    pid = str(mech.get("pack_id") or "").strip()
    default_source = f"{cid}/{pid}" if cid and pid else (pid or cid)
    vocab: list[dict[str, Any]] = []
    for field, default_kind in _MECHANICS_VOCAB_SECTION_KINDS.items():
        val = mech.get(field)
        items: list[Any]
        if isinstance(val, list):
            items = val
        elif isinstance(val, dict):
            items = [
                {"name": k, **v} if isinstance(v, dict) else {"name": k, "rule_text": str(v)}
                for k, v in val.items()
            ]
        else:
            continue
        for item in items:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                if not name:
                    continue
                rule_text = str(item.get("rule_text") or item.get("summary") or "").strip()
                if not rule_text:
                    continue
                raw_terms = item.get("trigger_terms")
                if raw_terms is None:
                    raw_terms = item.get("match_terms")
                if isinstance(raw_terms, list):
                    terms = [str(t).strip() for t in raw_terms if isinstance(t, str) and t.strip()]
                else:
                    terms = [name]
                kind = str(item.get("kind") or default_kind).strip()
                source_pack = str(item.get("source_pack") or default_source).strip()
                vocab.append(
                    {
                        "name": name,
                        "kind": kind,
                        "trigger_terms": terms or [name],
                        "rule_text": rule_text,
                        "source_pack": source_pack,
                    }
                )
    return vocab


def validate_mechanics_descriptor(mech: dict[str, Any]) -> list[str]:
    """Validate a custom mechanics descriptor and return error messages."""
    if not isinstance(mech, dict):
        return ["Mechanics descriptor must be a JSON object"]

    errors: list[str] = []

    if "schema_version" in mech and mech["schema_version"] is not None:
        sv = mech["schema_version"]
        if not _is_strict_int(sv) or sv != MECHANICS_SCHEMA_VERSION:
            errors.append(
                f"schema_version must equal {MECHANICS_SCHEMA_VERSION}, got {sv!r}"
            )

    for field in (
        "custom_types",
        "custom_races",
        "custom_counters",
        "custom_setcodes",
        "keywords",
    ):
        if field not in mech:
            errors.append(f"{field} is required")
            continue
        val = mech[field]
        if isinstance(val, list):
            for idx, item in enumerate(val):
                if isinstance(item, dict):
                    errors.extend(_validate_mechanics_entry_dict(item, f"{field}[{idx}]"))
                    continue
                if isinstance(item, str) and item.strip():
                    continue
                if _is_strict_int(item) and item >= 0:
                    continue
                errors.append(
                    f"{field}[{idx}] must be an object, non-empty string, or non-negative int"
                )
        elif isinstance(val, dict):
            for key, entry in val.items():
                if not isinstance(key, str) or not key.strip():
                    errors.append(f"{field} keys must be non-empty strings")
                elif isinstance(entry, dict):
                    errors.extend(_validate_mechanics_entry_dict(entry, f"{field}[{key!r}]"))
        else:
            errors.append(f"{field} must be a list or object")

    return errors


def validate_pinned_dependencies(deps: Any) -> list[str]:
    """Validate optional v2.1 pinned_dependencies entries on a pack descriptor."""
    if not isinstance(deps, list):
        return ["pinned_dependencies must be a list of dependency objects"]

    errors: list[str] = []
    for idx, dep in enumerate(deps):
        if not isinstance(dep, dict):
            errors.append(f"pinned_dependencies[{idx}] must be an object")
            continue

        errors.extend(
            _validate_pack_key(dep.get("pack_key", ""), f"pinned_dependencies[{idx}].pack_key")
        )
        errors.extend(
            validate_id(dep.get("block_id", ""), f"pinned_dependencies[{idx}].block_id")
        )

        pinned_version = dep.get("pinned_version")
        if not isinstance(pinned_version, str) or not pinned_version.strip():
            errors.append(
                f"pinned_dependencies[{idx}].pinned_version must be a non-empty string"
            )

        pinned_sha = dep.get("pinned_sha256")
        if not isinstance(pinned_sha, str) or (
            pinned_sha != "" and not _SHA256_RE.match(pinned_sha)
        ):
            errors.append(
                f"pinned_dependencies[{idx}].pinned_sha256 must be a 64-character hex string or empty"
            )

        bundled_fallback = dep.get("bundled_fallback")
        if not isinstance(bundled_fallback, bool):
            errors.append(
                f"pinned_dependencies[{idx}].bundled_fallback must be a boolean"
            )

        source_url = dep.get("source_url")
        if not isinstance(source_url, str) or (
            source_url != "" and not _is_valid_source_url(source_url)
        ):
            errors.append(
                f"pinned_dependencies[{idx}].source_url must be empty or a valid http://, https://, file:// URL, or local path"
            )

    return errors


def validate_creator_catalog(catalog: dict[str, Any]) -> list[str]:
    """Validate a creator-index.json catalog descriptor and return error messages."""
    if not isinstance(catalog, dict):
        return ["Creator catalog must be a JSON object"]

    errors: list[str] = []

    schema_version = catalog.get("schema_version")
    if (
        not _is_strict_int(schema_version)
        or schema_version != CREATOR_CATALOG_SCHEMA_VERSION
    ):
        errors.append(
            f"schema_version must equal {CREATOR_CATALOG_SCHEMA_VERSION}, got {schema_version!r}"
        )

    errors.extend(validate_id(catalog.get("creator_id", ""), "creator_id"))

    display_name = catalog.get("display_name")
    if not isinstance(display_name, str) or not display_name.strip():
        errors.append("display_name must be a non-empty string")

    updated_at = catalog.get("updated_at")
    if not isinstance(updated_at, str) or not updated_at.strip():
        errors.append("updated_at must be a non-empty string")

    errors.extend(_validate_creator_identity_fields(catalog))

    if "public_key" in catalog and catalog["public_key"] is not None:
        pub_key = catalog["public_key"]
        if not isinstance(pub_key, str) or not _SHA256_RE.match(pub_key):
            errors.append("public_key must be a 64-character hex Ed25519 public key")

    if "signature" in catalog and catalog["signature"] is not None:
        errors.extend(_validate_signature_block(catalog["signature"]))

    packs = catalog.get("packs")
    if not isinstance(packs, list):
        errors.append("packs must be a list of pack summary objects")
        return errors

    for idx, item in enumerate(packs):
        if not isinstance(item, dict):
            errors.append(f"packs[{idx}] must be an object")
            continue

        errors.extend(validate_id(item.get("pack_id", ""), f"packs[{idx}].pack_id"))
        errors.extend(
            _validate_pack_key(item.get("pack_key", ""), f"packs[{idx}].pack_key")
        )

        pack_version = item.get("pack_version")
        if not isinstance(pack_version, str) or not pack_version.strip():
            errors.append(f"packs[{idx}].pack_version must be a non-empty string")

        title = item.get("title")
        if not isinstance(title, str) or not title.strip():
            errors.append(f"packs[{idx}].title must be a non-empty string")

        description = item.get("description")
        if not isinstance(description, str):
            errors.append(f"packs[{idx}].description must be a string")

        card_count = item.get("card_count")
        if not _is_strict_int(card_count) or card_count < 0:
            errors.append(f"packs[{idx}].card_count must be a non-negative integer")

        pack_json_url = item.get("pack_json_url")
        if not _is_valid_source_url(pack_json_url):
            errors.append(
                f"packs[{idx}].pack_json_url must be a non-empty http://, https://, file:// URL, or local path"
            )

        compat_sha = item.get("compat_sha256")
        if not isinstance(compat_sha, str) or not _SHA256_RE.match(compat_sha):
            errors.append(
                f"packs[{idx}].compat_sha256 must be a 64-character hex SHA-256 string"
            )

        art_privacy = item.get("art_privacy")
        if art_privacy not in ART_PRIVACY_MODES:
            errors.append(
                f"packs[{idx}].art_privacy must be one of {ART_PRIVACY_MODES}, got {art_privacy!r}"
            )

    return errors


def validate_pack_descriptor(desc: dict[str, Any]) -> list[str]:
    """Validate a v1 or v2 pack.json descriptor dictionary and return error messages."""
    if not isinstance(desc, dict):
        return ["Pack descriptor must be a JSON object"]

    errors: list[str] = []

    schema_version = desc.get("schema_version")
    if (
        not _is_strict_int(schema_version)
        or schema_version not in SUPPORTED_PACK_SCHEMA_VERSIONS
    ):
        errors.append(
            f"schema_version must be one of {SUPPORTED_PACK_SCHEMA_VERSIONS}, got {schema_version!r}"
        )

    errors.extend(validate_id(desc.get("creator_id", ""), "creator_id"))
    errors.extend(validate_id(desc.get("pack_id", ""), "pack_id"))

    if "pack_version" in desc and desc["pack_version"] is not None:
        pv = desc["pack_version"]
        if not isinstance(pv, str) or not pv.strip():
            errors.append("pack_version must be a non-empty string")

    if "source_url" in desc and desc["source_url"] is not None:
        if not _is_valid_source_url(desc["source_url"]):
            errors.append(
                "source_url must be a non-empty http://, https://, file:// URL, or local path"
            )

    compat_sha = desc.get("compat_sha256")
    if not isinstance(compat_sha, str) or not _SHA256_RE.match(compat_sha):
        errors.append("compat_sha256 must be a 64-character hex SHA-256 string")

    pic_template = desc.get("pic_url_template")
    if pic_template is not None and pic_template != "":
        if not isinstance(pic_template, str) or "{}" not in pic_template:
            errors.append(
                "pic_url_template must be a string containing '{}' placeholder"
            )

    for int_list_field in ("passcodes", "system_ids"):
        items = desc.get(int_list_field)
        if not isinstance(items, list):
            errors.append(f"{int_list_field} must be a list of non-negative integers")
            continue
        for idx, item in enumerate(items):
            if not _is_strict_int(item) or item < 0:
                errors.append(
                    f"{int_list_field}[{idx}] must be a non-negative integer, got {item!r}"
                )

    for hex_list_field in ("setcodes", "counters"):
        items = desc.get(hex_list_field)
        if not isinstance(items, list):
            errors.append(f"{hex_list_field} must be a list of integers or hex strings")
            continue
        for idx, item in enumerate(items):
            parsed = _parse_int_or_hex(item)
            if parsed is None or parsed < 0:
                errors.append(
                    f"{hex_list_field}[{idx}] must be a non-negative int or hex string, got {item!r}"
                )

    race_bits = desc.get("race_bits")
    if not isinstance(race_bits, list):
        errors.append("race_bits must be a list of integers in 0..63")
    else:
        for idx, bit in enumerate(race_bits):
            if not _is_strict_int(bit) or not (0 <= bit <= 63):
                errors.append(
                    f"race_bits[{idx}] must be an integer in 0..63, got {bit!r}"
                )

    errors.extend(_validate_file_digest_map(desc.get("files"), "files"))

    # Optional v2 fields.
    if "art_files" in desc and desc["art_files"] is not None:
        errors.extend(_validate_file_digest_map(desc["art_files"], "art_files"))

    if "art_sha256" in desc and desc["art_sha256"] is not None:
        art_sha = desc["art_sha256"]
        if not isinstance(art_sha, str) or not _SHA256_RE.match(art_sha):
            errors.append("art_sha256 must be a 64-character hex SHA-256 string")

    if "art_revision" in desc and desc["art_revision"] is not None:
        rev = desc["art_revision"]
        if not _is_strict_int(rev) or rev < 0:
            errors.append("art_revision must be a non-negative integer")

    if "art_substantive" in desc and desc["art_substantive"] is not None:
        if not isinstance(desc["art_substantive"], bool):
            errors.append("art_substantive must be a boolean")

    if "art_privacy" in desc and desc["art_privacy"] is not None:
        if desc["art_privacy"] not in ART_PRIVACY_MODES:
            errors.append(
                f"art_privacy must be one of {ART_PRIVACY_MODES}, got {desc['art_privacy']!r}"
            )

    if "art_base_url" in desc and desc["art_base_url"] is not None:
        art_base = desc["art_base_url"]
        if art_base != "" and not _is_valid_source_url(art_base):
            errors.append(
                "art_base_url must be a valid http://, https://, file:// URL, or local path"
            )

    if "art_fallback_mode" in desc and desc["art_fallback_mode"] is not None:
        if desc["art_fallback_mode"] not in ART_FALLBACK_MODES:
            errors.append(
                f"art_fallback_mode must be one of {ART_FALLBACK_MODES}, got {desc['art_fallback_mode']!r}"
            )

    for block_list_field in ("blocks", "derived_blocks"):
        if block_list_field in desc and desc[block_list_field] is not None:
            block_list = desc[block_list_field]
            if not isinstance(block_list, list):
                errors.append(f"{block_list_field} must be a list of block descriptors")
            else:
                for idx, blk in enumerate(block_list):
                    for err in validate_block_descriptor(blk):
                        errors.append(f"{block_list_field}[{idx}]: {err}")

    if "mechanics" in desc and desc["mechanics"] is not None:
        for err in validate_mechanics_descriptor(desc["mechanics"]):
            errors.append(f"mechanics: {err}")

    # Optional v2.1 fields.
    if "schema_minor" in desc and desc["schema_minor"] is not None:
        sm = desc["schema_minor"]
        if not _is_strict_int(sm) or sm < 0:
            errors.append("schema_minor must be a non-negative integer")

    if "pinned_dependencies" in desc and desc["pinned_dependencies"] is not None:
        errors.extend(validate_pinned_dependencies(desc["pinned_dependencies"]))

    errors.extend(_validate_creator_identity_fields(desc))

    if "signature" in desc and desc["signature"] is not None:
        errors.extend(_validate_signature_block(desc["signature"]))

    return errors


def _canonical_json_bytes(
    obj: dict[str, Any], excluded_keys: frozenset[str], label: str
) -> bytes:
    if not isinstance(obj, dict):
        raise TypeError(f"{label} must be a dictionary")
    filtered = {k: v for k, v in obj.items() if k not in excluded_keys}
    encoded = json.dumps(
        filtered,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return encoded.encode("utf-8")


def canonical_pack_signing_payload(desc: dict[str, Any]) -> bytes:
    """Return canonical UTF-8 JSON bytes over desc excluding volatile/unsigned keys."""
    return _canonical_json_bytes(desc, _UNSIGNED_PACK_KEYS, "Pack descriptor")


def canonical_catalog_signing_payload(catalog: dict[str, Any]) -> bytes:
    """Return canonical UTF-8 JSON bytes over catalog excluding unsigned keys."""
    return _canonical_json_bytes(catalog, _UNSIGNED_CATALOG_KEYS, "Creator catalog")


__all__ = [
    "PACK_SCHEMA_VERSION",
    "SUPPORTED_PACK_SCHEMA_VERSIONS",
    "CREATOR_CATALOG_SCHEMA_VERSION",
    "BLOCK_SCHEMA_VERSION",
    "MECHANICS_SCHEMA_VERSION",
    "REPLAY_SNAPSHOT_SCHEMA_VERSION",
    "STUDIO_STATE_SCHEMA_VERSION",
    "CONFLICT_POLICIES",
    "ART_PRIVACY_MODES",
    "ART_FALLBACK_MODES",
    "P2P_TUNNEL_MODES",
    "STUDIO_SETTINGS_DEFAULTS",
    "BLOCK_CATEGORIES",
    "BLOCK_SHAPES",
    "ID_RE",
    "CREATOR_ANCHOR_RE",
    "CUSTOM_PASSCODE_MIN",
    "CUSTOM_PASSCODE_MAX",
    "PASSCODE_BLOCK_SIZE",
    "TOTAL_PASSCODE_BLOCKS",
    "RESERVED_CREATOR_ID",
    "RESERVED_PASSCODE_BLOCK",
    "normalize_id",
    "validate_id",
    "validate_creator_anchor",
    "validate_block_descriptor",
    "extract_mechanics_vocab",
    "validate_mechanics_descriptor",
    "validate_pinned_dependencies",
    "validate_creator_catalog",
    "validate_pack_descriptor",
    "canonical_pack_signing_payload",
    "canonical_catalog_signing_payload",
]
