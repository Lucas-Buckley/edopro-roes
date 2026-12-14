#include "data_manager.h"
#include <IReadFile.h>
#include <sqlite3.h>
#include <nlohmann/json.hpp>
#include <algorithm>
#include <cctype>
#include <stack>
#include <unordered_set>
#include "ireadfile_sqlite.h"
#include "bufferio.h"
#include "logging.h"
#include "utils.h"
#include "common.h"
#include "file_stream.h"
#include "fmt.h"

#if !defined(SQLITE_NOTICE)
#define SQLITE_NOTICE      27
#endif
#if !defined(SQLITE_WARNING)
#define SQLITE_WARNING     28
#endif

namespace ygo {

constexpr epro::wstringview DataManager::unknown_string;
static constexpr auto SELECT_STMT =
R"(SELECT datas.id,datas.ot,datas.alias,datas.setcode,datas.type,datas.atk,datas.def,datas.level,datas.race,datas.attribute,datas.category,texts.name,texts.desc,texts.str1,texts.str2,texts.str3,texts.str4,texts.str5,texts.str6,texts.str7,texts.str8,texts.str9,texts.str10,texts.str11,texts.str12,texts.str13,texts.str14,texts.str15,texts.str16
FROM datas,texts WHERE texts.id = datas.id ORDER BY texts.id;)"sv;

static constexpr auto SELECT_STMT_LOCALE =
R"(SELECT id,name,desc,str1,str2,str3,str4,str5,str6,str7,str8,str9,str10,str11,str12,str13,str14,str15,str16
FROM texts ORDER BY texts.id;)"sv;

DataManager::DataManager() : irrvfs(irrsqlite_createfilesystem()) {
	if(sqlite3_threadsafe())
		sqlite3_config(SQLITE_CONFIG_SINGLETHREAD);
	sqlite3_initialize();
	sqlite3_vfs_register(irrvfs.get(), 0);
	cards.reserve(25000);
	locales.reserve(15000);
}

DataManager::~DataManager() {
	sqlite3_vfs_unregister(irrvfs.get());
	sqlite3_shutdown();
}

void DataManager::ClearLocaleTexts() {
	for(auto& [code, localized_card_data] : indexes) {
		auto& [card_data, localized_string] = localized_card_data;
		localized_string = nullptr;
		if(card_data)
			card_data->_locale_strings = nullptr;
	}
	locales.clear();
}

sqlite3* DataManager::OpenDb(epro::path_stringview file) {
	cur_database = Utils::ToUTF8IfNeeded(file);
	sqlite3* pDB{ nullptr };
	if(sqlite3_open_v2(Utils::ToUTF8IfNeeded(Utils::GetAbsolutePath(file)).data(), &pDB, SQLITE_OPEN_READONLY, nullptr) != SQLITE_OK) {
		Error(pDB);
		pDB = nullptr;
	}
	return pDB;
}

sqlite3* DataManager::OpenDb(irr::io::IReadFile* reader) {
	const auto& filename = reader->getFileName();
	cur_database = Utils::ToUTF8IfNeeded({ filename.data(), filename.size() });
	sqlite3* pDB{ nullptr };
	if(irrdb_open(reader, &pDB, SQLITE_OPEN_READONLY) != SQLITE_OK) {
		Error(pDB);
		pDB = nullptr;
	}
	return pDB;
}

static inline bool GetWstring(std::wstring& out, sqlite3_stmt* stmt, int iCol) {
#if WCHAR_MAX == UINT16_MAX
	auto* text = static_cast<const wchar_t*>(sqlite3_column_text16(stmt, iCol));
	if(text == nullptr || *text == L'\0') {
		out.clear();
		return false;
	}
	auto len = static_cast<size_t>(sqlite3_column_bytes16(stmt, iCol)) / sizeof(wchar_t);
	out.assign(text, len);
#else
	auto* text = reinterpret_cast<const char*>(sqlite3_column_text(stmt, iCol));
	if(text == nullptr || *text == '\0') {
		out.clear();
		return false;
	}
	auto len = static_cast<size_t>(sqlite3_column_bytes(stmt, iCol));
	out = BufferIO::DecodeUTF8({ text, len });
#endif
	return true;
}

