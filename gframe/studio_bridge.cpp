#include "studio_bridge.h"

#include <chrono>
#include <cstdlib>
#include <cstring>
#include <iterator>
#include <nlohmann/json.hpp>

#include "file_stream.h"
#include "logging.h"
#include "utils.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <cwchar>
#else
#include <cerrno>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <climits>
#include <mach-o/dyld.h>
#endif
#endif

namespace ygo {

StudioBridge* gStudioBridge = nullptr;

namespace {

bool IsValidStudioDir(const std::string& dir) {
	if(dir.empty())
		return false;
	const auto dir_ps = Utils::ToPathString(dir);
	if(!Utils::DirectoryExists(dir_ps))
		return false;
	return Utils::FileExists(Utils::ToPathString(dir + "/__init__.py"))
		&& Utils::FileExists(Utils::ToPathString(dir + "/cli.py"));
}

std::string NormalizeAbsoluteUtf8(const std::string& path) {
	if(path.empty())
		return {};
	auto abs_ps = Utils::GetAbsolutePath(Utils::ToPathString(path));
	std::string utf8 = Utils::ToUTF8IfNeeded(abs_ps);
	while(utf8.size() > 1 && (utf8.back() == '/' || utf8.back() == '\\'))
		utf8.pop_back();
	return utf8;
}

std::string JoinPath(const std::string& base, const std::string& child) {
	if(base.empty())
		return child;
	if(base.back() == '/' || base.back() == '\\')
		return base + child;
	return base + "/" + child;
}

std::string ParentDirOf(const std::string& path) {
	if(path.empty())
		return {};
	std::string trimmed = path;
	while(trimmed.size() > 1 && (trimmed.back() == '/' || trimmed.back() == '\\'))
		trimmed.pop_back();
	const size_t pos = trimmed.find_last_of("/\\");
	if(pos == std::string::npos)
		return ".";
	if(pos == 0)
		return "/";
	return trimmed.substr(0, pos);
}

#ifdef __APPLE__
std::string GetRealExeFolderMac() {
	uint32_t size = 0;
	_NSGetExecutablePath(nullptr, &size);
	if(size == 0)
		return {};
	std::vector<char> buf(size + 1, '\0');
	if(_NSGetExecutablePath(buf.data(), &size) != 0)
		return {};
	char resolved[PATH_MAX];
	if(realpath(buf.data(), resolved) != nullptr)
		return ParentDirOf(resolved);
	return ParentDirOf(buf.data());
}
#endif

bool IsRegularFilePath(const std::string& path) {
	if(path.empty())
		return false;
	const auto ps = Utils::ToPathString(path);
	return Utils::FileExists(ps) && !Utils::DirectoryExists(ps);
}

#ifndef _WIN32
bool IsExecutableRegularFile(const std::string& path) {
	if(path.empty())
		return false;
	struct stat st {};
	if(stat(path.c_str(), &st) != 0)
		return false;
	if(!S_ISREG(st.st_mode))
		return false;
	return access(path.c_str(), X_OK) == 0;
}

std::string FindInPosixPath(const std::string& binary_name) {
	const char* raw_path = std::getenv("PATH");
	if(!raw_path)
		return {};
	std::string path_str(raw_path);
	size_t start = 0;
	while(start <= path_str.size()) {
		size_t colon = path_str.find(':', start);
		std::string dir = (colon == std::string::npos)
			? path_str.substr(start)
			: path_str.substr(start, colon - start);
		if(dir.empty())
			dir = ".";
		std::string cand = JoinPath(dir, binary_name);
		if(IsExecutableRegularFile(cand))
			return cand;
		if(colon == std::string::npos)
			break;
		start = colon + 1;
	}
	return {};
}

std::string BuildPrependPythonPath(const std::string& python_parent, const std::string& bridge_dir) {
	std::string prefix = python_parent;
	if(!bridge_dir.empty() && bridge_dir != python_parent) {
		if(prefix.empty())
			prefix = bridge_dir;
		else
			prefix += ":" + bridge_dir;
	}
	if(prefix.empty())
		return {};
	const char* existing = std::getenv("PYTHONPATH");
	if(!existing || existing[0] == '\0')
		return prefix;
	return prefix + ":" + std::string(existing);
}

bool SetCloexec(int fd) {
	const int flags = fcntl(fd, F_GETFD);
	if(flags < 0)
		return false;
	return fcntl(fd, F_SETFD, flags | FD_CLOEXEC) == 0;
}
#else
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

std::string WideToUtf8(const std::wstring& wide) {
	if(wide.empty())
		return {};
	const int needed = WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), nullptr, 0, nullptr, nullptr);
	if(needed <= 0)
		return {};
	std::string utf8(static_cast<size_t>(needed), '\0');
	WideCharToMultiByte(CP_UTF8, 0, wide.data(), static_cast<int>(wide.size()), utf8.data(), needed, nullptr, nullptr);
	return utf8;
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

std::vector<wchar_t> BuildWindowsEnvBlock(const std::string& python_parent, const std::string& bridge_path) {
	std::vector<std::wstring> entries;
	LPWCH raw_env = GetEnvironmentStringsW();
	bool set_pythonpath = false;
	bool set_unbuffered = false;
	bool set_roes_bridge = false;
	bool set_edopro_bridge = false;
	const std::string bridge_dir = bridge_path.empty() ? std::string{} : ParentDirOf(bridge_path);
	std::string py_prefix = python_parent;
	if(!bridge_dir.empty() && bridge_dir != python_parent) {
		if(py_prefix.empty())
			py_prefix = bridge_dir;
		else
			py_prefix += ";" + bridge_dir;
	}
	const std::wstring wide_parent = Utf8ToWide(py_prefix);
	const std::wstring wide_bridge = Utf8ToWide(bridge_path);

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
				} else if(_wcsicmp(key.c_str(), L"ROES_BRIDGE_PATH") == 0 && !wide_bridge.empty()) {
					entry = L"ROES_BRIDGE_PATH=" + wide_bridge;
					set_roes_bridge = true;
				} else if(_wcsicmp(key.c_str(), L"EDOPRO_OCG_BRIDGE_PATH") == 0 && !wide_bridge.empty()) {
					entry = L"EDOPRO_OCG_BRIDGE_PATH=" + wide_bridge;
					set_edopro_bridge = true;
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
	if(!set_roes_bridge && !wide_bridge.empty())
		entries.push_back(L"ROES_BRIDGE_PATH=" + wide_bridge);
	if(!set_edopro_bridge && !wide_bridge.empty())
		entries.push_back(L"EDOPRO_OCG_BRIDGE_PATH=" + wide_bridge);

	std::vector<wchar_t> block;
	for(const auto& e : entries) {
		block.insert(block.end(), e.begin(), e.end());
		block.push_back(L'\0');
	}
	block.push_back(L'\0');
	return block;
}

std::string FindInWindowsPath(const std::wstring& exe_name) {
	wchar_t buffer[MAX_PATH * 4];
	const DWORD len = SearchPathW(nullptr, exe_name.c_str(), nullptr, static_cast<DWORD>(std::size(buffer)), buffer, nullptr);
	if(len > 0 && len < std::size(buffer))
		return WideToUtf8(std::wstring(buffer, len));
	return {};
}
#endif

std::string ExtractJsonErrorMessage(const nlohmann::json& j, const std::string& fallback_stderr, const std::string& spawn_error) {
	if(!spawn_error.empty())
		return spawn_error;
	if(j.is_object()) {
		if(auto it = j.find("message"); it != j.end() && it->is_string())
			return it->get<std::string>();
		if(auto it = j.find("error"); it != j.end() && it->is_string())
			return it->get<std::string>();
	}
	if(!fallback_stderr.empty())
		return fallback_stderr;
	return "Studio CLI command failed";
}

} // namespace

