"""macOS `.app` / `.zip` self-contained zero-dependency bundler for EDOPro Custom Studio."""

from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
import shutil
import subprocess
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

from studio.packaging import (
    _copy_studio_runtime,
    _download_file,
    _safe_extract_tar,
    _write_deterministic_zip,
    default_repo_root,
)

DEFAULT_PYTHON_STANDALONE_TAG = "20250409"
DEFAULT_PYTHON_STANDALONE_VERSION = "3.12.10"

_SYSTEM_DYLIB_PREFIXES = (
    "/System/Library/",
    "/usr/lib/",
)
_DISALLOWED_OUTPUT_PREFIXES = (
    "/opt/homebrew/",
    "/usr/local/",
)


def _default_macos_python_url(arch: str | None = None) -> str:
    machine = (arch or platform.machine()).strip().lower()
    triple_arch = "aarch64" if machine in ("arm64", "aarch64") else "x86_64"
    tag = DEFAULT_PYTHON_STANDALONE_TAG
    ver = DEFAULT_PYTHON_STANDALONE_VERSION
    return (
        f"https://github.com/astral-sh/python-build-standalone/releases/download/"
        f"{tag}/cpython-{ver}%2B{tag}-{triple_arch}-apple-darwin-install_only.tar.gz"
    )