bool DataManager::ParseDB(sqlite3* pDB) {
	if(pDB == nullptr)
		return false;
	sqlite3_stmt* pStmt;
	if(sqlite3_prepare_v2(pDB, SELECT_STMT.data(), static_cast<int>(SELECT_STMT.size() + 1), &pStmt, 0) != SQLITE_OK)
		return Error(pDB);
	auto indexesiterator = indexes.begin();
	for(int step = sqlite3_step(pStmt); step != SQLITE_DONE; step = sqlite3_step(pStmt)) {
		if(step == SQLITE_WARNING || step == SQLITE_NOTICE)
			continue;
		if(step != SQLITE_ROW)
			return Error(pDB, pStmt);
		uint32_t code = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 0));
		auto ptr = &cards[code];
		CardString*& localestring = ptr->_locale_strings;
		localestring = nullptr;
		if(indexesiterator != indexes.end()) {
			while(indexesiterator != indexes.end() && indexesiterator->first < code)
				indexesiterator++;
			if(indexesiterator != indexes.end() && indexesiterator->first == code)
				localestring = indexesiterator->second.second;
		}
		CardString& cs = ptr->_strings;
		CardDataC& cd = ptr->_data;
		cd.code = code;
		cd.ot = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 1));
		cd.alias = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 2));
		cd.setcodes_p = nullptr;
		cd.setcodes.clear();
		uint64_t setcodes = sqlite3_column_int64(pStmt, 3);
		for(int i = 0; i < 4; i++) {
			uint16_t setcode = (setcodes >> (i * 16)) & 0xffff;
			if(setcode)
				cd.setcodes.push_back(setcode);
		}
		if(cd.setcodes.size()) {
			cd.setcodes.push_back(0);
			cd.setcodes_p = cd.setcodes.data();
		}
		cd.type = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 4));
		cd.attack = sqlite3_column_int(pStmt, 5);
		cd.defense = sqlite3_column_int(pStmt, 6);
		if(cd.type & TYPE_LINK) {
			cd.link_marker = cd.defense;
			cd.defense = 0;
		} else
			cd.link_marker = 0;

		int level = sqlite3_column_int(pStmt, 7);
		if(level < 0)
			cd.level = -(level & 0xff);
		else
			cd.level = level & 0xff;

		cd.lscale = (level >> 24) & 0xff;
		cd.rscale = (level >> 16) & 0xff;
		cd.race = static_cast<uint64_t>(sqlite3_column_int64(pStmt, 8));
		cd.attribute = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 9));
		cd.category = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 10));

		if(GetWstring(cs.name, pStmt, 11))
			cs.uppercase_name = Utils::ToUpperNoAccents(cs.name);
		else
			cs.uppercase_name.clear();

		if(GetWstring(cs.text, pStmt, 12))
			cs.uppercase_text = Utils::ToUpperNoAccents(cs.text);
		else
			cs.uppercase_text.clear();

		for(int i = 0; i < 16; ++i)
			(void)GetWstring(cs.desc[i], pStmt, i + 13);

		if(localestring)
			indexesiterator->second.first = ptr;
		else
			indexesiterator = indexes.emplace_hint(indexesiterator, cd.code, std::make_pair(ptr, localestring));
	}
	sqlite3_finalize(pStmt);
	sqlite3_close(pDB);
	return true;
}
bool DataManager::ParseLocaleDB(sqlite3* pDB) {
	if(pDB == nullptr)
		return false;
	sqlite3_stmt* pStmt;
	if(sqlite3_prepare_v2(pDB, SELECT_STMT_LOCALE.data(), static_cast<int>(SELECT_STMT_LOCALE.size() + 1), &pStmt, 0) != SQLITE_OK)
		return Error(pDB);
	auto indexesiterator = indexes.begin();
	for(int step = sqlite3_step(pStmt); step != SQLITE_DONE; step = sqlite3_step(pStmt)) {
		if(step == SQLITE_WARNING || step == SQLITE_NOTICE)
			continue;
		if(step != SQLITE_ROW)
			return Error(pDB, pStmt);

		auto code = static_cast<uint32_t>(sqlite3_column_int64(pStmt, 0));

		CardString& cs = locales[code];
		auto ptr = &cs;

		if(GetWstring(cs.name, pStmt, 1))
			cs.uppercase_name = Utils::ToUpperNoAccents(cs.name);
		else
			cs.uppercase_name.clear();

		if(GetWstring(cs.text, pStmt, 2))
			cs.uppercase_text = Utils::ToUpperNoAccents(cs.text);
		else
			cs.uppercase_text.clear();

		for(int i = 0; i < 16; ++i)
			(void)GetWstring(cs.desc[i], pStmt, i + 3);

		CardDataM* card_data = nullptr;
		if(indexesiterator != indexes.end()) {
			while(indexesiterator != indexes.end() && indexesiterator->first < code)
				indexesiterator++;
			if(indexesiterator != indexes.end() && indexesiterator->first == code)
				card_data = indexesiterator->second.first;
		}
		if(card_data) {
			card_data->_locale_strings = ptr;
			indexesiterator->second.second = ptr;
		} else {
			indexesiterator = indexes.emplace_hint(indexesiterator, code, std::make_pair(card_data, ptr));
		}
	}
	sqlite3_finalize(pStmt);
	sqlite3_close(pDB);
	return true;
}
bool DataManager::LoadStrings(const epro::path_string& file) {
	FileStream string_file{ file, FileStream::in };
	if(string_file.fail())
		return false;
	std::string str;
	while(std::getline(string_file, str)) {
		auto pos = str.find('\r');
		if(str.size() && pos != std::string::npos)
			str.erase(pos);
		if(str.empty() || str.at(0) != '!') {
			continue;
		}
		pos = str.find(' ');
		auto type = str.substr(1, pos - 1);
		str.erase(0, pos + 1);
		pos = str.find(' ');
		auto value = str.substr(0, pos);
		str.erase(0, pos + 1);
		try {
			if(type == "system") {
				_sysStrings.SetMain(std::stoi(value), BufferIO::DecodeUTF8(str));
			} else {
				LocaleStringHelper* obj;
				if(type == "victory")
					obj = &_victoryStrings;
				else if(type == "counter")
					obj = &_counterStrings;
				else if(type == "setname")
					obj = &_setnameStrings;
				else
					continue;
				obj->SetMain(std::stoi(value, 0, 16), BufferIO::DecodeUTF8(str));
			}
		}
		catch(...) {}
	}
	return true;
}
bool DataManager::LoadLocaleStrings(const epro::path_string& file) {
	FileStream string_file{ file, FileStream::in };
	if(string_file.fail())
		return false;
	std::string str;
	while(std::getline(string_file, str)) {
		auto pos = str.find('\r');
		if(str.size() && pos != std::string::npos)
			str.erase(pos);
		if(str.empty() || str.at(0) != '!') {
			continue;
		}
		pos = str.find(' ');
		auto type = str.substr(1, pos - 1);
		str.erase(0, pos + 1);
		pos = str.find(' ');
		auto value = str.substr(0, pos);
		str.erase(0, pos + 1);
		try {
			if(type == "system") {
				_sysStrings.SetLocale(std::stoi(value), BufferIO::DecodeUTF8(str));
			} else {
				LocaleStringHelper* obj;
				if(type == "victory")
					obj = &_victoryStrings;
				else if(type == "counter")
					obj = &_counterStrings;
				else if(type == "setname")
					obj = &_setnameStrings;
				else
					continue;
				obj->SetLocale(std::stoi(value, 0, 16), BufferIO::DecodeUTF8(str));
			}
		}
		catch(...) {}
	}
	return true;
}
bool DataManager::LoadIdsMapping(const epro::path_string& file) {
	FileStream mappings_file{ file, FileStream::in };
	if(mappings_file.fail())
		return false;
	nlohmann::json mappings;
	try {
		mappings_file >> mappings;
	} catch(const std::exception& e) {
		ErrorLog("Failed to load id mappings json \"{}\": {}", Utils::ToUTF8IfNeeded(file), e.what());
		return false;
	}
	auto cit = mappings.find("mappings");
	if(cit == mappings.end() || !cit->is_array())
		return false;
	try {
		for(auto& obj : *cit) {
			auto [old_code, new_code] = obj.get<std::pair<uint32_t, uint32_t>>();
			mapped_ids[old_code] = new_code;
		}
	} catch(const std::exception& e) {
		ErrorLog("Error while parsing mappings json \"{}\": {}", Utils::ToUTF8IfNeeded(file), e.what());
		return false;
	};
	return true;
}
void DataManager::ClearLocaleStrings() {
	_sysStrings.ClearLocales();
	_victoryStrings.ClearLocales();
	_counterStrings.ClearLocales();
	_setnameStrings.ClearLocales();
}
bool DataManager::Error(sqlite3* pDB, sqlite3_stmt* pStmt) const {
	ErrorLog("Error when loading database ({}): {}", cur_database, sqlite3_errmsg(pDB));
	if(pStmt)
		sqlite3_finalize(pStmt);
	sqlite3_close(pDB);
	return false;
}
const CardDataC* DataManager::GetCardData(uint32_t code) const {
	auto it = cards.find(code);
	if(it != cards.end())
		return &it->second._data;
	return nullptr;
}
const CardDataC* DataManager::GetMappedCardData(uint32_t code) const {
	auto it = mapped_ids.find(code);
	if(it != mapped_ids.end())
		return gDataManager->GetCardData(it->second);
	return nullptr;
}
epro::wstringview DataManager::GetName(uint32_t code) const {
	auto csit = cards.find(code);
	if(csit == cards.end() || csit->second.GetStrings().name.empty())
		return unknown_string;
	return csit->second.GetStrings().name;
}
epro::wstringview DataManager::GetText(uint32_t code) const {
	auto csit = cards.find(code);
	if(csit == cards.end() || csit->second.GetStrings().text.empty())
		return unknown_string;
	return csit->second.GetStrings().text;
}
epro::wstringview DataManager::GetUppercaseName(uint32_t code) const {
	auto csit = cards.find(code);
	if(csit == cards.end() || csit->second.GetStrings().name.empty())
		return unknown_string;
	return csit->second.GetStrings().uppercase_name;
}
epro::wstringview DataManager::GetUppercaseText(uint32_t code) const {
	auto csit = cards.find(code);
	if(csit == cards.end() || csit->second.GetStrings().text.empty())
		return unknown_string;
	return csit->second.GetStrings().uppercase_text;
}
epro::wstringview DataManager::GetDesc(uint64_t strCode, bool compat) const {
	uint32_t code = 0;
	uint32_t stringid = 0;
	if(compat) {
		if(strCode < 10000)
			return GetSysString(strCode);
		code = static_cast<uint32_t>(strCode >> 4);
		stringid = static_cast<uint32_t>(strCode & 0xf);
	} else {
		code = static_cast<uint32_t>(strCode >> 20);
		stringid = static_cast<uint32_t>(strCode & 0xfffff);
	}
	if(code == 0)
		return GetSysString(stringid);
	auto csit = cards.find(code);
	if(csit == cards.end())
		return unknown_string;
	epro::wstringview desc = csit->second.GetDesc(stringid);
	if(desc.empty())
		return unknown_string;
	return desc;
}
std::vector<uint16_t> DataManager::GetSetCode(const std::vector<epro::wstringview>& setname) const {
	std::vector<uint16_t> res;
	for(const auto& [setcode, localized_name] : _setnameStrings.map) {
		const auto& [base_name, localized] = localized_name;
		if(base_name.empty())
			continue;
		const auto str = Utils::ToUpperNoAccents(localized.size() ? localized : base_name);
		if(str.find(L'|') != std::wstring::npos) {
			for(const auto& name : Utils::TokenizeString<epro::wstringview>(str, L'|')) {
				if(Utils::ContainsSubstring(name, setname)) {
					res.push_back(static_cast<uint16_t>(setcode));
					break;
				}
			}
		} else {
			if(Utils::ContainsSubstring(str, setname))
				res.push_back(static_cast<uint16_t>(setcode));
		}
	}
	return res;
}
std::wstring DataManager::GetNumString(size_t num, bool bracket) const {
	if(!bracket)
		return epro::to_wstring(num);
	return epro::format(L"({})", num);
}

