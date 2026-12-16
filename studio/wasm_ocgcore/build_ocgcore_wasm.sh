#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
OCGCORE_DIR="$REPO_ROOT/subprojects/ocgcore"
LUA_DIR="$OCGCORE_DIR/lua"
OUT_DIR="$REPO_ROOT/studio/web/public/runtime"
OBJ_DIR="$REPO_ROOT/studio/build/wasm_ocgcore"

if ! command -v em++ >/dev/null 2>&1; then
  echo "error: em++ not found in PATH. Install Emscripten (emsdk or Homebrew emscripten) first." >&2
  exit 1
fi

if [[ ! -d "$OCGCORE_DIR" || ! -d "$LUA_DIR/src" ]]; then
  echo "error: subprojects/ocgcore not found at $OCGCORE_DIR" >&2
  exit 1
fi

mkdir -p "$OUT_DIR" "$OBJ_DIR"

COMMON_CXXFLAGS=(
  -O2
  -std=c++17
  -fexceptions
  -fno-rtti
)

LUA_SOURCES=(
  lapi.c
  lauxlib.c
  lbaselib.c
  lcode.c
  lctype.c
  ldebug.c
  ldo.c
  ldump.c
  lfunc.c
  lgc.c
  liolib.c
  llex.c
  lmathlib.c
  lmem.c
  lobject.c
  lopcodes.c
  lparser.c
  lstate.c
  lstring.c
  lstrlib.c
  ltable.c
  ltablib.c
  ltm.c
  lundump.c
  lvm.c
  lzio.c
)

OCGCORE_SOURCES=(
  card.cpp
  duel.cpp
  effect.cpp
  field.cpp
  interpreter.cpp
  libcard.cpp
  libdebug.cpp
  libduel.cpp
  libeffect.cpp
  libgroup.cpp
  ocgapi.cpp
  operations.cpp
  playerop.cpp
  processor.cpp
  processor_visit.cpp
  scriptlib.cpp
)

OBJECTS=()

echo "Compiling Lua 5.3 sources as C++ (with luaconf-customize.h)..."
for src in "${LUA_SOURCES[@]}"; do
  src_path="$LUA_DIR/src/$src"
  obj_path="$OBJ_DIR/lua_${src%.c}.o"
  if [[ ! -f "$obj_path" || "$src_path" -nt "$obj_path" || "$LUA_DIR/luaconf-customize.h" -nt "$obj_path" ]]; then
    em++ "${COMMON_CXXFLAGS[@]}" -w -x c++ \
      -include "$LUA_DIR/luaconf-customize.h" \
      -I"$LUA_DIR/src" \
      -c "$src_path" -o "$obj_path"
  fi
  OBJECTS+=("$obj_path")
done

echo "Compiling ocgcore C++ sources..."
for src in "${OCGCORE_SOURCES[@]}"; do
  src_path="$OCGCORE_DIR/$src"
  obj_path="$OBJ_DIR/ocg_${src%.cpp}.o"
  if [[ ! -f "$obj_path" || "$src_path" -nt "$obj_path" ]]; then
    em++ "${COMMON_CXXFLAGS[@]}" \
      -I"$OCGCORE_DIR" \
      -I"$LUA_DIR/src" \
      -c "$src_path" -o "$obj_path"
  fi
  OBJECTS+=("$obj_path")
done

echo "Compiling ocg_wasm_bridge.cpp..."
BRIDGE_SRC="$SCRIPT_DIR/ocg_wasm_bridge.cpp"
BRIDGE_OBJ="$OBJ_DIR/ocg_wasm_bridge.o"
em++ "${COMMON_CXXFLAGS[@]}" \
  -I"$OCGCORE_DIR" \
  -c "$BRIDGE_SRC" -o "$BRIDGE_OBJ"
OBJECTS+=("$BRIDGE_OBJ")

EXPORTED_FUNCTIONS=(
  _malloc
  _free
  _ocg_wasm_create_context
  _ocg_wasm_destroy_context
  _ocg_wasm_clear_cards
  _ocg_wasm_clear_scripts
  _ocg_wasm_register_card
  _ocg_wasm_register_script
  _ocg_wasm_load_script
  _ocg_wasm_create_duel
  _ocg_wasm_add_card
  _ocg_wasm_start_duel
  _ocg_wasm_process
  _ocg_wasm_get_message
  _ocg_wasm_set_response
  _ocg_wasm_query_count
  _ocg_wasm_query_field_info
  _ocg_wasm_query_location
  _ocg_wasm_query
  _ocg_wasm_drain_logs
)

EXPORTED_FUNCTIONS_STR="$(IFS=,; echo "${EXPORTED_FUNCTIONS[*]}")"
EXPORTED_RUNTIME_METHODS="cwrap,ccall,UTF8ToString,stringToUTF8,lengthBytesUTF8,HEAPU8,HEAPU32"

echo "Linking ocgcore.mjs + ocgcore.wasm..."
em++ "${COMMON_CXXFLAGS[@]}" \
  "${OBJECTS[@]}" \
  -sMODULARIZE=1 \
  -sEXPORT_ES6=1 \
  -sALLOW_MEMORY_GROWTH=1 \
  -sINITIAL_MEMORY=33554432 \
  -sEXPORTED_FUNCTIONS="$EXPORTED_FUNCTIONS_STR" \
  -sEXPORTED_RUNTIME_METHODS="$EXPORTED_RUNTIME_METHODS" \
  -o "$OUT_DIR/ocgcore.mjs"

ls -lh "$OUT_DIR/ocgcore.mjs" "$OUT_DIR/ocgcore.wasm"
