#!/usr/bin/env python3
"""Fetch pinned upstream dependencies, build libocgcore, and stage isolated dev profile."""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent.parent
PINS_PATH = ROOT / "deps" / "pins.json"
VENDOR_DIR = ROOT / "vendor"
DOWNLOADS_DIR = VENDOR_DIR / "_downloads"
BUILD_DIR = ROOT / "build" / "ocgcore"
LOCAL_PROFILE = ROOT / "local" / "edopro-dev"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_with_hash(url: str, dest: Path, expected_sha256: str | None) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file():
        actual = sha256_file(dest)
        if expected_sha256 is None or actual == expected_sha256:
            return actual
        dest.unlink()

    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "roes-edopro-setup/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        shutil.copyfileobj(resp, out)
    actual = sha256_file(tmp)
    if expected_sha256 is not None and actual != expected_sha256:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Checksum mismatch for {url}: expected {expected_sha256}, got {actual}")
    tmp.replace(dest)
    return actual


def extract_github_tarball(archive: Path, target_dir: Path) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    tmp_extract = target_dir.parent / (target_dir.name + "_extract_tmp")
    if tmp_extract.exists():
        shutil.rmtree(tmp_extract)
    tmp_extract.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tf:
        tf.extractall(tmp_extract, filter="data")
    entries = list(tmp_extract.iterdir())
    if len(entries) != 1 or not entries[0].is_dir():
        raise RuntimeError(f"Unexpected tarball layout in {archive}: {entries}")
    entries[0].rename(target_dir)
    tmp_extract.rmdir()


def setup_repos(pins: dict[str, Any], lock_checksums: bool = False, skip_client: bool = False) -> dict[str, str]:
    computed: dict[str, str] = {}
    for name, info in pins["repositories"].items():
        archive = DOWNLOADS_DIR / f"{name}-{info['commit']}.tar.gz"
        marker = VENDOR_DIR / name / ".pinned_commit"
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == info["commit"] and archive.is_file():
            actual = sha256_file(archive)
            if info["sha256"] and actual != info["sha256"]:
                raise RuntimeError(f"Cached archive checksum mismatch for {name}")
            computed[name] = actual
            continue
        print(f"[setup] Fetching {name} @ {info['commit'][:12]}...")
        actual = download_with_hash(info["url"], archive, info.get("sha256"))
        computed[name] = actual
        extract_github_tarball(archive, VENDOR_DIR / name)
        (VENDOR_DIR / name / ".pinned_commit").write_text(info["commit"] + "\n", encoding="utf-8")

    if lock_checksums:
        changed = False
        for name, digest in computed.items():
            if pins["repositories"][name].get("sha256") != digest:
                pins["repositories"][name]["sha256"] = digest
                changed = True
        if changed:
            PINS_PATH.write_text(json.dumps(pins, indent=2) + "\n", encoding="utf-8")
            print("[setup] Updated deps/pins.json with verified archive SHA-256 digests.")

    if not skip_client and platform.system() == "Darwin":
        setup_macos_dev_profile(pins["edopro_client"]["darwin"])
    return computed


def setup_macos_dev_profile(client_pin: dict[str, Any]) -> None:
    pkg_path = DOWNLOADS_DIR / client_pin["asset_name"]
    print(f"[setup] Verifying macOS client package {client_pin['asset_name']}...")
    download_with_hash(client_pin["url"], pkg_path, client_pin["sha256"])

    marker = LOCAL_PROFILE / ".client_version"
    expected_marker = f"{client_pin['release_tag']}:{client_pin['sha256']}"
    if marker.is_file() and marker.read_text(encoding="utf-8").strip() == expected_marker:
        print("[setup] Isolated macOS dev profile already staged.")
        return

    if LOCAL_PROFILE.exists():
        shutil.rmtree(LOCAL_PROFILE)
    LOCAL_PROFILE.mkdir(parents=True, exist_ok=True)
    expand_dir = LOCAL_PROFILE / "_pkg_expanded"
    if expand_dir.exists():
        shutil.rmtree(expand_dir)

    subprocess.run(
        ["pkgutil", "--expand-full", str(pkg_path), str(expand_dir)],
        check=True,
    )

    apps = list(expand_dir.rglob("*.app"))
    if not apps:
        raise RuntimeError("No .app bundle found inside expanded EDOPro .pkg")
    app_src = apps[0]
    app_dest = LOCAL_PROFILE / app_src.name
    shutil.move(str(app_src), str(app_dest))
    shutil.rmtree(expand_dir)

    # Stage Distribution base assets + CardScripts + BabelCDB into isolated dev profile
    # keeping vendor/ clean and read-only.
    dist_src = VENDOR_DIR / "Distribution"
    for item in dist_src.iterdir():
        if item.name.startswith("."):
            continue
        dest = LOCAL_PROFILE / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True)
        else:
            shutil.copy2(item, dest)

    script_dest = LOCAL_PROFILE / "script"
    script_dest.mkdir(parents=True, exist_ok=True)
    for item in (VENDOR_DIR / "CardScripts").iterdir():
        if item.name.startswith("."):
            continue
        target = script_dest / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)

    exp_dest = LOCAL_PROFILE / "expansions"
    exp_dest.mkdir(parents=True, exist_ok=True)
    for cdb in (VENDOR_DIR / "BabelCDB").glob("*.cdb"):
        shutil.copy2(cdb, exp_dest / cdb.name)

    marker.write_text(expected_marker + "\n", encoding="utf-8")
    print(f"[setup] Staged isolated EDOPro dev profile in local/edopro-dev ({app_dest.name}).")


