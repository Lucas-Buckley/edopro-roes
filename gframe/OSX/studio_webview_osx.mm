#include "../studio_webview.h"

#include <AvailabilityMacros.h>
#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>

#include <atomic>
#include <mutex>
#include <string>

#if __has_feature(objc_arc)
#define STUDIO_AUTORELEASE(x) (x)
#define STUDIO_RETAIN(x) (x)
#define STUDIO_RELEASE(x) ((void)0)
#else
#define STUDIO_AUTORELEASE(x) [(x) autorelease]
#define STUDIO_RETAIN(x) [(x) retain]
#define STUDIO_RELEASE(x) [(x) release]
#endif

namespace {

std::atomic<bool> g_isOpen{ false };
std::mutex g_stateMutex;
std::string g_currentUrl;
std::string g_currentTitle;

void RunOnMainQueue(dispatch_block_t block) {
	if([NSThread isMainThread]) {
		@autoreleasepool {
			block();
		}
	} else {
		dispatch_async(dispatch_get_main_queue(), ^{
			@autoreleasepool {
				block();
			}
		});
	}
}

NSString* ToNSString(const std::string& str) {
	if(str.empty())
		return @"";
	NSString* res = [NSString stringWithUTF8String:str.c_str()];
	return res ? res : @"";
}

bool IsBackgroundProhibitedApp() {
	return NSApp != nil && [NSApp activationPolicy] == NSApplicationActivationPolicyProhibited;
}

} // namespace

@interface StudioHostWindow : NSWindow
@end

@implementation StudioHostWindow

- (BOOL)canBecomeKeyWindow {
	return YES;
}

- (BOOL)canBecomeMainWindow {
	return YES;
}

- (NSRect)constrainFrameRect:(NSRect)frameRect toScreen:(NSScreen*)screen {
	if(IsBackgroundProhibitedApp()) {
		return frameRect;
	}
	return [super constrainFrameRect:frameRect toScreen:screen];
}

- (BOOL)performKeyEquivalent:(NSEvent*)event {
	if([super performKeyEquivalent:event])
		return YES;
	NSEventModifierFlags mods = [event modifierFlags] & NSEventModifierFlagDeviceIndependentFlagsMask;
	NSString* chars = [[event charactersIgnoringModifiers] lowercaseString];
	SEL action = nullptr;
	if(mods == NSEventModifierFlagCommand) {
		if([chars isEqualToString:@"a"])
			action = @selector(selectAll:);
		else if([chars isEqualToString:@"c"])
			action = @selector(copy:);
		else if([chars isEqualToString:@"v"])
			action = @selector(paste:);
		else if([chars isEqualToString:@"x"])
			action = @selector(cut:);
		else if([chars isEqualToString:@"z"])
			action = @selector(undo:);
	} else if(mods == (NSEventModifierFlagCommand | NSEventModifierFlagShift)) {
		if([chars isEqualToString:@"z"])
			action = @selector(redo:);
	}
	if(action && ([NSApp sendAction:action to:[self firstResponder] from:self] ||
	              [NSApp sendAction:action to:nil from:self]))
		return YES;
	return NO;
}

@end

@interface StudioWebViewController : NSObject <WKUIDelegate, WKNavigationDelegate, NSWindowDelegate> {
@private
	StudioHostWindow* _studioWindow;
	NSWindow* _hostWindow;
	WKWebView* _webView;
	NSTextField* _titleLabel;
	id _resizeObserver;
	id _moveObserver;
	id _closeObserver;
	BOOL _isClosing;
}

+ (void)openWithURL:(NSString*)urlString title:(NSString*)titleString;
+ (void)navigateToURL:(NSString*)urlString;
+ (void)closeShared;

@end

static StudioWebViewController* g_controller = nil;

static NSWindow* FindHostWindow(NSWindow* excludedWindow) {
	if(!NSApp)
		return nil;
	NSWindow* win = [NSApp mainWindow];
	if(win && win != excludedWindow && [win isVisible])
		return win;
	win = [NSApp keyWindow];
	if(win && win != excludedWindow && [win isVisible])
		return win;
	for(NSWindow* candidate in [NSApp windows]) {
		if(candidate != excludedWindow && [candidate isVisible] && ![candidate isKindOfClass:[NSPanel class]]) {
			return candidate;
		}
	}
	return nil;
}

