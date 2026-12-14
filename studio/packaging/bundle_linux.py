"""Linux `.tar.gz` self-contained zero-dependency bundler for EDOPro Custom Studio."""

from __future__ import annotations

import argparse
import gzip
import json
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from studio.packaging import (
    _copy_studio_runtime,
    _download_file,
    _safe_extract_tar,
    default_repo_root,
)

DEFAULT_PYTHON_STANDALONE_TAG = "20250409"
DEFAULT_PYTHON_STANDALONE_VERSION = "3.12.10"

_EXCLUDED_LIB_PREFIXES = (
    "libc.so",
    "libm.so",
    "libdl.so",
    "libpthread.so",
    "librt.so",
    "libresolv.so",
    "libutil.so",
    "libanl.so",
    "libnss_",
    "ld-linux",
    "linux-vdso.so",
    "libGL.so",
    "libEGL.so",
    "libGLX.so",
    "libGLdispatch.so",
    "libX11.so",
    "libXext.so",
    "libXrandr.so",
    "libXi.so",
    "libXcursor.so",
    "libXinerama.so",
    "libXfixes.so",
    "libXrender.so",
    "libxcb",
    "libdrm.so",
    "libwayland",
    "libstdc++.so",
    "libgcc_s.so",
)


def _default_linux_python_url(arch: str | None = None) -> str:
    machine = (arch or platform.machine()).strip().lower()
    triple_arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    tag = DEFAULT_PYTHON_STANDALONE_TAG
    ver = DEFAULT_PYTHON_STANDALONE_VERSION
    return (
        f"https://github.com/astral-sh/python-build-standalone/releases/download/"
        f"{tag}/cpython-{ver}%2B{tag}-{triple_arch}-unknown-linux-gnu-install_only.tar.gz"
    )


def _is_excluded_linux_lib(lib_name: str) -> bool:
    base = Path(lib_name).name
    return base.startswith(_EXCLUDED_LIB_PREFIXES)


