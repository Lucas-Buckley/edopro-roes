#include <cstdint>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <vector>

#include <sqlite3.h>

#include "ocgapi.h"
#include "ocgapi_constants.h"

namespace {

struct CardRecord {
    OCG_CardData data{};
    uint16_t setcodes[5]{};
};

struct DuelContext {
    OCG_Duel duel = nullptr;
    std::unordered_map<uint32_t, CardRecord> cards;
    std::vector<std::string> script_dirs;
    std::unordered_map<std::string, std::string> inline_scripts;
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

bool load_cdb_into(const char* path, std::unordered_map<uint32_t, CardRecord>& out) {
    sqlite3* db = nullptr;
    if (sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, nullptr) != SQLITE_OK) {
        if (db) sqlite3_close(db);
        return false;
    }
    const char* sql = "SELECT id, alias, setcode, type, atk, def, level, race, attribute FROM datas";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db, sql, -1, &stmt, nullptr) != SQLITE_OK) {
        sqlite3_close(db);
        return false;
    }
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        uint32_t code = static_cast<uint32_t>(sqlite3_column_int64(stmt, 0));
        if (out.find(code) != out.end()) {
            continue;  // Earlier CDB takes precedence
        }
        CardRecord rec{};
        rec.data.code = code;
        rec.data.alias = static_cast<uint32_t>(sqlite3_column_int64(stmt, 1));
        uint64_t raw_sc = static_cast<uint64_t>(sqlite3_column_int64(stmt, 2));
        size_t idx = 0;
        for (int shift = 0; shift < 64 && idx < 4; shift += 16) {
            uint16_t chunk = static_cast<uint16_t>((raw_sc >> shift) & 0xffffu);
            if (chunk != 0) {
                rec.setcodes[idx++] = chunk;
            }
        }
        rec.setcodes[idx] = 0;
        rec.data.setcodes = rec.setcodes;
        rec.data.type = static_cast<uint32_t>(sqlite3_column_int64(stmt, 3));
        rec.data.attack = static_cast<int32_t>(sqlite3_column_int64(stmt, 4));
        int32_t raw_def = static_cast<int32_t>(sqlite3_column_int64(stmt, 5));
        uint32_t raw_lvl = static_cast<uint32_t>(sqlite3_column_int64(stmt, 6));
        rec.data.race = static_cast<uint64_t>(sqlite3_column_int64(stmt, 7));
        rec.data.attribute = static_cast<uint32_t>(sqlite3_column_int64(stmt, 8));

        if (rec.data.type & TYPE_LINK) {
            rec.data.defense = 0;
            rec.data.link_marker = static_cast<uint32_t>(raw_def);
        } else {
            rec.data.defense = raw_def;
            rec.data.link_marker = 0;
        }
        rec.data.level = raw_lvl & 0xffu;
        rec.data.rscale = (raw_lvl >> 16) & 0xffu;
        rec.data.lscale = (raw_lvl >> 24) & 0xffu;

        out.emplace(code, rec);
    }
    sqlite3_finalize(stmt);
    sqlite3_close(db);
    // Fix dangling internal pointer after map insertion
    for (auto& kv : out) {
        kv.second.data.setcodes = kv.second.setcodes;
    }
    return true;
}

void card_reader_cb(void* payload, uint32_t code, OCG_CardData* data) {
    auto* ctx = static_cast<DuelContext*>(payload);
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
    auto* ctx = static_cast<DuelContext*>(payload);
    if (!name) return 0;
    std::string sname(name);

    // 1. Check inline overrides first
    auto it = ctx->inline_scripts.find(sname);
    if (it != ctx->inline_scripts.end()) {
        return OCG_LoadScript(duel, it->second.data(), static_cast<uint32_t>(it->second.size()), name);
    }

    // 2. Strip leading "./" or "script/" if present
    std::string rel = sname;
    if (rel.rfind("./", 0) == 0) rel = rel.substr(2);
    if (rel.rfind("script/", 0) == 0) rel = rel.substr(7);

    auto it_rel = ctx->inline_scripts.find(rel);
    if (it_rel != ctx->inline_scripts.end()) {
        return OCG_LoadScript(duel, it_rel->second.data(), static_cast<uint32_t>(it_rel->second.size()), name);
    }

    for (const auto& dir : ctx->script_dirs) {
        std::string full = dir + "/" + rel;
        std::ifstream ifs(full, std::ios::binary);
        if (ifs.is_open()) {
            std::ostringstream oss;
            oss << ifs.rdbuf();
            std::string buf = oss.str();
            return OCG_LoadScript(duel, buf.data(), static_cast<uint32_t>(buf.size()), name);
        }
    }
    return 0;
}

void log_handler_cb(void* payload, const char* str, int type) {
    auto* ctx = static_cast<DuelContext*>(payload);
    ctx->logs.emplace_back(type, str ? str : "");
}

}  // namespace