@implementation StudioWebViewController

+ (void)openWithURL:(NSString*)urlString title:(NSString*)titleString {
	if(!NSApp) {
		[NSApplication sharedApplication];
	}

	NSURL* url = [NSURL URLWithString:urlString];
	if(!url) {
		g_isOpen.store(false, std::memory_order_release);
		return;
	}

	NSString* resolvedTitle = (titleString && [titleString length] > 0) ? titleString : @"EDOPro Custom Studio";

	if(!g_controller) {
		g_controller = [[StudioWebViewController alloc] init];
	}
	[g_controller showWithURL:url title:resolvedTitle];
}

+ (void)navigateToURL:(NSString*)urlString {
	if(!g_controller)
		return;
	NSURL* url = [NSURL URLWithString:urlString];
	if(!url)
		return;
	[g_controller loadURL:url];
}

+ (void)closeShared {
	if(!g_controller) {
		g_isOpen.store(false, std::memory_order_release);
		return;
	}
	StudioWebViewController* controller = g_controller;
	g_controller = nil;
	[controller teardown];
	STUDIO_RELEASE(controller);
}

#if !__has_feature(objc_arc)
- (void)dealloc {
	[self removeObservers];
	STUDIO_RELEASE(_titleLabel);
	STUDIO_RELEASE(_webView);
	STUDIO_RELEASE(_studioWindow);
	[super dealloc];
}
#endif

- (void)showWithURL:(NSURL*)url title:(NSString*)titleString {
	if(!_studioWindow) {
		[self buildWindowWithTitle:titleString];
	} else {
		if(_titleLabel) {
			[_titleLabel setStringValue:titleString];
		}
		if(!_hostWindow) {
			[_studioWindow setTitle:titleString];
		}
		[self syncFrameToHostWindow];
	}

	[self loadURL:url];

	if(_hostWindow) {
		if(![[_hostWindow childWindows] containsObject:_studioWindow]) {
			[_hostWindow addChildWindow:_studioWindow ordered:NSWindowAbove];
		}
		if(!IsBackgroundProhibitedApp()) {
			[_studioWindow makeKeyAndOrderFront:nil];
		} else {
			[_hostWindow orderBack:nil];
		}
		if(_webView) {
			[_studioWindow makeFirstResponder:_webView];
		}
	} else {
		[NSApp activateIgnoringOtherApps:YES];
		[_studioWindow makeKeyAndOrderFront:nil];
		if(_webView) {
			[_studioWindow makeFirstResponder:_webView];
		}
	}

	g_isOpen.store(true, std::memory_order_release);
}

- (void)loadURL:(NSURL*)url {
	if(!_webView || !url)
		return;
	NSURLRequest* request = [NSURLRequest requestWithURL:url
	                                         cachePolicy:NSURLRequestReloadIgnoringLocalCacheData
	                                     timeoutInterval:30.0];
	[_webView loadRequest:request];
}