epro::wstringview DataManager::FormatLocation(uint32_t location, int sequence) const {
	if(location == 0x8) {
		if(sequence < 5)
			return GetSysString(1003);
		else if(sequence == 5)
			return GetSysString(1008);
		else
			return GetSysString(1009);
	}
	uint32_t filter = 1;
	int i = 1000;
	for(; filter != 0x100 && filter != location; filter <<= 1)
		++i;
	if(filter == location)
		return GetSysString(i);
	else
		return unknown_string;
}
std::wstring DataManager::FormatAttribute(uint32_t attribute) const {
	std::wstring res;
	for(uint32_t i = 1010, filter = 1; filter <= ATTRIBUTE_DIVINE; filter <<= 1, ++i) {
		if(attribute & filter) {
			if(!res.empty())
				res += L'|';
			res += GetSysString(i);
		}
	}
	if(res.empty())
		return std::wstring{ unknown_string };
	return res;
}
static std::wstring FormatSkill(uint64_t skill_type) {
	std::wstring res;
	for(uint32_t i = 2100; skill_type; skill_type >>= 1, ++i) {
		if(skill_type & 0x1u) {
			if(!res.empty())
				res += L'|';
			res += gDataManager->GetSysString(i);
		}
	}
	if(res.empty())
		return std::wstring{ DataManager::unknown_string };
	return res;
}
std::wstring DataManager::FormatRace(uint64_t race, bool isSkill) const {
	if(isSkill) return FormatSkill(race);
	std::wstring res;
	for(uint32_t i = 0; race; race >>= 1, ++i) {
		if(race & 0x1u) {
			if(!res.empty())
				res += L'|';
			res += GetSysString(GetRaceStringIndex(i));
		}
	}
	if(res.empty())
		return std::wstring{ unknown_string };
	return res;
}
std::wstring DataManager::FormatType(uint32_t type) const {
	std::wstring res;
	if(type & TYPE_SKILL)
		res += GetSysString(1077);
	if(type & TYPE_ACTION) {
		if (!res.empty())
			res += L'|';
		res += GetSysString(1078);
	}
	for(uint32_t i = 1050, filter = 1; filter != TYPE_SKILL; filter <<= 1, ++i) {
		if(type & filter) {
			if(!res.empty())
				res += L'|';
			res += GetSysString(i);
		}
	}
	if(res.empty())
		return std::wstring{ unknown_string };
	return res;
}
std::wstring DataManager::FormatScope(uint32_t scope, bool hideOCGTCG) const {
	static constexpr std::pair<uint32_t, uint32_t> SCOPES[]{
		{SCOPE_OCG, 1900},
		{SCOPE_TCG, 1901},
		{SCOPE_ANIME, 1265},
		{SCOPE_ILLEGAL, 1266},
		{SCOPE_VIDEO_GAME, 1267},
		{SCOPE_CUSTOM, 1268},
		{SCOPE_SPEED, 1910},
		{SCOPE_PRERELEASE, 1903},
		{SCOPE_RUSH, 1911}
	};
	if (hideOCGTCG && scope == SCOPE_OCG_TCG) return L"";
	std::wstring buffer;
	for(const auto& [val, stringid] : SCOPES) {
		if (scope & val) {
			if (!buffer.empty()) {
				buffer += L'/';
			}
			buffer += GetSysString(stringid);
		}
	}
	return buffer;
}
std::wstring DataManager::FormatSetName(const std::vector<uint16_t>& setcodes) const {
	std::wstring res;
	for(const auto& setcode : setcodes) {
		if(!setcode)
			break;
		auto name = GetSetName(setcode);
		if(!res.empty())
			res += L'|';
		if(name.empty())
			res += unknown_string;
		else
			res += name;
	}
	return res;
}
std::wstring DataManager::FormatLinkMarker(uint32_t link_marker) const {
	return epro::format(L"{}{}{}{}{}{}{}{}",
					   (link_marker & LINK_MARKER_TOP_LEFT)		? L"[\u2196]" : L"",
					   (link_marker & LINK_MARKER_TOP)			? L"[\u2191]" : L"",
					   (link_marker & LINK_MARKER_TOP_RIGHT)	? L"[\u2197]" : L"",
					   (link_marker & LINK_MARKER_LEFT)			? L"[\u2190]" : L"",
					   (link_marker & LINK_MARKER_RIGHT)		? L"[\u2192]" : L"",
					   (link_marker & LINK_MARKER_BOTTOM_LEFT)	? L"[\u2199]" : L"",
					   (link_marker & LINK_MARKER_BOTTOM)		? L"[\u2193]" : L"",
					   (link_marker & LINK_MARKER_BOTTOM_RIGHT)	? L"[\u2198]" : L"");
}
void DataManager::CardReader(void* payload, uint32_t code, OCG_CardData* data) {
	auto carddata = static_cast<DataManager*>(payload)->GetCardData(code);
	if(carddata != nullptr)
		memcpy(data, carddata, sizeof(CardData));
}
#define BINARY_OP(opcode,op) case opcode: {\
								if (stack.size() >= 2) {\
									auto rhs = stack.top();\
									stack.pop();\
									auto lhs = stack.top();\
									stack.pop();\
									stack.push(lhs op rhs);\
								}\
								break;\
							}
