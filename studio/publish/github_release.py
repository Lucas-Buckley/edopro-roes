"""Pack Schema v2 bundle builder and serverless GitHub Release publisher."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import mimetypes
import re
import sqlite3
import tarfile
import urllib.parse
from pathlib import Path
from typing import Any

from studio.core.crypto_tofu import load_or_create_creator_keypair, sign_pack_descriptor
from studio.core.schemas import (
    ART_FALLBACK_MODES,
    ART_PRIVACY_MODES,
    PACK_SCHEMA_VERSION,
    normalize_id,
    validate_block_descriptor,
    validate_id,
    validate_mechanics_descriptor,
    validate_pack_descriptor,
)
from studio.publish.github_auth import (
    GITHUB_API_BASE,
    HttpFn,
    github_api_headers,
    github_http_json,
    github_http_request,
)


class GitHubReleaseError(RuntimeError):
    """Raised when pack bundling or GitHub Release publishing fails."""

    def __init__(self, message: str, status: int = 0, payload: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.payload = payload


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _build_deterministic_targz(entries: list[tuple[str, bytes]]) -> bytes:
    """Create a deterministic USTAR gzip tarball with zeroed metadata."""
    raw_tar = io.BytesIO()
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        for arcname, payload in sorted(entries, key=lambda kv: kv[0]):
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(payload)
            ti.mtime = 0
            ti.uid = 0
            ti.gid = 0
            ti.uname = ""
            ti.gname = ""
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(payload))

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=gz_buf, mtime=0) as gf:
        gf.write(raw_tar.getvalue())
    return gz_buf.getvalue()


def _inspect_cdb_metadata(cdb_path: Path) -> tuple[set[int], set[int], set[int]]:
    """Extract passcodes, 16-bit setcodes, and custom race bits (>= 30) from a .cdb."""
    passcodes: set[int] = set()
    setcodes: set[int] = set()
    race_bits: set[int] = set()
    conn = sqlite3.connect(cdb_path)
    try:
        for cid, setcode, race in conn.execute("SELECT id, setcode, race FROM datas"):
            if cid is not None and int(cid) >= 0:
                passcodes.add(int(cid))
            sc = int(setcode or 0)
            for shift in (0, 16, 32, 48):
                chunk = (sc >> shift) & 0xFFFF
                if chunk:
                    setcodes.add(chunk)
            r = int(race or 0)
            for bit in range(30, 64):
                if (r >> bit) & 1:
                    race_bits.add(bit)
    finally:
        conn.close()
    return passcodes, setcodes, race_bits


def _inspect_strings_conf(text: str) -> tuple[set[int], set[int], set[int]]:
    """Extract setcodes, counters, and system IDs from strings.conf text."""
    setcodes: set[int] = set()
    counters: set[int] = set()
    system_ids: set[int] = set()
    for match in re.finditer(r"^!setname\s+0x([0-9a-fA-F]+)", text, re.MULTILINE):
        val = int(match.group(1), 16) & 0xFFFF
        if val:
            setcodes.add(val)
    for match in re.finditer(r"^!counter\s+0x([0-9a-fA-F]+)", text, re.MULTILINE):
        counters.add(int(match.group(1), 16))
    for match in re.finditer(r"^!system\s+(\d+)", text, re.MULTILINE):
        system_ids.add(int(match.group(1)))
    return setcodes, counters, system_ids


def _collect_workspace_files(
    pack_dir: Path,
    norm_pack_id: str,
) -> tuple[
    dict[str, bytes],
    dict[str, bytes],
    dict[str, str],
    list[dict[str, Any]],
    dict[str, Any] | None,
    set[int],
    set[int],
    set[int],
    set[int],
    set[int],
]:
    gameplay: dict[str, bytes] = {}
    art_entries: dict[str, bytes] = {}
    art_file_paths: dict[str, str] = {}
    blocks: list[dict[str, Any]] = []
    mechanics: dict[str, Any] | None = None

    passcodes: set[int] = set()
    setcodes: set[int] = set()
    race_bits: set[int] = set()
    system_ids: set[int] = set()
    counters: set[int] = set()

    cdb_files = sorted(pack_dir.glob("*.cdb"))
    if not cdb_files and (pack_dir / "expansions").is_dir():
        cdb_files = sorted((pack_dir / "expansions").glob("*.cdb"))
    for cdb_path in cdb_files:
        gameplay[cdb_path.name] = cdb_path.read_bytes()
        p_ids, sc_ids, r_bits = _inspect_cdb_metadata(cdb_path)
        passcodes.update(p_ids)
        setcodes.update(sc_ids)
        race_bits.update(r_bits)

    strings_path = pack_dir / "strings.conf"
    if strings_path.is_file():
        raw_strings = strings_path.read_bytes()
        gameplay["strings.conf"] = raw_strings
        s_sc, s_ctr, s_sys = _inspect_strings_conf(raw_strings.decode("utf-8", errors="replace"))
        setcodes.update(s_sc)
        counters.update(s_ctr)
        system_ids.update(s_sys)

    lflists_dir = pack_dir / "lflists"
    if lflists_dir.is_dir():
        for lf_path in sorted(lflists_dir.glob("*.conf")):
            gameplay[f"lflists/{lf_path.name}"] = lf_path.read_bytes()
    root_lflist = pack_dir / "lflist.conf"
    if root_lflist.is_file() and not any(k.startswith("lflists/") for k in gameplay):
        gameplay[f"lflists/{norm_pack_id}.lflist.conf"] = root_lflist.read_bytes()

    for script_dir_name in ("script", "scripts"):
        sdir = pack_dir / script_dir_name
        if sdir.is_dir():
            for lua_path in sorted(sdir.glob("*.lua")):
                rel = f"script/{lua_path.name}"
                if rel not in gameplay:
                    gameplay[rel] = lua_path.read_bytes()

    decks_dir = pack_dir / "decks"
    if decks_dir.is_dir():
        for ydk_path in sorted(decks_dir.glob("*.ydk")):
            gameplay[f"decks/{ydk_path.name}"] = ydk_path.read_bytes()

    blocks_dir = pack_dir / "blocks"
    if blocks_dir.is_dir():
        for blk_path in sorted(blocks_dir.glob("*.block.json")):
            raw_blk = blk_path.read_bytes()
            gameplay[f"blocks/{blk_path.name}"] = raw_blk
            parsed_blk = json.loads(raw_blk.decode("utf-8"))
            blocks.append(parsed_blk)

    mech_path = pack_dir / "mechanics.json"
    if mech_path.is_file():
        raw_mech = mech_path.read_bytes()
        gameplay["mechanics.json"] = raw_mech
        mechanics = json.loads(raw_mech.decode("utf-8"))

    pics_dir = pack_dir / "pics"
    if pics_dir.is_dir():
        for pic_path in sorted(pics_dir.iterdir()):
            if pic_path.is_file() and pic_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
                rel_pic = f"pics/{pic_path.name}"
                art_entries[rel_pic] = pic_path.read_bytes()
                art_file_paths[pic_path.name] = str(pic_path.resolve())

    return (
        gameplay,
        art_entries,
        art_file_paths,
        blocks,
        mechanics,
        passcodes,
        setcodes,
        race_bits,
        system_ids,
        counters,
    )


def build_publishable_bundle(
    pack_dir: Path | str,
    creator_id: str | None = None,
    pack_id: str | None = None,
    *,
    out_dir: Path | str | None = None,
    key_dir: Path | str | None = None,
    pack_version: str = "1.0.0",
    display_name: str | None = None,
    source_url: str | None = None,
    art_privacy: str = "public",
    art_base_url: str | None = None,
    art_fallback_mode: str = "procedural",
    pic_url_template: str | None = None,
    art_revision: int = 1,
    art_substantive: bool = False,
    blocks: list[dict[str, Any]] | None = None,
    derived_blocks: list[dict[str, Any]] | None = None,
    mechanics: dict[str, Any] | None = None,
    passcodes: list[int] | None = None,
    setcodes: list[int] | None = None,
    race_bits: list[int] | None = None,
    system_ids: list[int] | None = None,
    counters: list[int] | None = None,
) -> dict[str, Any]:
    """Build deterministic v2 pack/art tarballs and an Ed25519-signed pack.json."""
    src_dir = Path(pack_dir).resolve()
    if not src_dir.is_dir():
        raise GitHubReleaseError(f"Pack directory does not exist: {src_dir}")

    existing_desc: dict[str, Any] = {}
    existing_pack_json = src_dir / "pack.json"
    if existing_pack_json.is_file():
        try:
            loaded = json.loads(existing_pack_json.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_desc = loaded
        except (OSError, json.JSONDecodeError):
            existing_desc = {}

    raw_creator = creator_id or str(existing_desc.get("creator_id", ""))
    raw_pack = pack_id or str(existing_desc.get("pack_id", ""))
    norm_creator = normalize_id(raw_creator)
    norm_pack = normalize_id(raw_pack)
    for err in validate_id(norm_creator, "creator_id") + validate_id(norm_pack, "pack_id"):
        raise GitHubReleaseError(err)

    if art_privacy not in ART_PRIVACY_MODES:
        raise GitHubReleaseError(f"art_privacy must be one of {ART_PRIVACY_MODES}, got {art_privacy!r}")
    if art_fallback_mode not in ART_FALLBACK_MODES:
        raise GitHubReleaseError(
            f"art_fallback_mode must be one of {ART_FALLBACK_MODES}, got {art_fallback_mode!r}"
        )

    (
        gameplay_entries,
        art_entries,
        art_file_paths,
        disk_blocks,
        disk_mechanics,
        cdb_passcodes,
        cdb_setcodes,
        cdb_race_bits,
        str_system_ids,
        str_counters,
    ) = _collect_workspace_files(src_dir, norm_pack)

    if not gameplay_entries:
        raise GitHubReleaseError(f"No pack files (*.cdb, strings.conf, scripts, etc.) found in {src_dir}")

    final_blocks = blocks if blocks is not None else disk_blocks
    for idx, blk in enumerate(final_blocks):
        errs = validate_block_descriptor(blk)
        if errs:
            raise GitHubReleaseError(f"Invalid block[{idx}]: {'; '.join(errs)}")

    if derived_blocks is not None:
        for idx, blk in enumerate(derived_blocks):
            errs = validate_block_descriptor(blk)
            if errs:
                raise GitHubReleaseError(f"Invalid derived_blocks[{idx}]: {'; '.join(errs)}")

    final_mechanics = mechanics if mechanics is not None else disk_mechanics
    if final_mechanics is not None:
        errs = validate_mechanics_descriptor(final_mechanics)
        if errs:
            raise GitHubReleaseError(f"Invalid mechanics descriptor: {'; '.join(errs)}")

    file_hashes = {k: _sha256_bytes(v) for k, v in sorted(gameplay_entries.items())}
    compat_sha256 = _sha256_bytes(json.dumps(file_hashes, sort_keys=True).encode("utf-8"))

    art_hashes = {k: _sha256_bytes(v) for k, v in sorted(art_entries.items())}
    art_sha256 = (
        _sha256_bytes(json.dumps(art_hashes, sort_keys=True).encode("utf-8"))
        if art_hashes
        else None
    )

    final_passcodes = sorted(set(passcodes if passcodes is not None else cdb_passcodes))
    final_setcodes = sorted(set(setcodes if setcodes is not None else cdb_setcodes))
    final_race_bits = sorted(set(race_bits if race_bits is not None else cdb_race_bits))
    final_system_ids = sorted(set(system_ids if system_ids is not None else str_system_ids))
    final_counters = sorted(set(counters if counters is not None else str_counters))

    pack_desc: dict[str, Any] = {
        "schema_version": PACK_SCHEMA_VERSION,
        "creator_id": norm_creator,
        "display_name": display_name or str(existing_desc.get("display_name") or norm_creator),
        "pack_id": norm_pack,
        "pack_version": pack_version,
        "compat_sha256": compat_sha256,
        "passcodes": final_passcodes,
        "setcodes": final_setcodes,
        "race_bits": final_race_bits,
        "system_ids": final_system_ids,
        "counters": final_counters,
        "files": file_hashes,
        "art_privacy": art_privacy,
        "art_fallback_mode": art_fallback_mode,
        "art_revision": int(art_revision),
        "art_substantive": bool(art_substantive),
    }
    if source_url:
        pack_desc["source_url"] = source_url
    if art_base_url:
        pack_desc["art_base_url"] = art_base_url
    if pic_url_template:
        pack_desc["pic_url_template"] = pic_url_template
    if art_hashes:
        pack_desc["art_files"] = art_hashes
        pack_desc["art_sha256"] = art_sha256
    if final_blocks:
        pack_desc["blocks"] = final_blocks
    if derived_blocks:
        pack_desc["derived_blocks"] = derived_blocks
    if final_mechanics is not None:
        pack_desc["mechanics"] = final_mechanics

    target_out = Path(out_dir).resolve() if out_dir is not None else (src_dir / "dist")
    target_out.mkdir(parents=True, exist_ok=True)
    resolved_key_dir = Path(key_dir).resolve() if key_dir is not None else (target_out / ".keys")

    keypair = load_or_create_creator_keypair(resolved_key_dir, norm_creator)
    signed_desc = sign_pack_descriptor(pack_desc, keypair["private_key"], keypair["public_key"])

    desc_errors = validate_pack_descriptor(signed_desc)
    if desc_errors:
        raise GitHubReleaseError(f"Generated pack.json failed validation: {'; '.join(desc_errors)}")

    pack_json_bytes = (
        json.dumps(signed_desc, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    pack_json_path = target_out / "pack.json"
    pack_json_path.write_bytes(pack_json_bytes)

    bundle_prefix = f"{norm_creator}__{norm_pack}"
    tar_entries = list(gameplay_entries.items())
    tar_entries.append(("pack.json", pack_json_bytes))
    pack_archive_bytes = _build_deterministic_targz(tar_entries)
    pack_archive_sha = _sha256_bytes(pack_archive_bytes)

    archive_path = target_out / f"{bundle_prefix}-pack.tar.gz"
    archive_path.write_bytes(pack_archive_bytes)
    sha256_path = target_out / f"{bundle_prefix}-pack.sha256"
    sha256_path.write_text(f"{pack_archive_sha}  {archive_path.name}\n", encoding="utf-8")

    art_archive_path: Path | None = None
    art_sha256_path: Path | None = None
    art_archive_sha: str | None = None
    if art_privacy == "public" and art_entries:
        art_archive_bytes = _build_deterministic_targz(list(art_entries.items()))
        art_archive_sha = _sha256_bytes(art_archive_bytes)
        art_archive_path = target_out / f"{bundle_prefix}-art.tar.gz"
        art_archive_path.write_bytes(art_archive_bytes)
        art_sha256_path = target_out / f"{bundle_prefix}-art.sha256"
        art_sha256_path.write_text(f"{art_archive_sha}  {art_archive_path.name}\n", encoding="utf-8")

    return {
        "creator_id": norm_creator,
        "pack_id": norm_pack,
        "pack_version": pack_version,
        "public_key": keypair["public_key"],
        "pack_descriptor": signed_desc,
        "pack_json_path": str(pack_json_path),
        "archive_path": str(archive_path),
        "sha256_path": str(sha256_path),
        "archive_sha256": pack_archive_sha,
        "compat_sha256": compat_sha256,
        "art_archive_path": str(art_archive_path) if art_archive_path else None,
        "art_sha256_path": str(art_sha256_path) if art_sha256_path else None,
        "art_archive_sha256": art_archive_sha,
        "art_files": art_hashes,
        "art_file_paths": art_file_paths,
        "file_count": len(tar_entries),
    }


def _ensure_release_repo(
    token: str,
    owner: str,
    repo_name: str,
    http_fn: HttpFn | None,
) -> dict[str, Any]:
    repo_url = f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/{urllib.parse.quote(repo_name)}"
    status, _, payload = github_http_json(
        repo_url,
        method="GET",
        headers=github_api_headers(token),
        http_fn=http_fn,
    )
    if status == 200 and isinstance(payload, dict):
        return payload
    if status != 404:
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise GitHubReleaseError(f"Failed to check repo {owner}/{repo_name} ({status}): {msg}", status, payload)

    create_body = {
        "name": repo_name,
        "private": False,
        "auto_init": True,
        "description": f"EDOPro Custom Studio pack repository ({owner}/{repo_name})",
    }
    status, _, payload = github_http_json(
        f"{GITHUB_API_BASE}/user/repos",
        method="POST",
        headers=github_api_headers(token),
        json_body=create_body,
        http_fn=http_fn,
    )
    if status in (200, 201) and isinstance(payload, dict):
        return payload

    # Fallback for organization-owned repositories.
    org_status, _, org_payload = github_http_json(
        f"{GITHUB_API_BASE}/orgs/{urllib.parse.quote(owner)}/repos",
        method="POST",
        headers=github_api_headers(token),
        json_body=create_body,
        http_fn=http_fn,
    )
    if org_status in (200, 201) and isinstance(org_payload, dict):
        return org_payload

    msg = payload.get("message") if isinstance(payload, dict) else str(payload)
    raise GitHubReleaseError(f"Failed to create repo {owner}/{repo_name} ({status}): {msg}", status, payload)


def _get_or_create_release(
    token: str,
    owner: str,
    repo_name: str,
    tag: str,
    pack_desc: dict[str, Any],
    http_fn: HttpFn | None,
) -> dict[str, Any]:
    owner_q = urllib.parse.quote(owner)
    repo_q = urllib.parse.quote(repo_name)
    tag_q = urllib.parse.quote(tag, safe="")

    tag_url = f"{GITHUB_API_BASE}/repos/{owner_q}/{repo_q}/releases/tags/{tag_q}"
    status, _, payload = github_http_json(
        tag_url,
        method="GET",
        headers=github_api_headers(token),
        http_fn=http_fn,
    )
    if status == 200 and isinstance(payload, dict) and payload.get("id"):
        return payload
    if status not in (404,):
        msg = payload.get("message") if isinstance(payload, dict) else str(payload)
        raise GitHubReleaseError(f"Failed to fetch release {tag} ({status}): {msg}", status, payload)

    release_body = {
        "tag_name": tag,
        "name": f"{pack_desc.get('display_name', pack_desc.get('pack_id', tag))} ({tag})",
        "body": (
            f"EDOPro Custom Studio Pack `{pack_desc.get('creator_id')}/{pack_desc.get('pack_id')}` "
            f"v{pack_desc.get('pack_version', '1.0.0')}"
        ),
        "draft": False,
        "prerelease": False,
    }
    create_url = f"{GITHUB_API_BASE}/repos/{owner_q}/{repo_q}/releases"
    c_status, _, c_payload = github_http_json(
        create_url,
        method="POST",
        headers=github_api_headers(token),
        json_body=release_body,
        http_fn=http_fn,
    )
    if c_status not in (200, 201) or not isinstance(c_payload, dict) or not c_payload.get("id"):
        msg = c_payload.get("message") if isinstance(c_payload, dict) else str(c_payload)
        raise GitHubReleaseError(f"Failed to create release {tag} ({c_status}): {msg}", c_status, c_payload)
    return c_payload


def _upload_release_asset(
    token: str,
    owner: str,
    repo_name: str,
    upload_base: str,
    existing_assets: dict[str, int],
    asset_name: str,
    data: bytes,
    content_type: str,
    http_fn: HttpFn | None,
) -> dict[str, Any]:
    if asset_name in existing_assets:
        asset_id = existing_assets[asset_name]
        del_url = (
            f"{GITHUB_API_BASE}/repos/{urllib.parse.quote(owner)}/"
            f"{urllib.parse.quote(repo_name)}/releases/assets/{asset_id}"
        )
        d_status, _, _ = github_http_request(
            del_url,
            method="DELETE",
            headers=github_api_headers(token),
            http_fn=http_fn,
        )
        if d_status not in (200, 204, 404):
            raise GitHubReleaseError(
                f"Failed to delete existing release asset {asset_name} ({d_status})",
                status=d_status,
            )

    sep = "&" if "?" in upload_base else "?"
    upload_url = f"{upload_base}{sep}name={urllib.parse.quote(asset_name)}"
    headers = github_api_headers(token)
    headers["Content-Type"] = content_type
    status, _, raw = github_http_request(
        upload_url,
        method="POST",
        headers=headers,
        body=data,
        http_fn=http_fn,
    )
    parsed: Any = {}
    if raw:
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = {"raw": raw.decode("utf-8", errors="replace")}

    if status not in (200, 201):
        msg = parsed.get("message") if isinstance(parsed, dict) else str(parsed)
        raise GitHubReleaseError(
            f"Failed to upload asset {asset_name} ({status}): {msg}",
            status=status,
            payload=parsed,
        )
    if isinstance(parsed, dict):
        return {
            "name": str(parsed.get("name", asset_name)),
            "id": parsed.get("id"),
            "size": int(parsed.get("size", len(data))),
            "browser_download_url": str(parsed.get("browser_download_url", "")),
        }
    return {"name": asset_name, "id": None, "size": len(data), "browser_download_url": ""}


def publish_to_github_release(
    token: str,
    owner: str,
    repo_name: str,
    tag: str,
    bundle_result: dict[str, Any],
    include_public_art: bool = True,
    http_fn: HttpFn | None = None,
) -> dict[str, Any]:
    """Ensure repo & release exist on GitHub and upload pack + optional public art assets."""
    cleaned_token = str(token or "").strip()
    if not cleaned_token:
        raise GitHubReleaseError("GitHub token is required for publishing")
    if not owner or not repo_name or not tag:
        raise GitHubReleaseError("owner, repo_name, and tag must be non-empty")

    _ensure_release_repo(cleaned_token, owner, repo_name, http_fn)
    pack_desc = bundle_result.get("pack_descriptor") or {}
    release = _get_or_create_release(cleaned_token, owner, repo_name, tag, pack_desc, http_fn)

    release_id = release["id"]
    raw_upload_url = str(release.get("upload_url", "")).split("{", 1)[0]
    upload_base = raw_upload_url or (
        f"https://uploads.github.com/repos/{urllib.parse.quote(owner)}/"
        f"{urllib.parse.quote(repo_name)}/releases/{release_id}/assets"
    )
    existing_assets = {
        str(asset["name"]): int(asset["id"])
        for asset in (release.get("assets") or [])
        if isinstance(asset, dict) and asset.get("name") and asset.get("id") is not None
    }

    pack_json_path = Path(bundle_result["pack_json_path"])
    archive_path = Path(bundle_result["archive_path"])
    sha256_path = Path(bundle_result["sha256_path"])

    assets_to_upload: list[tuple[str, bytes, str]] = [
        ("pack.json", pack_json_path.read_bytes(), "application/json"),
        (archive_path.name, archive_path.read_bytes(), "application/gzip"),
        (sha256_path.name, sha256_path.read_bytes(), "text/plain"),
    ]

    art_privacy = pack_desc.get("art_privacy", "public")
    if include_public_art and art_privacy == "public":
        art_archive_str = bundle_result.get("art_archive_path")
        if art_archive_str:
            art_archive = Path(art_archive_str)
            if art_archive.is_file():
                assets_to_upload.append(("art-pack.tar.gz", art_archive.read_bytes(), "application/gzip"))
        for fname, fpath_str in sorted((bundle_result.get("art_file_paths") or {}).items()):
            fpath = Path(fpath_str)
            if fpath.is_file():
                mime, _ = mimetypes.guess_type(fpath.name)
                assets_to_upload.append((fname, fpath.read_bytes(), mime or "application/octet-stream"))

    uploaded: list[dict[str, Any]] = []
    for asset_name, payload_bytes, ctype in assets_to_upload:
        uploaded.append(
            _upload_release_asset(
                cleaned_token,
                owner,
                repo_name,
                upload_base,
                existing_assets,
                asset_name,
                payload_bytes,
                ctype,
                http_fn,
            )
        )

    return {
        "owner": owner,
        "repo_name": repo_name,
        "tag": tag,
        "release_id": release_id,
        "html_url": str(
            release.get("html_url", f"https://github.com/{owner}/{repo_name}/releases/tag/{tag}")
        ),
        "pack_json_url": f"https://github.com/{owner}/{repo_name}/releases/latest/download/pack.json",
        "tag_pack_json_url": f"https://github.com/{owner}/{repo_name}/releases/download/{tag}/pack.json",
        "uploaded_assets": uploaded,
    }
