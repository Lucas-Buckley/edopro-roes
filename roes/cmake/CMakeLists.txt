cmake_minimum_required(VERSION 3.20)
project(roes_ocgcore LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)

if(NOT DEFINED YGOPRO_CORE_DIR)
    set(YGOPRO_CORE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../vendor/ygopro-core")
endif()

if(NOT EXISTS "${YGOPRO_CORE_DIR}/ocgapi.cpp")
    message(FATAL_ERROR "ygopro-core sources not found at ${YGOPRO_CORE_DIR}. Run 'make setup' first.")
endif()

# Generate C++ Lua translation units matching ygopro-core/lua/meson.build
set(LUA_C_SOURCES
    lapi.c lauxlib.c lbaselib.c lcode.c lctype.c ldebug.c ldo.c ldump.c
    lfunc.c lgc.c liolib.c llex.c lmathlib.c lmem.c lobject.c lopcodes.c
    lparser.c lstate.c lstring.c lstrlib.c ltable.c ltablib.c ltm.c
    lundump.c lvm.c lzio.c
)

if(NOT DEFINED LUA_SRC_DIR)
    if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../vendor/lua/lapi.c")
        set(LUA_SRC_DIR "${CMAKE_CURRENT_SOURCE_DIR}/../vendor/lua")
    else()
        set(LUA_SRC_DIR "${YGOPRO_CORE_DIR}/lua/src")
    endif()
endif()

set(LUA_GENERATED_DIR "${CMAKE_CURRENT_BINARY_DIR}/lua_gen")
file(MAKE_DIRECTORY "${LUA_GENERATED_DIR}")

set(LUA_CXX_SOURCES "")
file(READ "${YGOPRO_CORE_DIR}/lua/luaconf-customize.h" LUA_CUSTOMIZE_HEADER)
foreach(LUA_FILE ${LUA_C_SOURCES})
    get_filename_component(BASE_NAME "${LUA_FILE}" NAME_WE)
    set(GEN_CPP "${LUA_GENERATED_DIR}/${BASE_NAME}.cpp")
    file(READ "${LUA_SRC_DIR}/${LUA_FILE}" LUA_RAW_SRC)
    file(WRITE "${GEN_CPP}" "${LUA_CUSTOMIZE_HEADER}\n#line 1 \"${LUA_FILE}\"\n${LUA_RAW_SRC}")
    list(APPEND LUA_CXX_SOURCES "${GEN_CPP}")
endforeach()

add_library(ocg_lua STATIC ${LUA_CXX_SOURCES})
target_include_directories(ocg_lua PUBLIC "${LUA_SRC_DIR}")
target_compile_options(ocg_lua PRIVATE -w -fno-rtti)

set(OCGCORE_SOURCES
    "${YGOPRO_CORE_DIR}/card.cpp"
    "${YGOPRO_CORE_DIR}/duel.cpp"
    "${YGOPRO_CORE_DIR}/effect.cpp"
    "${YGOPRO_CORE_DIR}/field.cpp"
    "${YGOPRO_CORE_DIR}/interpreter.cpp"
    "${YGOPRO_CORE_DIR}/libcard.cpp"
    "${YGOPRO_CORE_DIR}/libdebug.cpp"
    "${YGOPRO_CORE_DIR}/libduel.cpp"
    "${YGOPRO_CORE_DIR}/libeffect.cpp"
    "${YGOPRO_CORE_DIR}/libgroup.cpp"
    "${YGOPRO_CORE_DIR}/ocgapi.cpp"
    "${YGOPRO_CORE_DIR}/operations.cpp"
    "${YGOPRO_CORE_DIR}/playerop.cpp"
    "${YGOPRO_CORE_DIR}/processor.cpp"
    "${YGOPRO_CORE_DIR}/processor_visit.cpp"
    "${YGOPRO_CORE_DIR}/scriptlib.cpp"
)

add_library(ocgcore SHARED ${OCGCORE_SOURCES})
target_include_directories(ocgcore PUBLIC "${YGOPRO_CORE_DIR}")
target_link_libraries(ocgcore PRIVATE ocg_lua)
target_compile_definitions(ocgcore PRIVATE OCGCORE_EXPORT_FUNCTIONS)
if(APPLE)
    target_compile_definitions(ocgcore PRIVATE _LIBCPP_NO_EXCEPTIONS)
endif()
target_compile_options(ocgcore PRIVATE -fno-rtti -fvisibility=hidden -Wall -Wextra -Wno-unused-parameter)

# Build headless C++ driver bridge when present
set(BRIDGE_SRC "${CMAKE_CURRENT_SOURCE_DIR}/../driver/ocg_bridge.cpp")
if(EXISTS "${BRIDGE_SRC}")
    find_package(SQLite3 REQUIRED)
    add_library(ocg_bridge SHARED "${BRIDGE_SRC}")
    target_include_directories(ocg_bridge PRIVATE "${YGOPRO_CORE_DIR}")
    if(TARGET SQLite3::SQLite3)
        target_link_libraries(ocg_bridge PRIVATE ocgcore SQLite3::SQLite3)
    else()
        target_link_libraries(ocg_bridge PRIVATE ocgcore SQLite::SQLite3)
    endif()
    target_compile_options(ocg_bridge PRIVATE -Wall -Wextra -Wno-unused-parameter)
endif()