#define UNARY_OP(opcode,op) case opcode: {\
								if (stack.size() >= 1) {\
									auto val = stack.top();\
									stack.pop();\
									stack.push(op val);\
								}\
								break;\
							}
#define UNARY_OP_OP(opcode,val,op) UNARY_OP(opcode,cd->val op)
#define GET_OP(opcode,val) case opcode: {\
								stack.push(cd->val);\
								break;\
							}

//special cards
#define CARD_MARINE_DOLPHIN	78734254
#define CARD_TWINKLE_MOSS	13857930

bool DataManager::IsCardDeclarable(const CardDataC* cd, const uint64_t* opcode_list, size_t opcode_num, bool compat_mode) {
	std::stack<int64_t> stack;
	bool alias = false, token = false;
	for(size_t i = 0; i < opcode_num; ++i) {
		auto opcode = opcode_list[i];
		switch(opcode << (compat_mode ? 32 : 0)) {
		BINARY_OP(OPCODE_ADD, +);
		BINARY_OP(OPCODE_SUB, -);
		BINARY_OP(OPCODE_MUL, *);
		BINARY_OP(OPCODE_DIV, /);
		BINARY_OP(OPCODE_AND, &&);
		BINARY_OP(OPCODE_OR, ||);
		UNARY_OP(OPCODE_NEG, -);
		UNARY_OP(OPCODE_NOT, !);
		BINARY_OP(OPCODE_BAND, &);
		BINARY_OP(OPCODE_BOR, |);
		UNARY_OP(OPCODE_BNOT, ~);
		BINARY_OP(OPCODE_BXOR, ^);
		BINARY_OP(OPCODE_LSHIFT, <<);
		BINARY_OP(OPCODE_RSHIFT, >>);
		UNARY_OP_OP(OPCODE_ISCODE, code, ==);
		UNARY_OP_OP(OPCODE_ISTYPE, type, &);
		UNARY_OP_OP(OPCODE_ISRACE, race, &);
		UNARY_OP_OP(OPCODE_ISATTRIBUTE, attribute, &);
		GET_OP(OPCODE_GETCODE, code);
		GET_OP(OPCODE_GETTYPE, type);
		GET_OP(OPCODE_GETRACE, race);
		GET_OP(OPCODE_GETATTRIBUTE, attribute);
		//GET_OP(OPCODE_GETSETCARD, setcode);
		case OPCODE_ISSETCARD: {
			if (stack.size() >= 1) {
				int set_code = stack.top();
				stack.pop();
				bool res = false;
				uint16_t settype = set_code & 0xfff;
				uint16_t setsubtype = set_code & 0xf000;
				for(auto& sc : cd->setcodes) {
					if((sc & 0xfff) == settype && (sc & 0xf000 & setsubtype) == setsubtype) {
						res = true;
						break;
					}
				}
				stack.push(res);
			}
			break;
		}
		case OPCODE_ALLOW_ALIASES: {
			alias = true;
			break;
		}
		case OPCODE_ALLOW_TOKENS: {
			token = true;
			break;
		}
		default: {
			stack.push(opcode);
			break;
		}
		}
	}
	if(stack.size() != 1 || stack.top() == 0)
		return false;
	return cd->code == CARD_MARINE_DOLPHIN || cd->code == CARD_TWINKLE_MOSS
		|| ((alias || !cd->alias) && (token || ((cd->type & (TYPE_MONSTER + TYPE_TOKEN)) != (TYPE_MONSTER + TYPE_TOKEN))));
}
#undef BINARY_OP
#undef UNARY_OP
#undef UNARY_OP_OP
#undef GET_OP

inline bool is_skill(uint32_t type) {
	return (type & (TYPE_SKILL | TYPE_ACTION));
}
inline bool check_both_skills(uint32_t type1, uint32_t type2) {
	return is_skill(type1) && is_skill(type2);
}
inline bool check_either_skills(uint32_t type1, uint32_t type2) {
	return is_skill(type1) || is_skill(type2);
}
static constexpr uint32_t monster_spell_trap = TYPE_MONSTER | TYPE_SPELL | TYPE_TRAP;
static constexpr uint32_t not_monster_spell_trap = ~monster_spell_trap;
static constexpr uint32_t spsummon_proc_types = TYPE_LINK | TYPE_XYZ | TYPE_SYNCHRO | TYPE_RITUAL | TYPE_FUSION;

inline bool check_codes(const CardDataC* p1, const CardDataC* p2) {
	if(p1->alias == p2->code)
		return false;
	if(p2->alias == p1->code)
		return true;
	if(p1->IsInArtworkOffsetRange() && p2->IsInArtworkOffsetRange() && p1->alias == p2->alias) {
		auto inc1 = (p1->code < p1->alias) * 2 * CardDataC::CARD_ARTWORK_VERSIONS_OFFSET;
		auto inc2 = (p2->code < p1->alias) * 2 * CardDataC::CARD_ARTWORK_VERSIONS_OFFSET;
		return p1->code + inc1 < p2->code + inc2;
	}
	return p1->code < p2->code;
}

