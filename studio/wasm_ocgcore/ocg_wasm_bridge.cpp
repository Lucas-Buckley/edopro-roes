#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <unordered_map>
#include <utility>
#include <vector>

#ifdef __EMSCRIPTEN__
#include <emscripten/emscripten.h>
#else
#define EMSCRIPTEN_KEEPALIVE
#endif

#include "ocgapi.h"
#include "ocgapi_constants.h"

namespace {

struct CardRecord {
    OCG_CardData data{};
    uint16_t setcodes[5]{};
};

struct WasmOcgContext {
    OCG_Duel duel = nullptr;
    std::unordered_map<uint32_t, CardRecord> cards;
    std::unordered_map<std::string, std::string> scripts;
    std::unordered_map<std::string, std::string> scripts_by_base;
    std::vector<std::pair<int, std::string>> logs;
    std::vector<uint8_t> query_copy;
    std::string drained_logs_json;
};

std::string json_escape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        switch (c) {
            case '"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\b': out += "\\b"; break;
            case '\f': out += "\\f"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default:
                if (c < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                    out += buf;
                } else {
                    out.push_back(static_cast<char>(c));
                }
        }
    }
    return out;
}

std::string strip_script_prefixes(const std::string& path) {
    std::string rel = path;
    while (rel.rfind("./", 0) == 0 || rel.rfind(".\\", 0) == 0) {
        rel = rel.substr(2);
    }
    if (rel.rfind("script/", 0) == 0 || rel.rfind("script\\", 0) == 0) {
        rel = rel.substr(7);
    }
    return rel;
}

std::string basename_of(const std::string& path) {
    size_t pos = path.find_last_of("/\\");
    if (pos == std::string::npos) {
        return path;
    }
    return path.substr(pos + 1);
}

const std::string* find_script(const WasmOcgContext* ctx, const std::string& name) {
    if (!ctx) return nullptr;
    auto it = ctx->scripts.find(name);
    if (it != ctx->scripts.end()) {
        return &it->second;
    }

    std::string rel = strip_script_prefixes(name);
    if (rel != name) {
        auto it_rel = ctx->scripts.find(rel);
        if (it_rel != ctx->scripts.end()) {
            return &it_rel->second;
        }
    }

    std::string base = basename_of(rel);
    if (base != rel) {
        auto it_base_direct = ctx->scripts.find(base);
        if (it_base_direct != ctx->scripts.end()) {
            return &it_base_direct->second;
        }
    }

    auto it_base = ctx->scripts_by_base.find(base);
    if (it_base != ctx->scripts_by_base.end()) {
        auto it_target = ctx->scripts.find(it_base->second);
        if (it_target != ctx->scripts.end()) {
            return &it_target->second;
        }
    }
    return nullptr;
}

void card_reader_cb(void* payload, uint32_t code, OCG_CardData* data) {
    auto* ctx = static_cast<WasmOcgContext*>(payload);
    if (!ctx || !data) {
        if (data) std::memset(data, 0, sizeof(*data));
        return;
    }
    auto it = ctx->cards.find(code);
    if (it != ctx->cards.end()) {
        *data = it->second.data;
        data->setcodes = it->second.setcodes;
    } else {
        std::memset(data, 0, sizeof(*data));
    }
}

void card_reader_done_cb(void* /*payload*/, OCG_CardData* /*data*/) {}

int script_reader_cb(void* payload, OCG_Duel duel, const char* name) {
    auto* ctx = static_cast<WasmOcgContext*>(payload);
    if (!ctx || !duel || !name) return 0;
    const std::string* src = find_script(ctx, std::string(name));
    if (!src) return 0;
    return OCG_LoadScript(duel, src->data(), static_cast<uint32_t>(src->size()), name);
}

void log_handler_cb(void* payload, const char* str, int type) {
    auto* ctx = static_cast<WasmOcgContext*>(payload);
    if (!ctx) return;
    ctx->logs.emplace_back(type, str ? str : "");
}

uint64_t splitmix64_next(uint64_t& state) {
    state += 0x9e3779b97f4a7c15ULL;
    uint64_t z = state;
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
    return z ^ (z >> 31);
}

}  // namespace

