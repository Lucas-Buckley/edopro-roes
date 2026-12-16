"""Zero-dependency RFC 8032 Ed25519 signatures and TOFU pinning for pack descriptors."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import os
import secrets
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from studio.core.schemas import (
    canonical_catalog_signing_payload,
    canonical_pack_signing_payload,
    validate_id,
)

# Curve25519 / Ed25519 constants (RFC 8032 Section 5.1)
_P = 2**255 - 19
_Q = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = ((y * y - 1) * pow(_D * y * y + 1, _P - 2, _P)) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _recover_x(_BY, 0)
assert _BX is not None
_B = (_BX, _BY, 1, (_BX * _BY) % _P)
_IDENTITY = (0, 1, 1, 0)


def _point_add(
    p1: tuple[int, int, int, int], p2: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (t1 * 2 * _D * t2) % _P
    d = (z1 * 2 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return (
        (e * f) % _P,
        (g * h) % _P,
        (f * g) % _P,
        (e * h) % _P,
    )


def _point_double(p1: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x1, y1, z1, _ = p1
    a = (x1 * x1) % _P
    b = (y1 * y1) % _P
    c = (2 * z1 * z1) % _P
    d = (-a) % _P
    e = ((x1 + y1) ** 2 - a - b) % _P
    g = (d + b) % _P
    f = (g - c) % _P
    h = (d - b) % _P
    return (
        (e * f) % _P,
        (g * h) % _P,
        (f * g) % _P,
        (e * h) % _P,
    )


def _scalar_mult(
    point: tuple[int, int, int, int], scalar: int
) -> tuple[int, int, int, int]:
    acc = _IDENTITY
    addend = point
    k = scalar
    while k > 0:
        if k & 1:
            acc = _point_add(acc, addend)
        addend = _point_double(addend)
        k >>= 1
    return acc


def _encode_point(point: tuple[int, int, int, int]) -> bytes:
    x, y, z, _ = point
    z_inv = pow(z, _P - 2, _P)
    nx = (x * z_inv) % _P
    ny = (y * z_inv) % _P
    out = bytearray(ny.to_bytes(32, "little"))
    if nx & 1:
        out[31] |= 0x80
    return bytes(out)


def _decode_point(raw: bytes) -> tuple[int, int, int, int] | None:
    if len(raw) != 32:
        return None
    y_int = int.from_bytes(raw, "little")
    sign = (y_int >> 255) & 1
    y = y_int & ((1 << 255) - 1)
    if y >= _P:
        return None
    # RFC 8032 Section 5.1.3 decompression formula
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    v3 = (v * v * v) % _P
    v7 = (v3 * v3 * v) % _P
    x = (u * v3 * pow((u * v7) % _P, (_P - 5) // 8, _P)) % _P
    if (v * x * x - u) % _P != 0:
        x = (x * _I) % _P
        if (v * x * x - u) % _P != 0:
            return None
    if x == 0 and sign == 1:
        return None
    if (x & 1) != sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def _clamp_scalar(digest_prefix: bytes) -> int:
    a = int.from_bytes(digest_prefix, "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return a


def ed25519_keygen(seed: bytes | None = None) -> tuple[bytes, bytes]:
    """Return (private_seed_32b, public_key_32b) using RFC 8032 Ed25519."""
    if seed is None:
        seed = secrets.token_bytes(32)
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes")
    seed_bytes = bytes(seed)
    digest = hashlib.sha512(seed_bytes).digest()
    a = _clamp_scalar(digest[:32])
    pub = _encode_point(_scalar_mult(_B, a))
    return seed_bytes, pub


def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    """Sign message with a 32-byte Ed25519 seed and return the 64-byte signature."""
    if not isinstance(seed, (bytes, bytearray)) or len(seed) != 32:
        raise ValueError("Ed25519 private seed must be exactly 32 bytes")
    if not isinstance(message, (bytes, bytearray)):
        raise TypeError("message must be bytes")
    msg = bytes(message)
    digest = hashlib.sha512(bytes(seed)).digest()
    a = _clamp_scalar(digest[:32])
    prefix = digest[32:]
    pub = _encode_point(_scalar_mult(_B, a))

    r = int.from_bytes(hashlib.sha512(prefix + msg).digest(), "little") % _Q
    r_bytes = _encode_point(_scalar_mult(_B, r))
    k = int.from_bytes(hashlib.sha512(r_bytes + pub + msg).digest(), "little") % _Q
    s = (r + k * a) % _Q
    return r_bytes + s.to_bytes(32, "little")


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify a 64-byte RFC 8032 Ed25519 signature."""
    if (
        not isinstance(public_key, (bytes, bytearray))
        or len(public_key) != 32
        or not isinstance(signature, (bytes, bytearray))
        or len(signature) != 64
        or not isinstance(message, (bytes, bytearray))
    ):
        return False
    pub_bytes = bytes(public_key)
    sig_bytes = bytes(signature)
    msg = bytes(message)

    a_point = _decode_point(pub_bytes)
    r_point = _decode_point(sig_bytes[:32])
    if a_point is None or r_point is None:
        return False

    s = int.from_bytes(sig_bytes[32:], "little")
    if s >= _Q:
        return False

    k = int.from_bytes(hashlib.sha512(sig_bytes[:32] + pub_bytes + msg).digest(), "little") % _Q
    lhs = _scalar_mult(_B, s)
    rhs = _point_add(r_point, _scalar_mult(a_point, k))
    return hmac.compare_digest(_encode_point(lhs), _encode_point(rhs))