inline bool check_skills(const CardDataC* p1, const CardDataC* p2) {
	if(check_both_skills(p1->type, p2->type)) {
		if((p1->type & not_monster_spell_trap) == (p2->type & not_monster_spell_trap)) {
			return check_codes(p1, p2);
		} else {
			return (p1->type & not_monster_spell_trap) < (p2->type & not_monster_spell_trap);
		}
	}
	return is_skill(p2->type);
}
static bool card_sorter(const CardDataC* p1, const CardDataC* p2, bool(*sortoop)(const CardDataC* p1, const CardDataC* p2)) {
	if(check_either_skills(p1->type, p2->type))
		return check_skills(p1, p2);
	if((p1->type & monster_spell_trap) != (p2->type & monster_spell_trap))
		return (p1->type & monster_spell_trap) < (p2->type & monster_spell_trap);
	if((p1->type & monster_spell_trap) == TYPE_MONSTER) {
		return sortoop(p1, p2);
	}
	if((p1->type & not_monster_spell_trap) != (p2->type & not_monster_spell_trap))
		return (p1->type & not_monster_spell_trap) < (p2->type & not_monster_spell_trap);
	return check_codes(p1, p2);
}
inline uint32_t get_monster_card_type(uint32_t type) {
	if(type & spsummon_proc_types)
		return type & (spsummon_proc_types | TYPE_MONSTER);
	return type & (TYPE_NORMAL | TYPE_EFFECT | TYPE_MONSTER);
}
bool DataManager::deck_sort_lv(const CardDataC* p1, const CardDataC* p2) {
	return card_sorter(p1, p2, [](const CardDataC* p1, const CardDataC* p2)->bool {
		uint32_t type1 = get_monster_card_type(p1->type);
		uint32_t type2 = get_monster_card_type(p2->type);
		if(type1 != type2)
			return type1 < type2;
		if(p1->level != p2->level)
			return p1->level > p2->level;
		if(p1->attack != p2->attack)
			return p1->attack > p2->attack;
		if(p1->defense != p2->defense)
			return p1->defense > p2->defense;
		return check_codes(p1, p2);
	});
}
bool DataManager::deck_sort_atk(const CardDataC* p1, const CardDataC* p2) {
	return card_sorter(p1, p2, [](const CardDataC* p1, const CardDataC* p2)->bool {
		if(p1->attack != p2->attack)
			return p1->attack > p2->attack;
		if(p1->defense != p2->defense)
			return p1->defense > p2->defense;
		if(p1->level != p2->level)
			return p1->level > p2->level;
		uint32_t type1 = get_monster_card_type(p1->type);
		uint32_t type2 = get_monster_card_type(p2->type);
		if(type1 != type2)
			return type1 < type2;
		return check_codes(p1, p2);
	});
}
bool DataManager::deck_sort_def(const CardDataC* p1, const CardDataC* p2) {
	return card_sorter(p1, p2, [](const CardDataC* p1, const CardDataC* p2)->bool {
		if(p1->defense != p2->defense)
			return p1->defense > p2->defense;
		if(p1->attack != p2->attack)
			return p1->attack > p2->attack;
		if(p1->level != p2->level)
			return p1->level > p2->level;
		uint32_t type1 = get_monster_card_type(p1->type);
		uint32_t type2 = get_monster_card_type(p2->type);
		if(type1 != type2)
			return type1 < type2;
		return check_codes(p1, p2);
	});
}
bool DataManager::deck_sort_name(const CardDataC* p1, const CardDataC* p2) {
	int res = gDataManager->GetUppercaseName(p1->code).compare(gDataManager->GetUppercaseName(p2->code));
	if(res != 0)
		return res < 0;
	return check_codes(p1, p2);
}
bool DataManager::deck_sort_passcode_descending(const CardDataC* p1, const CardDataC* p2) {
	return p1->code < p2->code;
}

namespace {
std::string TrimAsciiWhitespace(std::string_view sv) {
	while(!sv.empty() && (sv.front() == ' ' || sv.front() == '\t' || sv.front() == '\r' || sv.front() == '\n'))
		sv.remove_prefix(1);
	while(!sv.empty() && (sv.back() == ' ' || sv.back() == '\t' || sv.back() == '\r' || sv.back() == '\n'))
		sv.remove_suffix(1);
	return std::string(sv);
}

bool ParseJsonPasscode(const nlohmann::json& val, uint32_t& out_code) {
	if(val.is_number_unsigned()) {
		const auto v = val.get<uint64_t>();
		if(v > 0 && v <= UINT32_MAX) {
			out_code = static_cast<uint32_t>(v);
			return true;
		}
		return false;
	}
	if(val.is_number_integer()) {
		const auto v = val.get<int64_t>();
		if(v > 0 && v <= UINT32_MAX) {
			out_code = static_cast<uint32_t>(v);
			return true;
		}
		return false;
	}
	if(val.is_string()) {
		try {
			const auto s = TrimAsciiWhitespace(val.get<std::string>());
			if(s.empty())
				return false;
			size_t idx = 0;
			const unsigned long parsed = std::stoul(s, &idx, 0);
			if(idx == s.size() && parsed > 0 && parsed <= UINT32_MAX) {
				out_code = static_cast<uint32_t>(parsed);
				return true;
			}
		} catch(...) {}
	}
	return false;
}

bool ParseJsonUint64(const nlohmann::json& val, uint64_t& out_val) {
	if(val.is_number_unsigned()) {
		out_val = val.get<uint64_t>();
		return true;
	}
	if(val.is_number_integer()) {
		const auto v = val.get<int64_t>();
		if(v >= 0) {
			out_val = static_cast<uint64_t>(v);
			return true;
		}
		return false;
	}
	if(val.is_string()) {
		try {
			const auto s = TrimAsciiWhitespace(val.get<std::string>());
			if(s.empty())
				return false;
			size_t idx = 0;
			const unsigned long long parsed = std::stoull(s, &idx, 0);
			if(idx == s.size()) {
				out_val = static_cast<uint64_t>(parsed);
				return true;
			}
		} catch(...) {}
	}
	return false;
}

std::string ReadJsonStringField(const nlohmann::json& obj, const char* key) {
	if(!obj.is_object())
		return {};
	auto it = obj.find(key);
	if(it != obj.end() && it->is_string())
		return TrimAsciiWhitespace(it->get<std::string>());
	return {};
}

std::string ToLowerAscii(std::string_view sv) {
	std::string out;
	out.reserve(sv.size());
	for(unsigned char c : sv)
		out.push_back(static_cast<char>(std::tolower(c)));
	return out;
}

bool ContainsTermCaseInsensitive(const std::string& haystack_lower, std::string_view term) {
	const std::string needle = ToLowerAscii(TrimAsciiWhitespace(term));
	if(needle.empty() || haystack_lower.size() < needle.size())
		return false;
	const bool check_left_boundary = std::isalnum(static_cast<unsigned char>(needle.front())) != 0;
	size_t pos = 0;
	while((pos = haystack_lower.find(needle, pos)) != std::string::npos) {
		if(!check_left_boundary || pos == 0 || !std::isalnum(static_cast<unsigned char>(haystack_lower[pos - 1])))
			return true;
		++pos;
	}
	return false;
}

std::string ReadRuleText(const nlohmann::json& obj) {
	for(const char* key : { "rule_text", "summary", "description" }) {
		if(auto v = ReadJsonStringField(obj, key); !v.empty())
			return v;
	}
	return {};
}

std::vector<std::string> ReadMatchTerms(const nlohmann::json& obj) {
	std::vector<std::string> terms;
	if(!obj.is_object())
		return terms;
	if(auto it = obj.find("match_terms"); it != obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(item.is_string()) {
				auto trimmed = TrimAsciiWhitespace(item.get<std::string>());
				if(!trimmed.empty())
					terms.push_back(std::move(trimmed));
			}
		}
	}
	return terms;
}

void UpsertMechanicEntry(std::vector<PackMechanicEntry>& list, PackMechanicEntry&& entry) {
	if(entry.name.empty())
		return;
	const std::string key_name = ToLowerAscii(entry.name);
	const std::string key_kind = ToLowerAscii(entry.kind);
	for(auto& existing : list) {
		if(ToLowerAscii(existing.name) == key_name && ToLowerAscii(existing.kind) == key_kind) {
			if(!entry.rule_text.empty() && (existing.rule_text.empty() || entry.rule_text.size() >= existing.rule_text.size()))
				existing.rule_text = entry.rule_text;
			for(const auto& term : entry.match_terms) {
				const std::string tl = ToLowerAscii(term);
				const bool dup = std::any_of(existing.match_terms.begin(), existing.match_terms.end(),
					[&](const std::string& cur) { return ToLowerAscii(cur) == tl; });
				if(!dup)
					existing.match_terms.push_back(term);
			}
			if(existing.value == 0 && entry.value != 0)
				existing.value = entry.value;
			if(existing.bit_mask == 0 && entry.bit_mask != 0)
				existing.bit_mask = entry.bit_mask;
			return;
		}
	}
	list.push_back(std::move(entry));
}

