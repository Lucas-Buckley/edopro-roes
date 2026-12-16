import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import {
  OCG_LOG_TYPE_ERROR,
  extractZipEntries,
  initWasmVerifierBridge,
  isWasmVerifierReady,
  resetWasmVerifierCache,
  verifyCardWithOcgWasm,
  verifyCardWithOcgWasmSync,
} from "../wasmVerifierBridge.ts";
import { registerWasmVerifyBridge } from "../studioWorker.ts";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WEB_ROOT = path.resolve(__dirname, "../../..");
const REPO_ROOT = path.resolve(WEB_ROOT, "../..");

const OCGCORE_MJS_PATH = path.join(WEB_ROOT, "public/runtime/ocgcore.mjs");
const LUA_CORE_ZIP_PATH = path.join(
  WEB_ROOT,
  "public/assets/official/lua-core.zip"
);
const ROES_MANIFEST_PATH = path.join(REPO_ROOT, "roes/data/roes_manifest.json");
const ROES_SCRIPTS_DIR = path.join(REPO_ROOT, "roes/scripts");

const OCGCORE_URL = pathToFileURL(OCGCORE_MJS_PATH).href;
const LUA_CORE_ZIP_URL = pathToFileURL(LUA_CORE_ZIP_PATH).href;

function buildStoredZip(files) {
  const encoder = new TextEncoder();
  const localParts = [];
  const cdParts = [];
  let offset = 0;

  for (const [name, content] of files) {
    const nameBytes = encoder.encode(name);
    const dataBytes =
      content instanceof Uint8Array ? content : encoder.encode(content);

    const local = new Uint8Array(30 + nameBytes.length + dataBytes.length);
    const ldv = new DataView(local.buffer);
    ldv.setUint32(0, 0x04034b50, true);
    ldv.setUint16(4, 20, true);
    ldv.setUint16(8, 0, true); // stored (method 0)
    ldv.setUint32(18, dataBytes.length, true);
    ldv.setUint32(22, dataBytes.length, true);
    ldv.setUint16(26, nameBytes.length, true);
    local.set(nameBytes, 30);
    local.set(dataBytes, 30 + nameBytes.length);
    localParts.push(local);

    const cd = new Uint8Array(46 + nameBytes.length);
    const cdv = new DataView(cd.buffer);
    cdv.setUint32(0, 0x02014b50, true);
    cdv.setUint16(4, 20, true);
    cdv.setUint16(6, 20, true);
    cdv.setUint16(10, 0, true); // stored
    cdv.setUint32(20, dataBytes.length, true);
    cdv.setUint32(24, dataBytes.length, true);
    cdv.setUint16(28, nameBytes.length, true);
    cdv.setUint32(42, offset, true);
    cd.set(nameBytes, 46);
    cdParts.push(cd);

    offset += local.length;
  }

  const cdSize = cdParts.reduce((acc, part) => acc + part.length, 0);
  const eocd = new Uint8Array(22);
  const edv = new DataView(eocd.buffer);
  edv.setUint32(0, 0x06054b50, true);
  edv.setUint16(8, files.length, true);
  edv.setUint16(10, files.length, true);
  edv.setUint32(12, cdSize, true);
  edv.setUint32(16, offset, true);

  const totalLen = offset + cdSize + eocd.length;
  const out = new Uint8Array(totalLen);
  let cursor = 0;
  for (const part of [...localParts, ...cdParts, eocd]) {
    out.set(part, cursor);
    cursor += part.length;
  }
  return out;
}