def _run_cmd(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        cmd_str = " ".join(args)
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(f"Command failed ({proc.returncode}): {cmd_str}\n{detail}")
    return proc.stdout


def _parse_otool_id(macho_path: Path) -> str | None:
    out = _run_cmd(["otool", "-D", str(macho_path)])
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    if len(lines) >= 2:
        return lines[1]
    return None


def _parse_otool_l(macho_path: Path) -> list[str]:
    out = _run_cmd(["otool", "-L", str(macho_path)])
    own_id = _parse_otool_id(macho_path)
    deps: list[str] = []
    lines = out.splitlines()
    for idx, line in enumerate(lines):
        if idx == 0 and line.rstrip().endswith(":"):
            continue
        stripped = line.strip()
        if not stripped:
            continue
        dep = stripped.split(" (compatibility version", 1)[0].strip()
        if idx == 1 and own_id and dep == own_id:
            continue
        if dep:
            deps.append(dep)
    return deps


def _parse_otool_rpaths(macho_path: Path) -> list[str]:
    out = _run_cmd(["otool", "-l", str(macho_path)])
    rpaths: list[str] = []
    lines = out.splitlines()
    in_rpath = False
    for line in lines:
        s = line.strip()
        if s == "cmd LC_RPATH":
            in_rpath = True
            continue
        if in_rpath:
            if s.startswith("cmd "):
                in_rpath = False
                continue
            if s.startswith("path "):
                rp = s[len("path "):].split(" (offset", 1)[0].strip()
                if rp:
                    rpaths.append(rp)
                in_rpath = False
    return rpaths


def _is_system_dylib(dep: str) -> bool:
    return dep.startswith(_SYSTEM_DYLIB_PREFIXES)


def _resolve_external_dylib(
    dep: str,
    *,
    orig_macho: Path,
    rpaths: list[str],
    extra_dirs: list[Path],
) -> Path | None:
    if _is_system_dylib(dep):
        return None
    if dep.startswith("@executable_path/"):
        rel = dep[len("@executable_path/"):]
        cand = (orig_macho.parent / rel).resolve()
        return cand if cand.is_file() else None
    if dep.startswith("@loader_path/"):
        rel = dep[len("@loader_path/"):]
        cand = (orig_macho.parent / rel).resolve()
        return cand if cand.is_file() else None
    if dep.startswith("@rpath/"):
        rel = dep[len("@rpath/"):]
        for rp in rpaths:
            expanded = rp
            if expanded.startswith("@loader_path"):
                expanded = str(orig_macho.parent) + expanded[len("@loader_path"):]
            elif expanded.startswith("@executable_path"):
                expanded = str(orig_macho.parent) + expanded[len("@executable_path"):]
            cand = (Path(expanded) / rel).resolve()
            if cand.is_file():
                return cand
        for edir in extra_dirs:
            cand = (edir / rel).resolve()
            if cand.is_file():
                return cand
        return None
    p = Path(dep)
    if p.is_file():
        return p.resolve()
    return None


def _write_default_info_plist(dest_plist: Path, *, executable_name: str = "EDOPro") -> None:
    payload = {
        "CFBundleExecutable": executable_name,
        "CFBundleIdentifier": "io.github.edo9300.edopro-custom-studio",
        "CFBundleName": "EDOPro Custom Studio",
        "CFBundleDisplayName": "EDOPro Custom Studio",
        "CFBundleShortVersionString": "41.0.2",
        "CFBundleVersion": "41.0.2",
        "CFBundleDevelopmentRegion": "English",
        "CFBundlePackageType": "APPL",
        "LSApplicationCategoryType": "public.app-category.card-games",
        "LSMinimumSystemVersion": "11.0",
        "NSPrincipalClass": "NSApplication",
        "NSHighResolutionCapable": True,
        "NSSupportsAutomaticGraphicsSwitching": True,
    }
    with dest_plist.open("wb") as fh:
        plistlib.dump(payload, fh, sort_keys=True)


def _prepare_info_plist_and_icons(
    contents_dir: Path,
    template_app: Path | None,
    *,
    executable_name: str = "EDOPro",
) -> None:
    resources_dir = contents_dir / "Resources"
    resources_dir.mkdir(parents=True, exist_ok=True)
    dest_plist = contents_dir / "Info.plist"

    if template_app is not None:
        tpl_contents = Path(template_app) / "Contents"
        tpl_plist = tpl_contents / "Info.plist"
        if tpl_plist.is_file():
            with tpl_plist.open("rb") as fh:
                plist_data = plistlib.load(fh)
            plist_data["CFBundleExecutable"] = executable_name
            with dest_plist.open("wb") as fh:
                plistlib.dump(plist_data, fh, sort_keys=False)
        else:
            _write_default_info_plist(dest_plist, executable_name=executable_name)

        tpl_res = tpl_contents / "Resources"
        if tpl_res.is_dir():
            for item in tpl_res.iterdir():
                if item.is_file() and item.suffix.lower() == ".icns":
                    shutil.copy2(item, resources_dir / item.name)
    else:
        _write_default_info_plist(dest_plist, executable_name=executable_name)


def _install_name_tool_change(target: Path, old_ref: str, new_ref: str) -> None:
    if old_ref == new_ref:
        return
    _run_cmd(["install_name_tool", "-change", old_ref, new_ref, str(target)])


def _collect_and_rewrite_macho_deps(
    bundled_exe: Path,
    orig_exe: Path,
    frameworks_dir: Path,
    bridge_dir: Path,
    bridge_source_map: dict[Path, Path],
) -> list[str]:
    """Recursively bundle non-system dylibs into `Frameworks/` and rewrite Mach-O refs."""
    frameworks_dir.mkdir(parents=True, exist_ok=True)

    # Track copied framework dylibs by basename -> resolved original path on disk.
    bundled_frameworks: dict[str, Path] = {}
    queue: deque[tuple[Path, Path, str]] = deque()
    queue.append((bundled_exe, orig_exe.resolve(), "exe"))

    bridge_names = {p.name for p in bridge_source_map}
    for b_dst, b_orig in sorted(bridge_source_map.items()):
        queue.append((b_dst, b_orig, "bridge"))

    extra_rpath_dirs = [orig_exe.resolve().parent]
    extra_rpath_dirs.extend(sorted({p.parent for p in bridge_source_map.values()}))

    while queue:
        cur_bundle_path, cur_orig_path, cur_kind = queue.popleft()
        deps = _parse_otool_l(cur_bundle_path)
        rpaths = _parse_otool_rpaths(cur_orig_path)

        for dep in deps:
            if _is_system_dylib(dep):
                continue
            dep_name = Path(dep).name
            # Sibling dylib already in bridge/ stays in bridge/.
            if cur_kind == "bridge" and dep_name in bridge_names:
                continue

            resolved = _resolve_external_dylib(
                dep,
                orig_macho=cur_orig_path,
                rpaths=rpaths,
                extra_dirs=extra_rpath_dirs,
            )
            if resolved is None:
                if dep.startswith(("@executable_path/", "@loader_path/")):
                    continue
                raise FileNotFoundError(
                    f"Unable to locate non-system dylib dependency '{dep}' for {cur_orig_path}"
                )

            if _is_system_dylib(str(resolved)):
                continue

            if dep_name not in bundled_frameworks:
                fw_dst = frameworks_dir / dep_name
                shutil.copy2(resolved, fw_dst)
                os.chmod(fw_dst, 0o755)
                bundled_frameworks[dep_name] = resolved
                queue.append((fw_dst, resolved, "framework"))

    # Rewrite Frameworks/*.dylib
    for fw_name in sorted(bundled_frameworks):
        fw_path = frameworks_dir / fw_name
        _run_cmd(["install_name_tool", "-id", f"@loader_path/{fw_name}", str(fw_path)])
        for rp in _parse_otool_rpaths(fw_path):
            if rp.startswith("/") and not _is_system_dylib(rp):
                _run_cmd(["install_name_tool", "-delete_rpath", rp, str(fw_path)])
        for dep in _parse_otool_l(fw_path):
            if _is_system_dylib(dep):
                continue
            dep_name = Path(dep).name
            if dep_name in bundled_frameworks:
                _install_name_tool_change(fw_path, dep, f"@loader_path/{dep_name}")

    # Rewrite bridge/*.dylib
    for b_dst in sorted(bridge_source_map):
        _run_cmd(["install_name_tool", "-id", f"@loader_path/{b_dst.name}", str(b_dst)])
        for rp in _parse_otool_rpaths(b_dst):
            _run_cmd(["install_name_tool", "-delete_rpath", rp, str(b_dst)])
        for dep in _parse_otool_l(b_dst):
            if _is_system_dylib(dep):
                continue
            dep_name = Path(dep).name
            if (bridge_dir / dep_name).is_file():
                _install_name_tool_change(b_dst, dep, f"@loader_path/{dep_name}")
            elif dep_name in bundled_frameworks:
                _install_name_tool_change(
                    b_dst, dep, f"@loader_path/../../../Frameworks/{dep_name}"
                )

    # Rewrite main executable Contents/MacOS/EDOPro
    for rp in _parse_otool_rpaths(bundled_exe):
        if rp.startswith("/") and not _is_system_dylib(rp):
            _run_cmd(["install_name_tool", "-delete_rpath", rp, str(bundled_exe)])
    for dep in _parse_otool_l(bundled_exe):
        if _is_system_dylib(dep):
            continue
        dep_name = Path(dep).name
        if dep_name in bundled_frameworks:
            _install_name_tool_change(
                bundled_exe, dep, f"@executable_path/../Frameworks/{dep_name}"
            )

    return sorted(bundled_frameworks)


def _codesign_bundle(out_app: Path, frameworks_dir: Path, runtime_dir: Path, bundled_exe: Path) -> None:
    """Ad-hoc sign all bundled Mach-O files and the `.app` bundle, then verify deeply."""
    if frameworks_dir.is_dir():
        for dylib in sorted(frameworks_dir.glob("*.dylib")):
            _run_cmd(["codesign", "--force", "--sign", "-", str(dylib)])

    if runtime_dir.is_dir():
        for cand in sorted(runtime_dir.rglob("*")):
            if cand.is_file() and not cand.is_symlink() and (
                cand.suffix in (".dylib", ".so")
                or (cand.parent.name == "tunnel" and cand.name == "edopro-tunnel")
            ):
                _run_cmd(["codesign", "--force", "--sign", "-", str(cand)])

    _run_cmd(["codesign", "--force", "--sign", "-", str(bundled_exe)])
    _run_cmd(["codesign", "--force", "--deep", "--sign", "-", str(out_app)])
    _run_cmd(["codesign", "--verify", "--deep", "--strict", str(out_app)])


def _verify_no_external_dylibs(
    bundled_exe: Path,
    frameworks_dir: Path,
    bridge_dir: Path,
) -> dict[str, list[str]]:
    """Verify via `otool -L` that zero Homebrew/local/rpath refs remain."""
    targets = [bundled_exe]
    if frameworks_dir.is_dir():
        targets.extend(sorted(frameworks_dir.glob("*.dylib")))
    if bridge_dir.is_dir():
        targets.extend(sorted(bridge_dir.glob("*.dylib")))

    deps_by_file: dict[str, list[str]] = {}
    violations: list[str] = []
    for target in targets:
        deps = _parse_otool_l(target)
        deps_by_file[target.name] = deps
        for dep in deps:
            if dep.startswith(_DISALLOWED_OUTPUT_PREFIXES) or dep.startswith("@rpath/"):
                violations.append(f"{target.name} -> {dep}")

    if violations:
        joined = "\n  ".join(violations)
        raise RuntimeError(f"Bundle still references non-portable dylibs:\n  {joined}")
    return deps_by_file


def bundle_macos_app(
    binary_path: Path,
    out_app: Path,
    *,
    repo_root: Path | None = None,
    template_app: Path | None = None,
    python_runtime_dir: Path | None = None,
    out_zip: Path | None = None,
    bridge_path: Path | None = None,
    include_web_dist: bool = True,
    fetch_python: bool = False,
    python_url: str | None = None,
) -> dict[str, Any]:
    """Build a self-contained macOS `.app` bundle (and optional `.zip`) for EDOPro Custom Studio."""
    binary_path = Path(binary_path).resolve()
    if not binary_path.is_file():
        raise FileNotFoundError(f"macOS binary not found: {binary_path}")

    resolved_repo = Path(repo_root).resolve() if repo_root is not None else default_repo_root()
    out_app = Path(out_app)
    if out_app.exists():
        shutil.rmtree(out_app)

    contents_dir = out_app / "Contents"
    macos_dir = contents_dir / "MacOS"
    frameworks_dir = contents_dir / "Frameworks"
    resources_dir = contents_dir / "Resources"
    runtime_dir = resources_dir / "studio_runtime"

    macos_dir.mkdir(parents=True, exist_ok=True)
    frameworks_dir.mkdir(parents=True, exist_ok=True)
    resources_dir.mkdir(parents=True, exist_ok=True)

    _prepare_info_plist_and_icons(contents_dir, template_app, executable_name="EDOPro")

    bundled_exe = macos_dir / "EDOPro"
    shutil.copy2(binary_path, bundled_exe)
    os.chmod(bundled_exe, 0o755)

    with tempfile.TemporaryDirectory(prefix="edopro_macos_py_") as py_tmp:
        effective_py_dir = python_runtime_dir
        if effective_py_dir is None and fetch_python:
            url = python_url or _default_macos_python_url()
            tmp_root = Path(py_tmp)
            archive_path = _download_file(url, tmp_root / "python-standalone.tar.gz")
            extract_dir = tmp_root / "extracted"
            _safe_extract_tar(archive_path, extract_dir)
            effective_py_dir = extract_dir

        runtime_info = _copy_studio_runtime(
            resolved_repo,
            runtime_dir,
            include_web_dist=include_web_dist,
            bridge_path=bridge_path,
            python_runtime_dir=effective_py_dir,
            target_platform="darwin",
        )

    bundled_frameworks = _collect_and_rewrite_macho_deps(
        bundled_exe=bundled_exe,
        orig_exe=binary_path,
        frameworks_dir=frameworks_dir,
        bridge_dir=runtime_info["bridge_dir"],
        bridge_source_map=runtime_info["bridge_source_map"],
    )

    _codesign_bundle(out_app, frameworks_dir, runtime_dir, bundled_exe)
    deps_by_file = _verify_no_external_dylibs(
        bundled_exe, frameworks_dir, runtime_info["bridge_dir"]
    )

    zip_result: str | None = None
    if out_zip is not None:
        out_zip_p = Path(out_zip)
        out_zip_p.parent.mkdir(parents=True, exist_ok=True)
        if shutil.which("ditto"):
            _run_cmd(
                [
                    "ditto",
                    "-c",
                    "-k",
                    "--sequesterRsrc",
                    "--keepParent",
                    str(out_app),
                    str(out_zip_p),
                ]
            )
        else:
            _write_deterministic_zip(out_app, out_zip_p, arc_root_name=out_app.name)
        zip_result = str(out_zip_p)

    return {
        "platform": "darwin",
        "out_app": str(out_app),
        "out_zip": zip_result,
        "executable": str(bundled_exe),
        "bundled_frameworks": bundled_frameworks,
        "bridge_files": [p.name for p in runtime_info["bridge_files"]],
        "python_bundled": runtime_info["python_dir"] is not None,
        "web_dist_present": runtime_info["web_dist_present"],
        "copied_roes_assets": runtime_info["copied_roes_assets"],
        "otool_deps": deps_by_file,
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bundle EDOPro Custom Studio into a zero-dependency macOS .app / .zip."
    )
    parser.add_argument("--binary", required=True, type=Path, help="Path to built EDOPro/ygopro Mach-O binary.")
    parser.add_argument("--out-app", required=True, type=Path, help="Output .app bundle path.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root(),
        help="Repository root containing studio/ and roes/.",
    )
    parser.add_argument("--template-app", type=Path, default=None, help="Optional template EDOPro.app for Info.plist and .icns.")
    parser.add_argument("--python-runtime-dir", type=Path, default=None, help="Optional pre-unpacked relocatable Python directory.")
    parser.add_argument(
        "--fetch-python",
        action="store_true",
        help="Opt-in: download pinned python-build-standalone macOS archive into studio_runtime/python/.",
    )
    parser.add_argument("--python-url", default=None, help="Optional override URL for --fetch-python.")
    parser.add_argument("--bridge-path", type=Path, default=None, help="Optional explicit path to libocg_bridge.dylib.")
    parser.add_argument("--out-zip", type=Path, default=None, help="Optional output distributable .zip path.")
    parser.add_argument("--no-web-dist", action="store_true", help="Exclude studio/web/dist/ from the bundle.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = bundle_macos_app(
        args.binary,
        args.out_app,
        repo_root=args.repo_root,
        template_app=args.template_app,
        python_runtime_dir=args.python_runtime_dir,
        out_zip=args.out_zip,
        bridge_path=args.bridge_path,
        include_web_dist=not args.no_web_dist,
        fetch_python=args.fetch_python,
        python_url=args.python_url,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