void ParseMechanicsJsonObject(const nlohmann::json& mech_obj,
                              const std::string& fallback_pack_key,
                              std::vector<PackMechanicEntry>& out_entries) {
	if(!mech_obj.is_object())
		return;

	std::string pack_key = fallback_pack_key;
	if(pack_key.empty()) {
		pack_key = ReadJsonStringField(mech_obj, "pack_key");
		if(pack_key.empty()) {
			const std::string cid = ReadJsonStringField(mech_obj, "creator_id");
			const std::string pid = ReadJsonStringField(mech_obj, "pack_id");
			if(!cid.empty() && !pid.empty())
				pack_key = cid + "/" + pid;
		}
	}
	if(pack_key.empty())
		return;

	if(auto it = mech_obj.find("custom_types"); it != mech_obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(!item.is_object())
				continue;
			PackMechanicEntry e;
			e.pack_key = pack_key;
			e.name = ReadJsonStringField(item, "name");
			const std::string category = ReadJsonStringField(item, "category");
			if(category == "monster_subtype")
				e.kind = "Custom Ability";
			else if(category == "spell_sub_property" || category == "trap_sub_property")
				e.kind = "Custom Subtype";
			else
				e.kind = "Custom Type";
			e.rule_text = ReadRuleText(item);
			e.match_terms = ReadMatchTerms(item);
			uint64_t val = 0;
			for(const char* k : { "setcode_int", "setcode", "value" }) {
				if(auto vit = item.find(k); vit != item.end() && ParseJsonUint64(*vit, val)) {
					e.value = static_cast<uint32_t>(val & 0xffffffffu);
					break;
				}
			}
			uint64_t mask = 0;
			for(const char* k : { "type_mask", "bit_mask" }) {
				if(auto mit = item.find(k); mit != item.end() && ParseJsonUint64(*mit, mask)) {
					e.bit_mask = mask;
					break;
				}
			}
			UpsertMechanicEntry(out_entries, std::move(e));
		}
	}

	if(auto it = mech_obj.find("custom_races"); it != mech_obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(!item.is_object())
				continue;
			PackMechanicEntry e;
			e.pack_key = pack_key;
			e.name = ReadJsonStringField(item, "name");
			e.kind = "Custom Race";
			e.rule_text = ReadRuleText(item);
			e.match_terms = ReadMatchTerms(item);
			uint64_t sys_id = 0;
			if(auto sit = item.find("system_id"); sit != item.end() && ParseJsonUint64(*sit, sys_id))
				e.value = static_cast<uint32_t>(sys_id & 0xffffffffu);
			uint64_t mask = 0;
			for(const char* k : { "value", "hex" }) {
				if(auto mit = item.find(k); mit != item.end() && ParseJsonUint64(*mit, mask)) {
					e.bit_mask = mask;
					break;
				}
			}
			if(e.bit_mask == 0) {
				uint64_t bit = 0;
				for(const char* k : { "bit", "race_bit" }) {
					if(auto bit_it = item.find(k); bit_it != item.end() && ParseJsonUint64(*bit_it, bit) && bit < 64) {
						e.bit_mask = (uint64_t{1} << bit);
						break;
					}
				}
			}
			UpsertMechanicEntry(out_entries, std::move(e));
		}
	}

	if(auto it = mech_obj.find("custom_counters"); it != mech_obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(!item.is_object())
				continue;
			PackMechanicEntry e;
			e.pack_key = pack_key;
			e.name = ReadJsonStringField(item, "name");
			e.kind = "Custom Counter";
			e.rule_text = ReadRuleText(item);
			e.match_terms = ReadMatchTerms(item);
			uint64_t val = 0;
			for(const char* k : { "value", "counter", "hex", "id", "code" }) {
				if(auto vit = item.find(k); vit != item.end() && ParseJsonUint64(*vit, val)) {
					e.value = static_cast<uint32_t>(val & 0xffffffffu);
					break;
				}
			}
			UpsertMechanicEntry(out_entries, std::move(e));
		}
	}

	if(auto it = mech_obj.find("keywords"); it != mech_obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(!item.is_object())
				continue;
			PackMechanicEntry e;
			e.pack_key = pack_key;
			e.name = ReadJsonStringField(item, "name");
			e.kind = "Custom Keyword";
			e.rule_text = ReadRuleText(item);
			e.match_terms = ReadMatchTerms(item);
			UpsertMechanicEntry(out_entries, std::move(e));
		}
	}

	if(auto it = mech_obj.find("custom_setcodes"); it != mech_obj.end() && it->is_array()) {
		for(const auto& item : *it) {
			if(!item.is_object())
				continue;
			PackMechanicEntry e;
			e.pack_key = pack_key;
			e.name = ReadJsonStringField(item, "name");
			e.kind = "Custom Setcode";
			e.rule_text = ReadRuleText(item);
			e.match_terms = ReadMatchTerms(item);
			uint64_t val = 0;
			for(const char* k : { "value", "setcode", "id", "code" }) {
				if(auto vit = item.find(k); vit != item.end() && ParseJsonUint64(*vit, val)) {
					e.value = static_cast<uint32_t>(val & 0xffffffffu);
					break;
				}
			}
			UpsertMechanicEntry(out_entries, std::move(e));
		}
	}
}

CardCreatorMeta NormalizeCreatorMeta(CardCreatorMeta meta) {
	if(meta.pack_key.empty() && !meta.creator_id.empty() && !meta.pack_id.empty())
		meta.pack_key = meta.creator_id + "/" + meta.pack_id;
	return meta;
}
} // namespace

void DataManager::RegisterPackCardMeta(uint32_t code, const CardCreatorMeta& meta) {
	if(code == 0)
		return;
	auto normalized = NormalizeCreatorMeta(meta);
	std::lock_guard<epro::mutex> lck(creator_meta_mutex);
	creator_metadata[code] = std::move(normalized);
}