def bytes_to_hex(data: bytes) -> str:
    """Encode raw bytes to lowercase hex."""
    return data.hex()


def hex_to_bytes(text: str, expected_len: int | None = None) -> bytes:
    """Decode hex string and optionally validate exact byte length."""
    if not isinstance(text, str):
        raise ValueError("Expected hex string")
    raw = bytes.fromhex(text.strip())
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(f"Expected {expected_len} bytes, got {len(raw)}")
    return raw


def bytes_to_b64url(data: bytes) -> str:
    """Encode raw bytes to unpadded base64url."""
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def b64url_to_bytes(text: str, expected_len: int | None = None) -> bytes:
    """Decode unpadded or padded base64url string and optionally check length."""
    if not isinstance(text, str):
        raise ValueError("Expected base64url string")
    padded = text.strip()
    padded += "=" * ((4 - len(padded) % 4) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(f"Expected {expected_len} bytes, got {len(raw)}")
    return raw


def generate_keypair() -> dict[str, str]:
    """Generate a fresh Ed25519 keypair serialized as lowercase hex strings."""
    priv, pub = ed25519_keygen()
    return {
        "alg": "ed25519",
        "public_key": bytes_to_hex(pub),
        "private_key": bytes_to_hex(priv),
    }


def _atomic_write_secret_json(path: Path, payload: dict[str, Any]) -> None:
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
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _validate_creator_id_arg(creator_id: str, field_name: str = "creator_id") -> None:
    id_errors = validate_id(creator_id, field_name)
    if id_errors:
        raise ValueError("; ".join(id_errors))


def _validate_keypair_data(
    data: Any,
    creator_id: str,
    *,
    source_label: str,
    allow_missing_public: bool = False,
) -> dict[str, str]:
    if not isinstance(data, dict):
        raise ValueError(f"Invalid keypair JSON in {source_label}")
    alg = data.get("alg")
    if alg is not None and alg != "ed25519":
        raise ValueError(f"Unsupported keypair algorithm in {source_label}: {alg!r}")
    priv_hex = str(data.get("private_key", "")).strip().lower()
    priv_bytes = hex_to_bytes(priv_hex, expected_len=32)
    _, derived_pub = ed25519_keygen(priv_bytes)
    raw_pub = data.get("public_key")
    if raw_pub is None and allow_missing_public:
        pub_bytes = derived_pub
    else:
        pub_hex = str(raw_pub or "").strip().lower()
        pub_bytes = hex_to_bytes(pub_hex, expected_len=32)
        if not hmac.compare_digest(derived_pub, pub_bytes):
            raise ValueError(f"Public key mismatch in {source_label}")
    return {
        "creator_id": creator_id,
        "alg": "ed25519",
        "public_key": pub_bytes.hex(),
        "private_key": priv_bytes.hex(),
    }


def load_or_create_creator_keypair(key_dir: Path, creator_id: str) -> dict[str, str]:
    """Load an existing creator Ed25519 keypair or create and persist a new one."""
    _validate_creator_id_arg(creator_id)

    directory = Path(key_dir)
    key_path = directory / f"{creator_id}.ed25519.json"
    if key_path.is_file():
        data = json.loads(key_path.read_text(encoding="utf-8"))
        return _validate_keypair_data(data, creator_id, source_label=str(key_path))

    kp = generate_keypair()
    record = {
        "creator_id": creator_id,
        "alg": "ed25519",
        "public_key": kp["public_key"],
        "private_key": kp["private_key"],
    }
    _atomic_write_secret_json(key_path, record)
    return record


def export_creator_keypair(key_dir: Path, creator_id: str) -> dict[str, str]:
    """Load and return an existing creator Ed25519 keypair without creating one."""
    _validate_creator_id_arg(creator_id)
    key_path = Path(key_dir) / f"{creator_id}.ed25519.json"
    if not key_path.is_file():
        raise FileNotFoundError(f"Creator keypair not found: {key_path}")
    data = json.loads(key_path.read_text(encoding="utf-8"))
    return _validate_keypair_data(data, creator_id, source_label=str(key_path))


def import_creator_keypair(
    key_dir: Path, creator_id: str, key_data: dict[str, Any]
) -> dict[str, str]:
    """Validate and persist an imported creator Ed25519 keypair under creator_id."""
    _validate_creator_id_arg(creator_id)
    record = _validate_keypair_data(
        key_data,
        creator_id,
        source_label="key_data",
        allow_missing_public=True,
    )
    key_path = Path(key_dir) / f"{creator_id}.ed25519.json"
    _atomic_write_secret_json(key_path, record)
    return record


def migrate_creator_keypair(
    key_dir: Path, old_creator_id: str, new_creator_id: str
) -> dict[str, str]:
    """Copy old_creator_id's keypair to new_creator_id if present and target doesn't exist."""
    _validate_creator_id_arg(old_creator_id, "old_creator_id")
    _validate_creator_id_arg(new_creator_id, "new_creator_id")
    directory = Path(key_dir)
    old_path = directory / f"{old_creator_id}.ed25519.json"
    new_path = directory / f"{new_creator_id}.ed25519.json"
    if not new_path.is_file() and old_path.is_file():
        old_record = export_creator_keypair(directory, old_creator_id)
        return import_creator_keypair(directory, new_creator_id, old_record)
    return load_or_create_creator_keypair(directory, new_creator_id)


def _sign_with_payload(
    obj: dict[str, Any],
    payload_fn: Callable[[dict[str, Any]], bytes],
    private_key_hex: str,
    public_key_hex: str,
) -> dict[str, Any]:
    priv_bytes = hex_to_bytes(private_key_hex, expected_len=32)
    pub_bytes = hex_to_bytes(public_key_hex, expected_len=32)
    _, derived_pub = ed25519_keygen(priv_bytes)
    if not hmac.compare_digest(derived_pub, pub_bytes):
        raise ValueError("public_key_hex does not match private_key_hex")

    updated = copy.deepcopy(obj)
    payload = payload_fn(updated)
    payload_sha = hashlib.sha256(payload).hexdigest()
    sig_hex = ed25519_sign(priv_bytes, payload).hex()
    updated["signature"] = {
        "alg": "ed25519",
        "public_key": pub_bytes.hex(),
        "sig": sig_hex,
        "signed_payload_sha256": payload_sha,
    }
    return updated


def sign_pack_descriptor(
    desc: dict[str, Any], private_key_hex: str, public_key_hex: str
) -> dict[str, Any]:
    """Sign a pack descriptor's canonical payload and return a copy with signature attached."""
    return _sign_with_payload(
        desc, canonical_pack_signing_payload, private_key_hex, public_key_hex
    )


def sign_creator_catalog(
    catalog: dict[str, Any], private_key_hex: str, public_key_hex: str
) -> dict[str, Any]:
    """Sign a creator catalog's canonical payload and return a copy with signature attached."""
    return _sign_with_payload(
        catalog, canonical_catalog_signing_payload, private_key_hex, public_key_hex
    )


def _verify_signed_object(
    obj: dict[str, Any], payload_fn: Callable[[dict[str, Any]], bytes]
) -> tuple[bool, str, str | None]:
    sig_block = obj.get("signature")
    if sig_block is None:
        return (True, "unsigned", None)

    if not isinstance(sig_block, dict) or sig_block.get("alg") != "ed25519":
        return (False, "invalid_signature", None)

    try:
        pub_bytes = hex_to_bytes(str(sig_block.get("public_key", "")), expected_len=32)
        sig_bytes = hex_to_bytes(str(sig_block.get("sig", "")), expected_len=64)
    except ValueError:
        return (False, "invalid_signature", None)

    payload = payload_fn(obj)
    declared_sha = sig_block.get("signed_payload_sha256")
    if declared_sha is not None:
        expected_sha = hashlib.sha256(payload).hexdigest()
        if not isinstance(declared_sha, str) or not hmac.compare_digest(
            declared_sha.strip().lower(), expected_sha
        ):
            return (False, "invalid_signature", None)

    if not ed25519_verify(pub_bytes, payload, sig_bytes):
        return (False, "invalid_signature", None)

    return (True, "verified", pub_bytes.hex())


def verify_creator_catalog_signature(
    catalog: dict[str, Any],
) -> tuple[bool, str, str | None]:
    """Verify a creator catalog's optional Ed25519 signature."""
    if not isinstance(catalog, dict):
        return (False, "invalid_signature", None)
    ok, status, sig_pub_hex = _verify_signed_object(
        catalog, canonical_catalog_signing_payload
    )
    if not ok:
        return (False, "invalid_signature", None)
    if status == "unsigned" or sig_pub_hex is None:
        return (True, "unsigned", None)
    declared_pub = catalog.get("public_key")
    if declared_pub is not None:
        if not isinstance(declared_pub, str) or not declared_pub.strip():
            return (False, "invalid_signature", None)
        if not hmac.compare_digest(declared_pub.strip().lower(), sig_pub_hex):
            return (False, "invalid_signature", None)
    return (True, "verified", sig_pub_hex)


def _parse_creator_pin(raw: Any) -> tuple[str | None, str]:
    """Extract (public_key_hex_or_None, creator_anchor) from a creator_pins entry."""
    if isinstance(raw, str):
        key = raw.strip().lower()
        return (key if key else None, "")
    if isinstance(raw, dict):
        raw_key = raw.get("public_key")
        key = (
            raw_key.strip().lower()
            if isinstance(raw_key, str) and raw_key.strip()
            else None
        )
        raw_anchor = raw.get("creator_anchor")
        anchor = raw_anchor.strip() if isinstance(raw_anchor, str) else ""
        return (key, anchor)
    return (None, "")


def verify_pack_tofu(
    desc: dict[str, Any],
    tofu_pins: dict[str, str],
    allow_unsigned: bool = True,
    *,
    creator_pins: dict[str, Any] | None = None,
    allow_key_rotation: bool = False,
) -> tuple[bool, str, str | None]:
    """Verify a pack descriptor signature against Trust-On-First-Use and creator pins."""
    if not isinstance(desc, dict):
        return (False, "invalid_descriptor", None)
    creator_id = desc.get("creator_id")
    pack_id = desc.get("pack_id")
    if not isinstance(creator_id, str) or not isinstance(pack_id, str) or not creator_id or not pack_id:
        return (False, "invalid_descriptor", None)

    pack_key = f"{creator_id}/{pack_id}"
    pinned_raw = tofu_pins.get(pack_key) if isinstance(tofu_pins, dict) else None
    pinned_key = pinned_raw.strip().lower() if isinstance(pinned_raw, str) and pinned_raw.strip() else None

    ok_sig, sig_status, sig_pub_hex = _verify_signed_object(
        desc, canonical_pack_signing_payload
    )
    if sig_status == "unsigned":
        if pinned_key is not None:
            return (False, "missing_signature_for_signed_pack", None)
        if allow_unsigned:
            return (True, "unsigned", None)
        return (False, "unsigned_rejected", None)
    if not ok_sig or sig_pub_hex is None:
        return (False, "invalid_signature", None)

    incoming_anchor = str(desc.get("creator_anchor") or "").strip()

    if pinned_key is not None and not hmac.compare_digest(pinned_key, sig_pub_hex):
        _, pinned_anchor = (
            _parse_creator_pin(creator_pins.get(creator_id))
            if isinstance(creator_pins, dict)
            else (None, "")
        )
        if pinned_anchor and incoming_anchor and pinned_anchor == incoming_anchor:
            if allow_key_rotation:
                return (True, "verified_key_rotated", sig_pub_hex)
            return (False, "creator_key_rotation_required", sig_pub_hex)
        return (False, "tofu_key_mismatch", None)

    creator_pin_matched = False
    if isinstance(creator_pins, dict):
        if creator_id in creator_pins:
            pinned_creator_key, pinned_anchor = _parse_creator_pin(creator_pins[creator_id])
            if pinned_creator_key is not None:
                if not hmac.compare_digest(pinned_creator_key, sig_pub_hex):
                    if pinned_anchor and incoming_anchor and pinned_anchor == incoming_anchor:
                        if allow_key_rotation:
                            return (True, "verified_key_rotated", sig_pub_hex)
                        return (False, "creator_key_rotation_required", sig_pub_hex)
                    return (False, "creator_key_mismatch", None)
                creator_pin_matched = True
        elif incoming_anchor:
            for other_id, other_raw in creator_pins.items():
                if other_id == creator_id:
                    continue
                other_key, other_anchor = _parse_creator_pin(other_raw)
                if other_anchor and other_anchor == incoming_anchor:
                    if other_key is None or hmac.compare_digest(other_key, sig_pub_hex):
                        return (True, "verified_renamed", sig_pub_hex)
                    if allow_key_rotation:
                        return (True, "verified_key_rotated", sig_pub_hex)
                    return (False, "creator_key_rotation_required", sig_pub_hex)

    if pinned_key is not None or creator_pin_matched:
        return (True, "verified", sig_pub_hex)

    return (True, "tofu_pinned_new", sig_pub_hex)
