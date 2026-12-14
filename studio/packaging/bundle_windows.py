"""Windows `.zip` self-contained zero-dependency bundler for EDOPro Custom Studio."""

from __future__ import annotations

import argparse
import json
import shutil
import struct
import tempfile
from collections import deque
from pathlib import Path
from typing import Any

from studio.packaging import (
    _copy_studio_runtime,
    _download_file,
    _safe_extract_zip,
    _write_deterministic_zip,
    default_repo_root,
)

DEFAULT_WINDOWS_EMBED_PYTHON_URL = (
    "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
)

_WINDOWS_SYSTEM_DLLS = frozenset(
    {
        "advapi32.dll",
        "avrt.dll",
        "bcrypt.dll",
        "comctl32.dll",
        "comdlg32.dll",
        "crypt32.dll",
        "d3d11.dll",
        "d3d12.dll",
        "dbghelp.dll",
        "dnsapi.dll",
        "dwmapi.dll",
        "dxgi.dll",
        "gdi32.dll",
        "glu32.dll",
        "hid.dll",
        "imm32.dll",
        "iphlpapi.dll",
        "kernel32.dll",
        "kernelbase.dll",
        "mf.dll",
        "mfplat.dll",
        "msvcrt.dll",
        "ncrypt.dll",
        "netapi32.dll",
        "netutils.dll",
        "normaliz.dll",
        "ntdll.dll",
        "odbc32.dll",
        "odbccp32.dll",
        "ole32.dll",
        "oleacc.dll",
        "oleaut32.dll",
        "opengl32.dll",
        "powrprof.dll",
        "psapi.dll",
        "rpcrt4.dll",
        "secur32.dll",
        "setupapi.dll",
        "shcore.dll",
        "shell32.dll",
        "shlwapi.dll",
        "ucrtbase.dll",
        "user32.dll",
        "userenv.dll",
        "uuid.dll",
        "uxtheme.dll",
        "version.dll",
        "winhttp.dll",
        "wininet.dll",
        "winmm.dll",
        "winspool.drv",
        "wlanapi.dll",
        "wldap32.dll",
        "ws2_32.dll",
        "wsock32.dll",
        "xinput1_4.dll",
    }
)


def _is_windows_system_dll(dll_name: str) -> bool:
    low = dll_name.strip().lower()
    if low in _WINDOWS_SYSTEM_DLLS:
        return True
    return low.startswith(("api-ms-win-", "ext-ms-win-"))