extern "C" {

#if defined(_WIN32)
#define ROES_API __declspec(dllexport)
#else
#define ROES_API __attribute__((visibility("default")))
#endif

ROES_API void* roes_duel_create(
    const uint64_t* seed4,
    uint64_t flags,
    uint32_t p0_lp,
    uint32_t p0_start_draw,
    uint32_t p0_draw_per_turn,
    uint32_t p1_lp,
    uint32_t p1_start_draw,
    uint32_t p1_draw_per_turn,
    const char** cdb_paths,
    int cdb_count,
    const char** script_dirs,
    int script_dir_count
) {
    auto* ctx = new DuelContext();
    for (int i = 0; i < cdb_count; ++i) {
        if (cdb_paths[i]) {
            load_cdb_into(cdb_paths[i], ctx->cards);
        }
    }
    for (int i = 0; i < script_dir_count; ++i) {
        if (script_dirs[i]) {
            ctx->script_dirs.emplace_back(script_dirs[i]);
        }
    }

    OCG_DuelOptions opts{};
    for (int i = 0; i < 4; ++i) {
        opts.seed[i] = seed4[i];
    }
    opts.flags = flags;
    opts.team1 = {p0_lp, p0_start_draw, p0_draw_per_turn};
    opts.team2 = {p1_lp, p1_start_draw, p1_draw_per_turn};
    opts.cardReader = card_reader_cb;
    opts.payload1 = ctx;
    opts.scriptReader = script_reader_cb;
    opts.payload2 = ctx;
    opts.logHandler = log_handler_cb;
    opts.payload3 = ctx;
    opts.cardReaderDone = card_reader_done_cb;
    opts.payload4 = ctx;
    opts.enableUnsafeLibraries = 0;

    int status = OCG_CreateDuel(&ctx->duel, &opts);
    if (status != OCG_DUEL_CREATION_SUCCESS || !ctx->duel) {
        delete ctx;
        return nullptr;
    }

    // Preload constant.lua and utility.lua matching EDOPro startup
    script_reader_cb(ctx, ctx->duel, "constant.lua");
    script_reader_cb(ctx, ctx->duel, "utility.lua");
    return ctx;
}

ROES_API void roes_duel_destroy(void* handle) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx) return;
    if (ctx->duel) {
        OCG_DestroyDuel(ctx->duel);
    }
    delete ctx;
}

ROES_API void roes_duel_set_inline_script(void* handle, const char* name, const char* source, uint32_t length) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !name || !source) return;
    ctx->inline_scripts[std::string(name)] = std::string(source, length);
}

ROES_API int roes_duel_load_script_buffer(void* handle, const char* name, const char* source, uint32_t length) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel || !name || !source) return 0;
    return OCG_LoadScript(ctx->duel, source, length, name);
}

ROES_API void roes_duel_new_card(
    void* handle,
    uint8_t team,
    uint8_t duelist,
    uint32_t code,
    uint8_t con,
    uint32_t loc,
    uint32_t seq,
    uint32_t pos
) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) return;
    OCG_NewCardInfo info{team, duelist, code, con, loc, seq, pos};
    OCG_DuelNewCard(ctx->duel, &info);
}

ROES_API void roes_duel_start(void* handle) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) return;
    OCG_StartDuel(ctx->duel);
}

ROES_API int roes_duel_process(void* handle) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) return OCG_DUEL_STATUS_END;
    return OCG_DuelProcess(ctx->duel);
}

ROES_API const uint8_t* roes_duel_get_message(void* handle, uint32_t* length) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) {
        if (length) *length = 0;
        return nullptr;
    }
    return static_cast<const uint8_t*>(OCG_DuelGetMessage(ctx->duel, length));
}

ROES_API void roes_duel_set_response(void* handle, const uint8_t* buf, uint32_t length) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) return;
    OCG_DuelSetResponse(ctx->duel, buf, length);
}

ROES_API uint32_t roes_duel_query_count(void* handle, uint8_t team, uint32_t loc) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) return 0;
    return OCG_DuelQueryCount(ctx->duel, team, loc);
}

ROES_API const uint8_t* roes_duel_query(
    void* handle,
    uint32_t flags,
    uint8_t con,
    uint32_t loc,
    uint32_t seq,
    uint32_t overlay_seq,
    uint32_t* length
) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) {
        if (length) *length = 0;
        return nullptr;
    }
    OCG_QueryInfo q{flags, con, loc, seq, overlay_seq};
    uint32_t len = 0;
    void* ptr = OCG_DuelQuery(ctx->duel, &len, &q);
    if (!ptr || len == 0) {
        if (length) *length = 0;
        return nullptr;
    }
    ctx->query_copy.assign(static_cast<uint8_t*>(ptr), static_cast<uint8_t*>(ptr) + len);
    if (length) *length = len;
    return ctx->query_copy.data();
}

ROES_API const uint8_t* roes_duel_query_location(
    void* handle,
    uint32_t flags,
    uint8_t con,
    uint32_t loc,
    uint32_t* length
) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx || !ctx->duel) {
        if (length) *length = 0;
        return nullptr;
    }
    OCG_QueryInfo q{flags, con, loc, 0, 0};
    uint32_t len = 0;
    void* ptr = OCG_DuelQueryLocation(ctx->duel, &len, &q);
    if (!ptr || len == 0) {
        if (length) *length = 0;
        return nullptr;
    }
    ctx->query_copy.assign(static_cast<uint8_t*>(ptr), static_cast<uint8_t*>(ptr) + len);
    if (length) *length = len;
    return ctx->query_copy.data();
}

ROES_API const char* roes_duel_drain_logs(void* handle) {
    auto* ctx = static_cast<DuelContext*>(handle);
    if (!ctx) return "[]";
    std::string json = "[";
    for (size_t i = 0; i < ctx->logs.size(); ++i) {
        if (i > 0) json += ",";
        json += "{\"type\":" + std::to_string(ctx->logs[i].first) +
                ",\"msg\":\"" + json_escape(ctx->logs[i].second) + "\"}";
    }
    json += "]";
    ctx->logs.clear();
    ctx->drained_logs_json = std::move(json);
    return ctx->drained_logs_json.c_str();
}

}  // extern "C"
