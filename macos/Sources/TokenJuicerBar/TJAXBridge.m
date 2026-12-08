#import "TJAXBridge.h"
#import <Cocoa/Cocoa.h>
#import <ApplicationServices/ApplicationServices.h>
#import <sqlite3.h>

static NSString *TJAXString(AXUIElementRef el, CFStringRef attr) {
    CFTypeRef val = NULL;
    if (AXUIElementCopyAttributeValue(el, attr, &val) != kAXErrorSuccess || !val) return @"";
    NSString *out = @"";
    if (CFGetTypeID(val) == CFStringGetTypeID()) out = [(__bridge NSString *)val copy];
    CFRelease(val);
    return out;
}

static BOOL TJAXBool(AXUIElementRef el, CFStringRef attr) {
    CFTypeRef val = NULL;
    if (AXUIElementCopyAttributeValue(el, attr, &val) != kAXErrorSuccess || !val) return NO;
    BOOL out = NO;
    if (CFGetTypeID(val) == CFBooleanGetTypeID()) out = CFBooleanGetValue((CFBooleanRef)val) ? YES : NO;
    CFRelease(val);
    return out;
}

static BOOL TJElementHasAction(AXUIElementRef el, NSString *targetAction) {
    CFArrayRef actArr = NULL;
    BOOL has = NO;
    if (AXUIElementCopyActionNames(el, &actArr) == kAXErrorSuccess && actArr) {
        NSArray *acts = (__bridge NSArray *)actArr;
        has = [acts containsObject:targetAction];
        CFRelease(actArr);
    }
    return has;
}

static AXUIElementRef TJCopyAncestor(AXUIElementRef el, int levels) {
    AXUIElementRef cur = el;
    CFRetain(cur);
    for (int i = 0; i < levels; i++) {
        CFTypeRef parent = NULL;
        if (AXUIElementCopyAttributeValue(cur, kAXParentAttribute, &parent) != kAXErrorSuccess || !parent) {
            break;
        }
        CFRelease(cur);
        cur = (AXUIElementRef)parent;
    }
    return cur;
}

static void TJWalkAX(AXUIElementRef el, int depth, int *visited, NSMutableArray<NSString *> *hits) {
    if (depth > 48 || *visited > 20000 || hits.count >= 160) return;
    (*visited)++;
    NSString *role = TJAXString(el, kAXRoleAttribute);
    if (depth > 0 && ([role isEqualToString:@"AXApplication"] || [role isEqualToString:@"AXMenuBar"] || [role isEqualToString:@"AXMenu"])) {
        return;
    }
    NSString *subrole = TJAXString(el, kAXSubroleAttribute);
    NSString *title = TJAXString(el, kAXTitleAttribute);
    NSString *desc = TJAXString(el, kAXDescriptionAttribute);
    NSString *ph = TJAXString(el, CFSTR("AXPlaceholderValue"));
    NSString *domId = TJAXString(el, CFSTR("AXDOMIdentifier"));
    Boolean settable = false;
    AXUIElementIsAttributeSettable(el, kAXValueAttribute, &settable);
    BOOL editable = TJAXBool(el, CFSTR("AXEditable"));

    BOOL interesting = ([role isEqualToString:@"AXWebArea"] ||
                        [role isEqualToString:@"AXTextArea"] ||
                        [role isEqualToString:@"AXTextField"] ||
                        [role isEqualToString:@"AXComboBox"] ||
                        editable ||
                        ph.length > 0 ||
                        (settable && ![role isEqualToString:@"AXScrollBar"] && ![role isEqualToString:@"AXSplitter"]));

    if (!interesting && ([role isEqualToString:@"AXButton"] || [role isEqualToString:@"AXStaticText"])) {
        NSString *combo = [[NSString stringWithFormat:@"%@ %@ %@", title, desc, domId] lowercaseString];
        if ([combo containsString:@"send"] || [combo containsString:@"submit"] ||
            [combo containsString:@"发送"] || [combo containsString:@"stop"] ||
            [combo containsString:@"new"] || title.length > 0 || desc.length > 0) {
            interesting = YES;
        } else if ([role isEqualToString:@"AXStaticText"]) {
            NSString *val = TJAXString(el, kAXValueAttribute);
            if (val.length > 0 && depth >= 20 && depth <= 32) {
                title = val;
                interesting = YES;
            }
        }
    }
    if (!interesting && depth <= 5) {
        interesting = YES;
    }

    if (interesting) {
        CFArrayRef actArr = NULL;
        NSString *acts = @"";
        if (AXUIElementCopyActionNames(el, &actArr) == kAXErrorSuccess && actArr) {
            acts = [(__bridge NSArray *)actArr componentsJoinedByString:@","];
            CFRelease(actArr);
        }
        NSString *tShort = title.length > 40 ? [[title substringToIndex:37] stringByAppendingString:@"..."] : title;
        NSString *dShort = desc.length > 40 ? [[desc substringToIndex:37] stringByAppendingString:@"..."] : desc;
        NSString *axUrl = @"";
        if ([role isEqualToString:@"AXWebArea"]) {
            CFTypeRef u = NULL;
            if (AXUIElementCopyAttributeValue(el, kAXURLAttribute, &u) == kAXErrorSuccess && u) {
                if (CFGetTypeID(u) == CFURLGetTypeID()) axUrl = [((__bridge NSURL *)u) absoluteString] ?: @"";
                else if (CFGetTypeID(u) == CFStringGetTypeID()) axUrl = [(__bridge NSString *)u copy];
                CFRelease(u);
            }
        }
        [hits addObject:[NSString stringWithFormat:@"  d=%d role=%@ sub=%@ title='%@' desc='%@' ph='%@' dom='%@' url='%@' edit=%d set=%d acts=[%@]",
                         depth, role, subrole, tShort, dShort, ph, domId, axUrl, editable ? 1 : 0, settable ? 1 : 0, acts]];
    }
    CFTypeRef children = NULL;
    if (AXUIElementCopyAttributeValue(el, kAXChildrenAttribute, &children) == kAXErrorSuccess && children) {
        if (CFGetTypeID(children) == CFArrayGetTypeID()) {
            CFIndex count = CFArrayGetCount((CFArrayRef)children);
            for (CFIndex i = 0; i < count && *visited <= 20000 && hits.count < 160; i++) {
                TJWalkAX((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)children, i), depth + 1, visited, hits);
            }
        }
        CFRelease(children);
    }
}

