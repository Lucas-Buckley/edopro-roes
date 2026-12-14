#include "match_trust_ui.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <mutex>
#include <random>
#include <set>
#include <thread>
#include <unordered_set>

#include <IrrlichtDevice.h>
#include <IEventReceiver.h>
#include <IGUIButton.h>
#include <IGUIEditBox.h>
#include <IGUIEnvironment.h>
#include <IGUIStaticText.h>
#include <IGUIWindow.h>
#include <nlohmann/json.hpp>

#include "CGUICustomText/CGUICustomText.h"
#include "bufferio.h"
#include "data_manager.h"
#include "file_stream.h"
#include "fmt.h"
#include "game.h"
#include "image_manager.h"
#include "logging.h"
#include "menu_handler.h"
#include "studio_bridge.h"
#include "utils.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace ygo {

namespace {

struct IncomingSyncItem {
	std::string match_id;
	std::string sender_name;
	std::string json_payload;
};

struct StageTask {
	std::string match_id;
	std::string opponent_name;
	std::string pack_key;
	std::string pack_name;
	std::string creator_id;
	std::string source_url;
	bool allow_untrusted{false};
	bool trust_creator_first{false};
};

struct StageOutcome {
	bool ok{false};
	std::string match_id;
	std::string opponent_name;
	std::string pack_key;
	std::string pack_name;
	std::string creator_id;
	std::string source_url;
	std::string error_json;
};

std::mutex g_state_mutex;
std::string g_active_match_id;
std::atomic<bool> g_has_active_match_temp_packs{false};
std::atomic<bool> g_pending_match_cleanup{false};
std::atomic<bool> g_is_lan_or_direct_room{false};
std::atomic<bool> g_opponent_studio_capable{false};
std::string g_pending_cleanup_match_id;

std::deque<IncomingSyncItem> g_incoming_sync_queue;
std::set<std::string> g_processed_sync_keys;

std::mutex g_worker_mutex;
std::condition_variable g_worker_cv;
std::deque<StageTask> g_worker_tasks;
std::deque<StageOutcome> g_stage_outcomes;
std::thread g_worker_thread;
bool g_worker_stop{false};
bool g_worker_running{false};

// Main-thread GUI & resource state
irr::gui::IGUIWindow* g_wTrustPrompt = nullptr;
irr::gui::IGUIStaticText* g_stTrustMessage = nullptr;
irr::gui::IGUIStaticText* g_stTrustDetails = nullptr;
irr::gui::IGUIButton* g_btnTrustAllowOnce = nullptr;
irr::gui::IGUIButton* g_btnTrustAlways = nullptr;
irr::gui::IGUIButton* g_btnTrustDecline = nullptr;
std::deque<TrustPromptRequest> g_pending_prompts;
TrustPromptRequest g_active_prompt;
bool g_has_active_prompt{false};

std::set<epro::path_string> g_loaded_match_pack_dirs;
std::vector<epro::path_string> g_active_match_script_dirs;
std::vector<epro::path_string> g_active_match_pic_dirs;

epro::path_string g_active_replay_path;
std::vector<epro::path_string> g_active_replay_script_dirs;
std::vector<epro::path_string> g_active_replay_pic_dirs;

std::string TrimAscii(std::string_view sv) {
	size_t start = 0;
	while(start < sv.size() && (sv[start] == ' ' || sv[start] == '\t' || sv[start] == '\r' || sv[start] == '\n'))
		++start;
	size_t end = sv.size();
	while(end > start && (sv[end - 1] == ' ' || sv[end - 1] == '\t' || sv[end - 1] == '\r' || sv[end - 1] == '\n'))
		--end;
	return std::string(sv.substr(start, end - start));
}

std::string ResolvePythonParent(const std::string& studio_root) {
	if(studio_root.empty())
		return {};
	std::string trimmed = studio_root;
	while(trimmed.size() > 1 && (trimmed.back() == '/' || trimmed.back() == '\\'))
		trimmed.pop_back();
	const size_t pos = trimmed.find_last_of("/\\");
	if(pos == std::string::npos)
		return ".";
	if(pos == 0)
		return "/";
	return trimmed.substr(0, pos);
}

#ifdef _WIN32
std::wstring Utf8ToWide(const std::string& utf8) {
	if(utf8.empty())
		return {};
	const int needed = MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), nullptr, 0);
	if(needed <= 0)
		return {};
	std::wstring wide(static_cast<size_t>(needed), L'\0');
	MultiByteToWideChar(CP_UTF8, 0, utf8.data(), static_cast<int>(utf8.size()), wide.data(), needed);
	return wide;
}

std::wstring QuoteWinArg(const std::wstring& arg) {
	if(arg.empty())
		return L"\"\"";
	if(arg.find_first_of(L" \t\n\v\"") == std::wstring::npos)
		return arg;
	std::wstring quoted;
	quoted.push_back(L'"');
	for(size_t i = 0; i < arg.size(); ++i) {
		size_t backslashes = 0;
		while(i < arg.size() && arg[i] == L'\\') {
			++backslashes;
			++i;
		}
		if(i == arg.size()) {
			quoted.append(backslashes * 2, L'\\');
			break;
		}
		if(arg[i] == L'"') {
			quoted.append(backslashes * 2 + 1, L'\\');
			quoted.push_back(L'"');
		} else {
			quoted.append(backslashes, L'\\');
			quoted.push_back(arg[i]);
		}
	}
	quoted.push_back(L'"');
	return quoted;
}

