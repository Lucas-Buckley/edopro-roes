"""Zero-dependency self-contained application packaging helpers for EDOPro Custom Studio."""

from __future__ import annotations

import os
import platform
import shutil
import stat
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

_SKIP_DIR_NAMES = frozenset(
    {
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".git",
        ".venv",
        "venv",
    }
)
_SKIP_FILE_SUFFIXES = (".pyc", ".pyo")
_SKIP_FILE_NAMES = frozenset({".DS_Store", "Thumbs.db"})

_ROES_TOOL_MODULES = (
    "__init__.py",
    "build_cdb.py",
    "manifest_check.py",
    "pack_publish.py",
    "pack_registry.py",
)
_ROES_DRIVER_FILES = (
    "__init__.py",
    "duel_runner.py",
)
_ROES_BUILD_ARTIFACTS = (
    "roes.cdb",
    "strings.conf",
    "lflist.conf",
)

_BRIDGE_NAMES_BY_PLATFORM: dict[str, tuple[str, ...]] = {
    "darwin": ("libocg_bridge.dylib",),
    "windows": ("ocg_bridge.dll", "libocg_bridge.dll"),
    "linux": ("libocg_bridge.so",),
}

_BRIDGE_COMPANIONS_BY_PLATFORM: dict[str, tuple[str, ...]] = {
    "darwin": ("libocgcore.dylib",),
    "windows": ("ocgcore.dll", "libocgcore.dll"),
    "linux": ("libocgcore.so",),
}


def default_repo_root() -> Path:
    """Return the repository root directory containing `studio/` and `roes/`."""
    return Path(__file__).resolve().parent.parent.parent


def _normalize_platform_name(target_platform: str | None) -> str:
    raw = (target_platform or platform.system()).strip().lower()
    if raw in ("darwin", "macos", "osx"):
        return "darwin"
    if raw in ("windows", "win32", "win"):
        return "windows"
    if raw in ("linux", "linux2"):
        return "linux"
    return raw


def _copy_clean_tree(src_dir: Path, dst_dir: Path, *, extra_skip_roots: set[Path] | None = None) -> None:
    """Copy a directory tree while skipping caches, build artifacts, and node_modules."""
    src_resolved = src_dir.resolve()
    skip_roots = {p.resolve() for p in (extra_skip_roots or set())}

    def _ignore(cur_dir: str, names: list[str]) -> set[str]:
        cur_path = Path(cur_dir).resolve()
        ignored: set[str] = set()
        for name in names:
            if name in _SKIP_DIR_NAMES or name in _SKIP_FILE_NAMES:
                ignored.add(name)
                continue
            if name.endswith(_SKIP_FILE_SUFFIXES):
                ignored.add(name)
                continue
            candidate = (cur_path / name).resolve()
            if candidate in skip_roots:
                ignored.add(name)
        return ignored

    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(src_resolved, dst_dir, symlinks=False, ignore=_ignore)


def _copy_roes_runtime_assets(roes_src: Path, dest_roes: Path) -> list[str]:
    """Copy the minimal flagship `roes/` assets needed at runtime."""
    copied: list[str] = []
    if not roes_src.is_dir():
        return copied

    dest_roes.mkdir(parents=True, exist_ok=True)

    single_files = (
        Path("data") / "roes_manifest.json",
        Path("mechanics.json"),
        *(Path("tools") / name for name in _ROES_TOOL_MODULES),
        *(Path("driver") / name for name in _ROES_DRIVER_FILES),
        *(Path("build") / name for name in _ROES_BUILD_ARTIFACTS),
    )
    for rel in single_files:
        src_file = roes_src / rel
        if src_file.is_file():
            dst_file = dest_roes / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            copied.append(rel.as_posix())

    for dir_name in ("blocks", "scripts"):
        src_sub = roes_src / dir_name
        if src_sub.is_dir():
            _copy_clean_tree(src_sub, dest_roes / dir_name)
            copied.append(f"{dir_name}/")

    return copied


def _resolve_python_root(python_runtime_dir: Path) -> Path:
    """Unwrap a nested `python/` directory from standalone archives if needed."""
    src = Path(python_runtime_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"Python runtime directory not found: {python_runtime_dir}")

    direct_markers = (
        src / "bin" / "python3.12",
        src / "bin" / "python3",
        src / "python.exe",
        src / "python3.12.exe",
    )
    if any(m.exists() for m in direct_markers):
        return src

    nested = src / "python"
    if nested.is_dir():
        nested_markers = (
            nested / "bin" / "python3.12",
            nested / "bin" / "python3",
            nested / "python.exe",
            nested / "python3.12.exe",
        )
        if any(m.exists() for m in nested_markers):
            return nested

    return src


