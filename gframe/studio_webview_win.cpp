#include "studio_webview.h"

#ifdef _WIN32

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <objbase.h>
#include <shellapi.h>

#include <atomic>
#include <cstdint>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include "utils.h"

namespace {

constexpr int kTopBarHeight = 40;
constexpr int kCloseButtonId = 1001;
constexpr int kCloseButtonWidth = 136;
constexpr int kCloseButtonHeight = 28;
constexpr int kCloseButtonRightMargin = 14;
constexpr int kCloseButtonTopMargin = 6;
constexpr UINT_PTR kHostSyncTimerId = 1;
constexpr UINT kHostSyncIntervalMs = 100;
constexpr wchar_t kContainerClassName[] = L"EDOProStudioWebViewHost";

const GUID kIidIUnknown = {
	0x00000000, 0x0000, 0x0000, { 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46 }
};
const GUID kIidCreateEnvHandler = {
	0x4e8a3389, 0xc9d8, 0x4bd2, { 0xb6, 0xb5, 0x12, 0x4f, 0xee, 0x6c, 0xc1, 0x4d }
};
const GUID kIidCreateControllerHandler = {
	0x6c4819f3, 0xc9b7, 0x4260, { 0x81, 0x27, 0xc9, 0xf5, 0xbd, 0xe7, 0xf6, 0x8c }
};

bool GuidEquals(REFIID a, const GUID& b) {
	return std::memcmp(&a, &b, sizeof(GUID)) == 0;
}

// Minimal ABI-compatible WebView2 COM interface definitions (no NuGet SDK headers required).
struct ICoreWebView2;
struct ICoreWebView2Controller;
struct ICoreWebView2Environment;

struct ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler : public IUnknown {
	virtual HRESULT STDMETHODCALLTYPE Invoke(HRESULT errorCode, ICoreWebView2Environment* createdEnvironment) = 0;
};

struct ICoreWebView2CreateCoreWebView2ControllerCompletedHandler : public IUnknown {
	virtual HRESULT STDMETHODCALLTYPE Invoke(HRESULT errorCode, ICoreWebView2Controller* createdController) = 0;
};

struct ICoreWebView2Environment : public IUnknown {
	virtual HRESULT STDMETHODCALLTYPE CreateCoreWebView2Controller(
		HWND parentWindow,
		ICoreWebView2CreateCoreWebView2ControllerCompletedHandler* handler) = 0;
	virtual HRESULT STDMETHODCALLTYPE CreateWebResourceResponse(
		IUnknown* content,
		int statusCode,
		LPCWSTR reasonPhrase,
		LPCWSTR headers,
		IUnknown** response) = 0;
	virtual HRESULT STDMETHODCALLTYPE get_BrowserVersionString(LPWSTR* versionInfo) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_NewBrowserVersionAvailable(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_NewBrowserVersionAvailable(int64_t token) = 0;
};

struct ICoreWebView2Controller : public IUnknown {
	virtual HRESULT STDMETHODCALLTYPE get_IsVisible(BOOL* isVisible) = 0;
	virtual HRESULT STDMETHODCALLTYPE put_IsVisible(BOOL isVisible) = 0;
	virtual HRESULT STDMETHODCALLTYPE get_Bounds(RECT* bounds) = 0;
	virtual HRESULT STDMETHODCALLTYPE put_Bounds(RECT bounds) = 0;
	virtual HRESULT STDMETHODCALLTYPE get_ZoomFactor(double* zoomFactor) = 0;
	virtual HRESULT STDMETHODCALLTYPE put_ZoomFactor(double zoomFactor) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_ZoomFactorChanged(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_ZoomFactorChanged(int64_t token) = 0;
	virtual HRESULT STDMETHODCALLTYPE SetBoundsAndZoomFactor(RECT bounds, double zoomFactor) = 0;
	virtual HRESULT STDMETHODCALLTYPE MoveFocus(int reason) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_MoveFocusRequested(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_MoveFocusRequested(int64_t token) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_GotFocus(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_GotFocus(int64_t token) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_LostFocus(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_LostFocus(int64_t token) = 0;
	virtual HRESULT STDMETHODCALLTYPE add_AcceleratorKeyPressed(IUnknown* eventHandler, void* token) = 0;
	virtual HRESULT STDMETHODCALLTYPE remove_AcceleratorKeyPressed(int64_t token) = 0;
	virtual HRESULT STDMETHODCALLTYPE get_ParentWindow(HWND* parentWindow) = 0;
	virtual HRESULT STDMETHODCALLTYPE put_ParentWindow(HWND parentWindow) = 0;
	virtual HRESULT STDMETHODCALLTYPE NotifyParentWindowPositionChanged() = 0;
	virtual HRESULT STDMETHODCALLTYPE Close() = 0;
	virtual HRESULT STDMETHODCALLTYPE get_CoreWebView2(ICoreWebView2** coreWebView2) = 0;
};

struct ICoreWebView2 : public IUnknown {
	virtual HRESULT STDMETHODCALLTYPE get_Settings(IUnknown** settings) = 0;
	virtual HRESULT STDMETHODCALLTYPE get_Source(LPWSTR* uri) = 0;
	virtual HRESULT STDMETHODCALLTYPE Navigate(LPCWSTR uri) = 0;
	virtual HRESULT STDMETHODCALLTYPE NavigateToString(LPCWSTR htmlContent) = 0;
};

using PFN_CreateCoreWebView2EnvironmentWithOptions = HRESULT(STDAPICALLTYPE*)(
	PCWSTR browserExecutableFolder,
	PCWSTR userDataFolder,
	IUnknown* environmentOptions,
	ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler* environmentCreatedHandler);

using PFN_CoInitializeEx = HRESULT(WINAPI*)(LPVOID pvReserved, DWORD dwCoInit);

std::mutex g_stateMutex;
std::atomic<bool> g_isOpen{ false };
uint64_t g_sessionGen = 0;

// Fallback Edge / Shell state
HANDLE g_processHandle = nullptr;
DWORD g_processId = 0;

// In-window WebView2 host state
HMODULE g_webView2Loader = nullptr;
PFN_CreateCoreWebView2EnvironmentWithOptions g_createEnvFn = nullptr;
bool g_comAttempted = false;
bool g_classRegistered = false;
HWND g_hostHwnd = nullptr;
HWND g_containerHwnd = nullptr;
HWND g_closeButtonHwnd = nullptr;
HFONT g_uiFont = nullptr;
ICoreWebView2Controller* g_controller = nullptr;
ICoreWebView2* g_webView = nullptr;

std::string g_currentTitle = "EDOPro Custom Studio";
std::wstring g_currentTitleWide = L"EDOPro Custom Studio";
std::wstring g_pendingUrl;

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

std::wstring GetExeDirectory() {
	wchar_t path[MAX_PATH * 4] = {};
	const DWORD len = GetModuleFileNameW(nullptr, path, static_cast<DWORD>(sizeof(path) / sizeof(path[0])));
	if(len == 0 || len >= (sizeof(path) / sizeof(path[0])))
		return {};
	std::wstring full(path, len);
	const size_t pos = full.find_last_of(L"\\/");
	if(pos == std::wstring::npos)
		return {};
	return full.substr(0, pos);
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

void EnsureComApartmentInitialized() {
	if(g_comAttempted)
		return;
	g_comAttempted = true;
	HMODULE ole32 = GetModuleHandleW(L"ole32.dll");
	if(!ole32)
		ole32 = LoadLibraryW(L"ole32.dll");
	if(ole32) {
		auto pCoInitEx = function_cast<PFN_CoInitializeEx>(GetProcAddress(ole32, "CoInitializeEx"));
		if(pCoInitEx) {
			pCoInitEx(nullptr, COINIT_APARTMENTTHREADED);
		}
	}
}

bool EnsureWebView2LoaderLoaded() {
	if(g_createEnvFn)
		return true;
	if(!g_webView2Loader) {
		const std::wstring exeDir = GetExeDirectory();
		if(!exeDir.empty()) {
			const std::wstring candidates[] = {
				exeDir + L"\\WebView2Loader.dll",
				exeDir + L"\\studio_runtime\\webview2\\WebView2Loader.dll",
			};
			for(const auto& cand : candidates) {
				const DWORD attrs = GetFileAttributesW(cand.c_str());
				if(attrs != INVALID_FILE_ATTRIBUTES && !(attrs & FILE_ATTRIBUTE_DIRECTORY)) {
					g_webView2Loader = LoadLibraryW(cand.c_str());
					if(g_webView2Loader)
						break;
				}
			}
		}
		if(!g_webView2Loader) {
			g_webView2Loader = LoadLibraryW(L"WebView2Loader.dll");
		}
	}
	if(!g_webView2Loader)
		return false;
	g_createEnvFn = function_cast<PFN_CreateCoreWebView2EnvironmentWithOptions>(
		GetProcAddress(g_webView2Loader, "CreateCoreWebView2EnvironmentWithOptions"));
	return g_createEnvFn != nullptr;
}

bool IsProcessTopLevelHostCandidate(HWND hwnd, HWND excludedContainer) {
	if(!hwnd || hwnd == excludedContainer || !IsWindow(hwnd) || !IsWindowVisible(hwnd))
		return false;
	DWORD pid = 0;
	GetWindowThreadProcessId(hwnd, &pid);
	if(pid != GetCurrentProcessId())
		return false;
	if(GetWindow(hwnd, GW_OWNER) != nullptr)
		return false;
	return true;
}

struct EnumHostCtx {
	DWORD pid;
	HWND excluded;
	HWND found;
};

BOOL CALLBACK EnumHostWindowProc(HWND hwnd, LPARAM lParam) {
	auto* ctx = reinterpret_cast<EnumHostCtx*>(lParam);
	if(!ctx)
		return FALSE;
	if(hwnd == ctx->excluded || !IsWindowVisible(hwnd))
		return TRUE;
	DWORD pid = 0;
	GetWindowThreadProcessId(hwnd, &pid);
	if(pid == ctx->pid && GetWindow(hwnd, GW_OWNER) == nullptr) {
		RECT rc{};
		if(GetClientRect(hwnd, &rc) && (rc.right - rc.left) >= 200 && (rc.bottom - rc.top) >= 150) {
			ctx->found = hwnd;
			return FALSE;
		}
	}
	return TRUE;
}

HWND FindEdoProHostWindow(HWND excludedContainer) {
	HWND active = GetActiveWindow();
	if(IsProcessTopLevelHostCandidate(active, excludedContainer))
		return active;

	HWND fg = GetForegroundWindow();
	if(IsProcessTopLevelHostCandidate(fg, excludedContainer))
		return fg;

	EnumHostCtx ctx{ GetCurrentProcessId(), excludedContainer, nullptr };
	EnumWindows(EnumHostWindowProc, reinterpret_cast<LPARAM>(&ctx));
	if(ctx.found)
		return ctx.found;

	HWND irr = FindWindowW(L"CIrrDeviceWin32", nullptr);
	if(IsProcessTopLevelHostCandidate(irr, excludedContainer))
		return irr;

	return nullptr;
}

void UpdateContainerLayout(HWND containerHwnd, int width, int height) {
	if(width <= 0 || height <= 0)
		return;

	HWND closeBtn = nullptr;
	ICoreWebView2Controller* controller = nullptr;
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		if(containerHwnd != g_containerHwnd)
			return;
		closeBtn = g_closeButtonHwnd;
		controller = g_controller;
		if(controller)
			controller->AddRef();
	}

	if(closeBtn && IsWindow(closeBtn)) {
		const int btnX = (width - kCloseButtonWidth - kCloseButtonRightMargin > 8)
			? (width - kCloseButtonWidth - kCloseButtonRightMargin)
			: 8;
		SetWindowPos(closeBtn, nullptr, btnX, kCloseButtonTopMargin, kCloseButtonWidth, kCloseButtonHeight, SWP_NOZORDER | SWP_NOACTIVATE);
	}

	if(controller) {
		RECT webBounds{};
		webBounds.left = 0;
		webBounds.top = (height > kTopBarHeight) ? kTopBarHeight : 0;
		webBounds.right = width;
		webBounds.bottom = height;
		controller->put_Bounds(webBounds);
		controller->NotifyParentWindowPositionChanged();
		controller->Release();
	}
}

void TeardownWebViewHost() {
	ICoreWebView2* webView = nullptr;
	ICoreWebView2Controller* controller = nullptr;
	HWND container = nullptr;
	HWND host = nullptr;

	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		++g_sessionGen;
		webView = g_webView;
		g_webView = nullptr;
		controller = g_controller;
		g_controller = nullptr;
		container = g_containerHwnd;
		g_containerHwnd = nullptr;
		g_closeButtonHwnd = nullptr;
		host = g_hostHwnd;
		g_hostHwnd = nullptr;
	}

	if(webView) {
		webView->Release();
	}
	if(controller) {
		controller->Close();
		controller->Release();
	}
	if(container && IsWindow(container)) {
		KillTimer(container, kHostSyncTimerId);
		DestroyWindow(container);
	}
	if(host && IsWindow(host)) {
		SetFocus(host);
	}
}

void FallbackToBrowserAfterWebViewFailure(uint64_t expectedGen) {
	std::wstring urlToOpen;
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		if(expectedGen != g_sessionGen)
			return;
		urlToOpen = g_pendingUrl;
	}

	TeardownWebViewHost();

	std::lock_guard<std::mutex> lock(g_stateMutex);
	if(urlToOpen.empty()) {
		g_isOpen.store(false, std::memory_order_release);
		return;
	}
	CloseTrackedProcessLocked();
	if(LaunchEdgeAppModeLocked(urlToOpen) || LaunchShellFallbackLocked(urlToOpen)) {
		g_isOpen.store(true, std::memory_order_release);
	} else {
		g_isOpen.store(false, std::memory_order_release);
	}
}

LRESULT CALLBACK StudioContainerWndProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
	switch(msg) {
		case WM_CREATE: {
			HFONT font = nullptr;
			{
				std::lock_guard<std::mutex> lock(g_stateMutex);
				if(!g_uiFont) {
					g_uiFont = CreateFontW(
						-14, 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
						DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
						CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS, L"Segoe UI");
				}
				font = g_uiFont;
			}

			RECT rc{};
			GetClientRect(hwnd, &rc);
			const int width = rc.right - rc.left;
			const int btnX = (width - kCloseButtonWidth - kCloseButtonRightMargin > 8)
				? (width - kCloseButtonWidth - kCloseButtonRightMargin)
				: 8;

			HWND btn = CreateWindowExW(
				0,
				L"BUTTON",
				L"Back to EDOPro",
				WS_CHILD | WS_VISIBLE | BS_OWNERDRAW,
				btnX,
				kCloseButtonTopMargin,
				kCloseButtonWidth,
				kCloseButtonHeight,
				hwnd,
				reinterpret_cast<HMENU>(static_cast<INT_PTR>(kCloseButtonId)),
				GetModuleHandleW(nullptr),
				nullptr);
			if(btn && font) {
				SendMessageW(btn, WM_SETFONT, reinterpret_cast<WPARAM>(font), TRUE);
			}

			{
				std::lock_guard<std::mutex> lock(g_stateMutex);
				g_closeButtonHwnd = btn;
			}
			SetTimer(hwnd, kHostSyncTimerId, kHostSyncIntervalMs, nullptr);
			return 0;
		}
		case WM_SIZE: {
			const int width = static_cast<int>(LOWORD(lParam));
			const int height = static_cast<int>(HIWORD(lParam));
			UpdateContainerLayout(hwnd, width, height);
			InvalidateRect(hwnd, nullptr, FALSE);
			return 0;
		}
		case WM_TIMER: {
			if(wParam == kHostSyncTimerId) {
				HWND host = nullptr;
				{
					std::lock_guard<std::mutex> lock(g_stateMutex);
					if(hwnd != g_containerHwnd)
						return 0;
					host = g_hostHwnd;
				}
				if(host) {
					if(!IsWindow(host)) {
						ygo::StudioWebView::Close();
						return 0;
					}
					RECT hostRc{};
					RECT curRc{};
					if(GetClientRect(host, &hostRc) && GetClientRect(hwnd, &curRc)) {
						const int hw = hostRc.right - hostRc.left;
						const int hh = hostRc.bottom - hostRc.top;
						const int cw = curRc.right - curRc.left;
						const int ch = curRc.bottom - curRc.top;
						if(hw > 0 && hh > 0 && (hw != cw || hh != ch)) {
							SetWindowPos(hwnd, HWND_TOP, 0, 0, hw, hh, SWP_NOACTIVATE);
						}
					}
				}
			}
			return 0;
		}
		case WM_PAINT: {
			PAINTSTRUCT ps{};
			HDC hdc = BeginPaint(hwnd, &ps);
			if(hdc) {
				RECT rc{};
				GetClientRect(hwnd, &rc);

				HBRUSH bgBrush = CreateSolidBrush(RGB(18, 23, 31));
				FillRect(hdc, &rc, bgBrush);
				DeleteObject(bgBrush);

				RECT topBarRc{ 0, 0, rc.right, (rc.bottom > kTopBarHeight) ? kTopBarHeight : rc.bottom };
				HBRUSH topBrush = CreateSolidBrush(RGB(20, 26, 36));
				FillRect(hdc, &topBarRc, topBrush);
				DeleteObject(topBrush);

				if(rc.bottom > kTopBarHeight) {
					RECT divRc{ 0, kTopBarHeight - 1, rc.right, kTopBarHeight };
					HBRUSH divBrush = CreateSolidBrush(RGB(44, 52, 66));
					FillRect(hdc, &divRc, divBrush);
					DeleteObject(divBrush);
				}

				std::wstring titleText;
				HFONT font = nullptr;
				{
					std::lock_guard<std::mutex> lock(g_stateMutex);
					titleText = g_currentTitleWide;
					font = g_uiFont;
				}

				RECT textRc{
					16,
					0,
					(rc.right - kCloseButtonWidth - kCloseButtonRightMargin - 12 > 120)
						? (rc.right - kCloseButtonWidth - kCloseButtonRightMargin - 12)
						: rc.right - 8,
					kTopBarHeight - 1
				};
				HGDIOBJ prevFont = font ? SelectObject(hdc, font) : nullptr;
				SetBkMode(hdc, TRANSPARENT);
				SetTextColor(hdc, RGB(235, 242, 252));
				DrawTextW(hdc, titleText.c_str(), -1, &textRc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
				if(prevFont)
					SelectObject(hdc, prevFont);
			}
			EndPaint(hwnd, &ps);
			return 0;
		}
		case WM_DRAWITEM: {
			const auto* dis = reinterpret_cast<const DRAWITEMSTRUCT*>(lParam);
			if(dis && dis->CtlID == static_cast<UINT>(kCloseButtonId)) {
				const bool pressed = (dis->itemState & ODS_SELECTED) != 0;
				const COLORREF fillCol = pressed ? RGB(52, 65, 87) : RGB(36, 45, 61);
				HBRUSH fillBrush = CreateSolidBrush(fillCol);
				FillRect(dis->hDC, &dis->rcItem, fillBrush);
				DeleteObject(fillBrush);

				HBRUSH borderBrush = CreateSolidBrush(RGB(74, 88, 112));
				FrameRect(dis->hDC, &dis->rcItem, borderBrush);
				DeleteObject(borderBrush);

				HFONT font = nullptr;
				{
					std::lock_guard<std::mutex> lock(g_stateMutex);
					font = g_uiFont;
				}
				HGDIOBJ prevFont = font ? SelectObject(dis->hDC, font) : nullptr;
				SetBkMode(dis->hDC, TRANSPARENT);
				SetTextColor(dis->hDC, RGB(235, 242, 252));
				RECT textRc = dis->rcItem;
				DrawTextW(dis->hDC, L"Back to EDOPro", -1, &textRc, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
				if(prevFont)
					SelectObject(dis->hDC, prevFont);
				return TRUE;
			}
			break;
		}
		case WM_COMMAND: {
			if(LOWORD(wParam) == kCloseButtonId && HIWORD(wParam) == BN_CLICKED) {
				ygo::StudioWebView::Close();
				return 0;
			}
			break;
		}
		case WM_SETFOCUS: {
			ICoreWebView2Controller* controller = nullptr;
			{
				std::lock_guard<std::mutex> lock(g_stateMutex);
				if(hwnd == g_containerHwnd && g_controller) {
					controller = g_controller;
					controller->AddRef();
				}
			}
			if(controller) {
				controller->MoveFocus(0);
				controller->Release();
			}
			return 0;
		}
		case WM_CLOSE: {
			ygo::StudioWebView::Close();
			return 0;
		}
		case WM_DESTROY: {
			KillTimer(hwnd, kHostSyncTimerId);
			return 0;
		}
		default:
			break;
	}
	return DefWindowProcW(hwnd, msg, wParam, lParam);
}

bool EnsureContainerClassRegistered() {
	if(g_classRegistered)
		return true;
	WNDCLASSEXW wc{};
	wc.cbSize = sizeof(wc);
	wc.style = CS_HREDRAW | CS_VREDRAW;
	wc.lpfnWndProc = StudioContainerWndProc;
	wc.hInstance = GetModuleHandleW(nullptr);
	wc.hCursor = LoadCursorW(nullptr, IDC_ARROW);
	wc.hbrBackground = nullptr;
	wc.lpszClassName = kContainerClassName;
	if(RegisterClassExW(&wc) == 0 && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) {
		return false;
	}
	g_classRegistered = true;
	return true;
}

class ControllerCompletedHandler final : public ICoreWebView2CreateCoreWebView2ControllerCompletedHandler {
public:
	explicit ControllerCompletedHandler(uint64_t sessionGen)
		: refCount_(1), sessionGen_(sessionGen) {}

	HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppvObject) override {
		if(!ppvObject)
			return E_POINTER;
		*ppvObject = nullptr;
		if(GuidEquals(riid, kIidIUnknown) || GuidEquals(riid, kIidCreateControllerHandler)) {
			*ppvObject = static_cast<ICoreWebView2CreateCoreWebView2ControllerCompletedHandler*>(this);
			AddRef();
			return S_OK;
		}
		return E_NOINTERFACE;
	}

	ULONG STDMETHODCALLTYPE AddRef() override {
		return refCount_.fetch_add(1, std::memory_order_relaxed) + 1;
	}

	ULONG STDMETHODCALLTYPE Release() override {
		const ULONG next = refCount_.fetch_sub(1, std::memory_order_acq_rel) - 1;
		if(next == 0)
			delete this;
		return next;
	}

	HRESULT STDMETHODCALLTYPE Invoke(HRESULT errorCode, ICoreWebView2Controller* createdController) override {
		if(FAILED(errorCode) || !createdController) {
			FallbackToBrowserAfterWebViewFailure(sessionGen_);
			return S_OK;
		}

		ICoreWebView2* coreWebView = nullptr;
		if(FAILED(createdController->get_CoreWebView2(&coreWebView)) || !coreWebView) {
			FallbackToBrowserAfterWebViewFailure(sessionGen_);
			return S_OK;
		}

		HWND containerHwnd = nullptr;
		std::wstring urlToLoad;
		{
			std::lock_guard<std::mutex> lock(g_stateMutex);
			if(sessionGen_ != g_sessionGen || !g_containerHwnd || !IsWindow(g_containerHwnd)) {
				coreWebView->Release();
				createdController->Close();
				return S_OK;
			}
			if(g_webView)
				g_webView->Release();
			if(g_controller) {
				g_controller->Close();
				g_controller->Release();
			}
			createdController->AddRef();
			g_controller = createdController;
			g_webView = coreWebView;
			containerHwnd = g_containerHwnd;
			urlToLoad = g_pendingUrl;
		}

		RECT rc{};
		GetClientRect(containerHwnd, &rc);
		RECT webBounds{};
		webBounds.left = 0;
		webBounds.top = ((rc.bottom - rc.top) > kTopBarHeight) ? kTopBarHeight : 0;
		webBounds.right = rc.right - rc.left;
		webBounds.bottom = rc.bottom - rc.top;

		createdController->put_Bounds(webBounds);
		createdController->put_IsVisible(TRUE);
		createdController->MoveFocus(0);
		if(!urlToLoad.empty()) {
			coreWebView->Navigate(urlToLoad.c_str());
		}
		return S_OK;
	}

private:
	std::atomic<ULONG> refCount_;
	uint64_t sessionGen_;
};

class EnvCompletedHandler final : public ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler {
public:
	explicit EnvCompletedHandler(uint64_t sessionGen, HWND containerHwnd)
		: refCount_(1), sessionGen_(sessionGen), containerHwnd_(containerHwnd) {}

	HRESULT STDMETHODCALLTYPE QueryInterface(REFIID riid, void** ppvObject) override {
		if(!ppvObject)
			return E_POINTER;
		*ppvObject = nullptr;
		if(GuidEquals(riid, kIidIUnknown) || GuidEquals(riid, kIidCreateEnvHandler)) {
			*ppvObject = static_cast<ICoreWebView2CreateCoreWebView2EnvironmentCompletedHandler*>(this);
			AddRef();
			return S_OK;
		}
		return E_NOINTERFACE;
	}

	ULONG STDMETHODCALLTYPE AddRef() override {
		return refCount_.fetch_add(1, std::memory_order_relaxed) + 1;
	}

	ULONG STDMETHODCALLTYPE Release() override {
		const ULONG next = refCount_.fetch_sub(1, std::memory_order_acq_rel) - 1;
		if(next == 0)
			delete this;
		return next;
	}

	HRESULT STDMETHODCALLTYPE Invoke(HRESULT errorCode, ICoreWebView2Environment* createdEnvironment) override {
		if(FAILED(errorCode) || !createdEnvironment) {
			FallbackToBrowserAfterWebViewFailure(sessionGen_);
			return S_OK;
		}

		{
			std::lock_guard<std::mutex> lock(g_stateMutex);
			if(sessionGen_ != g_sessionGen || containerHwnd_ != g_containerHwnd || !IsWindow(containerHwnd_)) {
				return S_OK;
			}
		}

		auto* controllerHandler = new ControllerCompletedHandler(sessionGen_);
		const HRESULT hr = createdEnvironment->CreateCoreWebView2Controller(containerHwnd_, controllerHandler);
		controllerHandler->Release();
		if(FAILED(hr)) {
			FallbackToBrowserAfterWebViewFailure(sessionGen_);
		}
		return S_OK;
	}

private:
	std::atomic<ULONG> refCount_;
	uint64_t sessionGen_;
	HWND containerHwnd_;
};

bool TryOpenInWindowWebView2(const std::wstring& wurl, const std::wstring& wtitle) {
	EnsureComApartmentInitialized();
	if(!EnsureWebView2LoaderLoaded() || !EnsureContainerClassRegistered())
		return false;

	HWND hostHwnd = FindEdoProHostWindow(nullptr);
	HWND containerHwnd = nullptr;
	if(hostHwnd) {
		RECT rc{};
		GetClientRect(hostHwnd, &rc);
		const int width = ((rc.right - rc.left) >= 320) ? (rc.right - rc.left) : 1280;
		const int height = ((rc.bottom - rc.top) >= 240) ? (rc.bottom - rc.top) : 720;
		containerHwnd = CreateWindowExW(
			0,
			kContainerClassName,
			wtitle.c_str(),
			WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
			0,
			0,
			width,
			height,
			hostHwnd,
			nullptr,
			GetModuleHandleW(nullptr),
			nullptr);
		if(containerHwnd) {
			SetWindowPos(containerHwnd, HWND_TOP, 0, 0, width, height, SWP_SHOWWINDOW);
		}
	} else {
		const int screenW = GetSystemMetrics(SM_CXSCREEN);
		const int screenH = GetSystemMetrics(SM_CYSCREEN);
		const int width = 1280;
		const int height = 800;
		const int x = (screenW > width) ? (screenW - width) / 2 : 0;
		const int y = (screenH > height) ? (screenH - height) / 2 : 0;
		containerHwnd = CreateWindowExW(
			0,
			kContainerClassName,
			wtitle.c_str(),
			WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN | WS_VISIBLE,
			x,
			y,
			width,
			height,
			nullptr,
			nullptr,
			GetModuleHandleW(nullptr),
			nullptr);
	}

	if(!containerHwnd)
		return false;

	uint64_t sessionGen = 0;
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		++g_sessionGen;
		sessionGen = g_sessionGen;
		g_hostHwnd = hostHwnd;
		g_containerHwnd = containerHwnd;
		g_currentTitleWide = wtitle;
		g_pendingUrl = wurl;
		g_isOpen.store(true, std::memory_order_release);
	}

	const std::wstring userDataDir = GetStudioUserDataDir();
	auto* envHandler = new EnvCompletedHandler(sessionGen, containerHwnd);
	const HRESULT hr = g_createEnvFn(
		nullptr,
		userDataDir.empty() ? nullptr : userDataDir.c_str(),
		nullptr,
		envHandler);
	envHandler->Release();

	if(FAILED(hr)) {
		TeardownWebViewHost();
		return false;
	}

	SetFocus(containerHwnd);
	return true;
}

} // namespace

namespace ygo {

bool StudioWebView::Open(const std::string& url, const std::string& title) {
	if(url.empty())
		return false;

	const std::wstring wurl = Utf8ToWide(url);
	if(wurl.empty())
		return false;

	const std::string resolvedTitle = title.empty() ? "EDOPro Custom Studio" : title;
	const std::wstring wtitle = Utf8ToWide(resolvedTitle);

	// If an in-window WebView2 container is already active, update in-place.
	{
		ICoreWebView2* webView = nullptr;
		HWND container = nullptr;
		bool reuseContainer = false;
		{
			std::lock_guard<std::mutex> lock(g_stateMutex);
			g_currentTitle = resolvedTitle;
			g_currentTitleWide = wtitle.empty() ? L"EDOPro Custom Studio" : wtitle;
			if(g_containerHwnd && IsWindow(g_containerHwnd)) {
				reuseContainer = true;
				container = g_containerHwnd;
				g_pendingUrl = wurl;
				if(g_webView) {
					webView = g_webView;
					webView->AddRef();
				}
			}
		}
		if(reuseContainer) {
			if(webView) {
				webView->Navigate(wurl.c_str());
				webView->Release();
			}
			InvalidateRect(container, nullptr, FALSE);
			SetWindowPos(container, HWND_TOP, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW);
			g_isOpen.store(true, std::memory_order_release);
			return true;
		}
	}

	TeardownWebViewHost();
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		g_currentTitle = resolvedTitle;
		g_currentTitleWide = wtitle.empty() ? L"EDOPro Custom Studio" : wtitle;
		CloseTrackedProcessLocked();
	}

	if(TryOpenInWindowWebView2(wurl, wtitle.empty() ? L"EDOPro Custom Studio" : wtitle)) {
		return true;
	}

	std::lock_guard<std::mutex> lock(g_stateMutex);
	if(LaunchEdgeAppModeLocked(wurl) || LaunchShellFallbackLocked(wurl)) {
		g_isOpen.store(true, std::memory_order_release);
		return true;
	}

	g_isOpen.store(false, std::memory_order_release);
	return false;
}

void StudioWebView::Close() {
	TeardownWebViewHost();
	std::lock_guard<std::mutex> lock(g_stateMutex);
	CloseTrackedProcessLocked();
	g_isOpen.store(false, std::memory_order_release);
}

bool StudioWebView::IsOpen() {
	HWND container = nullptr;
	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		container = g_containerHwnd;
	}
	if(container) {
		if(IsWindow(container)) {
			g_isOpen.store(true, std::memory_order_release);
			return true;
		}
		TeardownWebViewHost();
		g_isOpen.store(false, std::memory_order_release);
		return false;
	}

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

bool StudioWebView::PumpEvents() {
	return false;
}

} // namespace ygo

#endif // _WIN32