std::vector<wchar_t> BuildWindowsEnvBlock(const std::string& python_parent) {
	std::vector<std::wstring> entries;
	LPWCH raw_env = GetEnvironmentStringsW();
	bool set_pythonpath = false;
	bool set_unbuffered = false;
	const std::wstring wide_parent = Utf8ToWide(python_parent);

	if(raw_env) {
		const wchar_t* cur = raw_env;
		while(*cur != L'\0') {
			std::wstring entry(cur);
			cur += entry.size() + 1;
			const size_t eq = entry.find(L'=');
			if(eq != std::wstring::npos && eq > 0) {
				std::wstring key = entry.substr(0, eq);
				if(_wcsicmp(key.c_str(), L"PYTHONPATH") == 0 && !wide_parent.empty()) {
					std::wstring val = entry.substr(eq + 1);
					entry = L"PYTHONPATH=" + wide_parent + (val.empty() ? L"" : L";" + val);
					set_pythonpath = true;
				} else if(_wcsicmp(key.c_str(), L"PYTHONUNBUFFERED") == 0) {
					entry = L"PYTHONUNBUFFERED=1";
					set_unbuffered = true;
				}
			}
			entries.push_back(std::move(entry));
		}
		FreeEnvironmentStringsW(raw_env);
	}
	if(!set_pythonpath && !wide_parent.empty())
		entries.push_back(L"PYTHONPATH=" + wide_parent);
	if(!set_unbuffered)
		entries.push_back(L"PYTHONUNBUFFERED=1");

	std::vector<wchar_t> block;
	for(const auto& e : entries) {
		block.insert(block.end(), e.begin(), e.end());
		block.push_back(L'\0');
	}
	block.push_back(L'\0');
	return block;
}
#endif

bool RunStudioCliJson(const std::vector<std::string>& args, nlohmann::json* out_json = nullptr, int timeout_ms = 30000) {
	const std::string studio_root = StudioBridge::FindStudioRoot();
	if(studio_root.empty())
		return false;
	const std::string python_parent = ResolvePythonParent(studio_root);
	const std::string python_exe = StudioBridge::FindPythonExecutable();

	std::vector<std::string> full_args;
	full_args.reserve(args.size() + 5);
	full_args.push_back(python_exe);
	full_args.push_back("-m");
	full_args.push_back("studio.cli");
	full_args.push_back("--profile");
	full_args.push_back(".");
	full_args.insert(full_args.end(), args.begin(), args.end());

	std::string stdout_text;

#ifdef _WIN32
	SECURITY_ATTRIBUTES sa{};
	sa.nLength = sizeof(sa);
	sa.bInheritHandle = TRUE;
	HANDLE stdout_read = nullptr;
	HANDLE stdout_write = nullptr;
	if(!CreatePipe(&stdout_read, &stdout_write, &sa, 0))
		return false;
	SetHandleInformation(stdout_read, HANDLE_FLAG_INHERIT, 0);

	std::wstring cmdline;
	for(size_t i = 0; i < full_args.size(); ++i) {
		if(i > 0)
			cmdline.push_back(L' ');
		cmdline += QuoteWinArg(Utf8ToWide(full_args[i]));
	}
	auto env_block = BuildWindowsEnvBlock(python_parent);

	STARTUPINFOW si{};
	si.cb = sizeof(si);
	si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
	si.wShowWindow = SW_HIDE;
	si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
	si.hStdOutput = stdout_write;
	si.hStdError = stdout_write;

	PROCESS_INFORMATION pi{};
	const BOOL created = CreateProcessW(
		nullptr, cmdline.data(), nullptr, nullptr, TRUE,
		CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT, env_block.data(), nullptr, &si, &pi);
	CloseHandle(stdout_write);
	if(!created) {
		CloseHandle(stdout_read);
		return false;
	}
	CloseHandle(pi.hThread);

	const ULONGLONG start_tick = GetTickCount64();
	char buf[2048];
	while(true) {
		DWORD avail = 0;
		bool drained = false;
		while(PeekNamedPipe(stdout_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
			DWORD read_bytes = 0;
			const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
			if(ReadFile(stdout_read, buf, to_read, &read_bytes, nullptr) && read_bytes > 0) {
				stdout_text.append(buf, read_bytes);
				drained = true;
			} else {
				break;
			}
		}
		if(WaitForSingleObject(pi.hProcess, drained ? 0 : 15) == WAIT_OBJECT_0) {
			while(PeekNamedPipe(stdout_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
				DWORD read_bytes = 0;
				const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
				if(!ReadFile(stdout_read, buf, to_read, &read_bytes, nullptr) || read_bytes == 0)
					break;
				stdout_text.append(buf, read_bytes);
			}
			break;
		}
		if(timeout_ms > 0 && (GetTickCount64() - start_tick) >= static_cast<ULONGLONG>(timeout_ms)) {
			TerminateProcess(pi.hProcess, 1);
			WaitForSingleObject(pi.hProcess, 1000);
			break;
		}
	}
	CloseHandle(pi.hProcess);
	CloseHandle(stdout_read);
#else
	int pipefd[2] = { -1, -1 };
	if(pipe(pipefd) != 0)
		return false;
	fcntl(pipefd[0], F_SETFD, fcntl(pipefd[0], F_GETFD) | FD_CLOEXEC);

	std::string py_path = python_parent;
	if(const char* existing = std::getenv("PYTHONPATH"); existing && existing[0] != '\0')
		py_path += std::string(":") + existing;

	const pid_t pid = fork();
	if(pid < 0) {
		close(pipefd[0]);
		close(pipefd[1]);
		return false;
	}
	if(pid == 0) {
		const int devnull = open("/dev/null", O_RDONLY);
		if(devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			close(devnull);
		}
		dup2(pipefd[1], STDOUT_FILENO);
		dup2(pipefd[1], STDERR_FILENO);
		close(pipefd[0]);
		close(pipefd[1]);
		if(!py_path.empty())
			setenv("PYTHONPATH", py_path.c_str(), 1);
		setenv("PYTHONUNBUFFERED", "1", 1);

		std::vector<char*> c_args;
		c_args.reserve(full_args.size() + 1);
		for(auto& a : full_args)
			c_args.push_back(a.data());
		c_args.push_back(nullptr);
		execvp(python_exe.c_str(), c_args.data());
		_exit(127);
	}

	close(pipefd[1]);
	const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
	char buf[2048];
	while(true) {
		const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now()).count();
		if(remaining <= 0) {
			kill(pid, SIGKILL);
			break;
		}
		struct pollfd pfd {};
		pfd.fd = pipefd[0];
		pfd.events = POLLIN;
		const int pr = poll(&pfd, 1, static_cast<int>(remaining));
		if(pr < 0) {
			if(errno == EINTR)
				continue;
			break;
		}
		if(pr == 0) {
			kill(pid, SIGKILL);
			break;
		}
		const ssize_t n = read(pipefd[0], buf, sizeof(buf));
		if(n > 0) {
			stdout_text.append(buf, static_cast<size_t>(n));
		} else if(n == 0 || (n < 0 && errno != EINTR && errno != EAGAIN)) {
			break;
		}
	}
	close(pipefd[0]);
	int status = 0;
	while(waitpid(pid, &status, 0) < 0) {
		if(errno != EINTR)
			break;
	}
#endif

	if(stdout_text.empty())
		return false;
	const size_t first_brace = stdout_text.find('{');
	const size_t last_brace = stdout_text.rfind('}');
	if(first_brace == std::string::npos || last_brace == std::string::npos || last_brace < first_brace)
		return false;
	try {
		auto parsed = nlohmann::json::parse(stdout_text.substr(first_brace, last_brace - first_brace + 1));
		if(!parsed.is_object())
			return false;
		if(out_json)
			*out_json = parsed;
		return parsed.value("ok", false);
	} catch(const std::exception&) {
		return false;
	}
}

bool HasLocalPackSubscription(const std::string& pack_key) {
	if(pack_key.empty())
		return false;

	FileStream state_file{ EPRO_TEXT("./config/edopro_studio.json"), FileStream::in };
	if(!state_file.fail()) {
		try {
			nlohmann::json root;
			state_file >> root;
			if(root.is_object()) {
				auto it = root.find("subscriptions");
				if(it != root.end() && it->is_object() && it->contains(pack_key))
					return true;
			}
		} catch(const std::exception&) {}
	}

	std::string dir_name = pack_key;
	std::replace(dir_name.begin(), dir_name.end(), '/', '_');
	if(const size_t slash = pack_key.find('/'); slash != std::string::npos) {
		dir_name = pack_key.substr(0, slash) + "__" + pack_key.substr(slash + 1);
	}
	const auto pack_json_path = epro::format(EPRO_TEXT("./repositories/packs/{}/pack.json"), Utils::ToPathString(dir_name));
	return Utils::FileExists(pack_json_path);
}

std::string GenerateMatchId() {
	const auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
		std::chrono::system_clock::now().time_since_epoch()).count();
	static std::mt19937_64 rng{ std::random_device{}() };
	const uint32_t suffix = static_cast<uint32_t>(rng() & 0xffffffffULL);
	return epro::format("match_{:x}_{:08x}", static_cast<uint64_t>(now_ms), suffix);
}

