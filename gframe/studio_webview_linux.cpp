#include "studio_webview.h"

#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include <atomic>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

namespace {

std::mutex g_stateMutex;
std::atomic<bool> g_isOpen{ false };
pid_t g_childPid = -1;
bool g_childIsLongLived = false;
std::string g_currentTitle = "EDOPro Custom Studio";

std::string FindExecutableInPath(const char* name) {
	if(!name || !*name)
		return {};
	const char* pathEnv = std::getenv("PATH");
	if(!pathEnv)
		pathEnv = "/usr/local/bin:/usr/bin:/bin";

	std::string pathStr(pathEnv);
	size_t start = 0;
	while(start <= pathStr.size()) {
		size_t end = pathStr.find(':', start);
		if(end == std::string::npos)
			end = pathStr.size();
		std::string dir = pathStr.substr(start, end - start);
		if(dir.empty())
			dir = ".";
		std::string candidate = dir + "/" + name;
		if(access(candidate.c_str(), X_OK) == 0)
			return candidate;
		start = end + 1;
	}
	return {};
}

bool SpawnProcess(const std::string& exePath, const std::vector<std::string>& args, bool longLived) {
	std::vector<const char*> argv;
	argv.reserve(args.size() + 2);
	argv.push_back(exePath.c_str());
	for(const auto& arg : args) {
		argv.push_back(arg.c_str());
	}
	argv.push_back(nullptr);

	const pid_t pid = fork();
	if(pid < 0)
		return false;

	if(pid == 0) {
		execv(exePath.c_str(), const_cast<char* const*>(argv.data()));
		_exit(127);
	}

	if(!longLived) {
		int status = 0;
		waitpid(pid, &status, WNOHANG);
		g_childPid = -1;
		g_childIsLongLived = false;
		return true;
	}

	g_childPid = pid;
	g_childIsLongLived = true;
	return true;
}

void CloseChildLocked() {
	if(g_childPid > 0) {
		int status = 0;
		if(waitpid(g_childPid, &status, WNOHANG) == 0) {
			kill(g_childPid, SIGTERM);
			for(int i = 0; i < 15; ++i) {
				if(waitpid(g_childPid, &status, WNOHANG) != 0)
					break;
				usleep(50000);
			}
			if(waitpid(g_childPid, &status, WNOHANG) == 0) {
				kill(g_childPid, SIGKILL);
				waitpid(g_childPid, &status, 0);
			}
		}
		g_childPid = -1;
	}
	g_childIsLongLived = false;
}

bool IsChildAliveLocked() {
	if(g_childPid <= 0)
		return false;
	int status = 0;
	const pid_t res = waitpid(g_childPid, &status, WNOHANG);
	if(res == 0)
		return true;
	g_childPid = -1;
	g_childIsLongLived = false;
	return false;
}

} // namespace

namespace ygo {

bool StudioWebView::Open(const std::string& url, const std::string& title) {
	if(url.empty())
		return false;

	std::lock_guard<std::mutex> lock(g_stateMutex);
	g_currentTitle = title.empty() ? "EDOPro Custom Studio" : title;
	CloseChildLocked();

	// Prefer a dedicated app-mode browser window or WebKit runtime helper if available.
	const char* appBrowsers[] = {
		"chromium",
		"chromium-browser",
		"google-chrome",
		"microsoft-edge",
		"brave-browser",
	};

	const std::string appFlag = "--app=" + url;
	for(const char* browser : appBrowsers) {
		const std::string exePath = FindExecutableInPath(browser);
		if(!exePath.empty()) {
			if(SpawnProcess(exePath, { appFlag, "--new-window" }, true)) {
				g_isOpen.store(true, std::memory_order_release);
				return true;
			}
		}
	}

	const std::string xdgOpen = FindExecutableInPath("xdg-open");
	if(!xdgOpen.empty() && SpawnProcess(xdgOpen, { url }, false)) {
		g_isOpen.store(true, std::memory_order_release);
		return true;
	}

	g_isOpen.store(false, std::memory_order_release);
	return false;
}

void StudioWebView::Close() {
	std::lock_guard<std::mutex> lock(g_stateMutex);
	CloseChildLocked();
	g_isOpen.store(false, std::memory_order_release);
}

bool StudioWebView::IsOpen() {
	std::lock_guard<std::mutex> lock(g_stateMutex);
	if(g_childIsLongLived) {
		const bool alive = IsChildAliveLocked();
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