def _parse_ldd_dependencies(
    target: Path,
    *,
    extra_ld_library_paths: list[Path] | None = None,
) -> list[tuple[str, Path]]:
    """Run `ldd` on an ELF binary and return `(soname, resolved_path)` pairs."""
    ldd_bin = shutil.which("ldd")
    if ldd_bin is None or platform.system() != "Linux":
        return []

    env = os.environ.copy()
    if extra_ld_library_paths:
        extra = ":".join(str(p) for p in extra_ld_library_paths if p.is_dir())
        if extra:
            prev = env.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = f"{extra}:{prev}" if prev else extra

    proc = subprocess.run(
        [ldd_bin, str(target)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"ldd failed for {target}: {detail}")

    results: list[tuple[str, Path]] = []
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line or line.endswith(":"):
            continue
        if "=>" in line:
            left, right = line.split("=>", 1)
            soname = left.strip()
            right_str = right.strip().split(" (", 1)[0].strip()
            if not right_str or right_str == "not found":
                continue
            cand = Path(right_str)
            if cand.is_file():
                results.append((soname, cand.resolve()))
        else:
            path_part = line.split(" (", 1)[0].strip()
            if path_part.startswith("/"):
                cand = Path(path_part)
                if cand.is_file():
                    results.append((cand.name, cand.resolve()))
    return results


def _set_elf_rpath(patchelf_bin: str, target: Path, rpath: str) -> None:
    proc = subprocess.run(
        [patchelf_bin, "--force-rpath", "--set-rpath", rpath, str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"patchelf failed on {target}: {detail}")


def _write_launcher_wrapper(wrapper_path: Path) -> None:
    script = (
        "#!/usr/bin/env sh\n"
        "set -eu\n"
        'HERE="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"\n'
        'export LD_LIBRARY_PATH="$HERE/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"\n'
        'exec "$HERE/EDOPro" "$@"\n'
    )
    wrapper_path.write_text(script, encoding="utf-8")
    os.chmod(wrapper_path, 0o755)


def _write_deterministic_tar_gz(src_dir: Path, out_tar_gz: Path) -> Path:
    src_dir = Path(src_dir).resolve()
    out_tar_gz = Path(out_tar_gz)
    out_tar_gz.parent.mkdir(parents=True, exist_ok=True)
    root_name = src_dir.name

    def _reset_info(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = 0
        ti.gid = 0
        ti.uname = ""
        ti.gname = ""
        ti.mtime = 0
        return ti

    entries: list[Path] = [src_dir]
    for root, dirs, files in os.walk(src_dir):
        dirs.sort()
        files.sort()
        root_p = Path(root)
        for d in dirs:
            entries.append(root_p / d)
        for f in files:
            entries.append(root_p / f)

    with out_tar_gz.open("wb") as raw_fh, gzip.GzipFile(
        filename="", mode="wb", fileobj=raw_fh, mtime=0
    ) as gz_fh:
        with tarfile.open(fileobj=gz_fh, mode="w") as tf:
            for item in entries:
                rel = item.relative_to(src_dir).as_posix()
                arcname = root_name if rel == "." else f"{root_name}/{rel}"
                tf.add(item, arcname=arcname, recursive=False, filter=_reset_info)
    return out_tar_gz


def bundle_linux_dir(
    binary_path: Path,
    out_dir: Path,
    *,
    repo_root: Path | None = None,
    python_runtime_dir: Path | None = None,
    out_tar_gz: Path | None = None,
    bridge_path: Path | None = None,
    include_web_dist: bool = True,
    fetch_python: bool = False,
    python_url: str | None = None,
    lib_search_dirs: list[Path] | None = None,
) -> dict[str, Any]:
    """Assemble a self-contained Linux portable directory (and optional `.tar.gz`) for EDOPro Custom Studio."""
    binary_path = Path(binary_path).resolve()
    if not binary_path.is_file():
        raise FileNotFoundError(f"Linux binary not found: {binary_path}")

    resolved_repo = Path(repo_root).resolve() if repo_root is not None else default_repo_root()
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bundled_exe = out_dir / "EDOPro"
    shutil.copy2(binary_path, bundled_exe)
    os.chmod(bundled_exe, 0o755)

    lib_dir = out_dir / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)

    wrapper_path = out_dir / "EDOPro.sh"
    _write_launcher_wrapper(wrapper_path)

    with tempfile.TemporaryDirectory(prefix="edopro_linux_py_") as py_tmp:
        effective_py_dir = python_runtime_dir
        if effective_py_dir is None and fetch_python:
            url = python_url or _default_linux_python_url()
            tmp_root = Path(py_tmp)
            archive_path = _download_file(url, tmp_root / "python-standalone.tar.gz")
            extract_dir = tmp_root / "extracted"
            _safe_extract_tar(archive_path, extract_dir)
            effective_py_dir = extract_dir

        runtime_info = _copy_studio_runtime(
            resolved_repo,
            out_dir / "studio_runtime",
            include_web_dist=include_web_dist,
            bridge_path=bridge_path,
            python_runtime_dir=effective_py_dir,
            target_platform="linux",
        )

    copied_libs: list[str] = []
    warnings: list[str] = []
    bridge_names = {p.name for p in runtime_info["bridge_files"]}
    search_paths = [binary_path.parent]
    if lib_search_dirs:
        search_paths.extend(Path(p).resolve() for p in lib_search_dirs)

    if platform.system() == "Linux" and shutil.which("ldd"):
        seen_names: set[str] = set()
        inspect_targets = [bundled_exe, *runtime_info["bridge_files"]]
        for target in inspect_targets:
            for soname, resolved in _parse_ldd_dependencies(
                target, extra_ld_library_paths=search_paths
            ):
                if _is_excluded_linux_lib(soname) or _is_excluded_linux_lib(resolved.name):
                    continue
                if soname in bridge_names or resolved.name in bridge_names:
                    continue
                if soname not in seen_names:
                    dst_lib = lib_dir / soname
                    shutil.copy2(resolved, dst_lib)
                    os.chmod(dst_lib, 0o755)
                    seen_names.add(soname)
                    copied_libs.append(soname)
    else:
        warnings.append("ldd inspection skipped because host is not Linux")

    patchelf_bin = shutil.which("patchelf")
    rpath_applied = False
    if platform.system() == "Linux" and patchelf_bin is not None:
        _set_elf_rpath(patchelf_bin, bundled_exe, "$ORIGIN/lib")
        for lib_file in sorted(lib_dir.iterdir()):
            if lib_file.is_file():
                _set_elf_rpath(patchelf_bin, lib_file, "$ORIGIN")
        for b_file in runtime_info["bridge_files"]:
            if b_file.is_file():
                _set_elf_rpath(patchelf_bin, b_file, "$ORIGIN:$ORIGIN/../../lib")
        rpath_applied = True
    elif platform.system() == "Linux":
        warnings.append("patchelf not found; relying on EDOPro.sh LD_LIBRARY_PATH wrapper")

    (out_dir / "config").mkdir(parents=True, exist_ok=True)
    (out_dir / "expansions").mkdir(parents=True, exist_ok=True)

    tar_result: str | None = None
    if out_tar_gz is not None:
        _write_deterministic_tar_gz(out_dir, Path(out_tar_gz))
        tar_result = str(out_tar_gz)

    return {
        "platform": "linux",
        "out_dir": str(out_dir),
        "out_tar_gz": tar_result,
        "executable": str(bundled_exe),
        "wrapper": str(wrapper_path),
        "bundled_libs": sorted(copied_libs),
        "rpath_applied": rpath_applied,
        "bridge_files": [p.name for p in runtime_info["bridge_files"]],
        "python_bundled": runtime_info["python_dir"] is not None,
        "web_dist_present": runtime_info["web_dist_present"],
        "copied_roes_assets": runtime_info["copied_roes_assets"],
        "warnings": warnings,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bundle EDOPro Custom Studio into a zero-dependency Linux directory / .tar.gz."
    )
    parser.add_argument("--binary", required=True, type=Path, help="Path to built Linux EDOPro ELF binary.")
    parser.add_argument("--out-dir", required=True, type=Path, help="Output Linux distribution folder.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root(),
        help="Repository root containing studio/ and roes/.",
    )
    parser.add_argument("--python-runtime-dir", type=Path, default=None, help="Optional pre-unpacked relocatable Python directory.")
    parser.add_argument(
        "--fetch-python",
        action="store_true",
        help="Opt-in: download pinned python-build-standalone Linux archive into studio_runtime/python/.",
    )
    parser.add_argument("--python-url", default=None, help="Optional override URL for --fetch-python.")
    parser.add_argument("--bridge-path", type=Path, default=None, help="Optional explicit path to libocg_bridge.so.")
    parser.add_argument(
        "--lib-search-dir",
        dest="lib_search_dirs",
        action="append",
        type=Path,
        default=[],
        help="Additional LD_LIBRARY_PATH directory when inspecting ELF dependencies (repeatable).",
    )
    parser.add_argument("--out-tar-gz", type=Path, default=None, help="Optional output distributable .tar.gz path.")
    parser.add_argument("--no-web-dist", action="store_true", help="Exclude studio/web/dist/ from the bundle.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = bundle_linux_dir(
        args.binary,
        args.out_dir,
        repo_root=args.repo_root,
        python_runtime_dir=args.python_runtime_dir,
        out_tar_gz=args.out_tar_gz,
        bridge_path=args.bridge_path,
        include_web_dist=not args.no_web_dist,
        fetch_python=args.fetch_python,
        python_url=args.python_url,
        lib_search_dirs=args.lib_search_dirs,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