StudioBridge::~StudioBridge() {
	WaitForStartupSync();
	StopStudioServer();
}

std::string StudioBridge::FindStudioRoot() {
	const std::string exe_folder = Utils::ToUTF8IfNeeded(Utils::GetExeFolder());

	// 1. Prioritize bundled zero-dependency app runtime directories FIRST.
#ifdef __APPLE__
	const std::string real_exe_folder = GetRealExeFolderMac();
	if(!real_exe_folder.empty()) {
		const std::string mac_bundle_candidates[] = {
			JoinPath(real_exe_folder, "../Resources/studio_runtime/studio"),
			JoinPath(real_exe_folder, "studio_runtime/studio"),
		};
		for(const auto& cand : mac_bundle_candidates) {
			if(IsValidStudioDir(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
#endif
	if(!exe_folder.empty()) {
#ifdef __APPLE__
		const std::string bundled_exe_candidates[] = {
			JoinPath(exe_folder, "../Resources/studio_runtime/studio"),
			JoinPath(exe_folder, "studio_runtime/studio"),
		};
#else
		const std::string bundled_exe_candidates[] = {
			JoinPath(exe_folder, "studio_runtime/studio"),
		};
#endif
		for(const auto& cand : bundled_exe_candidates) {
			if(IsValidStudioDir(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	if(IsValidStudioDir("./studio_runtime/studio"))
		return NormalizeAbsoluteUtf8("./studio_runtime/studio");

	// 2. Development / override fallbacks.
	if(const char* env_root = std::getenv("EDOPRO_STUDIO_ROOT")) {
		const std::string raw(env_root);
		if(IsValidStudioDir(raw))
			return NormalizeAbsoluteUtf8(raw);
		const std::string nested = JoinPath(raw, "studio");
		if(IsValidStudioDir(nested))
			return NormalizeAbsoluteUtf8(nested);
	}

	const char* rel_candidates[] = {
		"./studio",
		"./../studio",
		"./../../studio",
	};
	for(const char* cand : rel_candidates) {
		if(IsValidStudioDir(cand))
			return NormalizeAbsoluteUtf8(cand);
	}

	if(!exe_folder.empty()) {
		const std::string exe_candidates[] = {
			JoinPath(exe_folder, "studio"),
			JoinPath(exe_folder, "../studio"),
			JoinPath(exe_folder, "../../studio"),
			JoinPath(exe_folder, "../../../studio"),
		};
		for(const auto& cand : exe_candidates) {
			if(IsValidStudioDir(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}

	return {};
}

std::string StudioBridge::ResolvePythonPathParent(const std::string& studio_root) {
	return ParentDirOf(studio_root);
}

std::string StudioBridge::ResolveBridgeLibraryPath(const std::string& studio_root) {
	if(const char* env_bridge = std::getenv("EDOPRO_OCG_BRIDGE_PATH")) {
		if(env_bridge[0] != '\0' && IsRegularFilePath(env_bridge))
			return NormalizeAbsoluteUtf8(env_bridge);
	}
	if(const char* env_roes_bridge = std::getenv("ROES_BRIDGE_PATH")) {
		if(env_roes_bridge[0] != '\0' && IsRegularFilePath(env_roes_bridge))
			return NormalizeAbsoluteUtf8(env_roes_bridge);
	}

#ifdef _WIN32
	const char* lib_names[] = { "ocg_bridge.dll", "libocg_bridge.dll" };
#elif defined(__APPLE__)
	const char* lib_names[] = { "libocg_bridge.dylib" };
#else
	const char* lib_names[] = { "libocg_bridge.so" };
#endif

	std::vector<std::string> bridge_dirs;
	if(!studio_root.empty()) {
		const std::string studio_parent = ResolvePythonPathParent(studio_root);
		bridge_dirs.push_back(JoinPath(studio_parent, "bridge"));
		bridge_dirs.push_back(JoinPath(studio_parent, "roes/build/ocgcore"));
		bridge_dirs.push_back(JoinPath(studio_parent, "roes/build/ocgcore/Release"));
	}

	const std::string exe_folder = Utils::ToUTF8IfNeeded(Utils::GetExeFolder());
#ifdef __APPLE__
	const std::string real_exe_folder = GetRealExeFolderMac();
	if(!real_exe_folder.empty()) {
		bridge_dirs.push_back(JoinPath(real_exe_folder, "../Resources/studio_runtime/bridge"));
		bridge_dirs.push_back(JoinPath(real_exe_folder, "studio_runtime/bridge"));
	}
#endif
	if(!exe_folder.empty()) {
#ifdef __APPLE__
		bridge_dirs.push_back(JoinPath(exe_folder, "../Resources/studio_runtime/bridge"));
#endif
		bridge_dirs.push_back(JoinPath(exe_folder, "studio_runtime/bridge"));
	}
	bridge_dirs.push_back("./studio_runtime/bridge");

	for(const auto& dir : bridge_dirs) {
		for(const char* name : lib_names) {
			const std::string cand = JoinPath(dir, name);
			if(IsRegularFilePath(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	return {};
}

std::string StudioBridge::FindPythonExecutable() {
	const std::string exe_folder = Utils::ToUTF8IfNeeded(Utils::GetExeFolder());

	// 1. Prioritize bundled standalone Python FIRST.
#ifdef _WIN32
	if(!exe_folder.empty()) {
		const std::string win_bundled[] = {
			JoinPath(exe_folder, "studio_runtime/python/python.exe"),
			JoinPath(exe_folder, "studio_runtime/python/python3.12.exe"),
		};
		for(const auto& cand : win_bundled) {
			if(IsRegularFilePath(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	for(const char* rel_win : { "./studio_runtime/python/python.exe", "./studio_runtime/python/python3.12.exe" }) {
		if(IsRegularFilePath(rel_win))
			return NormalizeAbsoluteUtf8(rel_win);
	}
#elif defined(__APPLE__)
	const std::string real_exe_folder = GetRealExeFolderMac();
	if(!real_exe_folder.empty()) {
		const std::string mac_real_bundled[] = {
			JoinPath(real_exe_folder, "../Resources/studio_runtime/python/bin/python3.12"),
			JoinPath(real_exe_folder, "../Resources/studio_runtime/python/bin/python3"),
			JoinPath(real_exe_folder, "studio_runtime/python/bin/python3.12"),
			JoinPath(real_exe_folder, "studio_runtime/python/bin/python3"),
		};
		for(const auto& cand : mac_real_bundled) {
			if(IsExecutableRegularFile(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	if(!exe_folder.empty()) {
		const std::string mac_bundled[] = {
			JoinPath(exe_folder, "../Resources/studio_runtime/python/bin/python3.12"),
			JoinPath(exe_folder, "../Resources/studio_runtime/python/bin/python3"),
			JoinPath(exe_folder, "studio_runtime/python/bin/python3.12"),
			JoinPath(exe_folder, "studio_runtime/python/bin/python3"),
		};
		for(const auto& cand : mac_bundled) {
			if(IsExecutableRegularFile(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	for(const char* rel_mac : { "./studio_runtime/python/bin/python3.12", "./studio_runtime/python/bin/python3" }) {
		if(IsExecutableRegularFile(rel_mac))
			return NormalizeAbsoluteUtf8(rel_mac);
	}
#else
	if(!exe_folder.empty()) {
		const std::string linux_bundled[] = {
			JoinPath(exe_folder, "studio_runtime/python/bin/python3.12"),
			JoinPath(exe_folder, "studio_runtime/python/bin/python3"),
		};
		for(const auto& cand : linux_bundled) {
			if(IsExecutableRegularFile(cand))
				return NormalizeAbsoluteUtf8(cand);
		}
	}
	for(const char* rel_linux : { "./studio_runtime/python/bin/python3.12", "./studio_runtime/python/bin/python3" }) {
		if(IsExecutableRegularFile(rel_linux))
			return NormalizeAbsoluteUtf8(rel_linux);
	}
#endif

	// 2. Explicit environment override and system fallbacks.
	if(const char* env_py = std::getenv("EDOPRO_STUDIO_PYTHON")) {
		if(env_py[0] != '\0')
			return std::string(env_py);
	}

#ifdef _WIN32
	for(const wchar_t* name : { L"python3.12.exe", L"python3.exe", L"python.exe" }) {
		auto found = FindInWindowsPath(name);
		if(!found.empty())
			return found;
	}
	return "python.exe";
#else
	if(auto found = FindInPosixPath("python3.12"); !found.empty())
		return found;
	for(const char* fixed : { "/opt/homebrew/bin/python3.12", "/usr/local/bin/python3.12" }) {
		if(IsExecutableRegularFile(fixed))
			return fixed;
	}
	if(auto found = FindInPosixPath("python3"); !found.empty())
		return found;
	for(const char* fixed : { "/opt/homebrew/bin/python3", "/usr/local/bin/python3", "/usr/bin/python3" }) {
		if(IsExecutableRegularFile(fixed))
			return fixed;
	}
	if(auto found = FindInPosixPath("python"); !found.empty())
		return found;
	return "python3";
#endif
}

StudioBridge::CommandOutput StudioBridge::RunStudioCli(const std::vector<std::string>& args, const std::string& profile_dir, int timeout_ms) {
	CommandOutput out;
	const std::string studio_root = FindStudioRoot();
	if(studio_root.empty()) {
		out.spawn_error = "Studio directory not found";
		return out;
	}
	const std::string python_parent = ResolvePythonPathParent(studio_root);
	const std::string bridge_path = ResolveBridgeLibraryPath(studio_root);
	const std::string python_exe = FindPythonExecutable();
	const std::string effective_profile = profile_dir.empty() ? "." : profile_dir;

	std::vector<std::string> full_args;
	full_args.reserve(args.size() + 6);
	full_args.push_back(python_exe);
	full_args.push_back("-m");
	full_args.push_back("studio.cli");
	full_args.push_back("--profile");
	full_args.push_back(effective_profile);
	full_args.insert(full_args.end(), args.begin(), args.end());

#ifdef _WIN32
	SECURITY_ATTRIBUTES sa{};
	sa.nLength = sizeof(sa);
	sa.bInheritHandle = TRUE;

	HANDLE stdout_read = nullptr;
	HANDLE stdout_write = nullptr;
	HANDLE stderr_read = nullptr;
	HANDLE stderr_write = nullptr;
	if(!CreatePipe(&stdout_read, &stdout_write, &sa, 0) || !CreatePipe(&stderr_read, &stderr_write, &sa, 0)) {
		if(stdout_read) CloseHandle(stdout_read);
		if(stdout_write) CloseHandle(stdout_write);
		if(stderr_read) CloseHandle(stderr_read);
		if(stderr_write) CloseHandle(stderr_write);
		out.spawn_error = "Failed to create subprocess pipes";
		return out;
	}
	SetHandleInformation(stdout_read, HANDLE_FLAG_INHERIT, 0);
	SetHandleInformation(stderr_read, HANDLE_FLAG_INHERIT, 0);

	std::wstring cmdline;
	for(size_t i = 0; i < full_args.size(); ++i) {
		if(i > 0)
			cmdline.push_back(L' ');
		cmdline += QuoteWinArg(Utf8ToWide(full_args[i]));
	}
	auto env_block = BuildWindowsEnvBlock(python_parent, bridge_path);

	STARTUPINFOW si{};
	si.cb = sizeof(si);
	si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
	si.wShowWindow = SW_HIDE;
	si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
	si.hStdOutput = stdout_write;
	si.hStdError = stderr_write;

	PROCESS_INFORMATION pi{};
	const BOOL created = CreateProcessW(
		nullptr,
		cmdline.data(),
		nullptr,
		nullptr,
		TRUE,
		CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
		env_block.data(),
		nullptr,
		&si,
		&pi);

	CloseHandle(stdout_write);
	CloseHandle(stderr_write);

	if(!created) {
		CloseHandle(stdout_read);
		CloseHandle(stderr_read);
		out.spawn_error = "Failed to spawn Python Studio CLI process";
		return out;
	}
	CloseHandle(pi.hThread);

	const ULONGLONG start_tick = GetTickCount64();
	bool timed_out = false;
	char buf[4096];
	while(true) {
		bool drained = false;
		DWORD avail = 0;
		while(PeekNamedPipe(stdout_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
			DWORD read_bytes = 0;
			const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
			if(ReadFile(stdout_read, buf, to_read, &read_bytes, nullptr) && read_bytes > 0) {
				out.stdout_text.append(buf, read_bytes);
				drained = true;
			} else {
				break;
			}
		}
		while(PeekNamedPipe(stderr_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
			DWORD read_bytes = 0;
			const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
			if(ReadFile(stderr_read, buf, to_read, &read_bytes, nullptr) && read_bytes > 0) {
				out.stderr_text.append(buf, read_bytes);
				drained = true;
			} else {
				break;
			}
		}
		const DWORD wait_res = WaitForSingleObject(pi.hProcess, drained ? 0 : 15);
		if(wait_res == WAIT_OBJECT_0) {
			while(PeekNamedPipe(stdout_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
				DWORD read_bytes = 0;
				const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
				if(!ReadFile(stdout_read, buf, to_read, &read_bytes, nullptr) || read_bytes == 0)
					break;
				out.stdout_text.append(buf, read_bytes);
			}
			while(PeekNamedPipe(stderr_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
				DWORD read_bytes = 0;
				const DWORD to_read = (avail < sizeof(buf)) ? avail : static_cast<DWORD>(sizeof(buf));
				if(!ReadFile(stderr_read, buf, to_read, &read_bytes, nullptr) || read_bytes == 0)
					break;
				out.stderr_text.append(buf, read_bytes);
			}
			break;
		}
		if(timeout_ms > 0 && (GetTickCount64() - start_tick) >= static_cast<ULONGLONG>(timeout_ms)) {
			timed_out = true;
			TerminateProcess(pi.hProcess, 1);
			WaitForSingleObject(pi.hProcess, 2000);
			break;
		}
	}

	DWORD exit_code = 1;
	if(!timed_out)
		GetExitCodeProcess(pi.hProcess, &exit_code);
	CloseHandle(pi.hProcess);
	CloseHandle(stdout_read);
	CloseHandle(stderr_read);

	if(timed_out) {
		out.exit_code = -1;
		out.spawn_error = "Studio CLI timed out";
	} else {
		out.exit_code = static_cast<int>(exit_code);
	}
	return out;
#else
	int stdout_pipe[2] = { -1, -1 };
	int stderr_pipe[2] = { -1, -1 };
	if(pipe(stdout_pipe) != 0 || pipe(stderr_pipe) != 0) {
		if(stdout_pipe[0] >= 0) close(stdout_pipe[0]);
		if(stdout_pipe[1] >= 0) close(stdout_pipe[1]);
		if(stderr_pipe[0] >= 0) close(stderr_pipe[0]);
		if(stderr_pipe[1] >= 0) close(stderr_pipe[1]);
		out.spawn_error = "Failed to create subprocess pipes";
		return out;
	}
	SetCloexec(stdout_pipe[0]);
	SetCloexec(stderr_pipe[0]);

	const std::string bridge_dir = bridge_path.empty() ? std::string{} : ParentDirOf(bridge_path);
	const std::string py_path = BuildPrependPythonPath(python_parent, bridge_dir);

	const pid_t pid = fork();
	if(pid < 0) {
		close(stdout_pipe[0]);
		close(stdout_pipe[1]);
		close(stderr_pipe[0]);
		close(stderr_pipe[1]);
		out.spawn_error = "fork() failed";
		return out;
	}
	if(pid == 0) {
		const int devnull = open("/dev/null", O_RDONLY);
		if(devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			close(devnull);
		}
		dup2(stdout_pipe[1], STDOUT_FILENO);
		dup2(stderr_pipe[1], STDERR_FILENO);
		close(stdout_pipe[0]);
		close(stdout_pipe[1]);
		close(stderr_pipe[0]);
		close(stderr_pipe[1]);

		if(!py_path.empty())
			setenv("PYTHONPATH", py_path.c_str(), 1);
		if(!bridge_path.empty()) {
			setenv("ROES_BRIDGE_PATH", bridge_path.c_str(), 1);
			setenv("EDOPRO_OCG_BRIDGE_PATH", bridge_path.c_str(), 1);
		}
		setenv("PYTHONUNBUFFERED", "1", 1);

		std::vector<char*> c_args;
		c_args.reserve(full_args.size() + 1);
		for(auto& a : full_args)
			c_args.push_back(a.data());
		c_args.push_back(nullptr);

		execvp(python_exe.c_str(), c_args.data());
		_exit(127);
	}

	close(stdout_pipe[1]);
	close(stderr_pipe[1]);

	bool out_open = true;
	bool err_open = true;
	bool timed_out = false;
	const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
	char buf[4096];

	while(out_open || err_open) {
		struct pollfd fds[2];
		nfds_t nfds = 0;
		if(out_open) {
			fds[nfds].fd = stdout_pipe[0];
			fds[nfds].events = POLLIN;
			fds[nfds].revents = 0;
			++nfds;
		}
		if(err_open) {
			fds[nfds].fd = stderr_pipe[0];
			fds[nfds].events = POLLIN;
			fds[nfds].revents = 0;
			++nfds;
		}

		int wait_ms = -1;
		if(timeout_ms > 0) {
			const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now()).count();
			if(remaining <= 0) {
				timed_out = true;
				break;
			}
			wait_ms = static_cast<int>(remaining);
		}

		const int pr = poll(fds, nfds, wait_ms);
		if(pr < 0) {
			if(errno == EINTR)
				continue;
			break;
		}
		if(pr == 0) {
			timed_out = true;
			break;
		}

		for(nfds_t i = 0; i < nfds; ++i) {
			if((fds[i].revents & (POLLIN | POLLHUP)) == 0)
				continue;
			const ssize_t n = read(fds[i].fd, buf, sizeof(buf));
			if(n > 0) {
				if(fds[i].fd == stdout_pipe[0])
					out.stdout_text.append(buf, static_cast<size_t>(n));
				else
					out.stderr_text.append(buf, static_cast<size_t>(n));
			} else if(n == 0 || (n < 0 && errno != EINTR && errno != EAGAIN)) {
				if(fds[i].fd == stdout_pipe[0])
					out_open = false;
				else
					err_open = false;
			}
		}
	}

	close(stdout_pipe[0]);
	close(stderr_pipe[0]);

	if(timed_out) {
		kill(pid, SIGKILL);
	}

	int status = 0;
	while(waitpid(pid, &status, 0) < 0) {
		if(errno != EINTR)
			break;
	}

	if(timed_out) {
		out.exit_code = -1;
		out.spawn_error = "Studio CLI timed out";
	} else if(WIFEXITED(status)) {
		out.exit_code = WEXITSTATUS(status);
	} else if(WIFSIGNALED(status)) {
		out.exit_code = 128 + WTERMSIG(status);
	}
	return out;
#endif
}

void StudioBridge::RunStartupSyncAsync(const std::string& profile_dir) {
	if(sync_in_progress_.exchange(true))
		return;
	if(sync_thread_.joinable())
		sync_thread_.join();

	sync_complete.store(false, std::memory_order_release);
	{
		std::lock_guard<std::mutex> lck(sync_mutex_);
		sync_result_ = StartupSyncResult{};
	}

	sync_thread_ = std::thread([this, profile_dir]() {
		StartupSyncResult res;
		res.ran = true;

		const CommandOutput cmd = RunStudioCli({ "sync", "--json" }, profile_dir, 120000);
		nlohmann::json parsed;
		bool has_json = false;
		if(!cmd.stdout_text.empty()) {
			try {
				parsed = nlohmann::json::parse(cmd.stdout_text);
				has_json = parsed.is_object();
			} catch(const std::exception&) {
				has_json = false;
			}
		}

		if(has_json) {
			res.ok = (cmd.exit_code == 0) && parsed.value("ok", false);
			if(auto it = parsed.find("packs_updated"); it != parsed.end() && it->is_number_integer())
				res.packs_updated = it->get<int>();
			else if(auto cit = parsed.find("count"); cit != parsed.end() && cit->is_number_integer())
				res.packs_updated = cit->get<int>();
			else if(auto sit = parsed.find("synced"); sit != parsed.end() && sit->is_array())
				res.packs_updated = static_cast<int>(sit->size());

			if(auto it = parsed.find("updated_pic_codes"); it != parsed.end() && it->is_array()) {
				for(const auto& item : *it) {
					if(item.is_number_unsigned()) {
						const auto v = item.get<uint64_t>();
						if(v > 0 && v <= UINT32_MAX)
							res.updated_pic_codes.push_back(static_cast<uint32_t>(v));
					} else if(item.is_number_integer()) {
						const auto v = item.get<int64_t>();
						if(v > 0 && v <= UINT32_MAX)
							res.updated_pic_codes.push_back(static_cast<uint32_t>(v));
					}
				}
			}

			if(auto it = parsed.find("art_updated_count"); it != parsed.end() && it->is_number_integer()) {
				res.art_updated_count = it->get<int>();
			} else if(auto dit = parsed.find("art_download_count"); dit != parsed.end() && dit->is_number_integer()) {
				res.art_updated_count = dit->get<int>();
			} else if(auto rit = parsed.find("results"); rit != parsed.end() && rit->is_object()) {
				int total_dl = 0;
				for(auto kv = rit->begin(); kv != rit->end(); ++kv) {
					if(kv.value().is_object())
						total_dl += kv.value().value("art_download_count", 0);
				}
				res.art_updated_count = total_dl > 0 ? total_dl : static_cast<int>(res.updated_pic_codes.size());
			} else {
				res.art_updated_count = static_cast<int>(res.updated_pic_codes.size());
			}

			if(auto it = parsed.find("art_failed_count"); it != parsed.end() && it->is_number_integer())
				res.art_failed_count = it->get<int>();
			else if(auto fit = parsed.find("art_failed_cards"); fit != parsed.end() && fit->is_array())
				res.art_failed_count = static_cast<int>(fit->size());

			if(auto it = parsed.find("art_substantive_alert"); it != parsed.end() && it->is_boolean()) {
				res.art_substantive_alert = it->get<bool>();
			} else if(auto ait = parsed.find("art_substantive"); ait != parsed.end() && ait->is_boolean()) {
				res.art_substantive_alert = ait->get<bool>();
			} else if(auto sub_it = parsed.find("substantive_art_changes"); sub_it != parsed.end() && sub_it->is_array()) {
				res.art_substantive_alert = !sub_it->empty();
				for(const auto& entry : *sub_it) {
					if(!entry.is_object())
						continue;
					const std::string note = entry.value("art_change_note", std::string{});
					if(!note.empty()) {
						if(!res.art_change_note.empty())
							res.art_change_note += "; ";
						res.art_change_note += note;
					}
				}
			}
			if(res.art_change_note.empty())
				res.art_change_note = parsed.value("art_change_note", std::string{});

			if(!res.ok)
				res.error_message = ExtractJsonErrorMessage(parsed, cmd.stderr_text, cmd.spawn_error);
		} else {
			res.ok = false;
			res.error_message = ExtractJsonErrorMessage(nlohmann::json{}, cmd.stderr_text, cmd.spawn_error);
		}

		{
			std::lock_guard<std::mutex> lck(sync_mutex_);
			sync_result_ = std::move(res);
		}
		sync_in_progress_.store(false, std::memory_order_release);
		sync_complete.store(true, std::memory_order_release);
	});
}

void StudioBridge::WaitForStartupSync() {
	if(sync_thread_.joinable())
		sync_thread_.join();
}

StartupSyncResult StudioBridge::GetStartupSyncResult() const {
	std::lock_guard<std::mutex> lck(sync_mutex_);
	return sync_result_;
}

bool StudioBridge::ConsumeStartupSyncResult(StartupSyncResult& out) {
	if(!sync_complete.exchange(false, std::memory_order_acq_rel))
		return false;
	std::lock_guard<std::mutex> lck(sync_mutex_);
	out = sync_result_;
	return true;
}

bool StudioBridge::IsServerProcessAliveLocked() const {
#ifdef _WIN32
	if(!server_process_handle_)
		return false;
	return WaitForSingleObject(static_cast<HANDLE>(server_process_handle_), 0) == WAIT_TIMEOUT;
#else
	if(server_pid_ <= 0)
		return false;
	int status = 0;
	const pid_t w = waitpid(server_pid_, &status, WNOHANG);
	return w == 0;
#endif
}

bool StudioBridge::IsStudioServerRunning() const {
	std::lock_guard<std::mutex> lck(server_mutex_);
	return IsServerProcessAliveLocked();
}

void StudioBridge::CleanupServerLocked() {
#ifdef _WIN32
	if(server_process_handle_) {
		HANDLE proc = static_cast<HANDLE>(server_process_handle_);
		if(WaitForSingleObject(proc, 0) == WAIT_TIMEOUT) {
			TerminateProcess(proc, 0);
			WaitForSingleObject(proc, 2000);
		}
		CloseHandle(proc);
		server_process_handle_ = nullptr;
	}
	if(server_drain_thread_.joinable())
		server_drain_thread_.join();
	if(server_stdout_handle_) {
		CloseHandle(static_cast<HANDLE>(server_stdout_handle_));
		server_stdout_handle_ = nullptr;
	}
	server_pid_ = 0;
#else
	if(server_pid_ > 0) {
		int status = 0;
		if(waitpid(server_pid_, &status, WNOHANG) == 0) {
			kill(server_pid_, SIGTERM);
			const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(2000);
			while(std::chrono::steady_clock::now() < deadline) {
				if(waitpid(server_pid_, &status, WNOHANG) != 0)
					break;
				std::this_thread::sleep_for(std::chrono::milliseconds(20));
			}
			if(waitpid(server_pid_, &status, WNOHANG) == 0) {
				kill(server_pid_, SIGKILL);
				while(waitpid(server_pid_, &status, 0) < 0) {
					if(errno != EINTR)
						break;
				}
			}
		}
		server_pid_ = -1;
	}
	if(server_drain_thread_.joinable())
		server_drain_thread_.join();
	if(server_stdout_fd_ >= 0) {
		close(server_stdout_fd_);
		server_stdout_fd_ = -1;
	}
#endif
	server_port_ = 0;
	server_url_.clear();
	server_token_.clear();
}

void StudioBridge::StopStudioServer() {
	std::lock_guard<std::mutex> lck(server_mutex_);
	CleanupServerLocked();
}

bool StudioBridge::EnsureStudioServerRunning(int& out_port, std::string& out_url, std::string& out_token, const std::string& profile_dir) {
	std::lock_guard<std::mutex> lck(server_mutex_);
	if(IsServerProcessAliveLocked() && server_port_ > 0 && !server_url_.empty()) {
		out_port = server_port_;
		out_url = server_url_;
		out_token = server_token_;
		return true;
	}
	CleanupServerLocked();

	const std::string studio_root = FindStudioRoot();
	if(studio_root.empty()) {
		ErrorLog("StudioBridge: studio directory not found; cannot start Studio server");
		return false;
	}
	const std::string python_parent = ResolvePythonPathParent(studio_root);
	const std::string bridge_path = ResolveBridgeLibraryPath(studio_root);
	const std::string python_exe = FindPythonExecutable();
	const std::string effective_profile = profile_dir.empty() ? "." : profile_dir;

	std::vector<std::string> args = {
		python_exe,
		"-m",
		"studio.server",
		"--profile",
		effective_profile,
		"--port",
		"0",
		"--print-ready-json",
	};

	std::string ready_line;
	bool got_ready = false;

#ifdef _WIN32
	SECURITY_ATTRIBUTES sa{};
	sa.nLength = sizeof(sa);
	sa.bInheritHandle = TRUE;

	HANDLE stdout_read = nullptr;
	HANDLE stdout_write = nullptr;
	if(!CreatePipe(&stdout_read, &stdout_write, &sa, 0)) {
		ErrorLog("StudioBridge: failed to create server stdout pipe");
		return false;
	}
	SetHandleInformation(stdout_read, HANDLE_FLAG_INHERIT, 0);

	std::wstring cmdline;
	for(size_t i = 0; i < args.size(); ++i) {
		if(i > 0)
			cmdline.push_back(L' ');
		cmdline += QuoteWinArg(Utf8ToWide(args[i]));
	}
	auto env_block = BuildWindowsEnvBlock(python_parent, bridge_path);

	STARTUPINFOW si{};
	si.cb = sizeof(si);
	si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
	si.wShowWindow = SW_HIDE;
	si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
	si.hStdOutput = stdout_write;
	si.hStdError = GetStdHandle(STD_ERROR_HANDLE);

	PROCESS_INFORMATION pi{};
	const BOOL created = CreateProcessW(
		nullptr,
		cmdline.data(),
		nullptr,
		nullptr,
		TRUE,
		CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
		env_block.data(),
		nullptr,
		&si,
		&pi);

	CloseHandle(stdout_write);
	if(!created) {
		CloseHandle(stdout_read);
		ErrorLog("StudioBridge: failed to start Studio server");
		return false;
	}
	CloseHandle(pi.hThread);
	server_process_handle_ = pi.hProcess;
	server_stdout_handle_ = stdout_read;
	server_pid_ = pi.dwProcessId;

	std::string buffer;
	const ULONGLONG start_tick = GetTickCount64();
	while((GetTickCount64() - start_tick) < 10000ULL) {
		DWORD avail = 0;
		if(PeekNamedPipe(stdout_read, nullptr, 0, nullptr, &avail, nullptr) && avail > 0) {
			char ch = '\0';
			DWORD read_bytes = 0;
			if(ReadFile(stdout_read, &ch, 1, &read_bytes, nullptr) && read_bytes == 1) {
				if(ch == '\n') {
					if(!buffer.empty()) {
						try {
							auto j = nlohmann::json::parse(buffer);
							if(j.is_object() && j.value("ok", false) && j.contains("port") && j.contains("url")) {
								ready_line = buffer;
								got_ready = true;
								break;
							}
						} catch(const std::exception&) {}
						buffer.clear();
					}
				} else if(ch != '\r') {
					buffer.push_back(ch);
				}
				continue;
			}
		}
		if(WaitForSingleObject(pi.hProcess, 15) == WAIT_OBJECT_0)
			break;
	}
#else
	int stdout_pipe[2] = { -1, -1 };
	if(pipe(stdout_pipe) != 0) {
		ErrorLog("StudioBridge: failed to create server stdout pipe");
		return false;
	}
	SetCloexec(stdout_pipe[0]);
	const std::string bridge_dir = bridge_path.empty() ? std::string{} : ParentDirOf(bridge_path);
	const std::string py_path = BuildPrependPythonPath(python_parent, bridge_dir);

	const pid_t pid = fork();
	if(pid < 0) {
		close(stdout_pipe[0]);
		close(stdout_pipe[1]);
		ErrorLog("StudioBridge: fork() failed starting Studio server");
		return false;
	}
	if(pid == 0) {
		const int devnull = open("/dev/null", O_RDWR);
		if(devnull >= 0) {
			dup2(devnull, STDIN_FILENO);
			dup2(devnull, STDERR_FILENO);
			close(devnull);
		}
		dup2(stdout_pipe[1], STDOUT_FILENO);
		close(stdout_pipe[0]);
		close(stdout_pipe[1]);

		if(!py_path.empty())
			setenv("PYTHONPATH", py_path.c_str(), 1);
		if(!bridge_path.empty()) {
			setenv("ROES_BRIDGE_PATH", bridge_path.c_str(), 1);
			setenv("EDOPRO_OCG_BRIDGE_PATH", bridge_path.c_str(), 1);
		}
		setenv("PYTHONUNBUFFERED", "1", 1);

		std::vector<char*> c_args;
		c_args.reserve(args.size() + 1);
		for(auto& a : args)
			c_args.push_back(a.data());
		c_args.push_back(nullptr);

		execvp(python_exe.c_str(), c_args.data());
		_exit(127);
	}

	close(stdout_pipe[1]);
	server_pid_ = pid;
	server_stdout_fd_ = stdout_pipe[0];

	std::string buffer;
	const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(10000);
	while(!got_ready) {
		const auto remaining = std::chrono::duration_cast<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now()).count();
		if(remaining <= 0)
			break;
		struct pollfd pfd {};
		pfd.fd = server_stdout_fd_;
		pfd.events = POLLIN;
		const int pr = poll(&pfd, 1, static_cast<int>(remaining));
		if(pr < 0) {
			if(errno == EINTR)
				continue;
			break;
		}
		if(pr == 0)
			break;
		if((pfd.revents & (POLLIN | POLLHUP)) == 0)
			continue;

		char ch = '\0';
		const ssize_t n = read(server_stdout_fd_, &ch, 1);
		if(n == 1) {
			if(ch == '\n') {
				if(!buffer.empty()) {
					try {
						auto j = nlohmann::json::parse(buffer);
						if(j.is_object() && j.value("ok", false) && j.contains("port") && j.contains("url")) {
							ready_line = buffer;
							got_ready = true;
							break;
						}
					} catch(const std::exception&) {}
					buffer.clear();
				}
			} else if(ch != '\r') {
				buffer.push_back(ch);
			}
		} else if(n == 0 || (n < 0 && errno != EINTR && errno != EAGAIN)) {
			break;
		}
	}
#endif

	if(!got_ready) {
		ErrorLog("StudioBridge: Studio server failed to emit ready JSON within timeout");
		CleanupServerLocked();
		return false;
	}

	try {
		const auto j = nlohmann::json::parse(ready_line);
		server_port_ = j.value("port", 0);
		server_url_ = j.value("url", std::string{});
		server_token_ = j.value("token", std::string{});
	} catch(const std::exception& e) {
		ErrorLog("StudioBridge: invalid server ready JSON: {}", e.what());
		CleanupServerLocked();
		return false;
	}

	if(server_port_ <= 0 || server_url_.empty()) {
		CleanupServerLocked();
		return false;
	}

#ifdef _WIN32
	HANDLE drain_handle = static_cast<HANDLE>(server_stdout_handle_);
	server_drain_thread_ = std::thread([drain_handle]() {
		char drain_buf[1024];
		DWORD read_bytes = 0;
		while(ReadFile(drain_handle, drain_buf, sizeof(drain_buf), &read_bytes, nullptr) && read_bytes > 0) {}
	});
#else
	const int drain_fd = server_stdout_fd_;
	server_drain_thread_ = std::thread([drain_fd]() {
		char drain_buf[1024];
		while(true) {
			const ssize_t n = read(drain_fd, drain_buf, sizeof(drain_buf));
			if(n > 0)
				continue;
			if(n < 0 && errno == EINTR)
				continue;
			break;
		}
	});
#endif

	out_port = server_port_;
	out_url = server_url_;
	out_token = server_token_;
	return true;
}

bool StudioBridge::SubscribePack(const std::string& source, const std::string& match_id_if_promote, std::string* out_message, const std::string& profile_dir) {
	std::vector<std::string> args;
	if(!match_id_if_promote.empty()) {
		args = { "match-temp", "promote", match_id_if_promote, source, "--json" };
	} else {
		args = { "packs", "subscribe", source, "--json" };
	}

	const CommandOutput cmd = RunStudioCli(args, profile_dir, 120000);
	nlohmann::json parsed;
	bool has_json = false;
	if(!cmd.stdout_text.empty()) {
		try {
			parsed = nlohmann::json::parse(cmd.stdout_text);
			has_json = parsed.is_object();
		} catch(const std::exception&) {
			has_json = false;
		}
	}

	const bool ok = (cmd.exit_code == 0) && has_json && parsed.value("ok", false);
	if(out_message) {
		if(ok) {
			const std::string pkey = parsed.value("pack_key", std::string{});
			*out_message = pkey.empty() ? "Subscribed pack successfully" : ("Subscribed: " + pkey);
		} else {
			*out_message = ExtractJsonErrorMessage(parsed, cmd.stderr_text, cmd.spawn_error);
		}
	}
	return ok;
}

bool StudioBridge::StageMatchTempPack(const std::string& source, const std::string& match_id, bool allow_untrusted, std::string& out_error_json, const std::string& profile_dir) {
	out_error_json.clear();
	std::vector<std::string> args = {
		"match-temp",
		"stage",
		source,
		"--match-id",
		match_id,
		"--json",
	};
	if(allow_untrusted)
		args.push_back("--allow-untrusted");

	const CommandOutput cmd = RunStudioCli(args, profile_dir, 120000);
	nlohmann::json parsed;
	bool has_json = false;
	if(!cmd.stdout_text.empty()) {
		try {
			parsed = nlohmann::json::parse(cmd.stdout_text);
			has_json = parsed.is_object();
		} catch(const std::exception&) {
			has_json = false;
		}
	}

	if(cmd.exit_code == 0 && has_json && parsed.value("ok", false))
		return true;

	if(has_json) {
		out_error_json = cmd.stdout_text;
	} else {
		nlohmann::json err = {
			{ "ok", false },
			{ "error", "cli_error" },
			{ "exit_code", cmd.exit_code },
			{ "message", ExtractJsonErrorMessage(nlohmann::json{}, cmd.stderr_text, cmd.spawn_error) },
		};
		out_error_json = err.dump();
	}
	return false;
}

bool StudioBridge::PurgeMatchTemp(const std::string& match_id, const std::string& profile_dir) {
	std::vector<std::string> args = { "match-temp", "purge" };
	if(!match_id.empty())
		args.push_back(match_id);
	args.push_back("--json");

	const CommandOutput cmd = RunStudioCli(args, profile_dir, 60000);
	if(cmd.exit_code != 0 || cmd.stdout_text.empty())
		return false;
	try {
		const auto j = nlohmann::json::parse(cmd.stdout_text);
		return j.is_object() && j.value("ok", false);
	} catch(const std::exception&) {
		return false;
	}
}

bool StudioBridge::ArchiveMatchReplay(const std::string& match_id, const std::string& replay_path, const std::string& profile_dir) {
	const CommandOutput cmd = RunStudioCli({ "replay", "archive", match_id, replay_path, "--json" }, profile_dir, 60000);
	if(cmd.exit_code != 0 || cmd.stdout_text.empty())
		return false;
	try {
		const auto j = nlohmann::json::parse(cmd.stdout_text);
		return j.is_object() && j.value("ok", false);
	} catch(const std::exception&) {
		return false;
	}
}

bool StudioBridge::ExtractReplayCards(const std::string& replay_path, std::vector<std::string>& out_cdbs, std::vector<std::string>& out_strings, std::vector<std::string>& out_scripts, std::vector<std::string>& out_pics, const std::string& profile_dir) {
	out_cdbs.clear();
	out_strings.clear();
	out_scripts.clear();
	out_pics.clear();

	const CommandOutput cmd = RunStudioCli({ "replay", "extract", replay_path, "--json" }, profile_dir, 60000);
	if(cmd.exit_code != 0 || cmd.stdout_text.empty())
		return false;

	try {
		const auto j = nlohmann::json::parse(cmd.stdout_text);
		if(!j.is_object() || !j.value("ok", false))
			return false;
		auto read_string_list = [&](const char* key, std::vector<std::string>& dest) {
			auto it = j.find(key);
			if(it == j.end() || !it->is_array())
				return;
			for(const auto& item : *it) {
				if(item.is_string())
					dest.push_back(item.get<std::string>());
			}
		};
		read_string_list("cdb_paths", out_cdbs);
		read_string_list("strings_confs", out_strings);
		read_string_list("script_dirs", out_scripts);
		read_string_list("pic_dirs", out_pics);
		return true;
	} catch(const std::exception&) {
		return false;
	}
}

bool StudioBridge::IsVanillaLanOverrideAllowed(const std::string& profile_dir) const {
	const std::string base = profile_dir.empty() ? "." : profile_dir;
	const std::string config_path = JoinPath(base, "config/edopro_studio.json");
	FileStream state_file{ Utils::ToPathString(config_path), FileStream::in };
	if(state_file.fail())
		return false;

	try {
		nlohmann::json root;
		state_file >> root;
		if(!root.is_object())
			return false;
		const auto settings_it = root.find("settings");
		if(settings_it == root.end() || !settings_it->is_object())
			return false;
		const auto allow_it = settings_it->find("allow_vanilla_lan_override");
		if(allow_it == settings_it->end() || !allow_it->is_boolean())
			return false;
		return allow_it->get<bool>();
	} catch(const std::exception&) {
		return false;
	}
}

std::string StudioBridge::RunStudioCommandJson(const std::vector<std::string>& args, const std::string& profile_dir, int timeout_ms) {
	const CommandOutput cmd = RunStudioCli(args, profile_dir, timeout_ms);
	if(!cmd.stdout_text.empty()) {
		try {
			const auto parsed = nlohmann::json::parse(cmd.stdout_text);
			if(parsed.is_object() || parsed.is_array()) {
				return cmd.stdout_text;
			}
		} catch(const std::exception&) {}
	}

	nlohmann::json err = {
		{ "ok", false },
		{ "error", "cli_error" },
		{ "exit_code", cmd.exit_code },
		{ "message", ExtractJsonErrorMessage(nlohmann::json{}, cmd.stderr_text, cmd.spawn_error) },
	};
	return err.dump();
}

} // namespace ygo
