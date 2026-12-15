"""Tests for official EDOPro card explorer, cloning, HTTP/CLI parity, and corpus benchmark."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from studio import cli as studio_cli
from studio.compiler.corpus_benchmark import run_corpus_benchmark
from studio.core.official_cards import (
    STAPLE_SHOWCASE_ENTRIES,
    TYPE_SPELL,
    TYPE_XYZ,
    clone_official_card_to_workspace,
    find_official_cdb,
    inspect_official_card,
    search_official_cards,
)
from studio.core.paths import ROES_ROOT
from studio.core.registry import derive_creator_passcode_block
from studio.server import StudioHTTPServer, StudioService, create_studio_server


def _http_request(
    port: int,
    method: str,
    path: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Perform a raw HTTP/1.1 loopback request."""
    req_headers: dict[str, str] = {"Connection": "close"}
    if headers:
        req_headers.update(headers)
    body_bytes: bytes | None = None
    if json_body is not None:
        body_bytes = json.dumps(json_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
        req_headers["Content-Length"] = str(len(body_bytes))

    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.request(method, path, body=body_bytes, headers=req_headers)
        resp = conn.getresponse()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        payload = resp.read()
        return resp.status, resp_headers, payload
    finally:
        conn.close()


def _json_request(
    port: int,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {}
    if token is not None:
        headers["X-Studio-Token"] = token
    status, resp_headers, raw = _http_request(
        port, method, path, json_body=json_body, headers=headers
    )
    decoded = json.loads(raw.decode("utf-8"))
    return status, resp_headers, decoded


def _run_cli_json(argv: list[str]) -> tuple[int, dict[str, Any]]:
    """Invoke studio.cli.main with captured stdout/stderr and parse JSON stdout."""
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc = studio_cli.main(argv)
    stdout_text = out_buf.getvalue().strip()
    if not stdout_text:
        raise AssertionError(
            f"CLI produced empty stdout for {argv!r}; stderr={err_buf.getvalue()!r}"
        )
    parsed = json.loads(stdout_text)
    if not isinstance(parsed, dict):
        raise AssertionError(f"Expected JSON object from CLI, got {type(parsed).__name__}")
    return rc, parsed


@unittest.skipUnless(
    find_official_cdb() is not None,
    "Official BabelCDB/cards.cdb is not available in this checkout",
)
class OfficialCorpusAndExplorerTests(unittest.TestCase):
    """Comprehensive tests for official card search, inspection, cloning, benchmark, HTTP, and CLI."""

    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            server.service.room_host_stop()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return server

    def test_all_21_staples_zero_raw_lua_and_ocgcore_valid(self) -> None:
        report = run_corpus_benchmark(staples_only=True, verify_ocgcore=True)
        self.assertTrue(report["ok"], f"Benchmark reported failure: {report}")
        self.assertEqual(len(STAPLE_SHOWCASE_ENTRIES), 21)
        self.assertEqual(len(report["staples"]), 21)
        self.assertEqual(report["parse_errors"], 0)

        for entry in report["staples"]:
            with self.subTest(passcode=entry["passcode"], name=entry["name"]):
                self.assertTrue(entry["found"], f"Missing staple script: {entry}")
                self.assertGreater(entry["total_steps"], 0)
                self.assertEqual(entry["raw_lua_count"], 0, f"Unexpected raw_lua: {entry}")
                self.assertTrue(entry["is_fully_visual"], f"Not fully visual: {entry}")
                self.assertTrue(
                    entry["ocgcore_ok"],
                    f"ocgcore verification failed: {entry.get('ocgcore_errors')}",
                )

    def test_official_corpus_benchmark_sample_zero_errors(self) -> None:
        official_scripts_dir = (ROES_ROOT / "vendor" / "CardScripts" / "official").resolve()
        self.assertTrue(
            official_scripts_dir.is_dir(),
            f"Expected official scripts directory at {official_scripts_dir}",
        )

        report = run_corpus_benchmark(scripts_dir=official_scripts_dir, limit=500)
        self.assertTrue(report["ok"])
        self.assertEqual(report["total_scripts"], 500)
        self.assertEqual(report["parse_errors"], 0)
        self.assertEqual(report["parsed_ok"], 500)
        self.assertGreater(report["zero_raw_lua_scripts"], 0)
        self.assertGreaterEqual(report["zero_raw_lua_pct"], 90.0)
        self.assertGreaterEqual(report["step_visual_pct"], 95.0)

        serialized = json.dumps(report)
        round_tripped = json.loads(serialized)
        self.assertEqual(round_tripped["total_scripts"], 500)
        self.assertEqual(round_tripped["parsed_ok"], 500)
        self.assertEqual(round_tripped["parse_errors"], 0)
        self.assertGreaterEqual(round_tripped["zero_raw_lua_pct"], 90.0)
        self.assertGreaterEqual(round_tripped["step_visual_pct"], 95.0)

    def test_stratified_lifted_official_cards_compile_and_verify_in_ocgcore(self) -> None:
        official_scripts_dir = (ROES_ROOT / "vendor" / "CardScripts" / "official").resolve()
        self.assertTrue(
            official_scripts_dir.is_dir(),
            f"Expected official scripts directory at {official_scripts_dir}",
        )

        report = run_corpus_benchmark(
            scripts_dir=official_scripts_dir,
            limit=500,
            verify_sample=50,
        )
        self.assertEqual(report["total_scripts"], 500)
        self.assertEqual(report["parse_errors"], 0)
        self.assertEqual(report["sample_ocgcore_tested"], 50)
        self.assertEqual(
            report["sample_ocgcore_failed"],
            0,
            f"ocgcore sample verification failures: {report['sample_ocgcore_failures']}",
        )
        self.assertEqual(report["sample_ocgcore_passed"], 50)
        self.assertTrue(report["ok"])

    def test_official_card_search_inspect_and_clone(self) -> None:
        # Search by name
        poly_res = search_official_cards(query="Polymerization")
        self.assertTrue(poly_res["ok"])
        self.assertTrue(poly_res["available"])
        self.assertIn(24094653, {c["passcode"] for c in poly_res["items"]})

        # Search by exact passcode
        call_res = search_official_cards(query="97077563")
        self.assertTrue(call_res["ok"])
        self.assertEqual([c["passcode"] for c in call_res["items"]], [97077563])
        self.assertEqual(call_res["items"][0]["name"], "Call of the Haunted")

        # Search by card_type="spell"
        spell_res = search_official_cards(card_type="spell", limit=25)
        self.assertGreater(spell_res["total"], 0)
        self.assertEqual(len(spell_res["items"]), 25)
        self.assertTrue(all(bool(c["type"] & TYPE_SPELL) for c in spell_res["items"]))

        # Search by card_type="xyz"
        xyz_res = search_official_cards(card_type="xyz", limit=25)
        self.assertGreater(xyz_res["total"], 0)
        self.assertEqual(len(xyz_res["items"]), 25)
        self.assertTrue(all(bool(c["type"] & TYPE_XYZ) for c in xyz_res["items"]))

        # Search staples_only=True
        staples_res = search_official_cards(staples_only=True)
        self.assertEqual(staples_res["total"], 21)
        self.assertEqual(len(staples_res["items"]), 21)
        self.assertTrue(all(c["is_staple"] for c in staples_res["items"]))

        # Inspect scripted staple cards
        for code, expected_name in (
            (24094653, "Polymerization"),
            (97077563, "Call of the Haunted"),
            (14558127, "Ash Blossom & Joyous Spring"),
        ):
            inspected = inspect_official_card(code)
            self.assertTrue(inspected["ok"])
            self.assertTrue(inspected["has_script"])
            self.assertEqual(inspected["card"]["passcode"], code)
            self.assertEqual(inspected["card"]["name"], expected_name)
            self.assertGreater(len(inspected["lua_source"].strip()), 0)
            self.assertGreater(len(inspected["program"].get("effects", [])), 0)
            self.assertEqual(inspected["coverage"]["raw_lua_count"], 0)
            self.assertTrue(inspected["coverage"]["is_fully_visual"])
            self.assertTrue(inspected["generated_psct"])

        # Inspect Normal Monster without Lua script
        bewd = inspect_official_card(89631133)
        self.assertTrue(bewd["ok"])
        self.assertEqual(bewd["card"]["passcode"], 89631133)
        self.assertEqual(bewd["card"]["name"], "Blue-Eyes White Dragon")
        self.assertEqual(bewd["card"]["atk"], 3000)
        self.assertEqual(bewd["card"]["def"], 2500)
        self.assertEqual(bewd["card"]["level"], 8)
        self.assertFalse(bewd["has_script"])
        self.assertIsNone(bewd["script_path"])
        self.assertEqual(bewd["lua_source"], "")
        self.assertEqual(bewd["program"]["effects"], [])
        self.assertEqual(bewd["coverage"]["total_steps"], 0)
        self.assertFalse(bewd["coverage"]["is_fully_visual"])

        # Clone into temporary workspace pack and verify via StudioService.get_card
        with tempfile.TemporaryDirectory(prefix="studio_official_clone_") as tmp_dir:
            profile_dir = Path(tmp_dir)
            svc = StudioService(profile=profile_dir)
            svc.workspace_init("clone-tester", "staple-remixes", display_name="Staple Remixes")
            expected_pb = derive_creator_passcode_block("clone-tester")

            ash_src = inspect_official_card(14558127)["card"]
            cloned = clone_official_card_to_workspace(
                14558127,
                "clone-tester/staple-remixes",
                new_name="Ash Blossom Remix",
                profile_root=profile_dir,
            )
            self.assertTrue(cloned["ok"])
            self.assertEqual(cloned["workspace_key"], "clone-tester/staple-remixes")

            new_passcode = int(cloned["passcode"])
            self.assertGreaterEqual(new_passcode, expected_pb["start"])
            self.assertLessEqual(new_passcode, expected_pb["end"])

            cloned_card = cloned["card"]
            self.assertEqual(cloned_card["name"], "Ash Blossom Remix")
            self.assertEqual(cloned_card["type"], ash_src["type"])
            self.assertEqual(cloned_card["atk"], ash_src["atk"])
            self.assertEqual(cloned_card["def"], ash_src["def"])
            self.assertEqual(cloned_card["level"], ash_src["level"])
            self.assertEqual(cloned_card["race"], ash_src["race"])
            self.assertEqual(cloned_card["attribute"], ash_src["attribute"])
            self.assertEqual(cloned_card["effect_text"], ash_src["desc"])

            vprog = cloned_card["visual_program"]
            self.assertEqual(vprog["passcode"], new_passcode)
            self.assertEqual(vprog["name"], "Ash Blossom Remix")
            self.assertGreater(len(vprog.get("effects", [])), 0)

            script_path = Path(cloned_card["script_path"])
            self.assertTrue(script_path.is_file())
            disk_lua = script_path.read_text(encoding="utf-8")
            self.assertGreater(len(disk_lua.strip()), 0)
            self.assertIn("initial_effect", disk_lua)

            fetched = svc.get_card("clone-tester/staple-remixes", new_passcode)
            self.assertTrue(fetched["ok"])
            self.assertEqual(fetched["card"]["passcode"], new_passcode)
            self.assertEqual(fetched["card"]["name"], "Ash Blossom Remix")
            self.assertEqual(fetched["card"]["atk"], ash_src["atk"])
            self.assertEqual(fetched["card"]["def"], ash_src["def"])
            self.assertEqual(fetched["card"]["visual_program"], vprog)
            self.assertEqual(fetched["card"]["lua_source"], disk_lua)

    def test_official_explorer_http_api_and_cli_e2e(self) -> None:
        with tempfile.TemporaryDirectory(prefix="studio_official_e2e_") as tmp_dir:
            profile_dir = Path(tmp_dir)
            server = self._start_server(profile_dir)
            tok = server.session_token

            # Initialize a workspace pack for cloning
            status, _, init_res = _json_request(
                server.port,
                "POST",
                "/api/workspace/init",
                token=tok,
                json_body={
                    "creator_id": "explorer-user",
                    "pack_id": "official-clones",
                    "display_name": "Official Clones",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(init_res["ok"])

            # GET /api/official/search
            status, _, search_res = _json_request(
                server.port, "GET", "/api/official/search?q=Polymerization&limit=10"
            )
            self.assertEqual(status, 200)
            self.assertTrue(search_res["ok"])
            self.assertTrue(search_res["available"])
            self.assertIn(24094653, {c["passcode"] for c in search_res["items"]})
            self.assertEqual(len(search_res["staples"]), 21)

            # GET /api/official/card/24094653
            status, _, insp_res = _json_request(
                server.port, "GET", "/api/official/card/24094653"
            )
            self.assertEqual(status, 200)
            self.assertTrue(insp_res["ok"])
            self.assertEqual(insp_res["card"]["passcode"], 24094653)
            self.assertEqual(insp_res["card"]["name"], "Polymerization")
            self.assertTrue(insp_res["coverage"]["is_fully_visual"])

            # GET /api/official/card/not-an-id -> 400
            status, _, bad_id_res = _json_request(
                server.port, "GET", "/api/official/card/not-an-id"
            )
            self.assertEqual(status, 400)
            self.assertFalse(bad_id_res["ok"])

            # POST /api/official/clone CSRF rejection without valid token
            status, _, no_tok_res = _json_request(
                server.port,
                "POST",
                "/api/official/clone",
                json_body={
                    "passcode": 24094653,
                    "workspace_key": "explorer-user/official-clones",
                },
            )
            self.assertEqual(status, 403)
            self.assertFalse(no_tok_res["ok"])

            status, _, bad_tok_res = _json_request(
                server.port,
                "POST",
                "/api/official/clone",
                token="invalid-token",
                json_body={
                    "passcode": 24094653,
                    "workspace_key": "explorer-user/official-clones",
                },
            )
            self.assertEqual(status, 403)
            self.assertFalse(bad_tok_res["ok"])

            # POST /api/official/clone with valid token
            status, _, clone_res = _json_request(
                server.port,
                "POST",
                "/api/official/clone",
                token=tok,
                json_body={
                    "passcode": 24094653,
                    "workspace_key": "explorer-user/official-clones",
                    "new_name": "HTTP Cloned Polymerization",
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(clone_res["ok"])
            http_passcode = int(clone_res["passcode"])
            self.assertEqual(clone_res["card"]["name"], "HTTP Cloned Polymerization")
            self.assertTrue(Path(clone_res["card"]["script_path"]).is_file())

            # GET /api/official/benchmark
            status, _, bench_res = _json_request(
                server.port,
                "GET",
                "/api/official/benchmark?staples_only=true&verify_ocgcore=true",
            )
            self.assertEqual(status, 200)
            self.assertTrue(bench_res["ok"])
            self.assertEqual(len(bench_res["staples"]), 21)
            self.assertTrue(all(st["ocgcore_ok"] for st in bench_res["staples"]))

            # CLI parity checks
            profile_str = str(profile_dir)

            rc, cli_search = _run_cli_json(
                [
                    "--profile",
                    profile_str,
                    "--json",
                    "official",
                    "search",
                    "--query",
                    "Polymerization",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_search["ok"])
            self.assertIn(24094653, {c["passcode"] for c in cli_search["items"]})

            rc, cli_inspect = _run_cli_json(
                ["--profile", profile_str, "--json", "official", "inspect", "24094653"]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_inspect["ok"])
            self.assertEqual(cli_inspect["card"]["name"], "Polymerization")
            self.assertTrue(cli_inspect["coverage"]["is_fully_visual"])

            rc, cli_clone = _run_cli_json(
                [
                    "--profile",
                    profile_str,
                    "--json",
                    "official",
                    "clone",
                    "97077563",
                    "--workspace",
                    "explorer-user/official-clones",
                    "--name",
                    "CLI Cloned Call",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_clone["ok"])
            cli_passcode = int(cli_clone["passcode"])
            self.assertNotEqual(cli_passcode, http_passcode)
            self.assertEqual(cli_clone["card"]["name"], "CLI Cloned Call")
            self.assertTrue(Path(cli_clone["card"]["script_path"]).is_file())

            rc, cli_bench = _run_cli_json(
                [
                    "--profile",
                    profile_str,
                    "--json",
                    "official",
                    "benchmark",
                    "--staples-only",
                ]
            )
            self.assertEqual(rc, 0)
            self.assertTrue(cli_bench["ok"])
            self.assertEqual(len(cli_bench["staples"]), 21)
            self.assertTrue(
                all(
                    st["found"] and st["raw_lua_count"] == 0 and st["is_fully_visual"]
                    for st in cli_bench["staples"]
                )
            )


if __name__ == "__main__":
    unittest.main()