void RemoveTrackedDirs(std::vector<epro::path_string>& target, const std::vector<epro::path_string>& tracked) {
	if(tracked.empty())
		return;
	for(const auto& dir : tracked) {
		target.erase(std::remove(target.begin(), target.end(), dir), target.end());
	}
}

void CollectNumericPicCodes(const epro::path_string& pic_dir, std::vector<uint32_t>& out_codes) {
	if(!Utils::DirectoryExists(pic_dir))
		return;
	for(const auto& file : Utils::FindFiles(pic_dir, { EPRO_TEXT("png"), EPRO_TEXT("jpg") }, 0)) {
		const std::string stem = Utils::ToUTF8IfNeeded(Utils::GetFileName(file, false));
		if(stem.empty())
			continue;
		bool all_digits = std::all_of(stem.begin(), stem.end(), [](unsigned char c) { return c >= '0' && c <= '9'; });
		if(!all_digits)
			continue;
		try {
			const unsigned long val = std::stoul(stem);
			if(val > 0 && val <= UINT32_MAX)
				out_codes.push_back(static_cast<uint32_t>(val));
		} catch(...) {}
	}
}

void InsertUniqueFront(std::vector<epro::path_string>& dest, std::vector<epro::path_string>& tracked, const epro::path_string& dir) {
	const epro::path_string normalized = Utils::NormalizePath(dir);
	if(normalized.empty())
		return;
	if(std::find(dest.begin(), dest.end(), normalized) == dest.end()) {
		dest.insert(dest.begin(), normalized);
		tracked.push_back(normalized);
	}
}

void LoadPackDirIntoGame(const epro::path_string& pack_dir,
                         std::vector<epro::path_string>& tracked_scripts,
                         std::vector<epro::path_string>& tracked_pics,
                         std::vector<uint32_t>& invalidated_codes) {
	if(!Utils::DirectoryExists(pack_dir))
		return;

	for(const auto& cdb : Utils::FindFiles(pack_dir, { EPRO_TEXT("cdb") }, 2)) {
		gDataManager->LoadDB(pack_dir + cdb);
	}
	if(Utils::FileExists(pack_dir + EPRO_TEXT("strings.conf")))
		gDataManager->LoadStrings(pack_dir + EPRO_TEXT("strings.conf"));
	for(const auto& conf : Utils::FindFiles(pack_dir, { EPRO_TEXT("conf") }, 2)) {
		if(Utils::GetFileName(conf, true) == EPRO_TEXT("strings.conf"))
			gDataManager->LoadStrings(pack_dir + conf);
	}

	const epro::path_string pack_json = pack_dir + EPRO_TEXT("pack.json");
	if(Utils::FileExists(pack_json))
		gDataManager->LoadCreatorMetadataFromPackJson(pack_json, true);

	const epro::path_string script_dir = Utils::NormalizePath(pack_dir + EPRO_TEXT("script"));
	if(Utils::DirectoryExists(script_dir)) {
		for(const auto& sub : Utils::FindSubfolders(script_dir, 2))
			InsertUniqueFront(mainGame->script_dirs, tracked_scripts, sub);
		InsertUniqueFront(mainGame->script_dirs, tracked_scripts, script_dir);
	}

	const epro::path_string pic_dir = Utils::NormalizePath(pack_dir + EPRO_TEXT("pics"));
	if(Utils::DirectoryExists(pic_dir)) {
		CollectNumericPicCodes(pic_dir, invalidated_codes);
		InsertUniqueFront(mainGame->pic_dirs, tracked_pics, pic_dir);
	}
}