def _copy_python_runtime(python_runtime_dir: Path, dest_python: Path) -> Path:
    """Copy a relocatable Python runtime into `dest_runtime/python/` preserving symlinks."""
    src_root = _resolve_python_root(python_runtime_dir)
    if dest_python.exists():
        shutil.rmtree(dest_python)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {
            n
            for n in names
            if n in _SKIP_DIR_NAMES or n in _SKIP_FILE_NAMES or n.endswith(_SKIP_FILE_SUFFIXES)
        }

    shutil.copytree(src_root, dest_python, symlinks=True, ignore=_ignore)
    return dest_python


def _copy_bridge_files(
    repo_root: Path,
    dest_bridge: Path,
    bridge_path: Path | None,
    *,
    plat: str,
) -> tuple[list[Path], dict[Path, Path]]:
    """Copy `libocg_bridge` and companion engine libraries into `dest_runtime/bridge/`."""
    dest_bridge.mkdir(parents=True, exist_ok=True)
    bridge_names = _BRIDGE_NAMES_BY_PLATFORM.get(plat, ("libocg_bridge.so",))
    companion_names = _BRIDGE_COMPANIONS_BY_PLATFORM.get(plat, ("libocgcore.so",))

    copied: list[Path] = []
    source_map: dict[Path, Path] = {}

    def _copy_one(src_file: Path) -> None:
        dst_file = dest_bridge / src_file.name
        shutil.copy2(src_file.resolve(), dst_file)
        os.chmod(dst_file, 0o755)
        if dst_file not in copied:
            copied.append(dst_file)
        source_map[dst_file] = src_file.resolve()

    if bridge_path is not None:
        bp = Path(bridge_path)
        if not bp.exists():
            raise FileNotFoundError(f"Bridge path not found: {bridge_path}")
        if bp.is_file():
            _copy_one(bp)
            for comp in companion_names:
                cand = bp.parent / comp
                if cand.is_file():
                    _copy_one(cand)
            return copied, source_map
        search_dirs = [bp]
    else:
        search_dirs = [
            repo_root / "roes" / "build" / "ocgcore",
            repo_root / "roes" / "build" / "ocgcore" / "Release",
            repo_root / "roes" / "driver",
        ]

    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        found_bridge: Path | None = None
        for bname in bridge_names:
            cand = sdir / bname
            if cand.is_file():
                found_bridge = cand
                break
        if found_bridge is not None:
            _copy_one(found_bridge)
            for comp in companion_names:
                cand = sdir / comp
                if cand.is_file():
                    _copy_one(cand)
            break

    return copied, source_map


def _copy_studio_runtime(
    repo_root: Path,
    dest_runtime: Path,
    include_web_dist: bool = True,
    bridge_path: Path | None = None,
    python_runtime_dir: Path | None = None,
    *,
    target_platform: str | None = None,
) -> dict[str, Any]:
    """Assemble a self-contained `studio_runtime/` tree for bundled EDOPro distributions."""
    repo_root = Path(repo_root).resolve()
    dest_runtime = Path(dest_runtime)
    plat = _normalize_platform_name(target_platform)

    studio_src = repo_root / "studio"
    if not studio_src.is_dir():
        raise FileNotFoundError(f"Studio source directory not found: {studio_src}")

    dest_runtime.mkdir(parents=True, exist_ok=True)

    skip_roots = {
        studio_src / "build",
        studio_src / "local",
    }
    if not include_web_dist:
        skip_roots.add(studio_src / "web" / "dist")

    dest_studio = dest_runtime / "studio"
    _copy_clean_tree(studio_src, dest_studio, extra_skip_roots=skip_roots)

    dest_roes = dest_runtime / "roes"
    copied_roes_assets = _copy_roes_runtime_assets(repo_root / "roes", dest_roes)

    dest_bridge = dest_runtime / "bridge"
    bridge_files, bridge_source_map = _copy_bridge_files(
        repo_root,
        dest_bridge,
        bridge_path,
        plat=plat,
    )

    tunnel_exe_name = "edopro-tunnel.exe" if plat == "windows" else "edopro-tunnel"
    dest_tunnel_dir = dest_runtime / "tunnel"
    copied_tunnel: Path | None = None
    tunnel_candidates = [
        repo_root / "studio" / "tunnel" / "target" / "release" / tunnel_exe_name,
        repo_root / "studio" / "tunnel" / "bin" / tunnel_exe_name,
        repo_root / "studio_runtime" / "tunnel" / tunnel_exe_name,
    ]
    for cand in tunnel_candidates:
        if cand.is_file():
            dest_tunnel_dir.mkdir(parents=True, exist_ok=True)
            copied_tunnel = dest_tunnel_dir / tunnel_exe_name
            shutil.copy2(cand.resolve(), copied_tunnel)
            os.chmod(copied_tunnel, 0o755)
            break

    dest_python: Path | None = None
    if python_runtime_dir is not None:
        dest_python = _copy_python_runtime(python_runtime_dir, dest_runtime / "python")

    return {
        "runtime_dir": dest_runtime,
        "studio_dir": dest_studio,
        "roes_dir": dest_roes,
        "bridge_dir": dest_bridge,
        "bridge_files": bridge_files,
        "bridge_source_map": bridge_source_map,
        "tunnel_binary": copied_tunnel,
        "python_dir": dest_python,
        "copied_roes_assets": copied_roes_assets,
        "web_dist_present": (dest_studio / "web" / "dist" / "index.html").is_file(),
    }


