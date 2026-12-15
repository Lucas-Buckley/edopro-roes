#ifndef STUDIO_WEBVIEW_H
#define STUDIO_WEBVIEW_H

#include <string>

namespace ygo {

class StudioWebView {
public:
	static bool Open(const std::string& url, const std::string& title = "EDOPro Custom Studio");
	static void Close();
	static bool IsOpen();
	static bool Navigate(const std::string& url);
	static bool PumpEvents();
};

} // namespace ygo

#endif // STUDIO_WEBVIEW_H