test("extractZipEntries extracts deflated lua-core.zip and stored fallback ZIPs", async () => {
  const rawZip = new Uint8Array(fs.readFileSync(LUA_CORE_ZIP_PATH));
  const coreEntries = await extractZipEntries(rawZip);

  assert.ok(coreEntries.has("constant.lua"), "lua-core.zip must contain constant.lua");
  assert.ok(coreEntries.has("utility.lua"), "lua-core.zip must contain utility.lua");
  assert.ok(
    coreEntries.has("proc_unofficial.lua"),
    "lua-core.zip must contain proc_unofficial.lua"
  );
  assert.ok(
    coreEntries.size >= 25,
    `Expected >= 25 core Lua files, got ${coreEntries.size}`
  );

  const storedZip = buildStoredZip([
    ["sample.lua", "return 42\n"],
    ["nested/helper.lua", "local x = 1\n"],
  ]);
  const storedEntries = await extractZipEntries(storedZip);
  assert.equal(
    new TextDecoder().decode(storedEntries.get("sample.lua")),
    "return 42\n"
  );
  assert.equal(
    new TextDecoder().decode(storedEntries.get("nested/helper.lua")),
    "local x = 1\n"
  );
});

test("verifyCardWithOcgWasm verifies valid custom card En Sabah Nur against real ocgcore.wasm", async () => {
  resetWasmVerifierCache();
  assert.equal(isWasmVerifierReady(), false);

  const manifest = JSON.parse(fs.readFileSync(ROES_MANIFEST_PATH, "utf8"));
  const enSabahNur = manifest.cards.find((c) => c.passcode === 990400001);
  assert.ok(enSabahNur, "En Sabah Nur (990400001) must exist in roes_manifest.json");

  const extraScripts = {};
  for (const fname of ["roes_constants.lua", "roes_lib.lua", "roes_mantle.lua"]) {
    extraScripts[fname] = fs.readFileSync(path.join(ROES_SCRIPTS_DIR, fname), "utf8");
  }
  const luaCode = fs.readFileSync(
    path.join(ROES_SCRIPTS_DIR, "c990400001.lua"),
    "utf8"
  );
  const dependencyCards = manifest.cards.filter((c) =>
    [990400002, 990400003, 990400006].includes(c.passcode)
  );

  const res = await verifyCardWithOcgWasm(
    {
      card: enSabahNur,
      code: enSabahNur.passcode,
      lua_code: luaCode,
      extra_scripts: extraScripts,
      dependency_cards: dependencyCards,
    },
    {
      ocgcoreUrl: OCGCORE_URL,
      luaCoreZipUrl: LUA_CORE_ZIP_URL,
    }
  );

  assert.equal(isWasmVerifierReady(), true);
  assert.equal(res.ok, true, `Expected En Sabah Nur to pass, got errors=${JSON.stringify(res.errors)}`);
  assert.equal(res.syntax_ok, true);
  assert.equal(res.ocgcore_checked, true);
  assert.equal(res.engine_tested, true);
  assert.equal(res.backend, "ocgcore-wasm");
  assert.deepEqual(res.errors, []);
  assert.ok(res.trace_events > 0, "Expected verification duel to emit trace events");
});