- (void)buildWindowWithTitle:(NSString*)titleString {
	static const CGFloat kTopBarHeight = 40.0;

	_hostWindow = FindHostWindow(nil);

	NSRect windowRect;
	NSWindowStyleMask styleMask;
	if(_hostWindow) {
		NSView* hostContent = [_hostWindow contentView];
		NSRect clientBounds = hostContent ? [hostContent bounds] : NSMakeRect(0, 0, 1280, 720);
		if(clientBounds.size.width < 320.0 || clientBounds.size.height < 240.0) {
			clientBounds = NSMakeRect(0, 0, 1280, 720);
		}
		windowRect = [_hostWindow convertRectToScreen:clientBounds];
		styleMask = NSWindowStyleMaskBorderless;
	} else {
		windowRect = NSMakeRect(0, 0, 1280, 800);
		styleMask = NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable | NSWindowStyleMaskResizable;
	}

	_studioWindow = [[StudioHostWindow alloc] initWithContentRect:windowRect
	                                                    styleMask:styleMask
	                                                      backing:NSBackingStoreBuffered
	                                                        defer:NO];
	[_studioWindow setReleasedWhenClosed:NO];
	[_studioWindow setDelegate:self];
	[_studioWindow setOpaque:YES];
	[_studioWindow setBackgroundColor:[NSColor colorWithSRGBRed:0.07 green:0.09 blue:0.12 alpha:1.0]];

	if(@available(macOS 10.14, *)) {
		[_studioWindow setAppearance:[NSAppearance appearanceNamed:NSAppearanceNameDarkAqua]];
	}

	if(_hostWindow) {
		[_studioWindow setHasShadow:NO];
		[_studioWindow setLevel:[_hostWindow level]];
		[_studioWindow setAlphaValue:[_hostWindow alphaValue]];
		if([_hostWindow alphaValue] < 1.0) {
			[_studioWindow setOpaque:NO];
		}
		if(IsBackgroundProhibitedApp()) {
			[_studioWindow setCollectionBehavior:[_hostWindow collectionBehavior]];
		}
		[self attachObserversForHostWindow:_hostWindow];
	} else {
		[_studioWindow setTitle:titleString];
		[_studioWindow setMinSize:NSMakeSize(800, 540)];
		[_studioWindow center];
	}

	NSView* rootView = [_studioWindow contentView];
	NSRect rootBounds = [rootView bounds];
	CGFloat topBarY = rootBounds.size.height - kTopBarHeight;

	NSView* topBar = STUDIO_AUTORELEASE([[NSView alloc] initWithFrame:NSMakeRect(0, topBarY, rootBounds.size.width, kTopBarHeight)]);
	[topBar setAutoresizingMask:NSViewWidthSizable | NSViewMinYMargin];
	[topBar setWantsLayer:YES];
	[[topBar layer] setBackgroundColor:[[NSColor colorWithSRGBRed:0.08 green:0.10 blue:0.14 alpha:1.0] CGColor]];
	[rootView addSubview:topBar];

	NSView* divider = STUDIO_AUTORELEASE([[NSView alloc] initWithFrame:NSMakeRect(0, 0, rootBounds.size.width, 1.0)]);
	[divider setAutoresizingMask:NSViewWidthSizable | NSViewMaxYMargin];
	[divider setWantsLayer:YES];
	[[divider layer] setBackgroundColor:[[NSColor colorWithSRGBRed:1.0 green:1.0 blue:1.0 alpha:0.10] CGColor]];
	[topBar addSubview:divider];

	CGFloat buttonWidth = 136.0;
	CGFloat rightMargin = 14.0;
	CGFloat leftMargin = 16.0;
	CGFloat labelWidth = rootBounds.size.width - leftMargin - buttonWidth - rightMargin - 12.0;
	if(labelWidth < 100.0)
		labelWidth = 100.0;

	_titleLabel = [[NSTextField alloc] initWithFrame:NSMakeRect(leftMargin, 10.0, labelWidth, 20.0)];
	[_titleLabel setStringValue:titleString];
	[_titleLabel setEditable:NO];
	[_titleLabel setSelectable:NO];
	[_titleLabel setBordered:NO];
	[_titleLabel setDrawsBackground:NO];
	[_titleLabel setTextColor:[NSColor colorWithSRGBRed:0.92 green:0.95 blue:0.99 alpha:1.0]];
	if(@available(macOS 10.11, *)) {
		[_titleLabel setFont:[NSFont systemFontOfSize:13.0 weight:NSFontWeightSemibold]];
	} else {
		[_titleLabel setFont:[NSFont boldSystemFontOfSize:13.0]];
	}
	[[_titleLabel cell] setLineBreakMode:NSLineBreakByTruncatingTail];
	[_titleLabel setAutoresizingMask:NSViewWidthSizable | NSViewMinYMargin | NSViewMaxYMargin];
	[topBar addSubview:_titleLabel];

	NSButton* closeButton = STUDIO_AUTORELEASE([[NSButton alloc] initWithFrame:NSMakeRect(rootBounds.size.width - buttonWidth - rightMargin, 6.0, buttonWidth, 28.0)]);
	[closeButton setTitle:@"Back to EDOPro"];
	[closeButton setBezelStyle:NSBezelStyleRounded];
	[closeButton setTarget:self];
	[closeButton setAction:@selector(onCloseClicked:)];
	[closeButton setAutoresizingMask:NSViewMinXMargin | NSViewMinYMargin | NSViewMaxYMargin];
	[topBar addSubview:closeButton];

	WKWebViewConfiguration* config = STUDIO_AUTORELEASE([[WKWebViewConfiguration alloc] init]);
	WKPreferences* prefs = [config preferences];
	[prefs setJavaScriptCanOpenWindowsAutomatically:YES];

#if !defined(NDEBUG)
	@try {
		[prefs setValue:@YES forKey:@"developerExtrasEnabled"];
	} @catch(NSException*) {
	}
#endif

	NSRect webFrame = NSMakeRect(0, 0, rootBounds.size.width, rootBounds.size.height - kTopBarHeight);
	_webView = [[WKWebView alloc] initWithFrame:webFrame configuration:config];
	[_webView setAutoresizingMask:NSViewWidthSizable | NSViewHeightSizable];
	[_webView setUIDelegate:self];
	[_webView setNavigationDelegate:self];
	[_webView setAllowsBackForwardNavigationGestures:YES];

#if !defined(NDEBUG) && defined(__MAC_13_3)
	if(@available(macOS 13.3, *)) {
		[_webView setInspectable:YES];
	}
#endif

	[rootView addSubview:_webView];
}

