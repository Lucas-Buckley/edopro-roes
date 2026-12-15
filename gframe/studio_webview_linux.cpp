#include "studio_webview.h"

#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

#include <atomic>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#ifndef MSG_NOSIGNAL
#define MSG_NOSIGNAL 0
#endif

namespace {

std::mutex g_stateMutex;
std::atomic<bool> g_isOpen{ false };
pid_t g_childPid = -1;
int g_cmdSockFd = -1;
bool g_childIsLongLived = false;
bool g_childIsWebKit = false;
std::string g_currentTitle = "EDOPro Custom Studio";

template <typename Fn>
bool LoadSymbol(void* handle, const char* name, Fn& out) {
	if(!handle) {
		out = nullptr;
		return false;
	}
	void* sym = dlsym(handle, name);
	if(!sym) {
		out = nullptr;
		return false;
	}
	std::memcpy(&out, &sym, sizeof(out));
	return true;
}

template <typename Fn>
bool LoadSymbolAny(void* primary, void* secondary, void* tertiary, const char* name, Fn& out) {
	return LoadSymbol(primary, name, out)
		|| LoadSymbol(secondary, name, out)
		|| LoadSymbol(tertiary, name, out);
}

bool SetCloexec(int fd) {
	const int flags = fcntl(fd, F_GETFD);
	if(flags < 0)
		return false;
	return fcntl(fd, F_SETFD, flags | FD_CLOEXEC) == 0;
}

bool WriteAllNoSigpipe(int fd, const char* data, size_t len) {
	size_t offset = 0;
	while(offset < len) {
		const ssize_t n = send(fd, data + offset, len - offset, MSG_NOSIGNAL);
		if(n > 0) {
			offset += static_cast<size_t>(n);
			continue;
		}
		if(n < 0 && errno == EINTR)
			continue;
		return false;
	}
	return true;
}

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

// Minimal X11 dynamic lookup to discover EDOPro's X11 Window ID without linking libX11.
struct XWindowAttrsMin {
	int x;
	int y;
	int width;
	int height;
	int border_width;
	int depth;
	void* visual;
	unsigned long root;
	int c_class;
	int bit_gravity;
	int win_gravity;
	int backing_store;
	unsigned long backing_planes;
	unsigned long backing_pixel;
	int save_under;
	unsigned long colormap;
	int map_installed;
	int map_state;
	long all_event_masks;
	long your_event_mask;
	long do_not_propagate_mask;
	int override_redirect;
	void* screen;
};

struct X11Api {
	void* lib{ nullptr };
	void* (*XOpenDisplay)(const char*) { nullptr };
	int (*XCloseDisplay)(void*) { nullptr };
	unsigned long (*XDefaultRootWindow)(void*) { nullptr };
	unsigned long (*XInternAtom)(void*, const char*, int) { nullptr };
	int (*XGetWindowProperty)(void*, unsigned long, unsigned long, long, long, int, unsigned long,
		unsigned long*, int*, unsigned long*, unsigned long*, unsigned char**) { nullptr };
	int (*XFree)(void*) { nullptr };
	int (*XQueryTree)(void*, unsigned long, unsigned long*, unsigned long*, unsigned long**, unsigned int*) { nullptr };
	int (*XGetInputFocus)(void*, unsigned long*, int*) { nullptr };
	int (*XReparentWindow)(void*, unsigned long, unsigned long, int, int) { nullptr };
	int (*XGetWindowAttributes)(void*, unsigned long, XWindowAttrsMin*) { nullptr };
	int (*XResizeWindow)(void*, unsigned long, unsigned int, unsigned int) { nullptr };
	int (*XMapRaised)(void*, unsigned long) { nullptr };
	int (*XSetInputFocus)(void*, unsigned long, int, unsigned long) { nullptr };
	int (*XFlush)(void*) { nullptr };
	int (*XSync)(void*, int) { nullptr };
	void* (*XSetErrorHandler)(int (*)(void*, void*)) { nullptr };