static AXUIElementRef TJFindComposerTextArea(AXUIElementRef el, int depth, int *visited) {
    if (depth > 52 || *visited > 60000) return NULL;
    (*visited)++;
    NSString *role = TJAXString(el, kAXRoleAttribute);
    if ([role isEqualToString:@"AXTextArea"]) {
        NSString *desc = [TJAXString(el, kAXDescriptionAttribute) lowercaseString];
        NSString *title = [TJAXString(el, kAXTitleAttribute) lowercaseString];
        Boolean settable = false;
        AXUIElementIsAttributeSettable(el, kAXValueAttribute, &settable);
        if (settable && ([desc containsString:@"message input"] || [title containsString:@"codex"] || [desc containsString:@"codex"] || [title containsString:@"ask"] || [desc containsString:@"ask"])) {
            CFRetain(el);
            return el;
        }
    }
    CFTypeRef children = NULL;
    if (AXUIElementCopyAttributeValue(el, kAXChildrenAttribute, &children) == kAXErrorSuccess && children) {
        if (CFGetTypeID(children) == CFArrayGetTypeID()) {
            CFIndex count = CFArrayGetCount((CFArrayRef)children);
            for (CFIndex i = 0; i < count && *visited <= 60000; i++) {
                AXUIElementRef found = TJFindComposerTextArea((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)children, i), depth + 1, visited);
                if (found) {
                    CFRelease(children);
                    return found;
                }
            }
        }
        CFRelease(children);
    }
    return NULL;
}

static void TJCollectButtons(AXUIElementRef el, int depth, int *visited, NSMutableArray<NSString *> *out) {
    if (depth > 10 || *visited > 400 || out.count >= 30) return;
    (*visited)++;
    NSString *role = TJAXString(el, kAXRoleAttribute);
    if ([role isEqualToString:@"AXButton"]) {
        NSString *t = TJAXString(el, kAXTitleAttribute);
        NSString *d = TJAXString(el, kAXDescriptionAttribute);
        Boolean en = TJAXBool(el, kAXEnabledAttribute);
        [out addObject:[NSString stringWithFormat:@"title='%@' desc='%@' en=%d", t, d, en ? 1 : 0]];
    }
    CFTypeRef children = NULL;
    if (AXUIElementCopyAttributeValue(el, kAXChildrenAttribute, &children) == kAXErrorSuccess && children) {
        if (CFGetTypeID(children) == CFArrayGetTypeID()) {
            CFIndex count = CFArrayGetCount((CFArrayRef)children);
            for (CFIndex i = 0; i < count; i++) {
                TJCollectButtons((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)children, i), depth + 1, visited, out);
            }
        }
        CFRelease(children);
    }
}