- (void)attachObserversForHostWindow:(NSWindow*)hostWindow {
	[self removeObservers];
	NSNotificationCenter* center = [NSNotificationCenter defaultCenter];
	StudioWebViewController* __unsafe_unretained weakSelf = self;

	_resizeObserver = STUDIO_RETAIN([center addObserverForName:NSWindowDidResizeNotification
	                                                    object:hostWindow
	                                                     queue:[NSOperationQueue mainQueue]
	                                                usingBlock:^(NSNotification* note) {
		                                                (void)note;
		                                                [weakSelf syncFrameToHostWindow];
	                                                }]);

	_moveObserver = STUDIO_RETAIN([center addObserverForName:NSWindowDidMoveNotification
	                                                  object:hostWindow
	                                                   queue:[NSOperationQueue mainQueue]
	                                              usingBlock:^(NSNotification* note) {
		                                              (void)note;
		                                              [weakSelf syncFrameToHostWindow];
	                                              }]);

	_closeObserver = STUDIO_RETAIN([center addObserverForName:NSWindowWillCloseNotification
	                                                   object:hostWindow
	                                                    queue:[NSOperationQueue mainQueue]
	                                               usingBlock:^(NSNotification* note) {
		                                               (void)note;
		                                               ygo::StudioWebView::Close();
	                                               }]);
}

- (void)removeObservers {
	NSNotificationCenter* center = [NSNotificationCenter defaultCenter];
	if(_resizeObserver) {
		[center removeObserver:_resizeObserver];
		STUDIO_RELEASE(_resizeObserver);
		_resizeObserver = nil;
	}
	if(_moveObserver) {
		[center removeObserver:_moveObserver];
		STUDIO_RELEASE(_moveObserver);
		_moveObserver = nil;
	}
	if(_closeObserver) {
		[center removeObserver:_closeObserver];
		STUDIO_RELEASE(_closeObserver);
		_closeObserver = nil;
	}
}

- (void)syncFrameToHostWindow {
	if(!_hostWindow || !_studioWindow)
		return;
	NSView* hostContent = [_hostWindow contentView];
	if(!hostContent)
		return;
	NSRect clientBounds = [hostContent bounds];
	if(clientBounds.size.width < 1.0 || clientBounds.size.height < 1.0)
		return;
	NSRect screenRect = [_hostWindow convertRectToScreen:clientBounds];
	[_studioWindow setFrame:screenRect display:YES];
}

- (void)onCloseClicked:(id)sender {
	(void)sender;
	ygo::StudioWebView::Close();
}