extern "C" {

EMSCRIPTEN_KEEPALIVE void* ocg_wasm_create_context() {
    return new WasmOcgContext();
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_destroy_context(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return;
    if (ctx->duel) {
        OCG_DestroyDuel(ctx->duel);
        ctx->duel = nullptr;
    }
    delete ctx;
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_clear_cards(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return;
    ctx->cards.clear();
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_clear_scripts(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return;
    ctx->scripts.clear();
    ctx->scripts_by_base.clear();
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_register_card(
    void* ctx_ptr,
    uint32_t code,
    uint32_t alias,
    uint32_t setcode_lo,
    uint32_t setcode_hi,
    uint32_t type,
    int32_t attack,
    int32_t defense_or_link,
    uint32_t level,
    uint32_t lscale,
    uint32_t rscale,
    uint32_t race_lo,
    uint32_t race_hi,
    uint32_t attribute
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return;

    CardRecord rec{};
    rec.data.code = code;
    rec.data.alias = alias;

    const uint64_t raw_setcode =
        (static_cast<uint64_t>(setcode_hi) << 32) | static_cast<uint64_t>(setcode_lo);
    size_t idx = 0;
    for (int shift = 0; shift < 64 && idx < 4; shift += 16) {
        const uint16_t chunk = static_cast<uint16_t>((raw_setcode >> shift) & 0xffffu);
        if (chunk != 0) {
            rec.setcodes[idx++] = chunk;
        }
    }
    rec.setcodes[idx] = 0;

    rec.data.type = type;
    rec.data.attack = attack;
    if (type & TYPE_LINK) {
        rec.data.defense = 0;
        rec.data.link_marker = static_cast<uint32_t>(defense_or_link);
    } else {
        rec.data.defense = defense_or_link;
        rec.data.link_marker = 0;
    }

    if (lscale == 0 && rscale == 0 && (level >> 16) != 0) {
        rec.data.level = level & 0xffu;
        rec.data.rscale = (level >> 16) & 0xffu;
        rec.data.lscale = (level >> 24) & 0xffu;
    } else {
        rec.data.level = level & 0xffu;
        rec.data.lscale = lscale;
        rec.data.rscale = rscale;
    }

    rec.data.race = (static_cast<uint64_t>(race_hi) << 32) | static_cast<uint64_t>(race_lo);
    rec.data.attribute = attribute;

    auto& stored = ctx->cards[code];
    stored = rec;
    stored.data.setcodes = stored.setcodes;
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_register_script(
    void* ctx_ptr,
    const char* name,
    const uint8_t* data,
    uint32_t len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !name) return;
    std::string key(name);
    if (key.empty()) return;

    std::string content;
    if (data && len > 0) {
        content.assign(reinterpret_cast<const char*>(data), len);
    }

    ctx->scripts[key] = std::move(content);
    std::string rel = strip_script_prefixes(key);
    std::string base = basename_of(rel);
    ctx->scripts_by_base[base] = key;
}

EMSCRIPTEN_KEEPALIVE int32_t ocg_wasm_load_script(
    void* ctx_ptr,
    const char* name,
    const uint8_t* data,
    uint32_t len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel || !name || !data) return 0;
    return OCG_LoadScript(
        ctx->duel,
        reinterpret_cast<const char*>(data),
        len,
        name
    );
}

EMSCRIPTEN_KEEPALIVE int32_t ocg_wasm_create_duel(
    void* ctx_ptr,
    uint32_t seed_lo,
    uint32_t seed_hi,
    uint32_t flags_lo,
    uint32_t flags_hi,
    uint32_t team1_lp,
    uint32_t team1_start_hand,
    uint32_t team1_draw,
    uint32_t team2_lp,
    uint32_t team2_start_hand,
    uint32_t team2_draw
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return OCG_DUEL_CREATION_NOT_CREATED;

    if (ctx->duel) {
        OCG_DestroyDuel(ctx->duel);
        ctx->duel = nullptr;
    }
    ctx->logs.clear();
    ctx->query_copy.clear();

    uint64_t seed0 = (static_cast<uint64_t>(seed_hi) << 32) | static_cast<uint64_t>(seed_lo);
    if (seed0 == 0) {
        seed0 = 0x9e3779b97f4a7c15ULL;
    }
    uint64_t mix = seed0;

    OCG_DuelOptions opts{};
    opts.seed[0] = seed0;
    opts.seed[1] = splitmix64_next(mix);
    opts.seed[2] = splitmix64_next(mix);
    opts.seed[3] = splitmix64_next(mix);
    opts.flags = (static_cast<uint64_t>(flags_hi) << 32) | static_cast<uint64_t>(flags_lo);
    opts.team1 = {team1_lp, team1_start_hand, team1_draw};
    opts.team2 = {team2_lp, team2_start_hand, team2_draw};
    opts.cardReader = card_reader_cb;
    opts.payload1 = ctx;
    opts.scriptReader = script_reader_cb;
    opts.payload2 = ctx;
    opts.logHandler = log_handler_cb;
    opts.payload3 = ctx;
    opts.cardReaderDone = card_reader_done_cb;
    opts.payload4 = ctx;
    opts.enableUnsafeLibraries = 0;

    const int status = OCG_CreateDuel(&ctx->duel, &opts);
    if (status != OCG_DUEL_CREATION_SUCCESS || !ctx->duel) {
        ctx->duel = nullptr;
        return status;
    }

    // Preload constant.lua and utility.lua matching EDOPro startup when registered.
    script_reader_cb(ctx, ctx->duel, "constant.lua");
    script_reader_cb(ctx, ctx->duel, "utility.lua");
    return status;
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_add_card(
    void* ctx_ptr,
    uint8_t team,
    uint32_t code,
    uint32_t code_alias,
    uint8_t con,
    uint8_t loc,
    uint32_t seq,
    uint32_t pos
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) return;
    const uint32_t actual_code = code != 0 ? code : code_alias;
    OCG_NewCardInfo info{
        team,
        0,
        actual_code,
        con,
        static_cast<uint32_t>(loc),
        seq,
        pos,
    };
    OCG_DuelNewCard(ctx->duel, &info);
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_start_duel(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) return;
    OCG_StartDuel(ctx->duel);
}

EMSCRIPTEN_KEEPALIVE int32_t ocg_wasm_process(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) return OCG_DUEL_STATUS_END;
    return OCG_DuelProcess(ctx->duel);
}

EMSCRIPTEN_KEEPALIVE const uint8_t* ocg_wasm_get_message(void* ctx_ptr, uint32_t* out_len) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    return static_cast<const uint8_t*>(OCG_DuelGetMessage(ctx->duel, out_len));
}

EMSCRIPTEN_KEEPALIVE void ocg_wasm_set_response(
    void* ctx_ptr,
    const uint8_t* data,
    uint32_t len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) return;
    OCG_DuelSetResponse(ctx->duel, data, len);
}

EMSCRIPTEN_KEEPALIVE uint32_t ocg_wasm_query_count(
    void* ctx_ptr,
    uint8_t team,
    uint32_t loc
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) return 0;
    return OCG_DuelQueryCount(ctx->duel, team, loc);
}