static AXUIElementRef TJFindButtonMatching(AXUIElementRef el, int depth, int *visited, BOOL (^predicate)(NSString *title, NSString *desc)) {
    if (depth > 12 || *visited > 600) return NULL;
    (*visited)++;
    NSString *role = TJAXString(el, kAXRoleAttribute);
    if ([role isEqualToString:@"AXButton"]) {
        NSString *t = TJAXString(el, kAXTitleAttribute);
        NSString *d = TJAXString(el, kAXDescriptionAttribute);
        if (predicate(t, d)) {
            CFRetain(el);
            return el;
        }
    }
    CFTypeRef children = NULL;
    if (AXUIElementCopyAttributeValue(el, kAXChildrenAttribute, &children) == kAXErrorSuccess && children) {
        if (CFGetTypeID(children) == CFArrayGetTypeID()) {
            CFIndex count = CFArrayGetCount((CFArrayRef)children);
            for (CFIndex i = 0; i < count; i++) {
                AXUIElementRef found = TJFindButtonMatching((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)children, i), depth + 1, visited, predicate);
                if (found) {
                    CFRelease(children);
                    return found;
                }
            }
        }
        CFRelease(children);
    }
    return NULL;
}

static BOOL TJIsScreenLockedOrAsleep(void) {
    if (CGDisplayIsAsleep(CGMainDisplayID())) {
        return YES;
    }
    CFDictionaryRef sess = CGSessionCopyCurrentDictionary();
    if (sess) {
        BOOL locked = NO;
        CFTypeRef lockedVal = CFDictionaryGetValue(sess, CFSTR("CGSSessionScreenIsLocked"));
        if (lockedVal && CFGetTypeID(lockedVal) == CFBooleanGetTypeID() && CFBooleanGetValue((CFBooleanRef)lockedVal)) {
            locked = YES;
        }
        CFTypeRef onConsole = CFDictionaryGetValue(sess, CFSTR("kCGSessionOnConsoleKey"));
        if (onConsole && CFGetTypeID(onConsole) == CFBooleanGetTypeID() && !CFBooleanGetValue((CFBooleanRef)onConsole)) {
            locked = YES;
        }
        CFRelease(sess);
        if (locked) return YES;
    }
    return NO;
}

static NSString * _Nullable TJReadCodexActiveSessionId(void) {
    NSString *dbPath = [NSHomeDirectory() stringByAppendingPathComponent:@".codex/.codex-global-state.sqlite"];
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(dbPath.UTF8String, &db, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK || !db) {
        if (db) sqlite3_close(db);
        return nil;
    }
    sqlite3_stmt *stmt = NULL;
    NSString *result = nil;
    const char *sql = "SELECT value FROM settings WHERE key = 'desktop-last-route-v1' LIMIT 1;";
    if (sqlite3_prepare_v2(db, sql, -1, &stmt, NULL) == SQLITE_OK) {
        if (sqlite3_step(stmt) == SQLITE_ROW) {
            const unsigned char *txt = sqlite3_column_text(stmt, 0);
            if (txt) {
                NSString *raw = [NSString stringWithUTF8String:(const char *)txt];
                // Value looks like "\"/local/01a1e8a8-17dd-7713-b9fc-071a72ea736b\""
                NSRegularExpression *re = [NSRegularExpression regularExpressionWithPattern:@"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}" options:0 error:nil];
                NSTextCheckingResult *m = [re firstMatchInString:raw options:0 range:NSMakeRange(0, raw.length)];
                if (m) {
                    result = [[raw substringWithRange:m.range] lowercaseString];
                }
            }
        }
        sqlite3_finalize(stmt);
    }
    sqlite3_close(db);
    return result;
}