	bool Load() {
		if(lib)
			return true;
		lib = dlopen("libX11.so.6", RTLD_LAZY | RTLD_LOCAL);
		if(!lib)
			lib = dlopen("libX11.so", RTLD_LAZY | RTLD_LOCAL);
		if(!lib)
			return false;
		const bool ok = LoadSymbol(lib, "XOpenDisplay", XOpenDisplay)
			&& LoadSymbol(lib, "XCloseDisplay", XCloseDisplay)
			&& LoadSymbol(lib, "XDefaultRootWindow", XDefaultRootWindow)
			&& LoadSymbol(lib, "XInternAtom", XInternAtom)
			&& LoadSymbol(lib, "XGetWindowProperty", XGetWindowProperty)
			&& LoadSymbol(lib, "XFree", XFree)
			&& LoadSymbol(lib, "XQueryTree", XQueryTree)
			&& LoadSymbol(lib, "XGetInputFocus", XGetInputFocus)
			&& LoadSymbol(lib, "XReparentWindow", XReparentWindow)
			&& LoadSymbol(lib, "XGetWindowAttributes", XGetWindowAttributes)
			&& LoadSymbol(lib, "XResizeWindow", XResizeWindow)
			&& LoadSymbol(lib, "XMapRaised", XMapRaised)
			&& LoadSymbol(lib, "XSetInputFocus", XSetInputFocus)
			&& LoadSymbol(lib, "XFlush", XFlush)
			&& LoadSymbol(lib, "XSync", XSync)
			&& LoadSymbol(lib, "XSetErrorHandler", XSetErrorHandler);
		if(!ok) {
			dlclose(lib);
			lib = nullptr;
			return false;
		}
		return true;
	}

	void Unload() {
		if(lib) {
			dlclose(lib);
			lib = nullptr;
		}
	}
};

unsigned long GetWindowPidProperty(const X11Api& x11, void* dpy, unsigned long win, unsigned long pidAtom, unsigned long cardinalAtom) {
	if(win == 0 || pidAtom == 0)
		return 0;
	unsigned long actualType = 0;
	int actualFormat = 0;
	unsigned long nItems = 0;
	unsigned long bytesAfter = 0;
	unsigned char* prop = nullptr;
	const int status = x11.XGetWindowProperty(
		dpy, win, pidAtom, 0, 1, 0, cardinalAtom,
		&actualType, &actualFormat, &nItems, &bytesAfter, &prop);
	unsigned long pid = 0;
	if(status == 0 && prop && nItems >= 1 && actualFormat == 32) {
		unsigned long val = 0;
		std::memcpy(&val, prop, sizeof(unsigned long));
		pid = val;
	}
	if(prop)
		x11.XFree(prop);
	return pid;
}

unsigned long FindWindowMatchingPidRecursive(const X11Api& x11, void* dpy, unsigned long win, unsigned long pidAtom, unsigned long cardinalAtom, unsigned long targetPid, int depth) {
	if(depth > 3 || win == 0)
		return 0;
	if(GetWindowPidProperty(x11, dpy, win, pidAtom, cardinalAtom) == targetPid) {
		XWindowAttrsMin attr{};
		if(x11.XGetWindowAttributes(dpy, win, &attr) != 0 && attr.width >= 200 && attr.height >= 150) {
			return win;
		}
	}
	unsigned long rootRet = 0;
	unsigned long parentRet = 0;
	unsigned long* children = nullptr;
	unsigned int nChildren = 0;
	if(x11.XQueryTree(dpy, win, &rootRet, &parentRet, &children, &nChildren) == 0)
		return 0;
	unsigned long found = 0;
	if(children) {
		for(unsigned int i = nChildren; i > 0; --i) {
			found = FindWindowMatchingPidRecursive(x11, dpy, children[i - 1], pidAtom, cardinalAtom, targetPid, depth + 1);
			if(found != 0)
				break;
		}
		x11.XFree(children);
	}
	return found;
}

unsigned long FindEdoProX11Window() {
	const char* displayEnv = std::getenv("DISPLAY");
	if(!displayEnv || displayEnv[0] == '\0')
		return 0;

	X11Api x11;
	if(!x11.Load())
		return 0;

	void* dpy = x11.XOpenDisplay(nullptr);
	if(!dpy) {
		x11.Unload();
		return 0;
	}

	const unsigned long targetPid = static_cast<unsigned long>(getpid());
	const unsigned long root = x11.XDefaultRootWindow(dpy);
	const unsigned long pidAtom = x11.XInternAtom(dpy, "_NET_WM_PID", 1);
	const unsigned long clientListAtom = x11.XInternAtom(dpy, "_NET_CLIENT_LIST", 1);
	const unsigned long cardinalAtom = 6; // XA_CARDINAL
	const unsigned long windowAtom = 33;  // XA_WINDOW

	unsigned long found = 0;

	// 1. Check currently focused window and its ancestors.
	unsigned long focusWin = 0;
	int revertTo = 0;
	x11.XGetInputFocus(dpy, &focusWin, &revertTo);
	unsigned long cur = focusWin;
	for(int hops = 0; hops < 8 && cur > 1; ++hops) {
		if(GetWindowPidProperty(x11, dpy, cur, pidAtom, cardinalAtom) == targetPid) {
			XWindowAttrsMin attr{};
			if(x11.XGetWindowAttributes(dpy, cur, &attr) != 0 && attr.width >= 200 && attr.height >= 150) {
				found = cur;
				break;
			}
		}
		unsigned long rootRet = 0;
		unsigned long parentRet = 0;
		unsigned long* children = nullptr;
		unsigned int nChildren = 0;
		if(x11.XQueryTree(dpy, cur, &rootRet, &parentRet, &children, &nChildren) == 0)
			break;
		if(children)
			x11.XFree(children);
		if(parentRet == 0 || parentRet == root)
			break;
		cur = parentRet;
	}

	// 2. Check _NET_CLIENT_LIST on root.
	if(found == 0 && clientListAtom != 0 && pidAtom != 0) {
		unsigned long actualType = 0;
		int actualFormat = 0;
		unsigned long nItems = 0;
		unsigned long bytesAfter = 0;
		unsigned char* prop = nullptr;
		if(x11.XGetWindowProperty(dpy, root, clientListAtom, 0, 1024, 0, windowAtom,
			&actualType, &actualFormat, &nItems, &bytesAfter, &prop) == 0 && prop && actualFormat == 32) {
			for(unsigned long i = 0; i < nItems; ++i) {
				unsigned long w = 0;
				std::memcpy(&w, prop + i * sizeof(unsigned long), sizeof(unsigned long));
				if(GetWindowPidProperty(x11, dpy, w, pidAtom, cardinalAtom) == targetPid) {
					XWindowAttrsMin attr{};
					if(x11.XGetWindowAttributes(dpy, w, &attr) != 0 && attr.width >= 200 && attr.height >= 150) {
						found = w;
						break;
					}
				}
			}
			x11.XFree(prop);
		}
	}

	// 3. Fallback: walk root XQueryTree.
	if(found == 0 && pidAtom != 0) {
		found = FindWindowMatchingPidRecursive(x11, dpy, root, pidAtom, cardinalAtom, targetPid, 0);
	}

	x11.XCloseDisplay(dpy);
	x11.Unload();
	return found;
}

// Isolated child WebKitGTK runtime structures (loaded exclusively via dlopen inside child).
struct GtkWebKitApi {
	void* webkitLib{ nullptr };
	void* gtkLib{ nullptr };
	void* gdkLib{ nullptr };
	void* gobjLib{ nullptr };
	void* glibLib{ nullptr };

