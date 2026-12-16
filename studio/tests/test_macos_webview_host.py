"""Native macOS WKWebView host, input, focus, and click-isolation tests."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from studio.server import StudioHTTPServer, create_studio_server

REPO_ROOT = Path(__file__).resolve().parents[2]
STUDIO_WEBVIEW_OSX_MM = REPO_ROOT / "gframe" / "OSX" / "studio_webview_osx.mm"

OBJCPP_HARNESS_SOURCE = r"""
#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <WebKit/WebKit.h>

#include "studio_webview.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <unistd.h>

static NSString* DescribeResponder(id resp) {
	if(!resp)
		return @"<nil>";
	return [NSString stringWithFormat:@"<%@:%p>", NSStringFromClass([resp class]), resp];
}

static NSString* DescribeWindow(NSWindow* win) {
	if(!win)
		return @"<nil>";
	return [NSString stringWithFormat:@"<%@:%p num=%ld visible=%d key=%d main=%d canKey=%d firstResponder=%@>",
	                                 NSStringFromClass([win class]),
	                                 win,
	                                 (long)[win windowNumber],
	                                 (int)[win isVisible],
	                                 (int)[win isKeyWindow],
	                                 (int)[win isMainWindow],
	                                 (int)[win canBecomeKeyWindow],
	                                 DescribeResponder([win firstResponder])];
}

static NSTimeInterval g_startUptime = 0;
static bool g_foregroundMode = false;
static pid_t g_selfPid = 0;

static bool VerifyDidNotStealFocus(const char* phase) {
	if(g_foregroundMode) {
		return true;
	}
	NSRunningApplication* front = [[NSWorkspace sharedWorkspace] frontmostApplication];
	pid_t frontPid = front ? [front processIdentifier] : -1;
	if([NSApp isActive] || frontPid == g_selfPid) {
		std::fprintf(stderr,
		             "[FAIL] Background test stole desktop focus during %s "
		             "(isActive=%d frontmost=%s pid=%d selfPid=%d)\n",
		             phase,
		             (int)[NSApp isActive],
		             front && [front localizedName] ? [[front localizedName] UTF8String] : "<nil>",
		             (int)frontPid,
		             (int)g_selfPid);
		return false;
	}

	CGDirectDisplayID displays[16];
	uint32_t displayCount = 0;
	CGRect displayBounds[16];
	if(CGGetActiveDisplayList(16, displays, &displayCount) == kCGErrorSuccess) {
		for(uint32_t i = 0; i < displayCount; i++) {
			displayBounds[i] = CGDisplayBounds(displays[i]);
		}
	}

	CFArrayRef windowList = CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID);
	bool exposed = false;
	if(windowList) {
		CFIndex count = CFArrayGetCount(windowList);
		for(CFIndex idx = 0; idx < count; idx++) {
			NSDictionary* info = (__bridge NSDictionary*)CFArrayGetValueAtIndex(windowList, idx);
			if([info[(__bridge NSString*)kCGWindowOwnerPID] intValue] != (int)g_selfPid) {
				continue;
			}
			double alpha = [info[(__bridge NSString*)kCGWindowAlpha] doubleValue];
			CGRect winBounds = CGRectZero;
			CGRectMakeWithDictionaryRepresentation(
			    (__bridge CFDictionaryRef)info[(__bridge NSString*)kCGWindowBounds], &winBounds);
			bool intersectsDisplay = false;
			for(uint32_t i = 0; i < displayCount; i++) {
				if(CGRectIntersectsRect(winBounds, displayBounds[i])) {
					intersectsDisplay = true;
					break;
				}
			}
			if(alpha > 0.0 || intersectsDisplay) {
				std::fprintf(stderr,
				             "[FAIL] Background test exposed on-screen window during %s "
				             "(alpha=%.2f intersects=%d bounds=(%.0f,%.0f,%.0f,%.0f))\n",
				             phase,
				             alpha,
				             (int)intersectsDisplay,
				             winBounds.origin.x,
				             winBounds.origin.y,
				             winBounds.size.width,
				             winBounds.size.height);
				exposed = true;
				break;
			}
		}
		CFRelease(windowList);
	}
	if(exposed) {
		return false;
	}
	return true;
}

@interface TestAppDelegate : NSObject <NSApplicationDelegate>
@end

@implementation TestAppDelegate
- (void)applicationDidBecomeActive:(NSNotification*)notification {
	(void)notification;
	std::fprintf(stderr, "[DIAG +%.3fs] AppDelegate: applicationDidBecomeActive (keyWindow=%s)\n",
	             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
	             [DescribeWindow([NSApp keyWindow]) UTF8String]);
}
- (void)applicationDidResignActive:(NSNotification*)notification {
	(void)notification;
	NSRunningApplication* front = [[NSWorkspace sharedWorkspace] frontmostApplication];
	std::fprintf(stderr, "[DIAG +%.3fs] AppDelegate: applicationDidResignActive (frontmost=%s bundle=%s)\n",
	             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
	             front ? [[front localizedName] UTF8String] : "<nil>",
	             front && [front bundleIdentifier] ? [[front bundleIdentifier] UTF8String] : "<nil>");
}
@end

@interface TestHostWindow : NSWindow
@property(nonatomic, assign) BOOL trackEvents;
@property(nonatomic, assign) NSInteger mouseDownCount;
@property(nonatomic, assign) NSInteger rightMouseDownCount;
@property(nonatomic, assign) NSInteger mouseUpCount;
@property(nonatomic, assign) NSInteger keyDownCount;
@property(nonatomic, assign) NSInteger keyUpCount;
@property(nonatomic, assign) NSInteger sendEventMouseCount;
@property(nonatomic, assign) NSInteger sendEventKeyCount;
- (void)resetEventCounters;
@end