static NSString *TJPrefixBeforeEllipsis(NSString *s) {
    NSRange r3 = [s rangeOfString:@"..."];
    NSRange ru = [s rangeOfString:@"…"];
    NSUInteger idx = NSNotFound;
    if (r3.location != NSNotFound) idx = r3.location;
    if (ru.location != NSNotFound && (idx == NSNotFound || ru.location < idx)) idx = ru.location;
    if (idx != NSNotFound && idx >= 6) {
        return [[s substringToIndex:idx] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
    }
    return nil;
}

static NSString *TJNormalizeCandidateTitle(NSString *candidate, NSString *bundleId) {
    NSString *c = [candidate stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([bundleId isEqualToString:@"com.google.antigravity"]) {
        // Window titles look like "<SessionTitle> - <Workspace> - Antigravity" or "<SessionTitle> (SSH: ...)"
        NSRange dashRange = [c rangeOfString:@" - "];
        if (dashRange.location != NSNotFound && dashRange.location > 0) {
            c = [[c substringToIndex:dashRange.location] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
        }
    }
    return c;
}

static BOOL TJTitleMatches(NSString *candidate, NSString *target, NSString *bundleId) {
    NSString *c = TJNormalizeCandidateTitle(candidate, bundleId);
    NSString *t = [target stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if (c.length == 0 || t.length == 0) return NO;
    if ([c isEqualToString:t]) return YES;

    // Only allow prefix matching when an ellipsis truncation marker is actually present
    NSString *tPre = TJPrefixBeforeEllipsis(t);
    if (tPre && [c hasPrefix:tPre]) return YES;

    NSString *cPre = TJPrefixBeforeEllipsis(c);
    if (cPre && [t hasPrefix:cPre]) return YES;

    return NO;
}

static AXUIElementRef TJFindSidebarSessionElement(AXUIElementRef el, int depth, int *visited, NSString *bundleId, NSString *targetTitle) {
    if (depth > 36 || *visited > 8000) return NULL;
    (*visited)++;
    NSString *role = TJAXString(el, kAXRoleAttribute);
    NSString *title = TJAXString(el, kAXTitleAttribute);
    NSString *desc = TJAXString(el, kAXDescriptionAttribute);

    if ([bundleId isEqualToString:@"com.openai.codex"]) {
        if ([role isEqualToString:@"AXButton"] && depth >= 16) {
            if (![title isEqualToString:@"取消置顶聊天"] && ![title isEqualToString:@"置顶聊天"] && ![title isEqualToString:@"归档聊天"]) {
                if (TJTitleMatches(title, targetTitle, bundleId) || TJTitleMatches(desc, targetTitle, bundleId)) {
                    CFRetain(el);
                    return el;
                }
            }
        }
    } else {
        if ([role isEqualToString:@"AXStaticText"] && depth >= 22 && depth <= 34) {
            if (TJTitleMatches(title, targetTitle, bundleId)) {
                if (TJElementHasAction(el, @"AXPress")) {
                    CFRetain(el);
                    return el;
                }
                AXUIElementRef anc = TJCopyAncestor(el, 2);
                if (TJElementHasAction(anc, @"AXPress")) {
                    return anc;
                }
                CFRelease(anc);
            }
        }
    }

    CFTypeRef children = NULL;
    if (AXUIElementCopyAttributeValue(el, kAXChildrenAttribute, &children) == kAXErrorSuccess && children) {
        if (CFGetTypeID(children) == CFArrayGetTypeID()) {
            CFIndex count = CFArrayGetCount((CFArrayRef)children);
            for (CFIndex i = 0; i < count && *visited <= 8000; i++) {
                AXUIElementRef found = TJFindSidebarSessionElement((AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)children, i), depth + 1, visited, bundleId, targetTitle);
                if (found) {
                    CFRelease(children);
                    return found;
                }
            }
        }
        CFRelease(children);
    }
    return NULL;
}

static AXUIElementRef TJFindWindowMatching(CFArrayRef wins, NSString *targetTitle, NSString *bundleId, NSString **matchedWinTitle) {
    CFIndex wc = CFArrayGetCount(wins);
    for (CFIndex w = 0; w < wc; w++) {
        AXUIElementRef win = (AXUIElementRef)CFArrayGetValueAtIndex(wins, w);
        NSString *role = TJAXString(win, kAXRoleAttribute);
        if (![role isEqualToString:@"AXWindow"]) continue;
        NSString *wt = TJAXString(win, kAXTitleAttribute);
        if (wt.length == 0) continue;
        if (targetTitle.length > 0 && TJTitleMatches(wt, targetTitle, bundleId)) {
            if (matchedWinTitle) *matchedWinTitle = wt;
            CFRetain(win);
            return win;
        }
    }
    return NULL;
}

static AXUIElementRef TJFirstStandardWindow(CFArrayRef wins, NSString **winTitle) {
    CFIndex wc = CFArrayGetCount(wins);
    for (CFIndex w = 0; w < wc; w++) {
        AXUIElementRef win = (AXUIElementRef)CFArrayGetValueAtIndex(wins, w);
        NSString *role = TJAXString(win, kAXRoleAttribute);
        if (![role isEqualToString:@"AXWindow"]) continue;
        NSString *sub = TJAXString(win, kAXSubroleAttribute);
        NSString *wt = TJAXString(win, kAXTitleAttribute);
        if (wt.length > 0 && ([sub isEqualToString:@"AXStandardWindow"] || sub.length == 0)) {
            if (winTitle) *winTitle = wt;
            CFRetain(win);
            return win;
        }
    }
    return NULL;
}

static void TJPostKeyCombo(CGKeyCode keyCode, CGEventFlags flags) {
    CGEventSourceRef src = CGEventSourceCreate(kCGEventSourceStateHIDSystemState);
    CGEventRef kd = CGEventCreateKeyboardEvent(src, keyCode, true);
    CGEventRef ku = CGEventCreateKeyboardEvent(src, keyCode, false);
    if (flags) {
        CGEventSetFlags(kd, flags);
        CGEventSetFlags(ku, flags);
    }
    CGEventPost(kCGHIDEventTap, kd);
    CGEventPost(kCGHIDEventTap, ku);
    CFRelease(kd);
    CFRelease(ku);
    if (src) CFRelease(src);
}

static void TJPrintJSONResult(NSDictionary *dict) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:dict options:0 error:nil];
    if (data) {
        NSString *s = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
        printf("%s\n", s.UTF8String);
    } else {
        printf("{\"ok\":false,\"error\":\"json encode error\"}\n");
    }
}

int TJRunAXSendFromFile(NSString *jsonPath) {
    NSData *raw = [NSData dataWithContentsOfFile:jsonPath];
    if (!raw) {
        TJPrintJSONResult(@{@"ok": @NO, @"error": @"无法读取请求 JSON 文件"});
        return 1;
    }
    NSDictionary *req = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
    if (![req isKindOfClass:[NSDictionary class]]) {
        TJPrintJSONResult(@{@"ok": @NO, @"error": @"请求 JSON 格式无效"});
        return 1;
    }

    NSString *bundleId = [req[@"bundle_id"] isKindOfClass:[NSString class]] ? req[@"bundle_id"] : @"";
    NSString *sessionId = [req[@"session_id"] isKindOfClass:[NSString class]] ? [req[@"session_id"] lowercaseString] : @"";
    NSString *sessionTitle = [req[@"session_title"] isKindOfClass:[NSString class]] ? req[@"session_title"] : @"";
    NSString *prompt = [req[@"prompt"] isKindOfClass:[NSString class]] ? req[@"prompt"] : @"";
    BOOL drySend = [req[@"dry_send"] boolValue];

    if (bundleId.length == 0 || prompt.length == 0) {
        TJPrintJSONResult(@{@"ok": @NO, @"error": @"缺少 bundle_id 或 prompt"});
        return 1;
    }

    if (TJIsScreenLockedOrAsleep()) {
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"screen_locked": @YES,
            @"error": @"屏幕处于熄灭或锁屏状态，桌面 UI 无法激活，将自动转交无头续跑通道"
        });
        return 1;
    }

    if (!AXIsProcessTrusted()) {
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"permission_denied": @YES,
            @"error": @"TokenJuicer 尚未开启 macOS 辅助功能权限（系统设置 → 隐私与安全性 → 辅助功能）"
        });
        return 1;
    }

    NSRunningApplication *targetApp = nil;
    for (NSRunningApplication *app in [[NSWorkspace sharedWorkspace] runningApplications]) {
        if ([app.bundleIdentifier isEqualToString:bundleId]) {
            targetApp = app;
            break;
        }
    }
    if (!targetApp) {
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"not_running": @YES,
            @"error": [NSString stringWithFormat:@"桌面端 (%@) 当前未运行", bundleId]
        });
        return 1;
    }

    AXUIElementRef appEl = AXUIElementCreateApplication(targetApp.processIdentifier);
    AXUIElementSetAttributeValue(appEl, CFSTR("AXEnhancedUserInterface"), kCFBooleanTrue);
    AXUIElementSetAttributeValue(appEl, CFSTR("AXManualAccessibility"), kCFBooleanTrue);
    [NSThread sleepForTimeInterval:0.25];

    CFTypeRef winsRef = NULL;
    if (AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute, &winsRef) != kAXErrorSuccess || !winsRef) {
        CFRelease(appEl);
        TJPrintJSONResult(@{@"ok": @NO, @"screen_locked": @YES, @"error": @"无法读取桌面端窗口列表（可能已锁屏）"});
        return 1;
    }

    NSString *anyStdTitle = @"";
    AXUIElementRef anyStd = TJFirstStandardWindow((CFArrayRef)winsRef, &anyStdTitle);
    if (!anyStd) {
        CFRelease(winsRef);
        CFRelease(appEl);
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"screen_locked": @YES,
            @"error": @"未检测到桌面端可见窗口（可能处于锁屏/熄屏状态），自动转交无头续跑通道"
        });
        return 1;
    }
    CFRelease(anyStd);

    NSString *matchedWinTitle = @"";
    AXUIElementRef targetWin = TJFindWindowMatching((CFArrayRef)winsRef, sessionTitle, bundleId, &matchedWinTitle);

    // If Codex is open on a thread whose title matches, also double-check desktop-last-route-v1 against session_id
    if (targetWin && [bundleId isEqualToString:@"com.openai.codex"] && sessionId.length > 0) {
        NSString *activeSid = TJReadCodexActiveSessionId();
        if (activeSid.length > 0 && ![activeSid isEqualToString:sessionId]) {
            CFRelease(targetWin);
            targetWin = NULL;
            matchedWinTitle = @"";
        }
    }

    BOOL switchedSidebar = NO;
    if (!targetWin && sessionTitle.length > 0) {
        CFIndex wc = CFArrayGetCount((CFArrayRef)winsRef);
        for (CFIndex w = 0; w < wc && !targetWin; w++) {
            AXUIElementRef win = (AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)winsRef, w);
            if (![TJAXString(win, kAXRoleAttribute) isEqualToString:@"AXWindow"]) continue;
            if (TJAXString(win, kAXTitleAttribute).length == 0) continue;
            int sv = 0;
            AXUIElementRef sbBtn = TJFindSidebarSessionElement(win, 0, &sv, bundleId, sessionTitle);
            if (!sbBtn && [bundleId isEqualToString:@"com.google.antigravity"]) {
                int mv = 0;
                AXUIElementRef showMore = TJFindButtonMatching(win, 0, &mv, ^BOOL(NSString *t, NSString *d) {
                    return [t hasPrefix:@"Show "] && [t hasSuffix:@" More"];
                });
                if (showMore) {
                    AXUIElementPerformAction(showMore, kAXPressAction);
                    CFRelease(showMore);
                    [NSThread sleepForTimeInterval:0.3];
                    sv = 0;
                    sbBtn = TJFindSidebarSessionElement(win, 0, &sv, bundleId, sessionTitle);
                }
            }
            if (sbBtn) {
                AXUIElementRef fallbackWin = (AXUIElementRef)CFRetain(win);
                AXUIElementPerformAction(sbBtn, kAXPressAction);
                CFRelease(sbBtn);
                switchedSidebar = YES;
                [NSThread sleepForTimeInterval:0.7];
                CFRelease(winsRef);
                winsRef = NULL;
                if (AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute, &winsRef) == kAXErrorSuccess && winsRef) {
                    targetWin = TJFindWindowMatching((CFArrayRef)winsRef, sessionTitle, bundleId, &matchedWinTitle);
                    if (!targetWin) {
                        targetWin = TJFirstStandardWindow((CFArrayRef)winsRef, &matchedWinTitle);
                    }
                }
                if (!targetWin) {
                    targetWin = fallbackWin;
                    matchedWinTitle = sessionTitle;
                } else {
                    CFRelease(fallbackWin);
                }
                break;
            }
        }
    }

    if (!targetWin) {
        if (winsRef) CFRelease(winsRef);
        CFRelease(appEl);
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"session_not_found": @YES,
            @"error": [NSString stringWithFormat:@"未在桌面端窗口或侧边栏精确匹配到会话「%@」", sessionTitle]
        });
        return 1;
    }

    // Hard session_id verification for Codex Desktop before sending
    NSString *verifiedSessionId = @"";
    if ([bundleId isEqualToString:@"com.openai.codex"] && sessionId.length > 0) {
        for (int k = 0; k < 6; k++) {
            NSString *curSid = TJReadCodexActiveSessionId();
            if (curSid.length > 0) {
                verifiedSessionId = curSid;
                if ([curSid isEqualToString:sessionId]) break;
            }
            [NSThread sleepForTimeInterval:0.25];
        }
        if (verifiedSessionId.length > 0 && ![verifiedSessionId isEqualToString:sessionId]) {
            CFRelease(targetWin);
            if (winsRef) CFRelease(winsRef);
            CFRelease(appEl);
            TJPrintJSONResult(@{
                @"ok": @NO,
                @"session_mismatch": @YES,
                @"expected_session_id": sessionId,
                @"actual_session_id": verifiedSessionId,
                @"error": [NSString stringWithFormat:@"会话 ID 校验不匹配（目标 %@，当前桌面停留在 %@），已中止发送防误发",
                           [sessionId substringToIndex:MIN((NSUInteger)8, sessionId.length)],
                           [verifiedSessionId substringToIndex:MIN((NSUInteger)8, verifiedSessionId.length)]]
            });
            return 1;
        }
    }

    AXUIElementRef composerBox = NULL;
    int maxAttempts = switchedSidebar ? 10 : 3;
    for (int attempt = 0; attempt < maxAttempts && !composerBox; attempt++) {
        int cv = 0;
        composerBox = TJFindComposerTextArea(targetWin, 0, &cv);
        if (!composerBox) {
            [NSThread sleepForTimeInterval:0.25];
        }
    }
    if (!composerBox) {
        CFRelease(targetWin);
        if (winsRef) CFRelease(winsRef);
        CFRelease(appEl);
        TJPrintJSONResult(@{@"ok": @NO, @"error": @"未找到桌面端消息输入框"});
        return 1;
    }

    AXUIElementRef container = TJCopyAncestor(composerBox, 4);
    int bv = 0;
    AXUIElementRef busyBtn = TJFindButtonMatching(container, 0, &bv, ^BOOL(NSString *t, NSString *d) {
        return ([t isEqualToString:@"停止"] || [t isEqualToString:@"Stop"] ||
                [t isEqualToString:@"Stop generating"] ||
                [d isEqualToString:@"Cancel (⌃C)"] || [d isEqualToString:@"Cancel"] || [d isEqualToString:@"停止"]);
    });
    if (busyBtn) {
        CFRelease(busyBtn);
        CFRelease(container);
        CFRelease(composerBox);
        CFRelease(targetWin);
        if (winsRef) CFRelease(winsRef);
        CFRelease(appEl);
        TJPrintJSONResult(@{
            @"ok": @NO,
            @"busy": @YES,
            @"window_title": matchedWinTitle ?: @"",
            @"error": @"目标桌面端会话正在生成回复中，暂不打断"
        });
        return 1;
    }

    // Wait briefly if the user is actively typing/clicking so we never steal mid-keystroke focus
    if (!drySend) {
        for (int i = 0; i < 40; i++) {
            CFTimeInterval idle = CGEventSourceSecondsSinceLastEventType(
                kCGEventSourceStateHIDSystemState, kCGAnyInputEventType
            );
            if (idle >= 1.2) break;
            [NSThread sleepForTimeInterval:0.25];
        }
    }

    NSRunningApplication *prevApp = [[NSWorkspace sharedWorkspace] frontmostApplication];
    BOOL needSwitch = (prevApp != nil && ![prevApp.bundleIdentifier isEqualToString:bundleId]);

    NSPasteboard *pb = [NSPasteboard generalPasteboard];
    NSString *savedPbStr = [pb stringForType:NSPasteboardTypeString];

    [targetApp activateWithOptions:NSApplicationActivateIgnoringOtherApps];
    AXUIElementPerformAction(targetWin, kAXRaiseAction);
    [NSThread sleepForTimeInterval:0.09];

    AXUIElementPerformAction(composerBox, kAXPressAction);
    AXUIElementSetAttributeValue(composerBox, kAXFocusedAttribute, kCFBooleanTrue);
    [NSThread sleepForTimeInterval:0.05];

    if (!drySend) {
        [pb clearContents];
        [pb setString:prompt forType:NSPasteboardTypeString];
        TJPostKeyCombo(9, kCGEventFlagMaskCommand); // Cmd+V
        [NSThread sleepForTimeInterval:0.10];

        int sv2 = 0;
        AXUIElementRef sendBtn = TJFindButtonMatching(container, 0, &sv2, ^BOOL(NSString *t, NSString *d) {
            NSString *tl = [t lowercaseString];
            NSString *dl = [d lowercaseString];
            return ([tl isEqualToString:@"发送"] || [tl isEqualToString:@"send"] || [tl isEqualToString:@"send message"] ||
                    [dl isEqualToString:@"发送"] || [dl isEqualToString:@"send"] || [dl isEqualToString:@"send message"]);
        });
        if (sendBtn && TJAXBool(sendBtn, kAXEnabledAttribute)) {
            AXUIElementPerformAction(sendBtn, kAXPressAction);
            CFRelease(sendBtn);
        } else {
            if (sendBtn) CFRelease(sendBtn);
            TJPostKeyCombo(36, 0); // Return
        }
        [NSThread sleepForTimeInterval:0.09];
    }

    // Restore clipboard & previous foreground app immediately
    [pb clearContents];
    if (savedPbStr) {
        [pb setString:savedPbStr forType:NSPasteboardTypeString];
    }
    if (needSwitch && prevApp) {
        [prevApp activateWithOptions:NSApplicationActivateIgnoringOtherApps];
    }

    CFRelease(container);
    CFRelease(composerBox);
    CFRelease(targetWin);
    if (winsRef) CFRelease(winsRef);
    CFRelease(appEl);

    TJPrintJSONResult(@{
        @"ok": @YES,
        @"switched_sidebar": @(switchedSidebar),
        @"window_title": matchedWinTitle ?: @"",
        @"verified_session_id": verifiedSessionId ?: @"",
        @"mode": needSwitch ? @"ax_micro_switch" : @"ax_inline",
        @"dry_send": @(drySend)
    });
    return 0;
}