	// GLib
	unsigned int (*g_timeout_add)(unsigned int, int (*)(void*), void*) { nullptr };
	void* (*g_io_channel_unix_new)(int) { nullptr };
	unsigned int (*g_io_add_watch)(void*, int, int (*)(void*, int, void*), void*) { nullptr };
	void (*g_io_channel_unref)(void*) { nullptr };

	// GObject
	unsigned long (*g_signal_connect_data)(void*, const char*, void (*)(void), void*, void*, int) { nullptr };

	// GTK3
	int (*gtk_init_check)(int*, char***) { nullptr };
	void (*gtk_main)(void) { nullptr };
	void (*gtk_main_quit)(void) { nullptr };
	void* (*gtk_window_new)(int) { nullptr };
	void (*gtk_window_set_title)(void*, const char*) { nullptr };
	void (*gtk_window_set_default_size)(void*, int, int) { nullptr };
	void (*gtk_window_resize)(void*, int, int) { nullptr };
	void (*gtk_window_set_decorated)(void*, int) { nullptr };
	void (*gtk_window_present)(void*) { nullptr };
	void (*gtk_widget_show_all)(void*) { nullptr };
	void (*gtk_widget_realize)(void*) { nullptr };
	void (*gtk_widget_set_size_request)(void*, int, int) { nullptr };
	void* (*gtk_widget_get_window)(void*) { nullptr };
	void* (*gtk_widget_get_style_context)(void*) { nullptr };
	void (*gtk_style_context_add_class)(void*, const char*) { nullptr };
	void* (*gtk_box_new)(int, int) { nullptr };
	void (*gtk_box_pack_start)(void*, void*, int, int, unsigned int) { nullptr };
	void (*gtk_box_pack_end)(void*, void*, int, int, unsigned int) { nullptr };
	void (*gtk_container_add)(void*, void*) { nullptr };
	void* (*gtk_label_new)(const char*) { nullptr };
	void (*gtk_widget_set_halign)(void*, int) { nullptr };
	void* (*gtk_button_new_with_label)(const char*) { nullptr };
	void* (*gtk_separator_new)(int) { nullptr };
	void* (*gtk_css_provider_new)(void) { nullptr };
	int (*gtk_css_provider_load_from_data)(void*, const char*, ptrdiff_t, void**) { nullptr };
	void (*gtk_style_context_add_provider_for_screen)(void*, void*, unsigned int) { nullptr };
	void* (*gdk_screen_get_default)(void) { nullptr };