test("verifyCardWithOcgWasm returns ok:false and error messages for invalid Lua scripts", async () => {
  await initWasmVerifierBridge({
    ocgcoreUrl: OCGCORE_URL,
    luaCoreZipUrl: LUA_CORE_ZIP_URL,
  });

  // 1. Lua syntax error caught directly by ocgcore.wasm
  const syntaxRes = verifyCardWithOcgWasmSync({
    code: 990999111,
    card: {
      passcode: 990999111,
      name: "Broken Syntax Card",
      type: 33,
      atk: 1000,
      def: 1000,
      level: 4,
      race: 1,
      attribute: 1,
    },
    lua_code: "local s,id=GetID()\nfunction s.initial_effect(c\n  -- missing closing paren\n",
    extra_scripts: {},
    dependency_cards: [],
  });

  assert.equal(syntaxRes.ok, false);
  assert.equal(syntaxRes.syntax_ok, false);
  assert.equal(syntaxRes.ocgcore_checked, true);
  assert.equal(syntaxRes.backend, "ocgcore-wasm");
  assert.ok(syntaxRes.errors.length > 0, "Expected syntax error message in errors[]");
  assert.ok(
    syntaxRes.logs.some(
      (entry) => entry.type === OCG_LOG_TYPE_ERROR && entry.text.length > 0
    ),
    `Expected OCG_LOG_TYPE_ERROR log entry, got ${JSON.stringify(syntaxRes.logs)}`
  );

  // 2. Valid Lua syntax that fails at runtime inside initial_effect
  const runtimeRes = await verifyCardWithOcgWasm({
    code: 990999112,
    card: {
      passcode: 990999112,
      name: "Broken Runtime Card",
      type: 33,
      atk: 1200,
      def: 800,
      level: 4,
      race: 1,
      attribute: 1,
    },
    lua_code:
      "local s,id=GetID()\nfunction s.initial_effect(c)\n  NonExistentOcgHelperCall(c)\nend\n",
    extra_scripts: {},
    dependency_cards: [],
  });

  assert.equal(runtimeRes.ok, false);
  assert.equal(runtimeRes.ocgcore_checked, true);
  assert.equal(runtimeRes.backend, "ocgcore-wasm");
  assert.ok(runtimeRes.errors.length > 0, "Expected runtime error message in errors[]");
  assert.ok(
    runtimeRes.errors.some(
      (e) =>
        e.includes("NonExistentOcgHelperCall") ||
        e.includes("attempt to call a nil value")
    ),
    `Unexpected runtime error text: ${JSON.stringify(runtimeRes.errors)}`
  );
});

test("registerWasmVerifyBridge wires set_wasm_verifier_hook in Pyodide runtime", async () => {
  resetWasmVerifierCache();
  const globalsMap = new Map();
  const executedPython = [];

  const mockPyodide = {
    FS: {
      mkdir() {},
      readdir() {
        return [];
      },
      stat() {
        return { mode: 0 };
      },
      readFile() {
        return new Uint8Array(0);
      },
      writeFile() {},
    },
    globals: {
      get(name) {
        return globalsMap.get(name);
      },
      set(name, value) {
        globalsMap.set(name, value);
      },
    },
    async loadPackage() {},
    runPython(code) {
      executedPython.push(code);
      return null;
    },
  };

  const runtimeBaseUrl = pathToFileURL(path.join(WEB_ROOT, "public/runtime/")).href;
  const assetsBaseUrl = pathToFileURL(path.join(WEB_ROOT, "public/assets/")).href;
  const luaCoreZipBytes = new Uint8Array(fs.readFileSync(LUA_CORE_ZIP_PATH));

  const handle = await registerWasmVerifyBridge(
    mockPyodide,
    runtimeBaseUrl,
    true,
    assetsBaseUrl,
    luaCoreZipBytes
  );

  assert.ok(handle, "Expected registerWasmVerifyBridge to return a valid handle");
  assert.equal(handle.available, true);
  assert.equal(typeof globalsMap.get("_studio_wasm_verify_json_fn"), "function");
  assert.ok(
    executedPython.some((src) => src.includes("set_wasm_verifier_hook")),
    "Expected Pyodide registration snippet to call studio.compiler.verifier.set_wasm_verifier_hook"
  );

  const jsonHook = globalsMap.get("_studio_wasm_verify_json_fn");
  const rawJson = jsonHook(
    JSON.stringify({
      code: 990999200,
      card: {
        passcode: 990999200,
        name: "Hook Smoke Card",
        type: 33,
        atk: 1500,
        def: 1200,
        level: 4,
        race: 1,
        attribute: 1,
      },
      lua_code: "local s,id=GetID()\nfunction s.initial_effect(c)\nend\n",
      extra_scripts: {},
      dependency_cards: [],
    })
  );
  const parsed = JSON.parse(rawJson);
  assert.equal(parsed.ok, true);
  assert.equal(parsed.backend, "ocgcore-wasm");
  assert.equal(parsed.ocgcore_checked, true);
});