void LoadStagedMatchTempPacksOnMainThread(const std::string& match_id) {
	if(match_id.empty() || !mainGame || !gDataManager)
		return;

	const epro::path_string match_dir = epro::format(EPRO_TEXT("./cache/match_temp/{}/"), Utils::ToPathString(match_id));
	if(!Utils::DirectoryExists(match_dir))
		return;

	std::vector<uint32_t> invalidated_codes;
	bool loaded_any = false;

	mainGame->imageManager.ClearCachedTextures();

	for(const auto& pdir : Utils::FindSubfolders(match_dir, 1, true)) {
		const epro::path_string base = Utils::GetFileName(pdir.substr(0, pdir.size() > 1 ? pdir.size() - 1 : pdir.size()), true);
		if(!base.empty() && base[0] == EPRO_TEXT('.'))
			continue;
		if(g_loaded_match_pack_dirs.find(pdir) != g_loaded_match_pack_dirs.end())
			continue;
		g_loaded_match_pack_dirs.insert(pdir);
		LoadPackDirIntoGame(pdir, g_active_match_script_dirs, g_active_match_pic_dirs, invalidated_codes);
		loaded_any = true;
	}

	if(!invalidated_codes.empty())
		mainGame->imageManager.InvalidateCardTextures(invalidated_codes);

	if(loaded_any) {
		g_has_active_match_temp_packs.store(true, std::memory_order_release);
		if(mainGame->showingcard)
			mainGame->ShowCardInfo(mainGame->showingcard, true);
	}
}

void WorkerLoop() {
	while(true) {
		StageTask task;
		{
			std::unique_lock<std::mutex> lock(g_worker_mutex);
			g_worker_cv.wait(lock, []() { return g_worker_stop || !g_worker_tasks.empty(); });
			if(g_worker_stop && g_worker_tasks.empty())
				return;
			task = std::move(g_worker_tasks.front());
			g_worker_tasks.pop_front();
		}

		if(!gStudioBridge)
			continue;

		if(task.trust_creator_first && !task.creator_id.empty()) {
			nlohmann::json trust_out;
			std::vector<std::string> trust_args = {
				"trust", "add", task.creator_id,
				"--display-name", task.opponent_name.empty() ? task.creator_id : task.opponent_name,
				"--json"
			};
			RunStudioCliJson(trust_args, &trust_out, 30000);
		}

		std::string err_json;
		const bool ok = gStudioBridge->StageMatchTempPack(
			task.source_url,
			task.match_id,
			task.allow_untrusted,
			err_json);

		StageOutcome outcome;
		outcome.ok = ok;
		outcome.match_id = task.match_id;
		outcome.opponent_name = task.opponent_name;
		outcome.pack_key = task.pack_key;
		outcome.pack_name = task.pack_name;
		outcome.creator_id = task.creator_id;
		outcome.source_url = task.source_url;
		outcome.error_json = std::move(err_json);

		std::lock_guard<std::mutex> lock(g_worker_mutex);
		g_stage_outcomes.push_back(std::move(outcome));
	}
}

void EnsureWorkerStarted() {
	std::lock_guard<std::mutex> lock(g_worker_mutex);
	if(g_worker_running)
		return;
	g_worker_stop = false;
	g_worker_running = true;
	g_worker_thread = std::thread(WorkerLoop);
}

void EnqueueStageTask(StageTask task) {
	EnsureWorkerStarted();
	{
		std::lock_guard<std::mutex> lock(g_worker_mutex);
		g_worker_tasks.push_back(std::move(task));
	}
	g_worker_cv.notify_one();
}

void EnsureTrustWindowCreated() {
	if(g_wTrustPrompt || !mainGame || !mainGame->env)
		return;
	auto* env = mainGame->env;
	g_wTrustPrompt = env->addWindow(mainGame->ResizeWinFromCenter(0, 0, 500, 240, 0, 0), false, L"Custom Cards Trust Check");
	g_wTrustPrompt->getCloseButton()->setVisible(false);
	g_wTrustPrompt->setVisible(false);

	auto st_msg = irr::gui::CGUICustomText::addCustomText(L"", false, env, g_wTrustPrompt, -1, mainGame->Scale(16, 34, 484, 150));
	st_msg->setWordWrap(true);
	g_stTrustMessage = st_msg;

	auto st_details = irr::gui::CGUICustomText::addCustomText(L"", false, env, g_wTrustPrompt, -1, mainGame->Scale(16, 152, 484, 184));
	st_details->setWordWrap(true);
	st_details->setOverrideColor(irr::video::SColor(255, 180, 220, 255));
	g_stTrustDetails = st_details;

	g_btnTrustAllowOnce = env->addButton(mainGame->Scale(16, 194, 198, 226), g_wTrustPrompt, BUTTON_TRUST_ALLOW_ONCE, L"Allow for this match only");
	g_btnTrustAlways = env->addButton(mainGame->Scale(208, 194, 344, 226), g_wTrustPrompt, BUTTON_TRUST_ALWAYS, L"Always trust");
	g_btnTrustDecline = env->addButton(mainGame->Scale(354, 194, 484, 226), g_wTrustPrompt, BUTTON_TRUST_DECLINE, L"Decline");
}

void ShowNextQueuedPromptIfAny() {
	if(g_has_active_prompt || g_pending_prompts.empty())
		return;
	TrustPromptRequest next = std::move(g_pending_prompts.front());
	g_pending_prompts.pop_front();
	MatchTrustUI::ShowPrompt(next);
}

void HideTrustWindow() {
	if(g_wTrustPrompt)
		g_wTrustPrompt->setVisible(false);
	g_has_active_prompt = false;
}

} // namespace