	// Optional X11 GDK helpers
	unsigned long (*gdk_x11_window_get_xid)(void*) { nullptr };
	void* (*gdk_display_get_default)(void) { nullptr };
	void* (*gdk_x11_display_get_xdisplay)(void*) { nullptr };

	// WebKit2GTK
	void* (*webkit_web_view_new)(void) { nullptr };
	void (*webkit_web_view_load_uri)(void*, const char*) { nullptr };
	void* (*webkit_web_view_get_settings)(void*) { nullptr };
	void (*webkit_settings_set_javascript_can_open_windows_automatically)(void*, int) { nullptr };

	bool Load() {
		const char* webkitNames[] = {
			"libwebkit2gtk-4.1.so.0",
			"libwebkit2gtk-4.0.so.0",
		};
		for(const char* name : webkitNames) {
			webkitLib = dlopen(name, RTLD_NOW | RTLD_LOCAL);
			if(webkitLib)
				break;
		}
		if(!webkitLib)
			return false;

		gtkLib = dlopen("libgtk-3.so.0", RTLD_LAZY | RTLD_LOCAL);
		gdkLib = dlopen("libgdk-3.so.0", RTLD_LAZY | RTLD_LOCAL);
		gobjLib = dlopen("libgobject-2.0.so.0", RTLD_LAZY | RTLD_LOCAL);
		glibLib = dlopen("libglib-2.0.so.0", RTLD_LAZY | RTLD_LOCAL);

		bool ok = true;
		ok = ok && LoadSymbol(webkitLib, "webkit_web_view_new", webkit_web_view_new);
		ok = ok && LoadSymbol(webkitLib, "webkit_web_view_load_uri", webkit_web_view_load_uri);
		LoadSymbol(webkitLib, "webkit_web_view_get_settings", webkit_web_view_get_settings);
		LoadSymbol(webkitLib, "webkit_settings_set_javascript_can_open_windows_automatically",
			webkit_settings_set_javascript_can_open_windows_automatically);

		ok = ok && LoadSymbolAny(glibLib, webkitLib, gtkLib, "g_timeout_add", g_timeout_add);
		ok = ok && LoadSymbolAny(glibLib, webkitLib, gtkLib, "g_io_channel_unix_new", g_io_channel_unix_new);
		ok = ok && LoadSymbolAny(glibLib, webkitLib, gtkLib, "g_io_add_watch", g_io_add_watch);
		ok = ok && LoadSymbolAny(glibLib, webkitLib, gtkLib, "g_io_channel_unref", g_io_channel_unref);

		ok = ok && LoadSymbolAny(gobjLib, webkitLib, gtkLib, "g_signal_connect_data", g_signal_connect_data);

		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_init_check", gtk_init_check);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_main", gtk_main);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_main_quit", gtk_main_quit);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_new", gtk_window_new);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_set_title", gtk_window_set_title);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_set_default_size", gtk_window_set_default_size);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_resize", gtk_window_resize);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_set_decorated", gtk_window_set_decorated);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_window_present", gtk_window_present);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_show_all", gtk_widget_show_all);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_realize", gtk_widget_realize);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_set_size_request", gtk_widget_set_size_request);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_get_window", gtk_widget_get_window);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_get_style_context", gtk_widget_get_style_context);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_style_context_add_class", gtk_style_context_add_class);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_box_new", gtk_box_new);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_box_pack_start", gtk_box_pack_start);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_box_pack_end", gtk_box_pack_end);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_container_add", gtk_container_add);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_label_new", gtk_label_new);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_widget_set_halign", gtk_widget_set_halign);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_button_new_with_label", gtk_button_new_with_label);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_separator_new", gtk_separator_new);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_css_provider_new", gtk_css_provider_new);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_css_provider_load_from_data", gtk_css_provider_load_from_data);
		ok = ok && LoadSymbolAny(gtkLib, webkitLib, nullptr, "gtk_style_context_add_provider_for_screen", gtk_style_context_add_provider_for_screen);
		ok = ok && LoadSymbolAny(gdkLib, gtkLib, webkitLib, "gdk_screen_get_default", gdk_screen_get_default);

		LoadSymbolAny(gdkLib, gtkLib, webkitLib, "gdk_x11_window_get_xid", gdk_x11_window_get_xid);
		LoadSymbolAny(gdkLib, gtkLib, webkitLib, "gdk_display_get_default", gdk_display_get_default);
		LoadSymbolAny(gdkLib, gtkLib, webkitLib, "gdk_x11_display_get_xdisplay", gdk_x11_display_get_xdisplay);

		return ok;
	}
};