- (void)teardown {
	if(_isClosing)
		return;
	_isClosing = YES;

	g_isOpen.store(false, std::memory_order_release);
	[self removeObservers];

	NSWindow* host = _hostWindow;
	_hostWindow = nil;

	if(_webView) {
		[_webView stopLoading];
		[_webView setUIDelegate:nil];
		[_webView setNavigationDelegate:nil];
	}

	if(_studioWindow) {
		[_studioWindow setDelegate:nil];
		if(host) {
			[host removeChildWindow:_studioWindow];
		}
		[_studioWindow orderOut:nil];
		[_studioWindow close];
	}

	if(host && [host isVisible] && !IsBackgroundProhibitedApp()) {
		[host makeKeyAndOrderFront:nil];
	}

	STUDIO_RELEASE(_titleLabel);
	_titleLabel = nil;
	STUDIO_RELEASE(_webView);
	_webView = nil;
	STUDIO_RELEASE(_studioWindow);
	_studioWindow = nil;
}

#pragma mark - NSWindowDelegate

- (void)windowWillClose:(NSNotification*)notification {
	(void)notification;
	if(_isClosing)
		return;
	g_isOpen.store(false, std::memory_order_release);
	if(g_controller == self) {
		g_controller = nil;
		[self teardown];
		STUDIO_RELEASE(self);
	} else {
		[self teardown];
	}
}

#pragma mark - WKUIDelegate

- (void)webView:(WKWebView*)webView
runOpenPanelWithParameters:(WKOpenPanelParameters*)parameters
          initiatedByFrame:(WKFrameInfo*)frame
         completionHandler:(void (^)(NSArray<NSURL*>* _Nullable URLs))completionHandler {
	(void)webView;
	(void)frame;

	NSOpenPanel* panel = [NSOpenPanel openPanel];
	[panel setCanChooseFiles:YES];
	if(@available(macOS 10.12, *)) {
		[panel setAllowsMultipleSelection:[parameters allowsMultipleSelection]];
		[panel setCanChooseDirectories:[parameters allowsDirectories]];
	} else {
		[panel setAllowsMultipleSelection:NO];
		[panel setCanChooseDirectories:NO];
	}

	NSWindow* modalWindow = _studioWindow ? static_cast<NSWindow*>(_studioWindow) : [NSApp mainWindow];
	if(modalWindow) {
		[panel beginSheetModalForWindow:modalWindow completionHandler:^(NSModalResponse result) {
			if(result == NSModalResponseOK) {
				completionHandler([panel URLs]);
			} else {
				completionHandler(nil);
			}
		}];
	} else {
		NSModalResponse result = [panel runModal];
		completionHandler(result == NSModalResponseOK ? [panel URLs] : nil);
	}
}

- (WKWebView*)webView:(WKWebView*)webView
createWebViewWithConfiguration:(WKWebViewConfiguration*)configuration
           forNavigationAction:(WKNavigationAction*)navigationAction
                windowFeatures:(WKWindowFeatures*)windowFeatures {
	(void)configuration;
	(void)windowFeatures;
	NSURL* targetUrl = [[navigationAction request] URL];
	if(!targetUrl)
		return nil;

	if(![navigationAction targetFrame]) {
		NSString* host = [targetUrl host];
		if(host && ([host isEqualToString:@"127.0.0.1"] || [host isEqualToString:@"localhost"])) {
			[webView loadRequest:[navigationAction request]];
		} else {
			[[NSWorkspace sharedWorkspace] openURL:targetUrl];
		}
	}
	return nil;
}

- (void)webView:(WKWebView*)webView
runJavaScriptAlertPanelWithMessage:(NSString*)message
                  initiatedByFrame:(WKFrameInfo*)frame
                 completionHandler:(void (^)(void))completionHandler {
	(void)webView;
	(void)frame;
	NSAlert* alert = STUDIO_AUTORELEASE([[NSAlert alloc] init]);
	[alert setMessageText:(_titleLabel ? [_titleLabel stringValue] : @"EDOPro Custom Studio")];
	[alert setInformativeText:(message ? message : @"")];
	[alert addButtonWithTitle:@"OK"];
	NSWindow* modalWindow = _studioWindow ? static_cast<NSWindow*>(_studioWindow) : [NSApp mainWindow];
	if(modalWindow) {
		[alert beginSheetModalForWindow:modalWindow completionHandler:^(NSModalResponse response) {
			(void)response;
			completionHandler();
		}];
	} else {
		[alert runModal];
		completionHandler();
	}
}