def lib_extension() -> str:
    return ".dylib" if platform.system() == "Darwin" else ".so"


def find_built_lib(name: str) -> Path:
    ext = lib_extension()
    candidates = [
        BUILD_DIR / f"lib{name}{ext}",
        BUILD_DIR / "Release" / f"lib{name}{ext}",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    raise FileNotFoundError(f"Built library lib{name}{ext} not found under {BUILD_DIR}")


def build_core() -> Path:
    cmake_src = ROOT / "cmake"
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    generator = "Ninja" if shutil.which("ninja") else "Unix Makefiles"
    subprocess.run(
        [
            "cmake",
            "-S",
            str(cmake_src),
            "-B",
            str(BUILD_DIR),
            "-G",
            generator,
            "-DCMAKE_BUILD_TYPE=Release",
        ],
        check=True,
    )
    subprocess.run(["cmake", "--build", str(BUILD_DIR), "--parallel"], check=True)
    return find_built_lib("ocgcore")


def check_ocgcore_version(lib_path: Path) -> tuple[int, int]:
    lib = ctypes.CDLL(str(lib_path))
    lib.OCG_GetVersion.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int)]
    lib.OCG_GetVersion.restype = None
    major = ctypes.c_int()
    minor = ctypes.c_int()
    lib.OCG_GetVersion(ctypes.byref(major), ctypes.byref(minor))
    return major.value, minor.value


def verify_setup(pins: dict[str, Any]) -> dict[str, Any]:
    for name, info in pins["repositories"].items():
        if not info.get("sha256"):
            raise RuntimeError(f"Repository {name} has unpinned sha256 in deps/pins.json")
        archive = DOWNLOADS_DIR / f"{name}-{info['commit']}.tar.gz"
        if not archive.is_file():
            raise RuntimeError(f"Missing downloaded archive for {name}; run 'make setup'")
        actual = sha256_file(archive)
        if actual != info["sha256"]:
            raise RuntimeError(f"Archive checksum mismatch for {name}: expected {info['sha256']}, got {actual}")

    lib_path = find_built_lib("ocgcore")
    major, minor = check_ocgcore_version(lib_path)
    if major < 10:
        raise RuntimeError(f"Unexpected OCGCore version {major}.{minor}")

    result: dict[str, Any] = {
        "ocgcore_version": f"{major}.{minor}",
        "platform": platform.system(),
        "machine": platform.machine(),
        "ocgcore_lib": lib_path.relative_to(ROOT).as_posix(),
        "repositories": {
            k: {"commit": v["commit"], "sha256": v["sha256"], "license": v["license"]}
            for k, v in pins["repositories"].items()
        },
    }

    if platform.system() == "Darwin":
        app_bundles = list(LOCAL_PROFILE.glob("*.app"))
        if not app_bundles:
            raise RuntimeError("Missing EDOPro .app bundle in isolated dev profile")
        app_path = app_bundles[0]
        exec_candidates = list((app_path / "Contents" / "MacOS").iterdir())
        file_out = subprocess.check_output(["file", str(exec_candidates[0])], text=True).strip()
        result["edopro_client"] = {
            "release_tag": pins["edopro_client"]["darwin"]["release_tag"],
            "sha256": pins["edopro_client"]["darwin"]["sha256"],
            "app_name": app_path.name,
            "binary_info": file_out.replace(str(ROOT), "<WORKSPACE>"),
        }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ROES dependency setup and core builder")
    parser.add_argument("action", choices=["setup", "build", "verify", "lock"])
    parser.add_argument("--skip-client", action="store_true", help="Skip macOS EDOPro app package download")
    args = parser.parse_args(argv)

    pins = json.loads(PINS_PATH.read_text(encoding="utf-8"))

    if args.action == "lock":
        setup_repos(pins, lock_checksums=True, skip_client=args.skip_client)
        build_core()
        info = verify_setup(json.loads(PINS_PATH.read_text(encoding="utf-8")))
        print(json.dumps(info, indent=2))
        return 0

    if args.action == "setup":
        setup_repos(pins, lock_checksums=False, skip_client=args.skip_client)
        return 0

    if args.action == "build":
        lib_path = build_core()
        major, minor = check_ocgcore_version(lib_path)
        print(f"[build] Built {lib_path.relative_to(ROOT)} (OCGCore {major}.{minor})")
        return 0

    if args.action == "verify":
        info = verify_setup(pins)
        print(json.dumps(info, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