struct ChildContext {
	GtkWebKitApi api;
	X11Api x11;
	void* xDisplay{ nullptr };
	void* window{ nullptr };
	void* webView{ nullptr };
	unsigned long parentXid{ 0 };
	unsigned long childXid{ 0 };
	int lastW{ 0 };
	int lastH{ 0 };
	int cmdFd{ -1 };
	std::string cmdBuffer;
	bool reparented{ false };
};

ChildContext* g_childCtx = nullptr;
std::atomic<bool> g_x11ErrorSeen{ false };

int IgnoreX11ErrorHandler(void*, void*) {
	g_x11ErrorSeen.store(true, std::memory_order_release);
	return 0;
}

void OnGtkQuitCallback(void*, void*) {
	if(g_childCtx && g_childCtx->api.gtk_main_quit) {
		g_childCtx->api.gtk_main_quit();
	}
}

int OnX11SyncTimer(void*) {
	if(!g_childCtx || !g_childCtx->reparented || !g_childCtx->xDisplay || g_childCtx->parentXid == 0)
		return 0;
	XWindowAttrsMin attr{};
	g_x11ErrorSeen.store(false, std::memory_order_release);
	const int ok = g_childCtx->x11.XGetWindowAttributes(g_childCtx->xDisplay, g_childCtx->parentXid, &attr);
	if(ok == 0 || g_x11ErrorSeen.load(std::memory_order_acquire)) {
		if(g_childCtx->api.gtk_main_quit)
			g_childCtx->api.gtk_main_quit();
		return 0;
	}
	if(attr.width > 0 && attr.height > 0 && (attr.width != g_childCtx->lastW || attr.height != g_childCtx->lastH)) {
		g_childCtx->lastW = attr.width;
		g_childCtx->lastH = attr.height;
		g_childCtx->api.gtk_window_resize(g_childCtx->window, attr.width, attr.height);
		g_childCtx->x11.XResizeWindow(
			g_childCtx->xDisplay,
			g_childCtx->childXid,
			static_cast<unsigned int>(attr.width),
			static_cast<unsigned int>(attr.height));
		g_childCtx->x11.XFlush(g_childCtx->xDisplay);
	}
	return 1;
}

int OnIpcWatch(void*, int condition, void*) {
	if(!g_childCtx)
		return 0;
	constexpr int kGioIn = 1;
	constexpr int kGioErr = 8;
	constexpr int kGioHup = 16;

	if((condition & kGioIn) != 0) {
		char buf[1024];
		while(true) {
			const ssize_t n = recv(g_childCtx->cmdFd, buf, sizeof(buf), MSG_DONTWAIT);
			if(n > 0) {
				g_childCtx->cmdBuffer.append(buf, static_cast<size_t>(n));
				size_t nl = std::string::npos;
				while((nl = g_childCtx->cmdBuffer.find('\n')) != std::string::npos) {
					std::string line = g_childCtx->cmdBuffer.substr(0, nl);
					g_childCtx->cmdBuffer.erase(0, nl + 1);
					if(line.rfind("NAV ", 0) == 0) {
						const std::string targetUrl = line.substr(4);
						if(!targetUrl.empty() && g_childCtx->webView && g_childCtx->api.webkit_web_view_load_uri) {
							g_childCtx->api.webkit_web_view_load_uri(g_childCtx->webView, targetUrl.c_str());
						}
					} else if(line == "QUIT") {
						if(g_childCtx->api.gtk_main_quit)
							g_childCtx->api.gtk_main_quit();
						return 0;
					}
				}
				continue;
			}
			if(n == 0) {
				if(g_childCtx->api.gtk_main_quit)
					g_childCtx->api.gtk_main_quit();
				return 0;
			}
			if(errno == EINTR)
				continue;
			break;
		}
	}

	if((condition & (kGioHup | kGioErr)) != 0) {
		if(g_childCtx->api.gtk_main_quit)
			g_childCtx->api.gtk_main_quit();
		return 0;
	}
	return 1;
}