- (void)webView:(WKWebView*)webView
runJavaScriptConfirmPanelWithMessage:(NSString*)message
                    initiatedByFrame:(WKFrameInfo*)frame
                   completionHandler:(void (^)(BOOL result))completionHandler {
	(void)webView;
	(void)frame;
	NSAlert* alert = STUDIO_AUTORELEASE([[NSAlert alloc] init]);
	[alert setMessageText:(_titleLabel ? [_titleLabel stringValue] : @"EDOPro Custom Studio")];
	[alert setInformativeText:(message ? message : @"")];
	[alert addButtonWithTitle:@"OK"];
	[alert addButtonWithTitle:@"Cancel"];
	NSWindow* modalWindow = _studioWindow ? static_cast<NSWindow*>(_studioWindow) : [NSApp mainWindow];
	if(modalWindow) {
		[alert beginSheetModalForWindow:modalWindow completionHandler:^(NSModalResponse response) {
			completionHandler(response == NSAlertFirstButtonReturn);
		}];
	} else {
		NSModalResponse response = [alert runModal];
		completionHandler(response == NSAlertFirstButtonReturn);
	}
}

@end

namespace ygo {

bool StudioWebView::Open(const std::string& url, const std::string& title) {
	if(url.empty())
		return false;

	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		g_currentUrl = url;
		g_currentTitle = title.empty() ? "EDOPro Custom Studio" : title;
	}

	g_isOpen.store(true, std::memory_order_release);

	std::string urlCopy = url;
	std::string titleCopy = title.empty() ? "EDOPro Custom Studio" : title;
	RunOnMainQueue(^{
		[StudioWebViewController openWithURL:ToNSString(urlCopy) title:ToNSString(titleCopy)];
	});

	return true;
}

void StudioWebView::Close() {
	g_isOpen.store(false, std::memory_order_release);
	RunOnMainQueue(^{
		[StudioWebViewController closeShared];
	});
}

bool StudioWebView::IsOpen() {
	return g_isOpen.load(std::memory_order_acquire);
}

bool StudioWebView::Navigate(const std::string& url) {
	if(url.empty())
		return false;

	if(!IsOpen()) {
		std::string titleCopy;
		{
			std::lock_guard<std::mutex> lock(g_stateMutex);
			titleCopy = g_currentTitle;
		}
		return Open(url, titleCopy);
	}

	{
		std::lock_guard<std::mutex> lock(g_stateMutex);
		g_currentUrl = url;
	}

	std::string urlCopy = url;
	RunOnMainQueue(^{
		[StudioWebViewController navigateToURL:ToNSString(urlCopy)];
	});

	return true;
}

bool StudioWebView::PumpEvents() {
	if(!IsOpen())
		return false;
	if(!NSApp || ![NSThread isMainThread])
		return true;
	@autoreleasepool {
		bool dispatchedAny = false;
		NSEvent* first = [NSApp nextEventMatchingMask:NSEventMaskAny
		                                    untilDate:[NSDate dateWithTimeIntervalSinceNow:0.016]
		                                       inMode:NSDefaultRunLoopMode
		                                      dequeue:YES];
		if(first) {
			NSEventType etype = [first type];
			if((etype == NSEventTypeLeftMouseDown || etype == NSEventTypeRightMouseDown || etype == NSEventTypeKeyDown) &&
			   g_controller != nil) {
				NSWindow* win = [first window];
				if(win && [win isKindOfClass:[StudioHostWindow class]] && ![win isKeyWindow] && !IsBackgroundProhibitedApp()) {
					[win makeKeyAndOrderFront:nil];
				}
			}
			[NSApp sendEvent:first];
			dispatchedAny = true;
		}
		while(IsOpen()) {
			NSEvent* event = [NSApp nextEventMatchingMask:NSEventMaskAny
			                                    untilDate:[NSDate distantPast]
			                                       inMode:NSDefaultRunLoopMode
			                                      dequeue:YES];
			if(!event)
				break;
			[NSApp sendEvent:event];
			dispatchedAny = true;
		}
		if(dispatchedAny) {
			[NSApp updateWindows];
		}
	}
	return IsOpen();
}

} // namespace ygo
