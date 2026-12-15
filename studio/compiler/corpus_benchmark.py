"""Corpus-wide visual coverage & ocgcore verification benchmark for official CardScripts."""

from __future__ import annotations

import argparse
import collections
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from studio.compiler.blocks_builtin import BlockRegistry
from studio.compiler.lua_codegen import compile_program_to_lua
from studio.compiler.lua_parser import parse_lua_to_program
from studio.compiler.verifier import TYPE_EFFECT, TYPE_MONSTER, verify_card_in_engine
from studio.core.official_cards import (
    STAPLE_SHOWCASE_ENTRIES,
    compute_program_coverage,
    find_official_cdb,
    find_official_script_dirs,
)


def _resolve_scripts_dir(scripts_dir: str | Path | None) -> Path:
    if scripts_dir is not None:
        return Path(scripts_dir).expanduser().resolve()
    dirs = find_official_script_dirs()
    if dirs:
        return dirs[0]
    return Path(__file__).resolve().parent.parent.parent / "roes" / "vendor" / "CardScripts" / "official"


def _load_cdb_metadata(cdb_path: Path | None, passcodes: list[int] | None = None) -> dict[int, dict[str, Any]]:
    """Fetch card metadata rows from cards.cdb keyed by passcode."""
    if cdb_path is None or not cdb_path.is_file():
        return {}
    str_cols = ", ".join(f"COALESCE(t.str{i}, '')" for i in range(1, 17))
    base_sql = (
        "SELECT d.id, d.ot, d.alias, d.setcode, d.type, d.atk, d.def, d.level, "
        f"d.race, d.attribute, d.category, COALESCE(t.name, ''), COALESCE(t.desc, ''), {str_cols} "
        "FROM datas d JOIN texts t ON d.id = t.id"
    )
    out: dict[int, dict[str, Any]] = {}
    conn = sqlite3.connect(f"{cdb_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        if passcodes:
            chunk = 500
            for start in range(0, len(passcodes), chunk):
                sub = passcodes[start : start + chunk]
                ph = ",".join("?" for _ in sub)
                rows = conn.execute(f"{base_sql} WHERE d.id IN ({ph})", sub).fetchall()
                for r in rows:
                    out[int(r[0])] = _row_to_card_meta(r)
        else:
            for r in conn.execute(base_sql):
                out[int(r[0])] = _row_to_card_meta(r)
    finally:
        conn.close()
    return out


def _row_to_card_meta(row: tuple[Any, ...]) -> dict[str, Any]:
    code = int(row[0])
    ctype = int(row[4] or 0)
    raw_lvl = int(row[7] or 0)
    is_pend = bool(ctype & 0x1000000)
    strs = [str(v or "") for v in row[13:29]]
    while strs and strs[-1] == "":
        strs.pop()
    return {
        "passcode": code,
        "ot": int(row[1] or 3),
        "alias": int(row[2] or 0),
        "setcode": int(row[3] or 0),
        "type": ctype,
        "atk": int(row[5] or 0),
        "def": int(row[6] or 0),
        "level": raw_lvl & 0xFF,
        "lscale": ((raw_lvl >> 24) & 0xFF) if is_pend else None,
        "rscale": ((raw_lvl >> 16) & 0xFF) if is_pend else None,
        "race": int(row[8] or 0),
        "attribute": int(row[9] or 0),
        "category": int(row[10] or 0),
        "name": str(row[11] or f"Card {code}"),
        "desc": str(row[12] or ""),
        "strings": strs,
    }


def _collect_raw_patterns(program: dict[str, Any], counter: collections.Counter[str]) -> None:
    """Count top-level lines of remaining raw_lua steps/effects."""
    def _walk(step: Any) -> None:
        if not isinstance(step, dict):
            return
        if step.get("block_id") == "builtin:raw_lua":
            code = str(step.get("params", {}).get("code", "")).strip()
            if code:
                counter[code.splitlines()[0][:100]] += 1
        cond_sock = step.get("condition_socket")
        if isinstance(cond_sock, dict):
            _walk(cond_sock)
        elif isinstance(cond_sock, list):
            for item in cond_sock:
                _walk(item)
        for key in ("then_steps", "else_steps", "steps", "first_steps", "next_steps"):
            sub = step.get(key)
            if isinstance(sub, list):
                for item in sub:
                    _walk(item)
        branches = step.get("branches")
        if isinstance(branches, dict):
            for bval in branches.values():
                if isinstance(bval, list):
                    for item in bval:
                        _walk(item)
                elif isinstance(bval, dict):
                    _walk(bval)
        options = step.get("options")
        if isinstance(options, list):
            for opt in options:
                if isinstance(opt, dict):
                    if "block_id" in opt:
                        _walk(opt)
                    if isinstance(opt.get("steps"), list):
                        for item in opt["steps"]:
                            _walk(item)

    for eff in program.get("effects") or []:
        if not isinstance(eff, dict):
            continue
        lane_steps = 0
        for lane in ("conditions", "costs", "targets", "operations"):
            items = eff.get(lane) or []
            lane_steps += len(items)
            for item in items:
                _walk(item)
        raw = str(eff.get("raw_lua", "") or "").strip()
        if lane_steps == 0 and raw:
            counter[raw.splitlines()[0][:100]] += 1


def _verify_program_with_ocgcore(
    prog: dict[str, Any],
    code: int,
    fallback_name: str,
    meta: dict[str, Any] | None,
    registry: BlockRegistry,
) -> tuple[bool, list[str], str]:
    """Compile a VisualCardProgram to Lua and verify it in real ocgcore."""
    card_data = meta or {
        "passcode": code,
        "name": fallback_name,
        "type": TYPE_MONSTER | TYPE_EFFECT,
        "level": 4,
        "atk": 1500,
        "def": 1200,
        "race": 1,
        "attribute": 1,
    }
    card_name = str(card_data.get("name") or fallback_name)
    try:
        recompiled, _ = compile_program_to_lua(prog, block_registry=registry)
        vres = verify_card_in_engine(card_data, recompiled)
        return bool(vres.get("ok")), list(vres.get("errors", [])), card_name
    except Exception as exc:
        return False, [f"{type(exc).__name__}: {exc}"], card_name


def _pick_stratified_sample(
    items: list[tuple[int, str, dict[str, Any]]],
    sample_size: int,
) -> list[tuple[int, str, dict[str, Any]]]:
    """Pick N evenly-spaced items across a sorted list of (passcode, name, program)."""
    if sample_size <= 0 or not items:
        return []
    ordered = sorted(items, key=lambda item: item[0])
    total = len(ordered)
    if sample_size >= total:
        return ordered
    if sample_size == 1:
        return [ordered[0]]
    indices = [round(i * (total - 1) / (sample_size - 1)) for i in range(sample_size)]
    return [ordered[idx] for idx in indices]


def run_corpus_benchmark(
    scripts_dir: str | Path | None = None,
    limit: int = 0,
    staples_only: bool = False,
    verify_ocgcore: bool = False,
    verify_sample: int = 0,
) -> dict[str, Any]:
    """Benchmark Lua->VisualCardProgram lifting across official CardScripts and 21 staples."""
    sdir = _resolve_scripts_dir(scripts_dir)
    registry = BlockRegistry(include_defaults=True)
    cdb_path = find_official_cdb()
    staple_codes = [code for code, _ in STAPLE_SHOWCASE_ENTRIES]

    if staples_only:
        target_files: list[Path] = []
        for code, _ in STAPLE_SHOWCASE_ENTRIES:
            cand = sdir / f"c{code}.lua"
            if cand.is_file():
                target_files.append(cand)
        cdb_meta = _load_cdb_metadata(cdb_path, staple_codes)
    else:
        target_files = sorted(
            p for p in sdir.glob("c*.lua") if p.stem[1:].isdigit()
        ) if sdir.is_dir() else []
        if limit > 0:
            target_files = target_files[:limit]
        needed_codes = staple_codes if verify_ocgcore else []
        if verify_ocgcore and 0 < len(target_files) <= 50:
            needed_codes = list({*staple_codes, *(int(p.stem[1:]) for p in target_files)})
        cdb_meta = _load_cdb_metadata(cdb_path, needed_codes) if needed_codes else {}

    parsed_ok = 0
    parse_errors = 0
    zero_raw_lua_scripts = 0
    total_steps = 0
    preset_steps = 0
    raw_lua_steps = 0
    custom_cond_steps = 0
    raw_counter: collections.Counter[str] = collections.Counter()
    parsed_cache: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    zero_raw_entries: list[tuple[int, str, dict[str, Any]]] = []

    for fpath in target_files:
        code = int(fpath.stem[1:])
        src = fpath.read_text(encoding="utf-8", errors="replace")
        meta = cdb_meta.get(code, {})
        card_name = str(meta.get("name") or fpath.stem)
        try:
            prog = parse_lua_to_program(src, passcode=code, name=card_name, block_registry=registry)
            cov = compute_program_coverage(prog)
            parsed_ok += 1
            total_steps += int(cov["total_steps"])
            preset_steps += int(cov["preset_steps"])
            raw_lua_steps += int(cov["raw_lua_count"])
            custom_cond_steps += int(cov["custom_cond_count"])
            if cov["raw_lua_count"] == 0 and cov["total_steps"] > 0:
                zero_raw_lua_scripts += 1
                if verify_sample > 0:
                    zero_raw_entries.append((code, card_name, prog))
            _collect_raw_patterns(prog, raw_counter)
            if code in staple_codes:
                parsed_cache[code] = (prog, cov)
        except Exception:
            parse_errors += 1

    staple_results: list[dict[str, Any]] = []
    ocgcore_all_ok = True

    for code, title in STAPLE_SHOWCASE_ENTRIES:
        spath = sdir / f"c{code}.lua"
        found = spath.is_file()
        if not found:
            ocgcore_all_ok = False
            staple_results.append(
                {
                    "passcode": code,
                    "name": title,
                    "found": False,
                    "total_steps": 0,
                    "raw_lua_count": 0,
                    "custom_cond_count": 0,
                    "is_fully_visual": False,
                    "ocgcore_ok": False if verify_ocgcore else None,
                    "ocgcore_errors": [f"Missing script c{code}.lua"] if verify_ocgcore else [],
                }
            )
            continue

        if code in parsed_cache:
            prog, cov = parsed_cache[code]
        else:
            src = spath.read_text(encoding="utf-8", errors="replace")
            try:
                prog = parse_lua_to_program(src, passcode=code, name=title, block_registry=registry)
                cov = compute_program_coverage(prog)
            except Exception as exc:
                ocgcore_all_ok = False
                staple_results.append(
                    {
                        "passcode": code,
                        "name": title,
                        "found": True,
                        "total_steps": 0,
                        "raw_lua_count": 1,
                        "custom_cond_count": 0,
                        "is_fully_visual": False,
                        "ocgcore_ok": False if verify_ocgcore else None,
                        "ocgcore_errors": [f"{type(exc).__name__}: {exc}"],
                    }
                )
                continue

        ocg_ok: bool | None = None
        ocg_errs: list[str] = []
        if verify_ocgcore:
            ocg_ok, ocg_errs, _ = _verify_program_with_ocgcore(
                prog, code, title, cdb_meta.get(code), registry
            )
            if not ocg_ok:
                ocgcore_all_ok = False

        staple_results.append(
            {
                "passcode": code,
                "name": title,
                "found": True,
                "total_steps": int(cov["total_steps"]),
                "raw_lua_count": int(cov["raw_lua_count"]),
                "custom_cond_count": int(cov["custom_cond_count"]),
                "is_fully_visual": bool(cov["is_fully_visual"]),
                "ocgcore_ok": ocg_ok,
                "ocgcore_errors": ocg_errs,
            }
        )

    sample_ocgcore_tested = 0
    sample_ocgcore_passed = 0
    sample_ocgcore_failed = 0
    sample_ocgcore_failures: list[dict[str, Any]] = []

    if verify_sample > 0 and zero_raw_entries:
        sampled = _pick_stratified_sample(zero_raw_entries, verify_sample)
        sample_codes = [c for c, _cname, _prog in sampled]
        sample_meta = _load_cdb_metadata(cdb_path, sample_codes)
        for code, cname, prog in sampled:
            sample_ocgcore_tested += 1
            ok, errs, resolved_name = _verify_program_with_ocgcore(
                prog,
                code,
                cname,
                sample_meta.get(code) or cdb_meta.get(code),
                registry,
            )
            if ok:
                sample_ocgcore_passed += 1
            else:
                sample_ocgcore_failed += 1
                if len(sample_ocgcore_failures) < 15:
                    sample_ocgcore_failures.append(
                        {
                            "passcode": code,
                            "name": resolved_name,
                            "errors": errs,
                        }
                    )

    total_scripts = len(target_files)
    zero_raw_lua_pct = round((zero_raw_lua_scripts / total_scripts) * 100.0, 2) if total_scripts else 0.0
    step_visual_pct = round(((total_steps - raw_lua_steps) / total_steps) * 100.0, 2) if total_steps else 100.0

    top_remaining = [
        {"pattern": pat, "count": cnt}
        for pat, cnt in raw_counter.most_common(25)
    ]

    return {
        "ok": (
            parse_errors == 0
            and (ocgcore_all_ok if verify_ocgcore else True)
            and (sample_ocgcore_failed == 0 if verify_sample > 0 else True)
        ),
        "scripts_dir": str(sdir),
        "total_scripts": total_scripts,
        "parsed_ok": parsed_ok,
        "parse_errors": parse_errors,
        "zero_raw_lua_scripts": zero_raw_lua_scripts,
        "zero_raw_lua_pct": zero_raw_lua_pct,
        "total_steps": total_steps,
        "preset_steps": preset_steps,
        "raw_lua_steps": raw_lua_steps,
        "custom_cond_steps": custom_cond_steps,
        "step_visual_pct": step_visual_pct,
        "sample_ocgcore_tested": sample_ocgcore_tested,
        "sample_ocgcore_passed": sample_ocgcore_passed,
        "sample_ocgcore_failed": sample_ocgcore_failed,
        "sample_ocgcore_failures": sample_ocgcore_failures,
        "top_remaining_raw_patterns": top_remaining,
        "staples": staple_results,
    }


def _format_report(report: dict[str, Any]) -> str:
    lines: list[str] = [
        f"Scripts dir:        {report['scripts_dir']}",
        f"Total scripts:      {report['total_scripts']} (parsed_ok={report['parsed_ok']}, parse_errors={report['parse_errors']})",
        f"Zero-raw scripts:   {report['zero_raw_lua_scripts']} ({report['zero_raw_lua_pct']}%)",
        f"Steps:              total={report['total_steps']}, preset={report['preset_steps']}, raw_lua={report['raw_lua_steps']}, custom_cond={report['custom_cond_steps']} ({report['step_visual_pct']}% non-raw)",
        "",
        "Staples (21):",
    ]
    for st in report["staples"]:
        ocg_str = "-" if st["ocgcore_ok"] is None else ("OK" if st["ocgcore_ok"] else f"FAIL({st['ocgcore_errors']})")
        lines.append(
            f"  {st['passcode']:8d}  {st['name']:34s}  steps={st['total_steps']:2d}  raw={st['raw_lua_count']:2d}  cond={st['custom_cond_count']:2d}  visual={str(st['is_fully_visual']):5s}  ocgcore={ocg_str}"
        )
    if report.get("sample_ocgcore_tested", 0) > 0:
        lines.append("")
        lines.append(
            f"Sample ocgcore verification: tested={report['sample_ocgcore_tested']}, "
            f"passed={report['sample_ocgcore_passed']}, failed={report['sample_ocgcore_failed']}"
        )
        for fail in report.get("sample_ocgcore_failures", []):
            lines.append(f"  FAIL {fail['passcode']} ({fail['name']}): {fail['errors']}")
    if report["top_remaining_raw_patterns"]:
        lines.append("")
        lines.append("Top remaining raw_lua patterns:")
        for item in report["top_remaining_raw_patterns"][:15]:
            lines.append(f"  {item['count']:5d}  {item['pattern']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark official CardScripts visual lifting & ocgcore verification.")
    parser.add_argument("--scripts-dir", default=None, help="Directory containing official c<passcode>.lua scripts.")
    parser.add_argument("--limit", type=int, default=0, help="Max number of scripts to scan (0 = all).")
    parser.add_argument("--staples-only", action="store_true", help="Benchmark only the 21 curated staple cards.")
    parser.add_argument("--verify-ocgcore", action="store_true", help="Recompile and verify staples against real ocgcore.")
    parser.add_argument(
        "--verify-sample",
        type=int,
        default=0,
        metavar="N",
        help="Stratified-sample N zero-raw parsed scripts and verify them against real ocgcore.",
    )
    parser.add_argument("--json", action="store_true", help="Output JSON report.")
    args = parser.parse_args(argv)

    report = run_corpus_benchmark(
        scripts_dir=args.scripts_dir,
        limit=args.limit,
        staples_only=args.staples_only,
        verify_ocgcore=args.verify_ocgcore,
        verify_sample=args.verify_sample,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_format_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