[[noreturn]] void RunWebKitGtkChild(int readyWriteFd, int cmdSockFd, unsigned long parentXid, const std::string& initialUrl, const std::string& title) {
#ifdef __linux__
	prctl(PR_SET_PDEATHSIG, SIGTERM);
	if(getppid() == 1)
		_exit(0);
#endif
	signal(SIGPIPE, SIG_IGN);
	signal(SIGTERM, SIG_DFL);
	signal(SIGINT, SIG_DFL);

	// Close inherited file descriptors from parent (X11/OpenGL/audio/sockets) except IPC FDs.
	for(int fd = 3; fd < 4096; ++fd) {
		if(fd != readyWriteFd && fd != cmdSockFd) {
			close(fd);
		}
	}

	const int devnull = open("/dev/null", O_RDWR);
	if(devnull >= 0) {
		dup2(devnull, STDIN_FILENO);
		dup2(devnull, STDOUT_FILENO);
		if(devnull > STDERR_FILENO)
			close(devnull);
	}

	if(parentXid != 0) {
		setenv("GDK_BACKEND", "x11", 1);
	}

	auto failReady = [&]() -> void {
		const char errByte = 'E';
		(void)!write(readyWriteFd, &errByte, 1);
		close(readyWriteFd);
		close(cmdSockFd);
		_exit(42);
	};

	ChildContext ctx;
	ctx.parentXid = parentXid;
	ctx.cmdFd = cmdSockFd;
	g_childCtx = &ctx;

	if(!ctx.api.Load()) {
		failReady();
	}

	char progName[] = "edopro-studio";
	char* argvArr[] = { progName, nullptr };
	char** argvPtr = argvArr;
	int argc = 1;
	if(ctx.api.gtk_init_check(&argc, &argvPtr) == 0) {
		failReady();
	}

	// Dark theme CSS matching macOS Studio window.
	if(void* screen = ctx.api.gdk_screen_get_default()) {
		if(void* css = ctx.api.gtk_css_provider_new()) {
			static const char kDarkCss[] =
				".studio-root { background-color: #12171f; }\n"
				".studio-topbar { background-color: #141a24; padding: 6px 14px; }\n"
				".studio-divider { background-color: rgba(255,255,255,0.10); min-height: 1px; }\n"
				".studio-title { color: #ebf2fc; font-weight: 600; font-size: 13px; }\n"
				".studio-close-btn { background-image: none; background-color: #242d3d; color: #ebf2fc; "
				"border: 1px solid rgba(255,255,255,0.16); border-radius: 5px; padding: 4px 12px; font-weight: 600; }\n"
				".studio-close-btn:hover { background-color: #303b4f; }\n";
			ctx.api.gtk_css_provider_load_from_data(css, kDarkCss, -1, nullptr);
			ctx.api.gtk_style_context_add_provider_for_screen(screen, css, 600);
		}
	}

	ctx.window = ctx.api.gtk_window_new(0); // GTK_WINDOW_TOPLEVEL
	if(!ctx.window) {
		failReady();
	}
	ctx.api.gtk_style_context_add_class(ctx.api.gtk_widget_get_style_context(ctx.window), "studio-root");
	ctx.api.gtk_window_set_title(ctx.window, title.c_str());

	void* vbox = ctx.api.gtk_box_new(1, 0); // GTK_ORIENTATION_VERTICAL
	void* topBar = ctx.api.gtk_box_new(0, 12); // GTK_ORIENTATION_HORIZONTAL
	ctx.api.gtk_widget_set_size_request(topBar, -1, 40);
	ctx.api.gtk_style_context_add_class(ctx.api.gtk_widget_get_style_context(topBar), "studio-topbar");

	void* titleLabel = ctx.api.gtk_label_new(title.c_str());
	ctx.api.gtk_widget_set_halign(titleLabel, 1); // GTK_ALIGN_START
	ctx.api.gtk_style_context_add_class(ctx.api.gtk_widget_get_style_context(titleLabel), "studio-title");

	void* closeBtn = ctx.api.gtk_button_new_with_label("Back to EDOPro");
	ctx.api.gtk_style_context_add_class(ctx.api.gtk_widget_get_style_context(closeBtn), "studio-close-btn");

	ctx.api.gtk_box_pack_start(topBar, titleLabel, 1, 1, 0);
	ctx.api.gtk_box_pack_end(topBar, closeBtn, 0, 0, 0);

	void* divider = ctx.api.gtk_separator_new(0);
	ctx.api.gtk_style_context_add_class(ctx.api.gtk_widget_get_style_context(divider), "studio-divider");

	ctx.webView = ctx.api.webkit_web_view_new();
	if(!ctx.webView) {
		failReady();
	}
	if(ctx.api.webkit_web_view_get_settings && ctx.api.webkit_settings_set_javascript_can_open_windows_automatically) {
		if(void* settings = ctx.api.webkit_web_view_get_settings(ctx.webView)) {
			ctx.api.webkit_settings_set_javascript_can_open_windows_automatically(settings, 1);
		}
	}

	ctx.api.gtk_box_pack_start(vbox, topBar, 0, 1, 0);
	ctx.api.gtk_box_pack_start(vbox, divider, 0, 1, 0);
	ctx.api.gtk_box_pack_start(vbox, ctx.webView, 1, 1, 0);
	ctx.api.gtk_container_add(ctx.window, vbox);

	void (*quitHandler)(void) = nullptr;
	{
		void (*tmp)(void*, void*) = OnGtkQuitCallback;
		std::memcpy(&quitHandler, &tmp, sizeof(quitHandler));
	}
	ctx.api.g_signal_connect_data(closeBtn, "clicked", quitHandler, nullptr, nullptr, 0);
	ctx.api.g_signal_connect_data(ctx.window, "destroy", quitHandler, nullptr, nullptr, 0);

	ctx.api.webkit_web_view_load_uri(ctx.webView, initialUrl.c_str());

	// Embed into EDOPro's X11 window when running under X11/XWayland.
	if(parentXid != 0 && ctx.api.gdk_x11_window_get_xid && ctx.api.gdk_display_get_default
		&& ctx.api.gdk_x11_display_get_xdisplay && ctx.x11.Load()) {
		void* gdkDisplay = ctx.api.gdk_display_get_default();
		void* xDpy = gdkDisplay ? ctx.api.gdk_x11_display_get_xdisplay(gdkDisplay) : nullptr;
		if(xDpy) {
			ctx.xDisplay = xDpy;
			ctx.x11.XSetErrorHandler(IgnoreX11ErrorHandler);
			XWindowAttrsMin attr{};
			g_x11ErrorSeen.store(false, std::memory_order_release);
			if(ctx.x11.XGetWindowAttributes(xDpy, parentXid, &attr) != 0
				&& !g_x11ErrorSeen.load(std::memory_order_acquire)
				&& attr.width >= 200 && attr.height >= 150) {
				ctx.api.gtk_window_set_decorated(ctx.window, 0);
				ctx.api.gtk_window_set_default_size(ctx.window, attr.width, attr.height);
				ctx.api.gtk_widget_realize(ctx.window);
				void* gdkWin = ctx.api.gtk_widget_get_window(ctx.window);
				const unsigned long childXid = gdkWin ? ctx.api.gdk_x11_window_get_xid(gdkWin) : 0;
				if(childXid != 0) {
					ctx.x11.XReparentWindow(xDpy, childXid, parentXid, 0, 0);
					ctx.x11.XSync(xDpy, 0);
					if(!g_x11ErrorSeen.load(std::memory_order_acquire)) {
						ctx.childXid = childXid;
						ctx.lastW = attr.width;
						ctx.lastH = attr.height;
						ctx.reparented = true;
						ctx.api.gtk_window_resize(ctx.window, attr.width, attr.height);
						ctx.api.gtk_widget_show_all(ctx.window);
						ctx.x11.XMapRaised(xDpy, childXid);
						ctx.x11.XResizeWindow(xDpy, childXid, static_cast<unsigned int>(attr.width), static_cast<unsigned int>(attr.height));
						ctx.x11.XSetInputFocus(xDpy, childXid, 1 /* RevertToParent */, 0 /* CurrentTime */);
						ctx.x11.XFlush(xDpy);
						ctx.api.g_timeout_add(100, OnX11SyncTimer, nullptr);
					}
				}
			}
		}
	}

	if(!ctx.reparented) {
		ctx.api.gtk_window_set_decorated(ctx.window, 1);
		ctx.api.gtk_window_set_default_size(ctx.window, 1280, 800);
		ctx.api.gtk_widget_show_all(ctx.window);
		ctx.api.gtk_window_present(ctx.window);
	}

	if(void* ioChan = ctx.api.g_io_channel_unix_new(cmdSockFd)) {
		ctx.api.g_io_add_watch(ioChan, 1 | 8 | 16 /* G_IO_IN | G_IO_ERR | G_IO_HUP */, OnIpcWatch, nullptr);
		ctx.api.g_io_channel_unref(ioChan);
	}

	const char okByte = 'O';
	(void)!write(readyWriteFd, &okByte, 1);
	close(readyWriteFd);

	ctx.api.gtk_main();
	close(cmdSockFd);
	_exit(0);
}