void DataManager::LoadCreatorMetadataFromPackJson(const epro::path_string& pack_json_path, bool is_temporary) {
	FileStream pack_file{ pack_json_path, FileStream::in };
	if(pack_file.fail())
		return;
	nlohmann::json root;
	try {
		pack_file >> root;
	} catch(const std::exception& e) {
		ErrorLog("Failed to load pack metadata json \"{}\": {}", Utils::ToUTF8IfNeeded(pack_json_path), e.what());
		return;
	}
	if(!root.is_object())
		return;

	CardCreatorMeta base_meta;
	base_meta.creator_id = ReadJsonStringField(root, "creator_id");
	base_meta.pack_id = ReadJsonStringField(root, "pack_id");
	base_meta.pack_key = ReadJsonStringField(root, "pack_key");
	base_meta.source_url = ReadJsonStringField(root, "source_url");
	base_meta.is_temporary = is_temporary;
	base_meta = NormalizeCreatorMeta(std::move(base_meta));

	std::vector<std::pair<uint32_t, CardCreatorMeta>> parsed_entries;

	if(auto it = root.find("passcodes"); it != root.end() && it->is_array()) {
		for(const auto& item : *it) {
			uint32_t code = 0;
			if(ParseJsonPasscode(item, code))
				parsed_entries.emplace_back(code, base_meta);
		}
	}

	auto extract_entry_meta = [&](const nlohmann::json& obj, const CardCreatorMeta& fallback) {
		CardCreatorMeta m = fallback;
		auto apply_from = [&](const nlohmann::json& src) {
			if(!src.is_object())
				return;
			if(auto v = ReadJsonStringField(src, "creator_id"); !v.empty())
				m.creator_id = std::move(v);
			if(auto v = ReadJsonStringField(src, "pack_id"); !v.empty())
				m.pack_id = std::move(v);
			if(auto v = ReadJsonStringField(src, "pack_key"); !v.empty())
				m.pack_key = std::move(v);
			if(auto v = ReadJsonStringField(src, "source_url"); !v.empty())
				m.source_url = std::move(v);
		};
		apply_from(obj);
		if(auto cit = obj.find("creator"); cit != obj.end() && cit->is_object())
			apply_from(*cit);
		m.is_temporary = is_temporary;
		return NormalizeCreatorMeta(std::move(m));
	};

	if(auto it = root.find("cards"); it != root.end()) {
		if(it->is_array()) {
			for(const auto& item : *it) {
				if(!item.is_object())
					continue;
				uint32_t code = 0;
				bool has_code = false;
				for(const char* key : { "passcode", "id", "code" }) {
					if(auto cit = item.find(key); cit != item.end() && ParseJsonPasscode(*cit, code)) {
						has_code = true;
						break;
					}
				}
				if(has_code)
					parsed_entries.emplace_back(code, extract_entry_meta(item, base_meta));
			}
		} else if(it->is_object()) {
			for(auto cit = it->begin(); cit != it->end(); ++cit) {
				uint32_t code = 0;
				bool has_code = false;
				if(cit.value().is_object()) {
					for(const char* key : { "passcode", "id", "code" }) {
						if(auto kid = cit.value().find(key); kid != cit.value().end() && ParseJsonPasscode(*kid, code)) {
							has_code = true;
							break;
						}
					}
				}
				if(!has_code)
					has_code = ParseJsonPasscode(nlohmann::json(cit.key()), code);
				if(has_code)
					parsed_entries.emplace_back(code, extract_entry_meta(cit.value(), base_meta));
			}
		}
	}

	if(auto it = root.find("packs"); it != root.end() && it->is_array()) {
		for(const auto& pack_obj : *it) {
			if(!pack_obj.is_object())
				continue;
			CardCreatorMeta pmeta = extract_entry_meta(pack_obj, base_meta);
			if(auto pit = pack_obj.find("passcodes"); pit != pack_obj.end() && pit->is_array()) {
				for(const auto& item : *pit) {
					uint32_t code = 0;
					if(ParseJsonPasscode(item, code))
						parsed_entries.emplace_back(code, pmeta);
				}
			}
		}
	}

	std::string base_display_name = ReadJsonStringField(root, "display_name");
	if(base_display_name.empty())
		base_display_name = ReadJsonStringField(root, "set_title");
	if(base_display_name.empty())
		base_display_name = base_meta.pack_id;
	if(base_display_name.empty())
		base_display_name = base_meta.pack_key;

	std::vector<PackMechanicEntry> parsed_mechanics;
	if(auto mit = root.find("mechanics"); mit != root.end() && mit->is_object()) {
		ParseMechanicsJsonObject(*mit, base_meta.pack_key, parsed_mechanics);
	}
	const epro::path_string sibling_mechanics_path = Utils::GetFilePath(pack_json_path) + EPRO_TEXT("mechanics.json");
	if(Utils::FileExists(sibling_mechanics_path)) {
		FileStream mech_file{ sibling_mechanics_path, FileStream::in };
		if(!mech_file.fail()) {
			try {
				nlohmann::json mech_root;
				mech_file >> mech_root;
				ParseMechanicsJsonObject(mech_root, base_meta.pack_key, parsed_mechanics);
			} catch(const std::exception& e) {
				ErrorLog("Failed to load sibling mechanics json \"{}\": {}", Utils::ToUTF8IfNeeded(sibling_mechanics_path), e.what());
			}
		}
	}

	if(parsed_entries.empty() && parsed_mechanics.empty() && (base_meta.pack_key.empty() || base_display_name.empty()))
		return;

	std::lock_guard<epro::mutex> lck(creator_meta_mutex);
	for(auto& [code, meta] : parsed_entries) {
		auto it = creator_metadata.find(code);
		if(!is_temporary || it == creator_metadata.end() || it->second.is_temporary)
			creator_metadata[code] = std::move(meta);
	}
	if(!base_meta.pack_key.empty() && !base_display_name.empty()) {
		auto dit = pack_display_names.find(base_meta.pack_key);
		if(!is_temporary || dit == pack_display_names.end() || dit->second.is_temporary)
			pack_display_names[base_meta.pack_key] = StoredPackDisplay{ base_display_name, is_temporary };
	}
	if(!parsed_mechanics.empty()) {
		std::unordered_map<std::string, std::vector<PackMechanicEntry>> grouped;
		for(auto& entry : parsed_mechanics)
			grouped[entry.pack_key].push_back(std::move(entry));
		for(auto& [pkey, entries] : grouped) {
			auto mit = pack_mechanics.find(pkey);
			if(!is_temporary || mit == pack_mechanics.end() || mit->second.is_temporary)
				pack_mechanics[pkey] = StoredPackMechanics{ std::move(entries), is_temporary };
		}
	}
}

void DataManager::ClearTemporaryCreatorMetadata() {
	std::lock_guard<epro::mutex> lck(creator_meta_mutex);
	for(auto it = creator_metadata.begin(); it != creator_metadata.end();) {
		if(it->second.is_temporary)
			it = creator_metadata.erase(it);
		else
			++it;
	}
	for(auto it = pack_mechanics.begin(); it != pack_mechanics.end();) {
		if(it->second.is_temporary)
			it = pack_mechanics.erase(it);
		else
			++it;
	}
	for(auto it = pack_display_names.begin(); it != pack_display_names.end();) {
		if(it->second.is_temporary)
			it = pack_display_names.erase(it);
		else
			++it;
	}
}