@implementation TestHostWindow

- (NSRect)constrainFrameRect:(NSRect)frameRect toScreen:(NSScreen*)screen {
	if(!g_foregroundMode) {
		return frameRect;
	}
	return [super constrainFrameRect:frameRect toScreen:screen];
}

- (void)resetEventCounters {
	_mouseDownCount = 0;
	_rightMouseDownCount = 0;
	_mouseUpCount = 0;
	_keyDownCount = 0;
	_keyUpCount = 0;
	_sendEventMouseCount = 0;
	_sendEventKeyCount = 0;
}

- (void)sendEvent:(NSEvent*)event {
	if(_trackEvents && event) {
		NSEventType t = [event type];
		if(t == NSEventTypeLeftMouseDown || t == NSEventTypeLeftMouseUp ||
		   t == NSEventTypeRightMouseDown || t == NSEventTypeRightMouseUp ||
		   t == NSEventTypeOtherMouseDown || t == NSEventTypeOtherMouseUp) {
			_sendEventMouseCount++;
		} else if(t == NSEventTypeKeyDown || t == NSEventTypeKeyUp) {
			_sendEventKeyCount++;
		}
	}
	[super sendEvent:event];
}

- (void)mouseDown:(NSEvent*)event {
	if(_trackEvents)
		_mouseDownCount++;
	[super mouseDown:event];
}

- (void)rightMouseDown:(NSEvent*)event {
	if(_trackEvents)
		_rightMouseDownCount++;
	[super rightMouseDown:event];
}

- (void)mouseUp:(NSEvent*)event {
	if(_trackEvents)
		_mouseUpCount++;
	[super mouseUp:event];
}

- (void)keyDown:(NSEvent*)event {
	if(_trackEvents)
		_keyDownCount++;
	[super keyDown:event];
}

- (void)keyUp:(NSEvent*)event {
	if(_trackEvents)
		_keyUpCount++;
	[super keyUp:event];
}

@end