void MatchTrustUI::BeginMatchSession() {
	std::string old_match_id;
	{
		std::lock_guard<std::mutex> lock(g_state_mutex);
		if(!g_active_match_id.empty()) {
			old_match_id = g_active_match_id;
			g_pending_cleanup_match_id = old_match_id;
			g_pending_match_cleanup.store(true, std::memory_order_release);
		}
		g_active_match_id = GenerateMatchId();
		g_has_active_match_temp_packs.store(false, std::memory_order_release);
		g_opponent_studio_capable.store(false, std::memory_order_release);
		g_incoming_sync_queue.clear();
		g_processed_sync_keys.clear();
	}
}

void MatchTrustUI::SetRoomIsLanOrDirect(bool is_lan_or_direct) {
	g_is_lan_or_direct_room.store(is_lan_or_direct, std::memory_order_release);
}

bool MatchTrustUI::IsRoomLanOrDirect() {
	return g_is_lan_or_direct_room.load(std::memory_order_acquire);
}

bool MatchTrustUI::IsOpponentStudioCapable() {
	return g_opponent_studio_capable.load(std::memory_order_acquire);
}

void MatchTrustUI::ResetOpponentCapability() {
	g_opponent_studio_capable.store(false, std::memory_order_release);
}

bool MatchTrustUI::CheckCustomDeckReadyAllowed(std::string& out_block_reason, bool& out_is_lan_override_possible) {
	out_block_reason.clear();
	out_is_lan_override_possible = false;

	if(!mainGame || !gDataManager)
		return true;

	const auto& deck = mainGame->deckBuilder.GetCurrentDeck();
	std::vector<uint32_t> codes;
	codes.reserve(deck.main.size() + deck.extra.size() + deck.side.size());
	for(const auto* c : deck.main)
		if(c) codes.push_back(c->code);
	for(const auto* c : deck.extra)
		if(c) codes.push_back(c->code);
	for(const auto* c : deck.side)
		if(c) codes.push_back(c->code);

	const std::vector<std::string> custom_packs = gDataManager->DetectDeckCustomPacks(codes);
	if(custom_packs.empty())
		return true;

	std::string pack_list;
	for(size_t i = 0; i < custom_packs.size(); ++i) {
		if(i > 0)
			pack_list += ", ";
		pack_list += custom_packs[i];
	}

	if(!g_is_lan_or_direct_room.load(std::memory_order_acquire)) {
		out_is_lan_override_possible = false;
		out_block_reason = "This deck uses custom cards (" + pack_list +
			"), which can't be played on standard public servers. Switch decks or Host a Room for Friends in Custom Card Studio.";
		return false;
	}

	if(!g_opponent_studio_capable.load(std::memory_order_acquire)) {
		const bool override_allowed = gStudioBridge && gStudioBridge->IsVanillaLanOverrideAllowed();
		if(!override_allowed) {
			out_is_lan_override_possible = true;
			out_block_reason = "Your opponent doesn't appear to have EDOPro Custom Studio. Playing custom cards (" +
				pack_list + ") against a vanilla client causes missing-card errors.";
			return false;
		}
	}

	return true;
}

std::string MatchTrustUI::GetActiveMatchId() {
	std::lock_guard<std::mutex> lock(g_state_mutex);
	return g_active_match_id;
}

bool MatchTrustUI::HasActiveMatchTempPacks() {
	return g_has_active_match_temp_packs.load(std::memory_order_acquire);
}

void MatchTrustUI::RequestMatchCleanup() {
	std::lock_guard<std::mutex> lock(g_state_mutex);
	if(!g_active_match_id.empty())
		g_pending_cleanup_match_id = g_active_match_id;
	g_active_match_id.clear();
	g_has_active_match_temp_packs.store(false, std::memory_order_release);
	g_opponent_studio_capable.store(false, std::memory_order_release);
	g_incoming_sync_queue.clear();
	g_processed_sync_keys.clear();
	g_pending_match_cleanup.store(true, std::memory_order_release);
}

void MatchTrustUI::CleanupMatchSession() {
	std::string match_to_purge;
	{
		std::lock_guard<std::mutex> lock(g_state_mutex);
		if(!g_pending_cleanup_match_id.empty()) {
			match_to_purge = std::move(g_pending_cleanup_match_id);
			g_pending_cleanup_match_id.clear();
		} else if(!g_active_match_id.empty()) {
			match_to_purge = std::move(g_active_match_id);
			g_active_match_id.clear();
		}
		g_has_active_match_temp_packs.store(false, std::memory_order_release);
		g_opponent_studio_capable.store(false, std::memory_order_release);
		g_incoming_sync_queue.clear();
		g_processed_sync_keys.clear();
		g_pending_match_cleanup.store(false, std::memory_order_release);
	}

	g_pending_prompts.clear();
	HideTrustWindow();

	if(mainGame) {
		if(!g_active_match_pic_dirs.empty() || !g_active_match_script_dirs.empty()) {
			mainGame->imageManager.ClearCachedTextures();
			std::vector<uint32_t> codes;
			for(const auto& pdir : g_active_match_pic_dirs)
				CollectNumericPicCodes(pdir, codes);
			RemoveTrackedDirs(mainGame->pic_dirs, g_active_match_pic_dirs);
			RemoveTrackedDirs(mainGame->script_dirs, g_active_match_script_dirs);
			if(!codes.empty())
				mainGame->imageManager.InvalidateCardTextures(codes);
		}
		if(mainGame->showingcard)
			mainGame->ShowCardInfo(mainGame->showingcard, true);
	}
	g_active_match_pic_dirs.clear();
	g_active_match_script_dirs.clear();
	g_loaded_match_pack_dirs.clear();

	if(gDataManager)
		gDataManager->ClearTemporaryCreatorMetadata();

	if(gStudioBridge && !match_to_purge.empty())
		gStudioBridge->PurgeMatchTemp(match_to_purge);
}

