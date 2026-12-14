#include "studio_webview.h"

#ifdef _WIN32

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <shellapi.h>

#include <atomic>
#include <mutex>
#include <string>
#include <vector>

namespace {

std::mutex g_stateMutex;
std::atomic<bool> g_isOpen{ false };
HANDLE g_processHandle = nullptr;
DWORD g_processId = 0;
std::string g_currentTitle = "EDOPro Custom Studio";

std::wstring Utf8ToWide(const std::string& input) {
	if(input.empty())
		return {};
	const int needed = MultiByteToWideChar(CP_UTF8, 0, input.data(), static_cast<int>(input.size()), nullptr, 0);
	if(needed <= 0)
		return {};
	std::wstring out(static_cast<size_t>(needed), L'\0');
	MultiByteToWideChar(CP_UTF8, 0, input.data(), static_cast<int>(input.size()), &out[0], needed);
	return out;
}

std::wstring EscapeArg(const std::wstring& arg) {
	std::wstring out = L"\"";
	for(wchar_t ch : arg) {
		if(ch == L'"')
			out += L"\\\"";
		else
			out += ch;
	}
	out += L"\"";
	return out;
}

std::wstring FindEdgeExecutable() {
	wchar_t buffer[MAX_PATH] = {};
	if(SearchPathW(nullptr, L"msedge.exe", nullptr, MAX_PATH, buffer, nullptr) > 0) {
		return buffer;
	}

	const wchar_t* envCandidates[] = {
		L"ProgramFiles(x86)",
		L"ProgramFiles",
		L"LocalAppData",
	};
	for(const wchar_t* envName : envCandidates) {
		wchar_t base[MAX_PATH] = {};
		const DWORD len = GetEnvironmentVariableW(envName, base, MAX_PATH);
		if(len == 0 || len >= MAX_PATH)
			continue;
		std::wstring candidate(base);
		candidate += L"\\Microsoft\\Edge\\Application\\msedge.exe";
		const DWORD attrs = GetFileAttributesW(candidate.c_str());
		if(attrs != INVALID_FILE_ATTRIBUTES && !(attrs & FILE_ATTRIBUTE_DIRECTORY)) {
			return candidate;
		}
	}
	return {};
}

std::wstring GetStudioUserDataDir() {
	wchar_t tempPath[MAX_PATH] = {};
	const DWORD len = GetTempPathW(MAX_PATH, tempPath);
	if(len == 0 || len >= MAX_PATH)
		return {};
	std::wstring dir(tempPath);
	dir += L"edopro-studio-webview";
	CreateDirectoryW(dir.c_str(), nullptr);
	return dir;
}

BOOL CALLBACK CloseProcessWindowsProc(HWND hwnd, LPARAM lParam) {
	const DWORD targetPid = static_cast<DWORD>(lParam);
	DWORD windowPid = 0;
	GetWindowThreadProcessId(hwnd, &windowPid);
	if(windowPid == targetPid) {
		PostMessageW(hwnd, WM_CLOSE, 0, 0);
	}
	return TRUE;
}

void CloseTrackedProcessLocked() {
	if(g_processHandle) {
		if(WaitForSingleObject(g_processHandle, 0) == WAIT_TIMEOUT) {
			if(g_processId != 0) {
				EnumWindows(CloseProcessWindowsProc, static_cast<LPARAM>(g_processId));
			}
			if(WaitForSingleObject(g_processHandle, 1500) == WAIT_TIMEOUT) {
				TerminateProcess(g_processHandle, 0);
			}
		}
		CloseHandle(g_processHandle);
		g_processHandle = nullptr;
	}
	g_processId = 0;
}

bool IsTrackedProcessAliveLocked() {
	if(!g_processHandle)
		return false;
	if(WaitForSingleObject(g_processHandle, 0) == WAIT_TIMEOUT)
		return true;
	CloseHandle(g_processHandle);
	g_processHandle = nullptr;
	g_processId = 0;
	return false;
}

bool LaunchEdgeAppModeLocked(const std::wstring& url) {
	const std::wstring edgePath = FindEdgeExecutable();
	if(edgePath.empty())
		return false;

	std::wstring cmdLine = EscapeArg(edgePath);
	cmdLine += L" --app=" + EscapeArg(url);
	cmdLine += L" --new-window";

	const std::wstring profileDir = GetStudioUserDataDir();
	if(!profileDir.empty()) {
		cmdLine += L" --user-data-dir=" + EscapeArg(profileDir);
	}

	std::vector<wchar_t> mutableCmd(cmdLine.begin(), cmdLine.end());
	mutableCmd.push_back(L'\0');

	STARTUPINFOW si{};
	si.cb = sizeof(si);
	PROCESS_INFORMATION pi{};
	if(!CreateProcessW(edgePath.c_str(), mutableCmd.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi)) {
		return false;
	}

	CloseHandle(pi.hThread);
	g_processHandle = pi.hProcess;
	g_processId = pi.dwProcessId;
	return true;
}

bool LaunchShellFallbackLocked(const std::wstring& url) {
	const HINSTANCE res = ShellExecuteW(nullptr, L"open", url.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
	return reinterpret_cast<INT_PTR>(res) > 32;
}

} // namespace

namespace ygo {

bool StudioWebView::Open(const std::string& url, const std::string& title) {
	if(url.empty())
		return false;

	const std::wstring wurl = Utf8ToWide(url);
	if(wurl.empty())
		return false;

	std::lock_guard<std::mutex> lock(g_stateMutex);
	g_currentTitle = title.empty() ? "EDOPro Custom Studio" : title;
	CloseTrackedProcessLocked();

	if(LaunchEdgeAppModeLocked(wurl) || LaunchShellFallbackLocked(wurl)) {
		g_isOpen.store(true, std::memory_order_release);
		return true;
	}

	g_isOpen.store(false, std::memory_order_release);
	return false;
}

void StudioWebView::Close() {
	std::lock_guard<std::mutex> lock(g_stateMutex);
	CloseTrackedProcessLocked();
	g_isOpen.store(false, std::memory_order_release);
}

bool StudioWebView::IsOpen() {
	std::lock_guard<std::mutex> lock(g_stateMutex);
	if(g_processHandle) {
		const bool alive = IsTrackedProcessAliveLocked();
		g_isOpen.store(alive, std::memory_order_release);
		return alive;
	}
	return g_isOpen.load(std::memory_order_acquire);
}

bool StudioWebView::Navigate(const std::string& url) {
	if(url.empty())
		return false;
	std::string titleCopy;
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		titleCopy = g_currentTitle;
	}
	return Open(url, titleCopy);
}

} // namespace ygo

#endif // _WIN32