def _download_file(url: str, dest_path: Path, timeout: float = 180.0) -> Path:
    """Download a file via stdlib urllib with atomic rename."""
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "edopro-studio-packager/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp, tmp_path.open("wb") as fh:
        shutil.copyfileobj(resp, fh)
    tmp_path.replace(dest_path)
    return dest_path


def _safe_extract_tar(archive_path: Path, dest_dir: Path) -> Path:
    """Extract a `.tar.gz` / `.tar.*` archive safely without path traversal."""
    dest_root = Path(dest_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "r:*") as tf:
        for member in tf.getmembers():
            member_path = (dest_root / member.name).resolve()
            if member_path != dest_root and dest_root not in member_path.parents:
                raise ValueError(f"Unsafe tar member path: {member.name}")
            if member.issym() and member.linkname:
                link_target = (member_path.parent / member.linkname).resolve()
                if link_target != dest_root and dest_root not in link_target.parents:
                    raise ValueError(f"Unsafe tar symlink target: {member.name} -> {member.linkname}")
            if member.islnk() and member.linkname:
                link_target = (dest_root / member.linkname).resolve()
                if link_target != dest_root and dest_root not in link_target.parents:
                    raise ValueError(f"Unsafe tar hardlink target: {member.name} -> {member.linkname}")
        tf.extractall(dest_root, filter="tar")
    return dest_root


def _safe_extract_zip(archive_path: Path, dest_dir: Path) -> Path:
    """Extract a `.zip` archive safely without path traversal."""
    dest_root = Path(dest_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive_path, "r") as zf:
        for info in zf.infolist():
            target_path = (dest_root / info.filename).resolve()
            if target_path != dest_root and dest_root not in target_path.parents:
                raise ValueError(f"Unsafe zip member path: {info.filename}")
        zf.extractall(dest_root)
    return dest_root


def _write_deterministic_zip(
    src_dir: Path,
    out_zip: Path,
    *,
    arc_root_name: str | None = None,
) -> Path:
    """Create a deterministic `.zip` archive of `src_dir` using stdlib `zipfile`."""
    src_dir = Path(src_dir).resolve()
    out_zip = Path(out_zip)
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    prefix = arc_root_name if arc_root_name is not None else src_dir.name

    files: list[Path] = []
    for root, dirs, filenames in os.walk(src_dir):
        dirs.sort()
        filenames.sort()
        root_p = Path(root)
        for fn in filenames:
            files.append(root_p / fn)

    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fp in files:
            rel = fp.relative_to(src_dir).as_posix()
            arcname = f"{prefix}/{rel}" if prefix else rel
            zinfo = zipfile.ZipInfo(filename=arcname, date_time=(2025, 1, 1, 0, 0, 0))
            st = fp.lstat()
            if stat.S_ISLNK(st.st_mode):
                target = os.readlink(fp)
                zinfo.create_system = 3
                zinfo.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(zinfo, target.encode("utf-8"))
            else:
                mode = stat.S_IMODE(st.st_mode)
                zinfo.create_system = 3
                zinfo.external_attr = (stat.S_IFREG | mode) << 16
                zinfo.compress_type = zipfile.ZIP_DEFLATED
                with fp.open("rb") as fh:
                    zf.writestr(zinfo, fh.read())
    return out_zip


__all__ = [
    "_copy_studio_runtime",
    "_download_file",
    "_safe_extract_tar",
    "_safe_extract_zip",
    "_write_deterministic_zip",
    "default_repo_root",
]