EMSCRIPTEN_KEEPALIVE const uint8_t* ocg_wasm_query_field_info(
    void* ctx_ptr,
    uint32_t* out_len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    uint32_t len = 0;
    void* ptr = OCG_DuelQueryField(ctx->duel, &len);
    if (!ptr || len == 0) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    ctx->query_copy.assign(static_cast<uint8_t*>(ptr), static_cast<uint8_t*>(ptr) + len);
    if (out_len) *out_len = len;
    return ctx->query_copy.data();
}

EMSCRIPTEN_KEEPALIVE const uint8_t* ocg_wasm_query_location(
    void* ctx_ptr,
    uint32_t flags,
    uint8_t con,
    uint32_t loc,
    uint32_t* out_len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    OCG_QueryInfo q{flags, con, loc, 0, 0};
    uint32_t len = 0;
    void* ptr = OCG_DuelQueryLocation(ctx->duel, &len, &q);
    if (!ptr || len == 0) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    ctx->query_copy.assign(static_cast<uint8_t*>(ptr), static_cast<uint8_t*>(ptr) + len);
    if (out_len) *out_len = len;
    return ctx->query_copy.data();
}

EMSCRIPTEN_KEEPALIVE const uint8_t* ocg_wasm_query(
    void* ctx_ptr,
    uint32_t flags,
    uint8_t con,
    uint32_t loc,
    uint32_t seq,
    uint32_t overlay_seq,
    uint32_t* out_len
) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx || !ctx->duel) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    OCG_QueryInfo q{flags, con, loc, seq, overlay_seq};
    uint32_t len = 0;
    void* ptr = OCG_DuelQuery(ctx->duel, &len, &q);
    if (!ptr || len == 0) {
        if (out_len) *out_len = 0;
        return nullptr;
    }
    ctx->query_copy.assign(static_cast<uint8_t*>(ptr), static_cast<uint8_t*>(ptr) + len);
    if (out_len) *out_len = len;
    return ctx->query_copy.data();
}

EMSCRIPTEN_KEEPALIVE const char* ocg_wasm_drain_logs(void* ctx_ptr) {
    auto* ctx = static_cast<WasmOcgContext*>(ctx_ptr);
    if (!ctx) return "[]";
    std::string json = "[";
    for (size_t i = 0; i < ctx->logs.size(); ++i) {
        if (i > 0) json += ",";
        json += "{\"type\":" + std::to_string(ctx->logs[i].first) +
                ",\"text\":\"" + json_escape(ctx->logs[i].second) + "\"}";
    }
    json += "]";
    ctx->logs.clear();
    ctx->drained_logs_json = std::move(json);
    return ctx->drained_logs_json.c_str();
}

}  // extern "C"
