# ocgcore WebAssembly Runtime Bridge

Compiles EDOPro's `subprojects/ocgcore` C++ engine and Lua 5.3 interpreter (with `luaconf-customize.h`) to WebAssembly via Emscripten (`ocgcore.mjs` + `ocgcore.wasm`), with an in-memory C ABI bridge (`ocg_wasm_bridge.cpp`) that requires **zero SQLite or filesystem dependencies** inside WASM.

## Outputs

Running the build script generates:
- `studio/web/public/runtime/ocgcore.mjs` (modularized ES6 loader, Node + Browser/WebWorker compatible)
- `studio/web/public/runtime/ocgcore.wasm`

Intermediate object files are cached in `studio/build/wasm_ocgcore/`.

## Prerequisites

- **Emscripten** (`em++` in `PATH`, e.g., `brew install emscripten` or `emsdk`)
- **Node.js** (tested on Node 26 ESM) for running verification

## Build & Verify

```bash
bash studio/wasm_ocgcore/build_ocgcore_wasm.sh
node studio/wasm_ocgcore/test_ocgcore_wasm.mjs
```

Note: `test_ocgcore_wasm.mjs` expects `roes/vendor/CardScripts/` to exist (populated by `python3 roes/tools/setup_deps.py setup --skip-client`).

## C ABI Summary (`ocg_wasm_bridge.cpp`)

All 64-bit values (`seed`, `flags`, `setcode`, `race`) are split into `(lo, hi)` `uint32_t` pairs so callers never require WASM BigInt ABI support.

- **Lifecycle:** `ocg_wasm_create_context`, `ocg_wasm_destroy_context`
- **In-Memory Registry:** `ocg_wasm_clear_cards`, `ocg_wasm_clear_scripts`, `ocg_wasm_register_card`, `ocg_wasm_register_script`, `ocg_wasm_load_script`
- **Duel Execution:** `ocg_wasm_create_duel`, `ocg_wasm_add_card`, `ocg_wasm_start_duel`, `ocg_wasm_process`, `ocg_wasm_get_message`, `ocg_wasm_set_response`
- **Queries & Logs:** `ocg_wasm_query_count`, `ocg_wasm_query_field_info`, `ocg_wasm_query_location`, `ocg_wasm_query`, `ocg_wasm_drain_logs` (returns JSON array of `{ "type": number, "text": string }` and clears stored logs)

### Exception Handling Note

`ocgcore`'s `interpreter.cpp` validates that Lua errors unwind C++ stack frames (`check_lua_stack_unwinding`). Therefore both Lua 5.3 (compiled as C++ with `luaconf-customize.h`) and `ocgcore` are compiled with `-fexceptions -fno-rtti`.