int TJRunAXProbe(void) {
    printf("AXIsProcessTrusted = %s\n", AXIsProcessTrusted() ? "YES" : "NO");
    if (!AXIsProcessTrusted()) {
        return 0;
    }
    for (NSRunningApplication *app in [[NSWorkspace sharedWorkspace] runningApplications]) {
        NSString *bid = app.bundleIdentifier ?: @"";
        if (!([bid isEqualToString:@"com.openai.codex"] || [bid isEqualToString:@"com.google.antigravity"])) {
            continue;
        }
        printf("\n=== %s (%s, pid=%d) ===\n", (app.localizedName ?: @"").UTF8String, bid.UTF8String, app.processIdentifier);
        AXUIElementRef appEl = AXUIElementCreateApplication(app.processIdentifier);
        AXUIElementSetAttributeValue(appEl, CFSTR("AXEnhancedUserInterface"), kCFBooleanTrue);
        AXUIElementSetAttributeValue(appEl, CFSTR("AXManualAccessibility"), kCFBooleanTrue);
        [NSThread sleepForTimeInterval:0.5];

        CFTypeRef focused = NULL;
        if (AXUIElementCopyAttributeValue(appEl, kAXFocusedUIElementAttribute, &focused) == kAXErrorSuccess && focused) {
            NSString *fRole = TJAXString((AXUIElementRef)focused, kAXRoleAttribute);
            NSString *fDesc = TJAXString((AXUIElementRef)focused, kAXDescriptionAttribute);
            Boolean fSet = false;
            AXUIElementIsAttributeSettable((AXUIElementRef)focused, kAXValueAttribute, &fSet);
            printf("  FocusedUIElement: role=%s desc='%s' valueSettable=%d\n", fRole.UTF8String, fDesc.UTF8String, fSet ? 1 : 0);
            CFRelease(focused);
        }

        CFTypeRef wins = NULL;
        AXError err = AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute, &wins);
        if (err != kAXErrorSuccess || !wins) {
            printf("  windows error = %d\n", (int)err);
            CFRelease(appEl);
            continue;
        }
        CFIndex wc = CFArrayGetCount((CFArrayRef)wins);
        printf("  windows = %ld\n", (long)wc);
        for (CFIndex w = 0; w < wc; w++) {
            AXUIElementRef win = (AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)wins, w);
            NSString *wrole = TJAXString(win, kAXRoleAttribute);
            int visited = 0;
            NSMutableArray<NSString *> *hits = [NSMutableArray array];
            TJWalkAX(win, 0, &visited, hits);
            printf("  Window[%ld] role=%s '%s' (visited=%d, hits=%lu):\n", (long)w, wrole.UTF8String, TJAXString(win, kAXTitleAttribute).UTF8String, visited, (unsigned long)hits.count);
            for (NSString *h in hits) printf("%s\n", h.UTF8String);
        }
        CFRelease(wins);
        CFRelease(appEl);
    }
    return 0;
}