void CloseChildLocked() {
	if(g_cmdSockFd >= 0) {
		const char quitCmd[] = "QUIT\n";
		WriteAllNoSigpipe(g_cmdSockFd, quitCmd, sizeof(quitCmd) - 1);
		close(g_cmdSockFd);
		g_cmdSockFd = -1;
	}
	if(g_childPid > 0) {
		int status = 0;
		if(waitpid(g_childPid, &status, WNOHANG) == 0) {
			if(!g_childIsWebKit) {
				kill(g_childPid, SIGTERM);
			}
			for(int i = 0; i < 15; ++i) {
				if(waitpid(g_childPid, &status, WNOHANG) != 0)
					break;
				usleep(50000);
			}
			if(waitpid(g_childPid, &status, WNOHANG) == 0) {
				kill(g_childPid, SIGTERM);
				usleep(100000);
				if(waitpid(g_childPid, &status, WNOHANG) == 0) {
					kill(g_childPid, SIGKILL);
					waitpid(g_childPid, &status, 0);
				}
			}
		}
		g_childPid = -1;
	}
	g_childIsLongLived = false;
	g_childIsWebKit = false;
}

bool IsChildAliveLocked() {
	if(g_childPid <= 0)
		return false;
	int status = 0;
	const pid_t res = waitpid(g_childPid, &status, WNOHANG);
	if(res == 0)
		return true;
	g_childPid = -1;
	if(g_cmdSockFd >= 0) {
		close(g_cmdSockFd);
		g_cmdSockFd = -1;
	}
	g_childIsLongLived = false;
	g_childIsWebKit = false;
	return false;
}