bool DataManager::GetCardCreatorMeta(uint32_t code, CardCreatorMeta& out) const {
	if(code == 0)
		return false;
	{
		std::lock_guard<epro::mutex> lck(creator_meta_mutex);
		auto it = creator_metadata.find(code);
		if(it != creator_metadata.end()) {
			out = it->second;
			return true;
		}
	}

	auto card_it = cards.find(code);
	if(card_it == cards.end())
		return false;
	const auto& desc_w = card_it->second.GetStrings().text;
	if(desc_w.empty())
		return false;

	const std::string desc = Utils::ToUTF8IfNeeded(desc_w);
	CardCreatorMeta parsed;

	auto extract_bracket_field = [&](std::string_view tag) -> std::string {
		size_t pos = desc.find(tag);
		if(pos == std::string::npos)
			return {};
		pos += tag.size();
		const size_t end = desc.find(']', pos);
		const size_t newline = desc.find_first_of("\r\n", pos);
		if(end == std::string::npos || (newline != std::string::npos && newline < end))
			return {};
		return TrimAsciiWhitespace(std::string_view(desc).substr(pos, end - pos));
	};

	const std::string creator_field = extract_bracket_field("[Creator:");
	if(!creator_field.empty()) {
		const size_t pipe_pos = creator_field.find('|');
		if(pipe_pos != std::string::npos) {
			parsed.creator_id = TrimAsciiWhitespace(std::string_view(creator_field).substr(0, pipe_pos));
			std::string right = TrimAsciiWhitespace(std::string_view(creator_field).substr(pipe_pos + 1));
			constexpr std::string_view pack_prefix = "Pack:";
			if(right.size() >= pack_prefix.size() && right.compare(0, pack_prefix.size(), pack_prefix) == 0)
				right = TrimAsciiWhitespace(std::string_view(right).substr(pack_prefix.size()));
			parsed.pack_id = std::move(right);
		} else {
			parsed.creator_id = creator_field;
		}
	}

	parsed.source_url = extract_bracket_field("[Source:");
	parsed = NormalizeCreatorMeta(std::move(parsed));
	if(parsed.creator_id.empty() && parsed.source_url.empty())
		return false;

	out = std::move(parsed);
	return true;
}

std::vector<PackMechanicEntry> DataManager::GetCardMechanicsEntries(uint32_t code) const {
	if(code == 0)
		return {};
	const CardDataC* cd = GetCardData(code);
	if(!cd)
		return {};

	CardCreatorMeta meta;
	bool has_meta = GetCardCreatorMeta(code, meta);
	if(!has_meta && cd->IsInArtworkOffsetRange())
		has_meta = GetCardCreatorMeta(cd->alias, meta);
	if(!has_meta || meta.pack_key.empty())
		return {};

	std::vector<PackMechanicEntry> candidates;
	{
		std::lock_guard<epro::mutex> lck(creator_meta_mutex);
		auto mit = pack_mechanics.find(meta.pack_key);
		if(mit == pack_mechanics.end() || mit->second.entries.empty())
			return {};
		candidates = mit->second.entries;
	}

	auto setcodes = cd->setcodes;
	if(cd->alias) {
		if(const CardDataC* alias_cd = GetCardData(cd->alias))
			setcodes = alias_cd->setcodes;
	}

	const uint32_t tmp_code = cd->IsInArtworkOffsetRange() ? cd->alias : code;
	std::string haystack;
	haystack += Utils::ToUTF8IfNeeded(GetName(tmp_code));
	haystack.push_back('\n');
	if(tmp_code != code) {
		haystack += Utils::ToUTF8IfNeeded(GetName(code));
		haystack.push_back('\n');
	}
	haystack += Utils::ToUTF8IfNeeded(FormatType(cd->type));
	haystack.push_back(' ');
	haystack += Utils::ToUTF8IfNeeded(FormatRace(cd->race, (cd->type & TYPE_SKILL) != 0));
	haystack.push_back(' ');
	haystack += Utils::ToUTF8IfNeeded(FormatSetName(setcodes));
	haystack.push_back('\n');

	auto append_card_strings = [&](uint32_t target_code) {
		auto csit = cards.find(target_code);
		if(csit == cards.end())
			return;
		const auto& cs = csit->second.GetStrings();
		if(!cs.text.empty()) {
			haystack += Utils::ToUTF8IfNeeded(cs.text);
			haystack.push_back('\n');
		}
		for(size_t i = 0; i < std::size(cs.desc); ++i) {
			if(!cs.desc[i].empty()) {
				haystack += Utils::ToUTF8IfNeeded(cs.desc[i]);
				haystack.push_back('\n');
			}
		}
	};
	append_card_strings(code);
	if(tmp_code != code)
		append_card_strings(tmp_code);

	const std::string haystack_lower = ToLowerAscii(haystack);

	std::vector<PackMechanicEntry> matched;
	std::unordered_map<std::string, size_t> seen_names;
	for(const auto& entry : candidates) {
		bool is_match = false;

		if(entry.value != 0 &&
		   (entry.kind == "Custom Ability" || entry.kind == "Custom Subtype" ||
		    entry.kind == "Custom Type" || entry.kind == "Custom Setcode")) {
			const uint16_t settype = static_cast<uint16_t>(entry.value & 0xfffu);
			const uint16_t setsubtype = static_cast<uint16_t>(entry.value & 0xf000u);
			for(uint16_t sc : setcodes) {
				if(!sc)
					break;
				if((sc & 0xfffu) == settype && (sc & 0xf000u & setsubtype) == setsubtype) {
					is_match = true;
					break;
				}
			}
		}

		if(!is_match && entry.kind == "Custom Race" && entry.bit_mask != 0) {
			if((cd->race & entry.bit_mask) != 0)
				is_match = true;
		}

		if(!is_match && !entry.name.empty()) {
			if(ContainsTermCaseInsensitive(haystack_lower, entry.name))
				is_match = true;
		}

		if(!is_match) {
			for(const auto& term : entry.match_terms) {
				if(ContainsTermCaseInsensitive(haystack_lower, term)) {
					is_match = true;
					break;
				}
			}
		}

		if(!is_match)
			continue;

		const std::string name_key = ToLowerAscii(entry.name);
		auto sit = seen_names.find(name_key);
		if(sit == seen_names.end()) {
			seen_names.emplace(name_key, matched.size());
			matched.push_back(entry);
		} else {
			auto& prev = matched[sit->second];
			if(prev.rule_text.empty() && !entry.rule_text.empty())
				prev = entry;
		}
	}
	return matched;
}

std::vector<std::string> DataManager::DetectDeckCustomPacks(const std::vector<uint32_t>& codes) const {
	std::vector<std::string> packs;
	std::unordered_set<std::string> seen;

	for(uint32_t code : codes) {
		if(code == 0)
			continue;
		CardCreatorMeta meta;
		bool has_meta = GetCardCreatorMeta(code, meta);
		if(!has_meta) {
			if(const CardDataC* cd = GetCardData(code); cd && cd->IsInArtworkOffsetRange())
				has_meta = GetCardCreatorMeta(cd->alias, meta);
		}

		if(has_meta) {
			std::string label;
			if(!meta.pack_key.empty()) {
				std::lock_guard<epro::mutex> lck(creator_meta_mutex);
				auto dit = pack_display_names.find(meta.pack_key);
				if(dit != pack_display_names.end() && !dit->second.display_name.empty())
					label = dit->second.display_name;
			}
			if(label.empty()) {
				if(!meta.pack_id.empty())
					label = meta.pack_id;
				else if(!meta.pack_key.empty())
					label = meta.pack_key;
				else if(!meta.creator_id.empty())
					label = meta.creator_id;
				else
					label = "Custom Pack";
			}
			if(seen.insert(label).second)
				packs.push_back(std::move(label));
		} else if(code >= 990000000u) {
			static constexpr const char* kUnknown = "Unknown Custom Cards";
			if(seen.insert(kUnknown).second)
				packs.emplace_back(kUnknown);
		}
	}
	return packs;
}

}