std::vector<std::string> MatchTrustUI::BuildOutboundSyncMessages() {
	std::vector<std::string> messages;
	messages.emplace_back(STUDIO_CAP_MSG);
	std::unordered_set<std::string> seen_keys;

	auto append_entry = [&](const std::string& pkey, const std::string& cid, const std::string& pname, const std::string& src) {
		if(src.empty())
			return;
		if(!pkey.empty() && !seen_keys.insert(pkey).second)
			return;

		nlohmann::json obj = nlohmann::json::object();
		if(!pkey.empty())
			obj["pack_key"] = pkey;
		if(!cid.empty())
			obj["creator_id"] = cid;
		if(!pname.empty())
			obj["pack_name"] = pname.size() > 48 ? pname.substr(0, 48) : pname;
		obj["source"] = src;

		std::string msg = std::string(PACK_SYNC_PREFIX) + obj.dump() + "]";
		if(msg.size() > 250 && obj.contains("pack_name")) {
			obj.erase("pack_name");
			msg = std::string(PACK_SYNC_PREFIX) + obj.dump() + "]";
		}
		if(msg.size() > 250 && obj.contains("creator_id")) {
			obj.erase("creator_id");
			msg = std::string(PACK_SYNC_PREFIX) + obj.dump() + "]";
		}
		if(msg.size() <= 255)
			messages.push_back(std::move(msg));
	};

	{
		FileStream state_file{ EPRO_TEXT("./config/edopro_studio.json"), FileStream::in };
		if(!state_file.fail()) {
			try {
				nlohmann::json root;
				state_file >> root;
				auto it = root.find("subscriptions");
				if(it != root.end() && it->is_object()) {
					for(auto kv = it->begin(); kv != it->end(); ++kv) {
						if(!kv.value().is_object())
							continue;
						const std::string pkey = kv.key();
						const std::string cid = kv.value().value("creator_id", std::string{});
						const std::string pname = kv.value().value("display_name", std::string{});
						std::string src = kv.value().value("source_url", std::string{});
						if(src.empty())
							src = kv.value().value("source", std::string{});
						append_entry(pkey, cid, pname, src);
					}
				}
			} catch(const std::exception&) {}
		}
	}

	for(const auto& pdir : Utils::FindSubfolders(EPRO_TEXT("./repositories/packs/"), 1, true)) {
		const epro::path_string pj = pdir + EPRO_TEXT("pack.json");
		if(!Utils::FileExists(pj))
			continue;
		FileStream pack_file{ pj, FileStream::in };
		if(pack_file.fail())
			continue;
		try {
			nlohmann::json root;
			pack_file >> root;
			if(!root.is_object())
				continue;
			const std::string cid = root.value("creator_id", std::string{});
			const std::string pid = root.value("pack_id", std::string{});
			std::string pkey = root.value("pack_key", std::string{});
			if(pkey.empty() && !cid.empty() && !pid.empty())
				pkey = cid + "/" + pid;
			const std::string pname = root.value("display_name", std::string{});
			const std::string src = root.value("source_url", std::string{});
			append_entry(pkey, cid, pname, src);
		} catch(const std::exception&) {}
	}

	return messages;
}

bool MatchTrustUI::TryInterceptChatMessage(const std::string& sender_utf8, const std::string& msg_utf8, bool is_from_opponent) {
	const std::string trimmed = TrimAscii(msg_utf8);
	if(trimmed == STUDIO_CAP_MSG) {
		if(is_from_opponent)
			g_opponent_studio_capable.store(true, std::memory_order_release);
		return true;
	}
	const size_t prefix_len = std::strlen(PACK_SYNC_PREFIX);
	if(trimmed.size() <= prefix_len + 1)
		return false;
	if(trimmed.compare(0, prefix_len, PACK_SYNC_PREFIX) != 0)
		return false;
	if(trimmed.back() != ']')
		return false;

	const std::string json_payload = trimmed.substr(prefix_len, trimmed.size() - prefix_len - 1);
	EnqueueIncomingPackSync(sender_utf8, json_payload);
	return true;
}

void MatchTrustUI::EnqueueIncomingPackSync(const std::string& sender_utf8, const std::string& json_payload) {
	std::lock_guard<std::mutex> lock(g_state_mutex);
	if(g_active_match_id.empty())
		return;
	g_incoming_sync_queue.push_back(IncomingSyncItem{ g_active_match_id, sender_utf8, json_payload });
}

bool MatchTrustUI::LoadReplayCustomCards(const epro::path_string& replay_path) {
	CleanupReplayCustomCards();
	if(!gStudioBridge || !mainGame || !gDataManager)
		return false;

	const epro::path_string archive_path = replay_path + EPRO_TEXT(".custom_cards.tar.gz");
	if(!Utils::FileExists(archive_path))
		return false;

	std::vector<std::string> cdbs, strings, scripts, pics;
	if(!gStudioBridge->ExtractReplayCards(Utils::ToUTF8IfNeeded(replay_path), cdbs, strings, scripts, pics))
		return false;

	g_active_replay_path = replay_path;
	mainGame->imageManager.ClearCachedTextures();

	for(const auto& cdb : cdbs)
		gDataManager->LoadDB(Utils::ToPathString(cdb));
	for(const auto& str : strings)
		gDataManager->LoadStrings(Utils::ToPathString(str));

	std::set<epro::path_string> pack_roots;
	auto record_pack_root_from_sub = [&](const epro::path_string& sub) {
		epro::path_string normalized = Utils::NormalizePath(sub, false);
		epro::path_string parent = Utils::GetFilePath(normalized);
		if(!parent.empty())
			pack_roots.insert(Utils::NormalizePath(parent));
	};

	for(const auto& s : scripts) {
		const epro::path_string ps = Utils::ToPathString(s);
		InsertUniqueFront(mainGame->script_dirs, g_active_replay_script_dirs, ps);
		record_pack_root_from_sub(ps);
	}

	std::vector<uint32_t> codes;
	for(const auto& p : pics) {
		const epro::path_string ps = Utils::ToPathString(p);
		CollectNumericPicCodes(Utils::NormalizePath(ps), codes);
		InsertUniqueFront(mainGame->pic_dirs, g_active_replay_pic_dirs, ps);
		record_pack_root_from_sub(ps);
	}

	for(const auto& cdb : cdbs) {
		const epro::path_string dir = Utils::GetFilePath(Utils::ToPathString(cdb));
		if(!dir.empty())
			pack_roots.insert(Utils::NormalizePath(dir));
	}

	for(const auto& root : pack_roots) {
		const epro::path_string pj = root + EPRO_TEXT("pack.json");
		if(Utils::FileExists(pj))
			gDataManager->LoadCreatorMetadataFromPackJson(pj, true);
	}

	if(!codes.empty())
		mainGame->imageManager.InvalidateCardTextures(codes);

	return true;
}

