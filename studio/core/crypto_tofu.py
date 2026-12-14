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
from pathlib import Path
from typing import Any

from studio.core.schemas import canonical_pack_signing_payload, validate_id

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


def load_or_create_creator_keypair(key_dir: Path, creator_id: str) -> dict[str, str]:
    """Load an existing creator Ed25519 keypair or create and persist a new one."""
    id_errors = validate_id(creator_id, "creator_id")
    if id_errors:
        raise ValueError("; ".join(id_errors))

    directory = Path(key_dir)
    key_path = directory / f"{creator_id}.ed25519.json"
    if key_path.is_file():
        data = json.loads(key_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError(f"Invalid keypair JSON in {key_path}")
        priv_hex = str(data.get("private_key", "")).strip().lower()
        pub_hex = str(data.get("public_key", "")).strip().lower()
        priv_bytes = hex_to_bytes(priv_hex, expected_len=32)
        pub_bytes = hex_to_bytes(pub_hex, expected_len=32)
        _, derived_pub = ed25519_keygen(priv_bytes)
        if not hmac.compare_digest(derived_pub, pub_bytes):
            raise ValueError(f"Public key mismatch in {key_path}")
        return {
            "creator_id": creator_id,
            "alg": "ed25519",
            "public_key": pub_hex,
            "private_key": priv_hex,
        }

    kp = generate_keypair()
    record = {
        "creator_id": creator_id,
        "alg": "ed25519",
        "public_key": kp["public_key"],
        "private_key": kp["private_key"],
    }
    _atomic_write_secret_json(key_path, record)
    return record


def sign_pack_descriptor(
    desc: dict[str, Any], private_key_hex: str, public_key_hex: str
) -> dict[str, Any]:
    """Sign a pack descriptor's canonical payload and return a copy with signature attached."""
    priv_bytes = hex_to_bytes(private_key_hex, expected_len=32)
    pub_bytes = hex_to_bytes(public_key_hex, expected_len=32)
    _, derived_pub = ed25519_keygen(priv_bytes)
    if not hmac.compare_digest(derived_pub, pub_bytes):
        raise ValueError("public_key_hex does not match private_key_hex")

    updated = copy.deepcopy(desc)
    payload = canonical_pack_signing_payload(updated)
    payload_sha = hashlib.sha256(payload).hexdigest()
    sig_hex = ed25519_sign(priv_bytes, payload).hex()
    updated["signature"] = {
        "alg": "ed25519",
        "public_key": pub_bytes.hex(),
        "sig": sig_hex,
        "signed_payload_sha256": payload_sha,
    }
    return updated


def verify_pack_tofu(
    desc: dict[str, Any],
    tofu_pins: dict[str, str],
    allow_unsigned: bool = True,
) -> tuple[bool, str, str | None]:
    """Verify a pack descriptor signature against Trust-On-First-Use pins."""
    if not isinstance(desc, dict):
        return (False, "invalid_descriptor", None)
    creator_id = desc.get("creator_id")
    pack_id = desc.get("pack_id")
    if not isinstance(creator_id, str) or not isinstance(pack_id, str) or not creator_id or not pack_id:
        return (False, "invalid_descriptor", None)

    pack_key = f"{creator_id}/{pack_id}"
    pinned_raw = tofu_pins.get(pack_key) if isinstance(tofu_pins, dict) else None
    pinned_key = pinned_raw.strip().lower() if isinstance(pinned_raw, str) and pinned_raw.strip() else None

    sig_block = desc.get("signature")
    if sig_block is None:
        if pinned_key is not None:
            return (False, "missing_signature_for_signed_pack", None)
        if allow_unsigned:
            return (True, "unsigned", None)
        return (False, "unsigned_rejected", None)

    if not isinstance(sig_block, dict) or sig_block.get("alg") != "ed25519":
        return (False, "invalid_signature", None)

    try:
        pub_bytes = hex_to_bytes(str(sig_block.get("public_key", "")), expected_len=32)
        sig_bytes = hex_to_bytes(str(sig_block.get("sig", "")), expected_len=64)
    except ValueError:
        return (False, "invalid_signature", None)

    payload = canonical_pack_signing_payload(desc)
    declared_sha = sig_block.get("signed_payload_sha256")
    if declared_sha is not None:
        expected_sha = hashlib.sha256(payload).hexdigest()
        if not isinstance(declared_sha, str) or not hmac.compare_digest(
            declared_sha.strip().lower(), expected_sha
        ):
            return (False, "invalid_signature", None)

    if not ed25519_verify(pub_bytes, payload, sig_bytes):
        return (False, "invalid_signature", None)

    sig_pub_hex = pub_bytes.hex()
    if pinned_key is not None:
        if not hmac.compare_digest(pinned_key, sig_pub_hex):
            return (False, "tofu_key_mismatch", None)
        return (True, "verified", sig_pub_hex)

    return (True, "tofu_pinned_new", sig_pub_hex)