bool LaunchIsolatedWebKitGtkLocked(const std::string& url, const std::string& title) {
	int readyPipe[2] = { -1, -1 };
	int cmdSock[2] = { -1, -1 };
	if(pipe(readyPipe) != 0)
		return false;
	if(socketpair(AF_UNIX, SOCK_STREAM, 0, cmdSock) != 0) {
		close(readyPipe[0]);
		close(readyPipe[1]);
		return false;
	}
	SetCloexec(readyPipe[0]);
	SetCloexec(cmdSock[1]);

	const unsigned long parentXid = FindEdoProX11Window();

	const pid_t pid = fork();
	if(pid < 0) {
		close(readyPipe[0]);
		close(readyPipe[1]);
		close(cmdSock[0]);
		close(cmdSock[1]);
		return false;
	}

	if(pid == 0) {
		close(readyPipe[0]);
		close(cmdSock[1]);
		RunWebKitGtkChild(readyPipe[1], cmdSock[0], parentXid, url, title);
	}

	close(readyPipe[1]);
	close(cmdSock[0]);

	char readyByte = '\0';
	bool readyOk = false;
	struct pollfd pfd{};
	pfd.fd = readyPipe[0];
	pfd.events = POLLIN;
	const int pr = poll(&pfd, 1, 3500);
	if(pr > 0 && (pfd.revents & POLLIN) != 0) {
		const ssize_t n = read(readyPipe[0], &readyByte, 1);
		if(n == 1 && readyByte == 'O') {
			readyOk = true;
		}
	}
	close(readyPipe[0]);

	if(!readyOk) {
		close(cmdSock[1]);
		int status = 0;
		if(waitpid(pid, &status, WNOHANG) == 0) {
			kill(pid, SIGKILL);
			waitpid(pid, &status, 0);
		}
		return false;
	}

	g_childPid = pid;
	g_cmdSockFd = cmdSock[1];
	g_childIsLongLived = true;
	g_childIsWebKit = true;
	return true;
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
		g_childIsWebKit = false;
		return true;
	}

	g_childPid = pid;
	g_childIsLongLived = true;
	g_childIsWebKit = false;
	return true;
}

} // namespace

namespace ygo {

bool StudioWebView::Open(const std::string& url, const std::string& title) {
	if(url.empty())
		return false;

	std::lock_guard<std::mutex> lock(g_stateMutex);
	g_currentTitle = title.empty() ? "EDOPro Custom Studio" : title;
	CloseChildLocked();

	if(LaunchIsolatedWebKitGtkLocked(url, g_currentTitle)) {
		g_isOpen.store(true, std::memory_order_release);
		return true;
	}

	// Fallback to Chromium/Chrome/Edge --app= or xdg-open if WebKitGTK is unavailable.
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
		if(g_childIsWebKit && g_cmdSockFd >= 0 && IsChildAliveLocked()) {
			const std::string cmd = "NAV " + url + "\n";
			if(WriteAllNoSigpipe(g_cmdSockFd, cmd.data(), cmd.size())) {
				g_isOpen.store(true, std::memory_order_release);
				return true;
			}
		}
		titleCopy = g_currentTitle;
	}
	return Open(url, titleCopy);
}

bool StudioWebView::PumpEvents() {
	return false;
}

} // namespace ygo