void MatchTrustUI::CleanupReplayCustomCards() {
	const epro::path_string replay_path = std::move(g_active_replay_path);
	g_active_replay_path.clear();

	if(mainGame && (!g_active_replay_pic_dirs.empty() || !g_active_replay_script_dirs.empty())) {
		mainGame->imageManager.ClearCachedTextures();
		std::vector<uint32_t> codes;
		for(const auto& pdir : g_active_replay_pic_dirs)
			CollectNumericPicCodes(pdir, codes);
		RemoveTrackedDirs(mainGame->pic_dirs, g_active_replay_pic_dirs);
		RemoveTrackedDirs(mainGame->script_dirs, g_active_replay_script_dirs);
		if(!codes.empty())
			mainGame->imageManager.InvalidateCardTextures(codes);
	}
	g_active_replay_pic_dirs.clear();
	g_active_replay_script_dirs.clear();

	if(!replay_path.empty()) {
		if(gDataManager)
			gDataManager->ClearTemporaryCreatorMetadata();
		nlohmann::json out;
		RunStudioCliJson({ "replay", "cleanup", Utils::ToUTF8IfNeeded(replay_path), "--json" }, &out, 30000);
	}
}

void MatchTrustUI::Tick() {
	if(g_pending_match_cleanup.load(std::memory_order_acquire))
		CleanupMatchSession();

	std::deque<IncomingSyncItem> incoming;
	std::string current_match_id;
	{
		std::lock_guard<std::mutex> lock(g_state_mutex);
		current_match_id = g_active_match_id;
		incoming.swap(g_incoming_sync_queue);
	}

	const std::string local_nick = mainGame ? Utils::ToUTF8IfNeeded(mainGame->ebNickName->getText()) : std::string{};
	for(const auto& item : incoming) {
		if(item.match_id != current_match_id || current_match_id.empty())
			continue;
		nlohmann::json parsed;
		try {
			parsed = nlohmann::json::parse(item.json_payload);
		} catch(const std::exception&) {
			continue;
		}
		if(!parsed.is_object())
			continue;

		const std::string pkey = parsed.value("pack_key", std::string{});
		const std::string cid = parsed.value("creator_id", std::string{});
		const std::string pname = parsed.value("pack_name", std::string{});
		std::string src = parsed.value("source", std::string{});
		if(src.empty())
			src = parsed.value("source_url", std::string{});
		if(src.empty())
			continue;

		if(!pkey.empty() && HasLocalPackSubscription(pkey))
			continue;
		if(!local_nick.empty() && item.sender_name == local_nick && !pkey.empty())
			continue;

		const std::string dedup_key = pkey + "|" + src;
		{
			std::lock_guard<std::mutex> lock(g_state_mutex);
			if(g_active_match_id != item.match_id)
				continue;
			if(!g_processed_sync_keys.insert(dedup_key).second)
				continue;
		}

		StageTask task;
		task.match_id = item.match_id;
		task.opponent_name = item.sender_name;
		task.pack_key = pkey;
		task.pack_name = pname;
		task.creator_id = cid;
		task.source_url = src;
		task.allow_untrusted = false;
		EnqueueStageTask(std::move(task));
	}

	std::deque<StageOutcome> outcomes;
	{
		std::lock_guard<std::mutex> lock(g_worker_mutex);
		outcomes.swap(g_stage_outcomes);
	}

	for(const auto& outcome : outcomes) {
		if(outcome.match_id != GetActiveMatchId() || outcome.match_id.empty())
			continue;
		if(outcome.ok) {
			LoadStagedMatchTempPacksOnMainThread(outcome.match_id);
			continue;
		}

		nlohmann::json err;
		try {
			err = nlohmann::json::parse(outcome.error_json);
		} catch(const std::exception&) {
			err = nlohmann::json::object();
		}
		const std::string err_code = err.value("error", std::string{});
		if(err_code == "trust_required") {
			TrustPromptRequest req;
			req.opponent_name = outcome.opponent_name.empty() ? "Your opponent" : outcome.opponent_name;
			req.creator_id = err.value("creator_id", outcome.creator_id);
			req.pack_id = err.value("pack_id", std::string{});
			req.pack_key = err.value("pack_key", outcome.pack_key);
			req.pack_name = err.value("pack_name", outcome.pack_name);
			if(req.pack_name.empty())
				req.pack_name = !req.pack_key.empty() ? req.pack_key : req.pack_id;
			req.source_url = err.value("source_url", outcome.source_url);
			if(req.source_url.empty())
				req.source_url = outcome.source_url;
			req.match_id = outcome.match_id;
			req.card_count = err.value("card_count", 0);
			req.tofu_status = err.value("tofu_status", std::string{});

			if(IsPromptVisible())
				g_pending_prompts.push_back(std::move(req));
			else
				ShowPrompt(req);
		} else {
			const std::string msg = err.value("message", std::string("Unknown staging error"));
			ErrorLog("MatchTrustUI: failed to stage custom pack '{}': {}", outcome.source_url, msg);
		}
	}
}

void MatchTrustUI::OnResize() {
	if(g_wTrustPrompt && mainGame)
		mainGame->SetCentered(g_wTrustPrompt, false);
}