def _read_cstr(data: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(data):
        return ""
    end = data.find(b"\x00", offset)
    if end == -1:
        end = len(data)
    return data[offset:end].decode("ascii", errors="ignore")


def _parse_pe_imports(pe_path: Path) -> list[str]:
    """Extract imported and delay-loaded DLL names from a PE32/PE32+ binary."""
    data = pe_path.read_bytes()
    if len(data) < 0x40 or data[:2] != b"MZ":
        return []

    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if e_lfanew + 24 > len(data) or data[e_lfanew : e_lfanew + 4] != b"PE\x00\x00":
        return []

    coff = e_lfanew + 4
    num_sections = struct.unpack_from("<H", data, coff + 2)[0]
    size_opt = struct.unpack_from("<H", data, coff + 16)[0]
    opt = coff + 20
    if opt + size_opt > len(data) or size_opt < 96:
        return []

    magic = struct.unpack_from("<H", data, opt)[0]
    if magic == 0x10B:
        num_rva_off = opt + 92
        data_dir_off = opt + 96
    elif magic == 0x20B:
        num_rva_off = opt + 108
        data_dir_off = opt + 112
    else:
        return []

    num_rva = struct.unpack_from("<I", data, num_rva_off)[0]
    sec_off = opt + size_opt
    sections: list[tuple[int, int, int]] = []
    for i in range(num_sections):
        entry = sec_off + i * 40
        if entry + 40 > len(data):
            break
        vsize, vaddr, raw_size, raw_ptr = struct.unpack_from("<IIII", data, entry + 8)
        span = max(vsize, raw_size)
        sections.append((vaddr, span, raw_ptr))

    def _rva_to_off(rva: int) -> int | None:
        for vaddr, span, raw_ptr in sections:
            if vaddr <= rva < vaddr + span:
                off = raw_ptr + (rva - vaddr)
                if 0 <= off < len(data):
                    return off
        return None

    dlls: list[str] = []
    seen: set[str] = set()

    def _add_dll(name: str) -> None:
        cleaned = name.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            dlls.append(cleaned)

    # Standard Import Directory (index 1)
    if num_rva > 1 and data_dir_off + 16 <= opt + size_opt:
        imp_rva, _imp_size = struct.unpack_from("<II", data, data_dir_off + 8)
        if imp_rva:
            cur = _rva_to_off(imp_rva)
            while cur is not None and cur + 20 <= len(data):
                oft, _ts, _fwd, name_rva, ft = struct.unpack_from("<5I", data, cur)
                if oft == 0 and name_rva == 0 and ft == 0:
                    break
                if name_rva:
                    name_off = _rva_to_off(name_rva)
                    if name_off is not None:
                        _add_dll(_read_cstr(data, name_off))
                cur += 20

    # Delay-Load Import Directory (index 13)
    if num_rva > 13 and data_dir_off + 14 * 8 <= opt + size_opt:
        dly_rva, _dly_size = struct.unpack_from("<II", data, data_dir_off + 13 * 8)
        if dly_rva:
            cur = _rva_to_off(dly_rva)
            while cur is not None and cur + 32 <= len(data):
                fields = struct.unpack_from("<8I", data, cur)
                if all(v == 0 for v in fields):
                    break
                dll_name_rva = fields[1]
                if dll_name_rva:
                    name_off = _rva_to_off(dll_name_rva)
                    if name_off is not None:
                        _add_dll(_read_cstr(data, name_off))
                cur += 32

    return dlls


def _build_case_insensitive_dll_index(search_dirs: list[Path]) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for sdir in search_dirs:
        if not sdir.is_dir():
            continue
        for item in sorted(sdir.iterdir()):
            if item.is_file() and item.suffix.lower() == ".dll":
                key = item.name.lower()
                if key not in index:
                    index[key] = item.resolve()
    return index


def _patch_embed_python_pth(python_dir: Path) -> None:
    """Ensure Windows embeddable Python's `._pth` allows importing `studio_runtime`."""
    for pth_file in sorted(python_dir.glob("python*._pth")):
        lines = pth_file.read_text(encoding="utf-8").splitlines()
        new_lines: list[str] = []
        has_parent = False
        for line in lines:
            stripped = line.strip()
            if stripped == "..":
                has_parent = True
            if stripped == "#import site":
                new_lines.append("import site")
            else:
                new_lines.append(line)
        if not has_parent:
            new_lines.append("..")
        pth_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


def bundle_windows_dir(
    binary_path: Path,
    out_dir: Path,
    *,
    repo_root: Path | None = None,
    dll_search_dirs: list[Path] | None = None,
    python_runtime_dir: Path | None = None,
    webview2_loader_dll: Path | None = None,
    out_zip: Path | None = None,
    bridge_path: Path | None = None,
    include_web_dist: bool = True,
    fetch_embed_python: bool = False,
    python_url: str | None = None,
) -> dict[str, Any]:
    """Assemble a self-contained Windows portable directory (and optional `.zip`) for EDOPro Custom Studio."""
    binary_path = Path(binary_path).resolve()
    if not binary_path.is_file():
        raise FileNotFoundError(f"Windows binary not found: {binary_path}")

    resolved_repo = Path(repo_root).resolve() if repo_root is not None else default_repo_root()
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    bundled_exe = out_dir / "EDOPro.exe"
    shutil.copy2(binary_path, bundled_exe)

    copied_webview2: str | None = None
    if webview2_loader_dll is not None:
        wv_src = Path(webview2_loader_dll).resolve()
        if not wv_src.is_file():
            raise FileNotFoundError(f"WebView2Loader.dll not found: {webview2_loader_dll}")
        wv_dst = out_dir / wv_src.name
        shutil.copy2(wv_src, wv_dst)
        copied_webview2 = wv_dst.name

    with tempfile.TemporaryDirectory(prefix="edopro_win_py_") as py_tmp:
        effective_py_dir = python_runtime_dir
        if effective_py_dir is None and fetch_embed_python:
            url = python_url or DEFAULT_WINDOWS_EMBED_PYTHON_URL
            tmp_root = Path(py_tmp)
            zip_path = _download_file(url, tmp_root / "python-embed.zip")
            extract_dir = tmp_root / "extracted"
            _safe_extract_zip(zip_path, extract_dir)
            _patch_embed_python_pth(extract_dir)
            effective_py_dir = extract_dir

        runtime_info = _copy_studio_runtime(
            resolved_repo,
            out_dir / "studio_runtime",
            include_web_dist=include_web_dist,
            bridge_path=bridge_path,
            python_runtime_dir=effective_py_dir,
            target_platform="windows",
        )

    search_dirs: list[Path] = [binary_path.parent]
    if webview2_loader_dll is not None:
        search_dirs.append(Path(webview2_loader_dll).resolve().parent)
    if dll_search_dirs:
        search_dirs.extend(Path(d).resolve() for d in dll_search_dirs)

    dll_index = _build_case_insensitive_dll_index(search_dirs)
    copied_dlls: dict[str, Path] = {}
    missing_dlls: list[str] = []

    queue: deque[Path] = deque([bundled_exe])
    if copied_webview2 is not None:
        queue.append(out_dir / copied_webview2)
    for bfile in runtime_info["bridge_files"]:
        queue.append(bfile)

    bridge_names_lower = {p.name.lower() for p in runtime_info["bridge_files"]}
    visited_pe: set[Path] = set()

    while queue:
        pe_file = queue.popleft()
        if pe_file in visited_pe or not pe_file.is_file():
            continue
        visited_pe.add(pe_file)

        for dep in _parse_pe_imports(pe_file):
            low = dep.lower()
            if _is_windows_system_dll(low):
                continue
            if copied_webview2 and low == copied_webview2.lower():
                continue
            if low in bridge_names_lower:
                continue
            if low in copied_dlls:
                continue

            src_dll = dll_index.get(low)
            if src_dll is not None and src_dll.is_file():
                dst_dll = out_dir / src_dll.name
                shutil.copy2(src_dll, dst_dll)
                copied_dlls[low] = dst_dll
                queue.append(dst_dll)
            elif low not in missing_dlls:
                missing_dlls.append(dep)

    (out_dir / "config").mkdir(parents=True, exist_ok=True)
    (out_dir / "expansions").mkdir(parents=True, exist_ok=True)

    zip_result: str | None = None
    if out_zip is not None:
        _write_deterministic_zip(out_dir, Path(out_zip), arc_root_name=out_dir.name)
        zip_result = str(out_zip)

    return {
        "platform": "windows",
        "out_dir": str(out_dir),
        "out_zip": zip_result,
        "executable": str(bundled_exe),
        "webview2_loader": copied_webview2,
        "bundled_dlls": sorted(p.name for p in copied_dlls.values()),
        "unresolved_non_system_dlls": sorted(missing_dlls),
        "bridge_files": [p.name for p in runtime_info["bridge_files"]],
        "python_bundled": runtime_info["python_dir"] is not None,
        "web_dist_present": runtime_info["web_dist_present"],
        "copied_roes_assets": runtime_info["copied_roes_assets"],
    }


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Bundle EDOPro Custom Studio into a zero-dependency Windows directory / .zip."
    )
    parser.add_argument("--binary", required=True, type=Path, help="Path to built EDOPro.exe.")
    parser.add_argument("--out-dir", required=True, type=Path, help="Output Windows distribution folder.")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=default_repo_root(),
        help="Repository root containing studio/ and roes/.",
    )
    parser.add_argument(
        "--dll-search-dir",
        dest="dll_search_dirs",
        action="append",
        type=Path,
        default=[],
        help="Additional directory to search for MinGW/vcpkg runtime DLLs (repeatable).",
    )
    parser.add_argument("--python-runtime-dir", type=Path, default=None, help="Optional pre-unpacked embeddable Python directory.")
    parser.add_argument(
        "--fetch-embed-python",
        action="store_true",
        help="Opt-in: download python.org Windows embeddable 3.12 zip into studio_runtime/python/.",
    )
    parser.add_argument("--python-url", default=None, help="Optional override URL for --fetch-embed-python.")
    parser.add_argument("--webview2-loader-dll", type=Path, default=None, help="Optional WebView2Loader.dll path.")
    parser.add_argument("--bridge-path", type=Path, default=None, help="Optional explicit path to ocg_bridge.dll.")
    parser.add_argument("--out-zip", type=Path, default=None, help="Optional output distributable .zip path.")
    parser.add_argument("--no-web-dist", action="store_true", help="Exclude studio/web/dist/ from the bundle.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    summary = bundle_windows_dir(
        args.binary,
        args.out_dir,
        repo_root=args.repo_root,
        dll_search_dirs=args.dll_search_dirs,
        python_runtime_dir=args.python_runtime_dir,
        webview2_loader_dll=args.webview2_loader_dll,
        out_zip=args.out_zip,
        bridge_path=args.bridge_path,
        include_web_dist=not args.no_web_dist,
        fetch_embed_python=args.fetch_embed_python,
        python_url=args.python_url,
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