int TJRunAXDryWrite(void) {
    printf("AXIsProcessTrusted = %s\n", AXIsProcessTrusted() ? "YES" : "NO");
    if (!AXIsProcessTrusted()) return 0;

    for (NSRunningApplication *app in [[NSWorkspace sharedWorkspace] runningApplications]) {
        NSString *bid = app.bundleIdentifier ?: @"";
        if (!([bid isEqualToString:@"com.openai.codex"] || [bid isEqualToString:@"com.google.antigravity"])) {
            continue;
        }
        printf("\n=== DryWrite %s (%s, pid=%d) ===\n", (app.localizedName ?: @"").UTF8String, bid.UTF8String, app.processIdentifier);
        AXUIElementRef appEl = AXUIElementCreateApplication(app.processIdentifier);
        AXUIElementSetAttributeValue(appEl, CFSTR("AXEnhancedUserInterface"), kCFBooleanTrue);
        AXUIElementSetAttributeValue(appEl, CFSTR("AXManualAccessibility"), kCFBooleanTrue);
        [NSThread sleepForTimeInterval:0.4];

        CFTypeRef wins = NULL;
        if (AXUIElementCopyAttributeValue(appEl, kAXWindowsAttribute, &wins) != kAXErrorSuccess || !wins) {
            printf("  no windows\n");
            CFRelease(appEl);
            continue;
        }
        CFIndex wc = CFArrayGetCount((CFArrayRef)wins);
        AXUIElementRef targetBox = NULL;
        NSString *targetWinTitle = @"";
        NSString *origVal = @"";
        for (CFIndex w = 0; w < wc; w++) {
            AXUIElementRef win = (AXUIElementRef)CFArrayGetValueAtIndex((CFArrayRef)wins, w);
            NSString *wt = TJAXString(win, kAXTitleAttribute);
            if (wt.length == 0) continue;
            int visited = 0;
            AXUIElementRef box = TJFindComposerTextArea(win, 0, &visited);
            if (box) {
                NSString *orig = TJAXString(box, kAXValueAttribute);
                NSString *trimmed = [orig stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
                if (trimmed.length == 0 || [trimmed isEqualToString:@"和 Codex 一起工作"]) {
                    targetBox = box;
                    targetWinTitle = wt;
                    origVal = orig;
                    break;
                }
                CFRelease(box);
            }
        }
        if (!targetBox) {
            printf("  no empty composer AXTextArea found\n");
            CFRelease(wins);
            CFRelease(appEl);
            continue;
        }

        printf("  target window: '%s'\n", targetWinTitle.UTF8String);
        AXUIElementRef container = TJCopyAncestor(targetBox, 4);
        NSMutableArray<NSString *> *btnBefore = [NSMutableArray array];
        int bv = 0;
        TJCollectButtons(container, 0, &bv, btnBefore);
        printf("  buttons BEFORE: [%s]\n", [btnBefore componentsJoinedByString:@" | "].UTF8String);
        printf("  orig len=%lu\n", (unsigned long)origVal.length);

        CFRelease(container);
        CFRelease(targetBox);
        CFRelease(wins);
        CFRelease(appEl);
    }
    return 0;
}