bool MatchTrustUI::ShowPrompt(const TrustPromptRequest& req) {
	if(!mainGame || !mainGame->env)
		return false;
	EnsureTrustWindowCreated();
	if(!g_wTrustPrompt)
		return false;

	g_active_prompt = req;
	g_has_active_prompt = true;

	const std::wstring opp_w = BufferIO::DecodeUTF8(req.opponent_name.empty() ? "Your opponent" : req.opponent_name);
	const std::wstring pack_w = BufferIO::DecodeUTF8(req.pack_name.empty() ? req.pack_key : req.pack_name);
	const std::wstring body = epro::format(
		L"{} is using custom cards you don't have yet ({}). Custom cards include scripts that run during the duel. Only allow cards from people you trust.",
		opp_w, pack_w);
	g_stTrustMessage->setText(body.data());

	const std::wstring creator_w = BufferIO::DecodeUTF8(req.creator_id);
	const std::wstring details = req.card_count > 0
		? epro::format(L"Creator: {}   |   {} card(s)", creator_w, req.card_count)
		: epro::format(L"Creator: {}", creator_w);
	g_stTrustDetails->setText(details.data());

	mainGame->SetCentered(g_wTrustPrompt, false);
	mainGame->PopupElement(g_wTrustPrompt);
	if(g_wTrustPrompt->getParent())
		g_wTrustPrompt->getParent()->bringToFront(g_wTrustPrompt);
	mainGame->env->setFocus(g_wTrustPrompt);
	return true;
}

bool MatchTrustUI::IsPromptVisible() {
	return g_has_active_prompt && g_wTrustPrompt && g_wTrustPrompt->isVisible();
}

bool MatchTrustUI::HandleEvent(const irr::SEvent& event) {
	if(!IsPromptVisible())
		return false;

	if(event.EventType == irr::EET_GUI_EVENT) {
		auto* caller = event.GUIEvent.Caller;
		const int id = caller ? caller->getID() : -1;
		if(event.GUIEvent.EventType == irr::gui::EGET_ELEMENT_CLOSED && caller == g_wTrustPrompt) {
			HideTrustWindow();
			ShowNextQueuedPromptIfAny();
			return true;
		}
		if(event.GUIEvent.EventType == irr::gui::EGET_BUTTON_CLICKED) {
			if(id == BUTTON_TRUST_ALLOW_ONCE) {
				TrustPromptRequest req = g_active_prompt;
				HideTrustWindow();
				if(!req.match_id.empty() && req.match_id == GetActiveMatchId() && !req.source_url.empty()) {
					StageTask task;
					task.match_id = req.match_id;
					task.opponent_name = req.opponent_name;
					task.pack_key = req.pack_key;
					task.pack_name = req.pack_name;
					task.creator_id = req.creator_id;
					task.source_url = req.source_url;
					task.allow_untrusted = true;
					EnqueueStageTask(std::move(task));
				}
				ShowNextQueuedPromptIfAny();
				return true;
			}
			if(id == BUTTON_TRUST_ALWAYS) {
				TrustPromptRequest req = g_active_prompt;
				HideTrustWindow();
				if(!req.match_id.empty() && req.match_id == GetActiveMatchId() && !req.source_url.empty()) {
					StageTask task;
					task.match_id = req.match_id;
					task.opponent_name = req.opponent_name;
					task.pack_key = req.pack_key;
					task.pack_name = req.pack_name;
					task.creator_id = req.creator_id;
					task.source_url = req.source_url;
					task.allow_untrusted = true;
					task.trust_creator_first = true;
					EnqueueStageTask(std::move(task));
				}
				ShowNextQueuedPromptIfAny();
				return true;
			}
			if(id == BUTTON_TRUST_DECLINE) {
				TrustPromptRequest req = g_active_prompt;
				HideTrustWindow();
				if(mainGame) {
					const std::wstring opp_w = BufferIO::DecodeUTF8(req.opponent_name.empty() ? "opponent" : req.opponent_name);
					mainGame->AddLog(epro::format(L"Declined custom cards from {}.", opp_w));
				}
				ShowNextQueuedPromptIfAny();
				return true;
			}
		}
		// Keep modal window in front while visible and block clicks on other controls
		if(g_wTrustPrompt->getParent())
			g_wTrustPrompt->getParent()->bringToFront(g_wTrustPrompt);
		if(event.GUIEvent.EventType == irr::gui::EGET_BUTTON_CLICKED ||
		   event.GUIEvent.EventType == irr::gui::EGET_LISTBOX_CHANGED ||
		   event.GUIEvent.EventType == irr::gui::EGET_COMBO_BOX_CHANGED) {
			return true;
		}
	}

	if(event.EventType == irr::EET_MOUSE_INPUT_EVENT &&
	   (event.MouseInput.Event == irr::EMIE_LMOUSE_PRESSED_DOWN ||
	    event.MouseInput.Event == irr::EMIE_RMOUSE_PRESSED_DOWN)) {
		if(g_wTrustPrompt->getParent())
			g_wTrustPrompt->getParent()->bringToFront(g_wTrustPrompt);
		const irr::core::vector2di pos{ event.MouseInput.X, event.MouseInput.Y };
		if(!g_wTrustPrompt->getAbsoluteClippingRect().isPointInside(pos))
			return true;
	}

	return false;
}

void MatchTrustUI::Shutdown() {
	{
		std::lock_guard<std::mutex> lock(g_worker_mutex);
		g_worker_stop = true;
		g_worker_tasks.clear();
		g_stage_outcomes.clear();
	}
	g_worker_cv.notify_all();
	if(g_worker_thread.joinable())
		g_worker_thread.join();
	{
		std::lock_guard<std::mutex> lock(g_worker_mutex);
		g_worker_running = false;
	}

	CleanupReplayCustomCards();
	CleanupMatchSession();

	g_wTrustPrompt = nullptr;
	g_stTrustMessage = nullptr;
	g_stTrustDetails = nullptr;
	g_btnTrustAllowOnce = nullptr;
	g_btnTrustAlways = nullptr;
	g_btnTrustDecline = nullptr;
	g_pending_prompts.clear();
	g_has_active_prompt = false;
}

} // namespace ygo