static void PumpRunLoopOnce(NSTimeInterval seconds) {
	@autoreleasepool {
		if(ygo::StudioWebView::IsOpen()) {
			ygo::StudioWebView::PumpEvents();
		} else {
			NSEvent* ev = nil;
			while((ev = [NSApp nextEventMatchingMask:NSEventMaskAny
			                               untilDate:[NSDate distantPast]
			                                  inMode:NSDefaultRunLoopMode
			                                 dequeue:YES])) {
				[NSApp sendEvent:ev];
			}
		}
		[[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode
		                         beforeDate:[NSDate dateWithTimeIntervalSinceNow:seconds]];
	}
}

static void PumpForSeconds(double totalSeconds) {
	auto deadline = std::chrono::steady_clock::now() +
	                std::chrono::milliseconds(static_cast<long long>(totalSeconds * 1000.0));
	while(std::chrono::steady_clock::now() < deadline) {
		PumpRunLoopOnce(0.015);
	}
}

static id EvalJS(WKWebView* webView, NSString* script, double timeoutSeconds, NSError** outError) {
	__block BOOL done = NO;
	__block id resultObj = nil;
	__block NSError* resultErr = nil;

	[webView evaluateJavaScript:script
	          completionHandler:^(id result, NSError* error) {
		          resultObj = result;
		          resultErr = error;
		          done = YES;
	          }];

	auto deadline = std::chrono::steady_clock::now() +
	                std::chrono::milliseconds(static_cast<long long>(timeoutSeconds * 1000.0));
	while(!done && std::chrono::steady_clock::now() < deadline) {
		PumpRunLoopOnce(0.01);
	}

	if(outError) {
		*outError = resultErr;
	}
	if(!done) {
		if(outError && !*outError) {
			*outError = [NSError errorWithDomain:@"StudioWebViewTest"
			                                code:-1
			                            userInfo:@{NSLocalizedDescriptionKey : @"evaluateJavaScript timed out"}];
		}
		return nil;
	}
	return resultObj;
}

static NSWindow* FindStudioChildWindow(NSWindow* hostWindow) {
	Class studioClass = NSClassFromString(@"StudioHostWindow");
	for(NSWindow* child in [hostWindow childWindows]) {
		if(studioClass && [child isKindOfClass:studioClass]) {
			return child;
		}
	}
	return nil;
}

static WKWebView* FindWKWebView(NSView* root) {
	if([root isKindOfClass:[WKWebView class]])
		return (WKWebView*)root;
	for(NSView* sub in [root subviews]) {
		WKWebView* found = FindWKWebView(sub);
		if(found)
			return found;
	}
	return nil;
}

static void TypeKeyCharacter(NSWindow* targetWindow,
                             NSString* chars,
                             unsigned short keyCode,
                             NSEventModifierFlags mods) {
	NSTimeInterval ts = [[NSProcessInfo processInfo] systemUptime];
	NSInteger winNum = [targetWindow windowNumber];
	NSEvent* down = [NSEvent keyEventWithType:NSEventTypeKeyDown
	                                 location:NSZeroPoint
	                            modifierFlags:mods
	                                timestamp:ts
	                             windowNumber:winNum
	                                  context:nil
	                               characters:chars
	              charactersIgnoringModifiers:chars
	                                isARepeat:NO
	                                  keyCode:keyCode];
	if(g_foregroundMode) {
		[NSApp postEvent:down atStart:NO];
		PumpForSeconds(0.03);
	} else {
		if((mods & NSEventModifierFlagCommand) != 0) {
			if(![targetWindow performKeyEquivalent:down]) {
				[targetWindow sendEvent:down];
			}
		} else {
			[targetWindow sendEvent:down];
		}
		PumpForSeconds(0.03);
	}

	NSTimeInterval upTs = [[NSProcessInfo processInfo] systemUptime];
	NSEvent* up = [NSEvent keyEventWithType:NSEventTypeKeyUp
	                               location:NSZeroPoint
	                          modifierFlags:mods
	                              timestamp:upTs
	                           windowNumber:winNum
	                                context:nil
	                             characters:chars
	            charactersIgnoringModifiers:chars
	                              isARepeat:NO
	                                keyCode:keyCode];
	if(g_foregroundMode) {
		[NSApp postEvent:up atStart:NO];
	} else {
		[targetWindow sendEvent:up];
	}
	PumpForSeconds(0.03);
	std::fprintf(stderr,
	             "[DIAG +%.3fs] Typed '%s' (keyCode=%u)\n",
	             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
	             [chars UTF8String],
	             (unsigned)keyCode);
}

static void PostMouseClick(NSWindow* targetWindow, NSPoint windowPoint, bool viaAppQueue = false) {
	NSTimeInterval ts = [[NSProcessInfo processInfo] systemUptime];
	NSInteger winNum = [targetWindow windowNumber];
	NSEvent* down = [NSEvent mouseEventWithType:NSEventTypeLeftMouseDown
	                                   location:windowPoint
	                              modifierFlags:0
	                                  timestamp:ts
	                               windowNumber:winNum
	                                    context:nil
	                                eventNumber:1
	                                 clickCount:1
	                                   pressure:1.0];
	NSEvent* up = [NSEvent mouseEventWithType:NSEventTypeLeftMouseUp
	                                 location:windowPoint
	                            modifierFlags:0
	                                timestamp:ts + 0.01
	                             windowNumber:winNum
	                                  context:nil
	                                eventNumber:2
	                                 clickCount:1
	                                   pressure:0.0];
	if(g_foregroundMode || viaAppQueue) {
		[NSApp postEvent:down atStart:NO];
		[NSApp postEvent:up atStart:NO];
	} else {
		[targetWindow sendEvent:down];
		[targetWindow sendEvent:up];
	}
}

static void EnsureTestAppActive(const char* phase, NSWindow* targetWindow = nil) {
	if(!g_foregroundMode) {
		return;
	}
	if(![NSApp isActive] || (targetWindow && [NSApp keyWindow] != targetWindow)) {
		NSRunningApplication* front = [[NSWorkspace sharedWorkspace] frontmostApplication];
		std::fprintf(stderr,
		             "[DIAG +%.3fs] Re-activating test app before %s (was preempted by frontmost=%s)\n",
		             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
		             phase,
		             front ? [[front localizedName] UTF8String] : "<nil>");
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
		[NSApp activateIgnoringOtherApps:YES];
#pragma clang diagnostic pop
		if(targetWindow) {
			[targetWindow makeKeyAndOrderFront:nil];
		}
		auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(500);
		while(std::chrono::steady_clock::now() < deadline) {
			PumpForSeconds(0.02);
			if([NSApp isActive] && (!targetWindow || [NSApp keyWindow] == targetWindow)) {
				break;
			}
		}
	}
}

static void PrintSessionDiagnostics(void) {
	CFDictionaryRef sessionDict = CGSessionCopyCurrentDictionary();
	if(sessionDict) {
		NSDictionary* dict = CFBridgingRelease(sessionDict);
		id onConsole = dict[(__bridge NSString*)kCGSessionOnConsoleKey];
		id userName = dict[(__bridge NSString*)kCGSessionUserNameKey];
		std::fprintf(stderr,
		             "[DIAG] CGSessionCopyCurrentDictionary present: onConsole=%s user=%s keys=%lu\n",
		             onConsole ? [[onConsole description] UTF8String] : "<nil>",
		             userName ? [[userName description] UTF8String] : "<nil>",
		             (unsigned long)[dict count]);
	} else {
		std::fprintf(stderr, "[DIAG] CGSessionCopyCurrentDictionary returned NULL (headless/no GUI session)\n");
	}
}

int main(int argc, const char** argv) {
	if(argc < 2) {
		std::fprintf(stderr, "Usage: %s <studio_url>\n", argv[0]);
		return 2;
	}
	const std::string studioUrl = argv[1];

	@autoreleasepool {
		const char* fgEnv = std::getenv("EDOPRO_MACOS_WEBVIEW_FOREGROUND");
		g_foregroundMode = (fgEnv && std::string(fgEnv) == "1");
		g_selfPid = getpid();
		g_startUptime = [[NSProcessInfo processInfo] systemUptime];
		PrintSessionDiagnostics();

		[[NSUserDefaults standardUserDefaults] registerDefaults:@{
			@"ApplePressAndHoldEnabled" : @NO,
			@"WebAutomaticSpellingCorrectionEnabled" : @NO,
			@"WebContinuousSpellCheckingEnabled" : @NO,
		}];

		[NSApplication sharedApplication];
		TestAppDelegate* appDelegate = [[TestAppDelegate alloc] init];
		[NSApp setDelegate:appDelegate];
		if(g_foregroundMode) {
			BOOL regularOk = [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
			std::fprintf(stderr, "[DIAG] setActivationPolicy(Regular) -> %d (current=%ld)\n",
			             (int)regularOk, (long)[NSApp activationPolicy]);
			if(!regularOk) {
				BOOL accessoryOk = [NSApp setActivationPolicy:NSApplicationActivationPolicyAccessory];
				std::fprintf(stderr, "[DIAG] Fallback setActivationPolicy(Accessory) -> %d (current=%ld)\n",
				             (int)accessoryOk, (long)[NSApp activationPolicy]);
			}
		} else {
			BOOL prohibitedOk = [NSApp setActivationPolicy:NSApplicationActivationPolicyProhibited];
			std::fprintf(stderr, "[DIAG] setActivationPolicy(Prohibited) -> %d (current=%ld)\n",
			             (int)prohibitedOk, (long)[NSApp activationPolicy]);
		}

		NSRect initialRect = g_foregroundMode
		                         ? NSMakeRect(120, 120, 1180, 760)
		                         : NSMakeRect(-32000, -32000, 1180, 760);
		TestHostWindow* hostWindow =
		    [[TestHostWindow alloc] initWithContentRect:initialRect
		                                      styleMask:(NSWindowStyleMaskTitled |
		                                                 NSWindowStyleMaskClosable |
		                                                 NSWindowStyleMaskMiniaturizable |
		                                                 NSWindowStyleMaskResizable)
		                                        backing:NSBackingStoreBuffered
		                                          defer:NO];
		[hostWindow setTitle:@"Mock EDOPro Host"];
		[hostWindow setReleasedWhenClosed:NO];
		[hostWindow setTrackEvents:NO];
		if(!g_foregroundMode) {
			[hostWindow setLevel:kCGDesktopWindowLevel];
			[hostWindow setOpaque:NO];
			[hostWindow setAlphaValue:0.0];
			[hostWindow setCollectionBehavior:(NSWindowCollectionBehaviorIgnoresCycle | NSWindowCollectionBehaviorTransient)];
			[hostWindow setFrameOrigin:NSMakePoint(-32000, -32000)];
		}

		[NSApp finishLaunching];
		if(g_foregroundMode) {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
			[NSApp activateIgnoringOtherApps:YES];
#pragma clang diagnostic pop
			[hostWindow makeKeyAndOrderFront:nil];
		} else {
			[hostWindow orderBack:nil];
		}
		// Mirror CIrrDeviceOSX clearing firstResponder before Studio opens.
		[hostWindow makeFirstResponder:nil];
		PumpForSeconds(0.2);

		std::fprintf(stderr, "[DIAG] Before Open: NSApp.isActive=%d keyWindow=%s hostWindow=%s\n",
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeWindow(hostWindow) UTF8String]);
		if(!VerifyDidNotStealFocus("before Open")) {
			return 27;
		}

		[hostWindow resetEventCounters];
		[hostWindow setTrackEvents:YES];

		if(!ygo::StudioWebView::Open(studioUrl, "EDOPro Custom Studio")) {
			std::fprintf(stderr, "[FAIL] StudioWebView::Open returned false\n");
			return 10;
		}
		if(!ygo::StudioWebView::IsOpen()) {
			std::fprintf(stderr, "[FAIL] StudioWebView::IsOpen() == false immediately after Open()\n");
			return 11;
		}
		if(!VerifyDidNotStealFocus("immediately after Open")) {
			return 27;
		}

		NSWindow* studioWindow = nil;
		WKWebView* webView = nil;
		NSDictionary* inputInfo = nil;

		auto loadDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(15);
		while(std::chrono::steady_clock::now() < loadDeadline) {
			PumpRunLoopOnce(0.02);

			if(!studioWindow) {
				studioWindow = FindStudioChildWindow(hostWindow);
				if(studioWindow && !g_foregroundMode) {
					[studioWindow setAlphaValue:0.0];
					[studioWindow setLevel:kCGDesktopWindowLevel];
					[hostWindow orderBack:nil];
				}
			}
			if(studioWindow && !webView) {
				webView = FindWKWebView([studioWindow contentView]);
			}
			if(studioWindow && webView && ![webView isLoading]) {
				NSError* jsErr = nil;
				id res = EvalJS(
				    webView,
				    @"(() => {"
				     "  const el = document.querySelector('input[aria-label=\"Pack source\"], input[type=\"text\"], textarea');"
				     "  if (!el) return null;"
				     "  const r = el.getBoundingClientRect();"
				     "  if (r.width <= 0 || r.height <= 0) return null;"
				     "  return { tag: el.tagName, aria: el.getAttribute('aria-label') || '', placeholder: el.placeholder || '', x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height };"
				     "})()",
				    2.0,
				    &jsErr);
				if([res isKindOfClass:[NSDictionary class]]) {
					inputInfo = (NSDictionary*)res;
					break;
				}
			}
		}

		std::fprintf(stderr, "[DIAG] After Load: isOpen=%d NSApp.isActive=%d keyWindow=%s mainWindow=%s hostWindow=%s studioWindow=%s\n",
		             (int)ygo::StudioWebView::IsOpen(),
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeWindow([NSApp mainWindow]) UTF8String],
		             [DescribeWindow(hostWindow) UTF8String],
		             [DescribeWindow(studioWindow) UTF8String]);

		if(!ygo::StudioWebView::IsOpen()) {
			std::fprintf(stderr, "[FAIL] StudioWebView::IsOpen() became false during page load\n");
			return 12;
		}
		if(!studioWindow) {
			std::fprintf(stderr, "[FAIL] StudioHostWindow not found in [hostWindow childWindows] (count=%lu)\n",
			             (unsigned long)[[hostWindow childWindows] count]);
			return 13;
		}
		if(![studioWindow canBecomeKeyWindow]) {
			std::fprintf(stderr, "[FAIL] [studioWindow canBecomeKeyWindow] == NO\n");
			return 14;
		}
		if(!webView) {
			std::fprintf(stderr, "[FAIL] WKWebView subview not found inside StudioHostWindow\n");
			return 15;
		}
		if(!inputInfo) {
			NSError* domErr = nil;
			id htmlDiag = EvalJS(webView, @"document.documentElement ? document.documentElement.innerHTML.slice(0, 500) : '<no root>'", 2.0, &domErr);
			std::fprintf(stderr, "[FAIL] Studio UI did not render a visible <input>/<textarea>. DOM=%s err=%s\n",
			             htmlDiag ? [[htmlDiag description] UTF8String] : "<nil>",
			             domErr ? [[domErr localizedDescription] UTF8String] : "<none>");
			return 16;
		}

		std::fprintf(stderr, "[DIAG] Found Studio input: %s\n", [[inputInfo description] UTF8String]);

		// Verify responder ownership (and keyWindow ownership in foreground mode / non-activation in background mode).
		NSResponder* fr = [studioWindow firstResponder];
		BOOL webViewResponder =
		    fr != nil &&
		    (fr == webView ||
		     ([fr isKindOfClass:[NSView class]] && [(NSView*)fr isDescendantOf:webView]));
		if(!webViewResponder) {
			std::fprintf(stderr,
			             "[FAIL] StudioHostWindow firstResponder is NOT WKWebView: %s\n",
			             [DescribeResponder(fr) UTF8String]);
			return 17;
		}
		if(g_foregroundMode) {
			if(![NSApp isActive]) {
				EnsureTestAppActive("keyWindow check", studioWindow);
				[studioWindow makeKeyAndOrderFront:nil];
				PumpForSeconds(0.1);
			}
			if(![NSApp isActive]) {
				ygo::StudioWebView::Close();
				PumpForSeconds(0.2);
				if(ygo::StudioWebView::IsOpen()) {
					std::fprintf(stderr, "[FAIL] StudioWebView::IsOpen() still true after Close()\n");
					return 23;
				}
				if([[hostWindow childWindows] count] != 0) {
					std::fprintf(stderr, "[FAIL] hostWindow still has %lu childWindows after Close()\n",
					             (unsigned long)[[hostWindow childWindows] count]);
					return 24;
				}
				if(![hostWindow isVisible]) {
					std::fprintf(stderr, "[FAIL] hostWindow is not visible after Close()\n");
					return 25;
				}
				std::fprintf(stderr,
				             "[SKIP_INTERACTIVE] macOS WindowServer refused app activation (screen locked / loginwindow); "
				             "non-interactive WKWebView host checks passed.\n");
				return 42;
			}
			if([NSApp keyWindow] != studioWindow) {
				std::fprintf(stderr,
				             "[FAIL] [NSApp keyWindow] is NOT StudioHostWindow! keyWindow=%s studioWindow=%s hostWindow=%s\n",
				             [DescribeWindow([NSApp keyWindow]) UTF8String],
				             [DescribeWindow(studioWindow) UTF8String],
				             [DescribeWindow(hostWindow) UTF8String]);
				return 17;
			}
		} else {
			if(![studioWindow isVisible]) {
				std::fprintf(stderr, "[FAIL] StudioHostWindow is NOT visible after Open()\n");
				return 17;
			}
			if(!VerifyDidNotStealFocus("after Open")) {
				return 27;
			}
		}

		// Navigate to Card Creator & Publish tab via a real mouse click on its sidebar button.
		NSError* navBtnErr = nil;
		id navBtnRect = EvalJS(
		    webView,
		    @"(() => {"
		     "  const btns = Array.from(document.querySelectorAll('button.nav-item'));"
		     "  const creatorBtn = btns.find(b => b.textContent && b.textContent.includes('Card Creator'));"
		     "  if (!creatorBtn) return null;"
		     "  const r = creatorBtn.getBoundingClientRect();"
		     "  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };"
		     "})()",
		    2.0,
		    &navBtnErr);
		if([navBtnRect isKindOfClass:[NSDictionary class]]) {
			EnsureTestAppActive("nav click", studioWindow);
			double bx = [navBtnRect[@"x"] doubleValue];
			double by = [navBtnRect[@"y"] doubleValue];
			NSPoint ptWeb = NSMakePoint(bx, [webView isFlipped] ? by : ([webView bounds].size.height - by));
			NSPoint ptWin = [webView convertPoint:ptWeb toView:nil];
			PostMouseClick(studioWindow, ptWin);
			PumpForSeconds(0.2);

			// Wait for "+ New Custom Pack" button to appear after creator workspaces load, then click it.
			NSDictionary* newPackBtnRect = nil;
			auto btnDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
			while(std::chrono::steady_clock::now() < btnDeadline) {
				PumpRunLoopOnce(0.02);
				NSError* btnErr = nil;
				id res = EvalJS(
				    webView,
				    @"(() => {"
				     "  const btns = Array.from(document.querySelectorAll('button'));"
				     "  const btn = btns.find(b => b.textContent && b.textContent.includes('New Custom Pack'));"
				     "  if (!btn) return null;"
				     "  const r = btn.getBoundingClientRect();"
				     "  if (r.width <= 0 || r.height <= 0) return null;"
				     "  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };"
				     "})()",
				    2.0,
				    &btnErr);
				if([res isKindOfClass:[NSDictionary class]]) {
					newPackBtnRect = (NSDictionary*)res;
					break;
				}
			}
			if([newPackBtnRect isKindOfClass:[NSDictionary class]]) {
				EnsureTestAppActive("new pack modal click", studioWindow);
				double nx = [newPackBtnRect[@"x"] doubleValue];
				double ny = [newPackBtnRect[@"y"] doubleValue];
				NSPoint nptWeb = NSMakePoint(nx, [webView isFlipped] ? ny : ([webView bounds].size.height - ny));
				NSPoint nptWin = [webView convertPoint:nptWeb toView:nil];
				PostMouseClick(studioWindow, nptWin);
				PumpForSeconds(0.2);

				NSError* modalCheckErr = nil;
				id modalReady = EvalJS(
				    webView,
				    @"Boolean(document.querySelector('input[placeholder*=\"astral-knights\"]'))",
				    1.0,
				    &modalCheckErr);
				if(![modalReady respondsToSelector:@selector(boolValue)] || ![modalReady boolValue]) {
					EnsureTestAppActive("new pack modal retry", studioWindow);
					NSError* retryErr = nil;
					EvalJS(
					    webView,
					    @"(() => {"
					     "  const btns = Array.from(document.querySelectorAll('button'));"
					     "  const btn = btns.find(b => b.textContent && b.textContent.includes('New Custom Pack'));"
					     "  if (btn) btn.click();"
					     "  return Boolean(btn);"
					     "})()",
					    2.0,
					    &retryErr);
					PumpForSeconds(0.2);
				}
			}
			// Allow async creator identity banner inside the modal to finish settling before measuring input coords.
			PumpForSeconds(0.25);
		}

		// Locate and focus the Pack ID input inside the modal (or fallback to any visible Studio text input).
		NSDictionary* targetRect = nil;
		NSError* targetErr = nil;
		auto inputDeadline = std::chrono::steady_clock::now() + std::chrono::seconds(5);
		while(std::chrono::steady_clock::now() < inputDeadline) {
			PumpRunLoopOnce(0.02);
			targetErr = nil;
			id res = EvalJS(
			    webView,
			    @"(() => {"
			     "  const el = document.querySelector('input[placeholder*=\"astral-knights\"], input[placeholder*=\"alex-duelist\"], input[aria-label=\"Pack source\"], input[type=\"text\"], textarea');"
			     "  if (!el) return null;"
			     "  el.scrollIntoView({ block: 'center', inline: 'center' });"
			     "  const r = el.getBoundingClientRect();"
			     "  if (r.width <= 0 || r.height <= 0) return null;"
			     "  el.focus();"
			     "  return { placeholder: el.placeholder || '', aria: el.getAttribute('aria-label') || '', x: r.left + r.width / 2, y: r.top + r.height / 2, activeMatch: document.activeElement === el };"
			     "})()",
			    2.0,
			    &targetErr);
			if([res isKindOfClass:[NSDictionary class]]) {
				targetRect = (NSDictionary*)res;
				break;
			}
		}
		if(!targetRect) {
			std::fprintf(stderr, "[FAIL] Failed to focus Studio input: err=%s\n",
			             targetErr ? [[targetErr localizedDescription] UTF8String] : "<none>");
			return 18;
		}
		std::fprintf(stderr, "[DIAG] Target input after nav+focus: %s\n", [[targetRect description] UTF8String]);

		// Click inside the <input> so WebKit's native responder also activates for text input.
		EnsureTestAppActive("input click", studioWindow);
		NSError* clickRectErr = nil;
		id freshRect = EvalJS(
		    webView,
		    @"(() => {"
		     "  const el = document.querySelector('input[placeholder*=\"astral-knights\"], input[placeholder*=\"alex-duelist\"], input[aria-label=\"Pack source\"], input[type=\"text\"], textarea');"
		     "  if (!el) return null;"
		     "  el.scrollIntoView({ block: 'center', inline: 'center' });"
		     "  const r = el.getBoundingClientRect();"
		     "  el.focus();"
		     "  return { x: r.left + r.width / 2, y: r.top + r.height / 2 };"
		     "})()",
		    2.0,
		    &clickRectErr);
		if([freshRect isKindOfClass:[NSDictionary class]]) {
			targetRect = (NSDictionary*)freshRect;
		}
		double ix = [targetRect[@"x"] doubleValue];
		double iy = [targetRect[@"y"] doubleValue];
		NSPoint inputPtWeb = NSMakePoint(ix, [webView isFlipped] ? iy : ([webView bounds].size.height - iy));
		NSPoint inputPtWin = [webView convertPoint:inputPtWeb toView:nil];
		PostMouseClick(studioWindow, inputPtWin);
		PumpForSeconds(0.15);
		EvalJS(
		    webView,
		    @"(() => { const el = document.querySelector('input[placeholder*=\"astral-knights\"], input[placeholder*=\"alex-duelist\"], input[aria-label=\"Pack source\"], input[type=\"text\"], textarea'); if (el && document.activeElement !== el) el.focus(); })()",
		    1.0,
		    nil);

		std::fprintf(stderr, "[DIAG] After clicking input: keyWindow=%s studioWindow.firstResponder=%s\n",
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeResponder([studioWindow firstResponder]) UTF8String]);

		// Dispatch real NSEvent keyDown/keyUp for "abc" via [NSApp postEvent:atStart:NO] and PumpEvents().
		EnsureTestAppActive("typing 'abc'", studioWindow);
		std::fprintf(stderr,
		             "[DIAG +%.3fs] Before typing 'abc': isActive=%d keyWindow=%s firstResponder=%s\n",
		             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeResponder([studioWindow firstResponder]) UTF8String]);
		TypeKeyCharacter(studioWindow, @"a", 0, 0);
		TypeKeyCharacter(studioWindow, @"b", 11, 0);
		TypeKeyCharacter(studioWindow, @"c", 8, 0);
		PumpForSeconds(0.15);

		NSError* valErr = nil;
		id typedState = EvalJS(
		    webView,
		    @"(() => {"
		     "  const el = document.activeElement;"
		     "  return el ? { tag: el.tagName, value: el.value ?? null, placeholder: el.placeholder || '' } : null;"
		     "})()",
		    2.0,
		    &valErr);
		std::fprintf(stderr,
		             "[DIAG +%.3fs] Input state after typing 'abc': %s err=%s isActive=%d keyWindow=%s\n",
		             [[NSProcessInfo processInfo] systemUptime] - g_startUptime,
		             typedState ? [[typedState description] UTF8String] : "<nil>",
		             valErr ? [[valErr localizedDescription] UTF8String] : "<none>",
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String]);

		NSString* typedValue = ([typedState isKindOfClass:[NSDictionary class]] && [typedState[@"value"] isKindOfClass:[NSString class]])
		                           ? (NSString*)typedState[@"value"]
		                           : @"";
		if(![[typedValue lowercaseString] containsString:@"abc"]) {
			std::fprintf(stderr,
			             "[FAIL] Typing NSEvent 'abc' did NOT populate focused <input>! value='%s' keyWindow=%s firstResponder=%s\n",
			             [typedValue UTF8String],
			             [DescribeWindow([NSApp keyWindow]) UTF8String],
			             [DescribeResponder([studioWindow firstResponder]) UTF8String]);
			return 19;
		}

		// Test Cmd+V paste via performKeyEquivalent: / paste: and restore user's clipboard
		EnsureTestAppActive("Cmd+V paste", studioWindow);
		NSPasteboard* pb = [NSPasteboard generalPasteboard];
		NSString* savedClipboard = [pb stringForType:NSPasteboardTypeString];
		[pb clearContents];
		[pb setString:@"xyz" forType:NSPasteboardTypeString];
		std::fprintf(stderr, "[DIAG] Before Cmd+V: isActive=%d keyWindow=%s firstResponder=%s pasteboard='%s'\n",
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeResponder([studioWindow firstResponder]) UTF8String],
		             [[pb stringForType:NSPasteboardTypeString] UTF8String] ?: "<nil>");
		TypeKeyCharacter(studioWindow, @"v", 9, NSEventModifierFlagCommand);
		PumpForSeconds(0.15);

		NSError* pasteErr = nil;
		id pastedState = EvalJS(
		    webView,
		    @"(() => {"
		     "  const el = document.activeElement;"
		     "  return el ? { tag: el.tagName, value: el.value ?? null } : null;"
		     "})()",
		    2.0,
		    &pasteErr);
		[pb clearContents];
		if(savedClipboard) {
			[pb setString:savedClipboard forType:NSPasteboardTypeString];
		}
		std::fprintf(stderr, "[DIAG] Input state after Cmd+V 'xyz': %s err=%s isActive=%d keyWindow=%s\n",
		             pastedState ? [[pastedState description] UTF8String] : "<nil>",
		             pasteErr ? [[pasteErr localizedDescription] UTF8String] : "<none>",
		             (int)[NSApp isActive],
		             [DescribeWindow([NSApp keyWindow]) UTF8String]);

		NSString* pastedValue = ([pastedState isKindOfClass:[NSDictionary class]] && [pastedState[@"value"] isKindOfClass:[NSString class]])
		                            ? (NSString*)pastedState[@"value"]
		                            : @"";
		if(![[pastedValue lowercaseString] containsString:@"abcxyz"] || ![pastedValue containsString:@"xyz"]) {
			std::fprintf(stderr,
			             "[FAIL] Cmd+V paste did NOT produce 'abcxyz'! value='%s' keyWindow=%s firstResponder=%s\n",
			             [pastedValue UTF8String],
			             [DescribeWindow([NSApp keyWindow]) UTF8String],
			             [DescribeResponder([studioWindow firstResponder]) UTF8String]);
			return 20;
		}

		// Dispatch a real mouse click inside [studioWindow frame] and verify zero events leak to hostWindow.
		NSRect studioBounds = [[studioWindow contentView] bounds];
		NSPoint centerInStudio = NSMakePoint(studioBounds.size.width * 0.5, studioBounds.size.height * 0.5);
		PostMouseClick(studioWindow, centerInStudio, false);
		PumpForSeconds(0.1);
		if(!g_foregroundMode) {
			PostMouseClick(studioWindow, centerInStudio, true);
			PumpForSeconds(0.15);
		}
		if(!VerifyDidNotStealFocus("after click isolation")) {
			return 27;
		}

		std::fprintf(stderr,
		             "[DIAG] Host leak counters: mouseDown=%ld rightMouseDown=%ld mouseUp=%ld keyDown=%ld keyUp=%ld sendMouse=%ld sendKey=%ld\n",
		             (long)[hostWindow mouseDownCount],
		             (long)[hostWindow rightMouseDownCount],
		             (long)[hostWindow mouseUpCount],
		             (long)[hostWindow keyDownCount],
		             (long)[hostWindow keyUpCount],
		             (long)[hostWindow sendEventMouseCount],
		             (long)[hostWindow sendEventKeyCount]);

		if([hostWindow mouseDownCount] != 0 || [hostWindow rightMouseDownCount] != 0 ||
		   [hostWindow mouseUpCount] != 0 || [hostWindow keyDownCount] != 0 ||
		   [hostWindow keyUpCount] != 0 || [hostWindow sendEventMouseCount] != 0 ||
		   [hostWindow sendEventKeyCount] != 0) {
			std::fprintf(stderr, "[FAIL] Mouse or key events leaked to hostWindow!\n");
			return 21;
		}

		if([studioWindow ignoresMouseEvents]) {
			std::fprintf(stderr, "[FAIL] StudioHostWindow has ignoresMouseEvents == YES!\n");
			return 22;
		}

		// Ensure the test process remains active if another desktop app (e.g. Chrome) reclaimed focus during async WebKit startup.
		EnsureTestAppActive("Close()");

		// Close Studio and verify clean restoration of hostWindow.
		[hostWindow setTrackEvents:NO];
		ygo::StudioWebView::Close();
		std::fprintf(stderr, "[DIAG] Immediately after Close: isOpen=%d isActive=%d childCount=%lu keyWindow=%s mainWindow=%s hostWindow=%s\n",
		             (int)ygo::StudioWebView::IsOpen(),
		             (int)[NSApp isActive],
		             (unsigned long)[[hostWindow childWindows] count],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeWindow([NSApp mainWindow]) UTF8String],
		             [DescribeWindow(hostWindow) UTF8String]);
		PumpForSeconds(0.2);

		std::fprintf(stderr, "[DIAG] After Close + 0.2s pump: isOpen=%d isActive=%d childCount=%lu keyWindow=%s mainWindow=%s hostWindow=%s\n",
		             (int)ygo::StudioWebView::IsOpen(),
		             (int)[NSApp isActive],
		             (unsigned long)[[hostWindow childWindows] count],
		             [DescribeWindow([NSApp keyWindow]) UTF8String],
		             [DescribeWindow([NSApp mainWindow]) UTF8String],
		             [DescribeWindow(hostWindow) UTF8String]);

		if(ygo::StudioWebView::IsOpen()) {
			std::fprintf(stderr, "[FAIL] StudioWebView::IsOpen() still true after Close()\n");
			return 23;
		}
		if([[hostWindow childWindows] count] != 0) {
			std::fprintf(stderr, "[FAIL] hostWindow still has %lu childWindows after Close()\n",
			             (unsigned long)[[hostWindow childWindows] count]);
			return 24;
		}
		if(![hostWindow isVisible]) {
			std::fprintf(stderr, "[FAIL] hostWindow is not visible after Close()\n");
			return 25;
		}
		if(g_foregroundMode) {
			if([NSApp keyWindow] != hostWindow) {
				std::fprintf(stderr, "[FAIL] hostWindow did not regain keyWindow after Close()! keyWindow=%s\n",
				             [DescribeWindow([NSApp keyWindow]) UTF8String]);
				return 26;
			}
		} else {
			if([studioWindow isVisible]) {
				std::fprintf(stderr, "[FAIL] studioWindow is still visible after Close()\n");
				return 26;
			}
			if(!VerifyDidNotStealFocus("after Close")) {
				return 27;
			}
		}

		std::fprintf(stdout, "[PASS] All native macOS WKWebView host, input, Cmd+V paste, and click-isolation checks passed.\n");
		return 0;
	}
}
"""


@unittest.skipUnless(sys.platform == "darwin", "macOS Cocoa/WKWebView host test")
class MacOSWebViewHostTests(unittest.TestCase):
    """Native macOS WKWebView focus, keyboard typing, paste, and click-isolation tests."""

    def _start_server(self, profile: Path) -> StudioHTTPServer:
        server = create_studio_server(profile=profile, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def _cleanup() -> None:
            server.service.room_host_stop()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5.0)

        self.addCleanup(_cleanup)
        return server

    def test_wkwebview_input_focus_paste_and_click_isolation(self) -> None:
        self.assertTrue(
            STUDIO_WEBVIEW_OSX_MM.is_file(),
            f"Missing macOS StudioWebView implementation: {STUDIO_WEBVIEW_OSX_MM}",
        )
        clangxx = shutil.which("clang++")
        self.assertIsNotNone(clangxx, "clang++ is required to compile the macOS WebView test harness")
        assert clangxx is not None

        with tempfile.TemporaryDirectory(prefix="studio_macos_webview_test_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            profile_dir = tmp_path / "profile"
            profile_dir.mkdir(parents=True, exist_ok=True)
            server = self._start_server(profile_dir)
            studio_url = f"http://127.0.0.1:{server.port}/"

            harness_mm = tmp_path / "webview_host_test.mm"
            binary_path = tmp_path / "webview_host_test"
            harness_mm.write_text(OBJCPP_HARNESS_SOURCE, encoding="utf-8")

            compile_cmd = [
                clangxx,
                "-std=c++17",
                "-fobjc-arc",
                "-O2",
                "-Wall",
                "-Wextra",
                f"-I{REPO_ROOT / 'gframe'}",
                str(harness_mm),
                str(STUDIO_WEBVIEW_OSX_MM),
                "-framework",
                "AppKit",
                "-framework",
                "WebKit",
                "-framework",
                "CoreGraphics",
                "-o",
                str(binary_path),
            ]
            compile_res = subprocess.run(
                compile_cmd,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(
                compile_res.returncode,
                0,
                f"clang++ failed ({compile_res.returncode}):\nSTDOUT:\n{compile_res.stdout}\nSTDERR:\n{compile_res.stderr}",
            )

            env = os.environ.copy()
            run_res = subprocess.run(
                [str(binary_path), studio_url],
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
                check=False,
            )
            diag_output = f"STDOUT:\n{run_res.stdout}\nSTDERR:\n{run_res.stderr}"
            print(diag_output, file=sys.stderr, flush=True)
            if run_res.returncode == 42:
                self.skipTest(
                    "macOS WindowServer screen is locked (loginwindow); "
                    "non-interactive WKWebView host checks passed"
                )
            self.assertEqual(
                run_res.returncode,
                0,
                f"macOS WKWebView host harness failed with code {run_res.returncode}:\n{diag_output}",
            )
            self.assertIn("[PASS]", run_res.stdout)


if __name__ == "__main__":
    unittest.main()
