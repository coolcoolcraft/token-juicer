#import <Cocoa/Cocoa.h>
#import "TJModels.h"
#import "TJProbes.h"
#import "TJPopoverController.h"

@interface TJAppDelegate : NSObject <NSApplicationDelegate, TJPopoverDelegate>
@property (nonatomic, strong) NSStatusItem *statusItem;
@property (nonatomic, strong) NSPopover *popover;
@property (nonatomic, strong) TJPopoverController *popoverController;

@property (nonatomic, strong) NSArray<TJPoolQuota *> *pools;
@property (nonatomic, strong) NSArray<TJWatchSummary *> *watches;
@property (nonatomic, assign) BOOL isRefreshing;
@property (nonatomic, assign) BOOL isCheckingWatches;
@property (nonatomic, assign) BOOL isOpeningWeb;
@property (nonatomic, strong, nullable) NSDate *lastUpdated;
@property (nonatomic, copy, nullable) NSString *actionMessage;
@property (nonatomic, assign) TJDisplayMode displayMode;
@property (nonatomic, assign) NSInteger refreshInterval;
@property (nonatomic, copy) NSString *languageSetting;
@property (nonatomic, assign) BOOL launchAtLogin;
@property (nonatomic, strong, nullable) NSTimer *refreshTimer;
@property (nonatomic, strong, nullable) NSTimer *actionBannerTimer;
@property (nonatomic, strong, nullable) NSTask *caffeinateTask;
@property (nonatomic, assign) BOOL keepAwake;
@property (nonatomic, assign) BOOL manualKeepAwake;
@property (nonatomic, assign) BOOL autoKeepAwake;
@property (nonatomic, strong) NSMutableDictionary<NSString *, NSNumber *> *lastFiveHourPct;
@end

@implementation TJAppDelegate

- (NSString *)launchAgentPath {
    return [NSHomeDirectory() stringByAppendingPathComponent:@"Library/LaunchAgents/com.tokenjuicer.menubar.plist"];
}

- (NSString *)projectPath {
    NSString *envDir = NSProcessInfo.processInfo.environment[@"TOKEN_JUICER_PROJECT_DIR"];
    if (envDir.length > 0) return envDir;
    return [NSHomeDirectory() stringByAppendingPathComponent:@"project/token-juicer"];
}

- (nullable NSString *)findStandaloneJuicerBinary {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *bundled = [NSBundle.mainBundle.bundlePath stringByAppendingPathComponent:@"Contents/Helpers/juicer"];
    if ([fm isExecutableFileAtPath:bundled]) return bundled;
    NSArray<NSString *> *candidates = @[
        [NSHomeDirectory() stringByAppendingPathComponent:@".local/bin/juicer"],
        @"/opt/homebrew/bin/juicer",
        @"/usr/local/bin/juicer",
    ];
    for (NSString *c in candidates) {
        if ([fm isExecutableFileAtPath:c]) return c;
    }
    return nil;
}

- (nullable NSTask *)makeJuicerTaskWithArguments:(NSArray<NSString *> *)juicerArgs {
    NSString *standalone = [self findStandaloneJuicerBinary];
    if (standalone) {
        NSTask *t = [[NSTask alloc] init];
        t.executableURL = [NSURL fileURLWithPath:standalone];
        t.arguments = juicerArgs;
        t.environment = TJEnrichedEnvironment();
        return t;
    }
    NSString *uv = TJFindUvBinary();
    if (!uv) return nil;
    NSTask *t = [[NSTask alloc] init];
    t.executableURL = [NSURL fileURLWithPath:uv];
    t.arguments = [@[@"run", @"juicer"] arrayByAddingObjectsFromArray:juicerArgs];
    t.currentDirectoryURL = [NSURL fileURLWithPath:[self projectPath]];
    t.environment = TJEnrichedEnvironment();
    return t;
}

- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    NSUserDefaults *ud = [NSUserDefaults standardUserDefaults];
    self.displayMode = (TJDisplayMode)[ud integerForKey:@"tj_display_mode"];
    NSInteger savedInt = [ud integerForKey:@"tj_refresh_interval"];
    self.refreshInterval = (savedInt == 60 || savedInt == 180 || savedInt == 300 || savedInt == 900) ? savedInt : 180;
    self.languageSetting = TJLoadLanguageSetting();
    self.launchAtLogin = [[NSFileManager defaultManager] fileExistsAtPath:[self launchAgentPath]];
    if ([ud boolForKey:@"tj_keep_awake"]) {
        self.manualKeepAwake = YES;
        [self setKeepAwake:YES persist:NO];
    }

    NSMutableArray<TJPoolQuota *> *initialPools = [NSMutableArray array];
    for (NSString *pid in TJLoadVisiblePoolIds()) {
        [initialPools addObject:[TJPoolQuota placeholderForPoolId:pid]];
    }
    self.pools = initialPools;
    self.watches = TJLoadActiveWatches();
    [self syncAutoKeepAwake];
    self.lastFiveHourPct = [NSMutableDictionary dictionary];

    self.statusItem = [[NSStatusBar systemStatusBar] statusItemWithLength:NSVariableStatusItemLength];
    NSStatusBarButton *btn = self.statusItem.button;
    btn.target = self;
    btn.action = @selector(togglePopover:);
    btn.imagePosition = NSImageLeft;

    self.popoverController = [[TJPopoverController alloc] init];
    self.popoverController.delegate = self;

    self.popover = [[NSPopover alloc] init];
    self.popover.contentViewController = self.popoverController;
    self.popover.behavior = NSPopoverBehaviorTransient;

    [self updateUI];
    [self scheduleTimer];
    [self refreshQuotas];
}

- (NSString *)statusTitleText {
    if (self.displayMode == TJDisplayModeBarsOnly) {
        return @"";
    }
    NSMutableArray<NSString *> *parts = [NSMutableArray array];
    for (TJPoolQuota *q in self.pools) {
        NSNumber *pct = [q effectiveFiveHourRemainingPct];
        NSString *val = pct ? [NSString stringWithFormat:@"%.0f%%", pct.doubleValue] : @"--";
        if (self.displayMode == TJDisplayModeCompactText) {
            [parts addObject:[NSString stringWithFormat:@"%@:%@", q.shortLabel, val]];
        } else {
            [parts addObject:val];
        }
    }
    return [parts componentsJoinedByString:@" "];
}

- (void)updateUI {
    self.popoverController.keepAwake = self.keepAwake;
    NSStatusBarButton *btn = self.statusItem.button;
    if (self.displayMode == TJDisplayModeCompactText) {
        btn.image = nil;
    } else {
        btn.image = TJRenderMenuBarMeterIcon(self.pools);
    }

    NSString *title = [self statusTitleText];
    if (title.length > 0) {
        NSFont *font = [NSFont monospacedDigitSystemFontOfSize:11.5 weight:NSFontWeightMedium];
        btn.attributedTitle = [[NSAttributedString alloc] initWithString:(self.displayMode == TJDisplayModeCompactText ? title : [@" " stringByAppendingString:title])
                                                                attributes:@{NSFontAttributeName: font}];
    } else {
        btn.title = @"";
    }

    [self.popoverController updateWithPools:self.pools
                                    watches:self.watches ?: @[]
                                 refreshing:self.isRefreshing
                                lastUpdated:self.lastUpdated
                              actionMessage:self.actionMessage
                                displayMode:self.displayMode
                            refreshInterval:self.refreshInterval
                            languageSetting:self.languageSetting ?: @"auto"
                              launchAtLogin:self.launchAtLogin];
}

- (void)scheduleTimer {
    [self.refreshTimer invalidate];
    self.refreshTimer = [NSTimer scheduledTimerWithTimeInterval:(NSTimeInterval)self.refreshInterval
                                                         target:self
                                                       selector:@selector(refreshQuotas)
                                                       userInfo:nil
                                                        repeats:YES];
}

- (void)refreshQuotas {
    if (self.isRefreshing) return;
    self.isRefreshing = YES;
    self.languageSetting = TJLoadLanguageSetting();
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSArray<TJPoolQuota *> *results = TJProbeAllPools();
        NSArray<TJWatchSummary *> *watches = TJLoadActiveWatches();
        dispatch_async(dispatch_get_main_queue(), ^{
            self.languageSetting = TJLoadLanguageSetting();
            for (TJPoolQuota *q in results) {
                NSNumber *newPct = [q effectiveFiveHourRemainingPct];
                NSNumber *oldPct = self.lastFiveHourPct[q.poolId];
                if (oldPct && newPct && oldPct.doubleValue <= 15.0 && newPct.doubleValue >= 50.0) {
                    [self sendNotificationWithTitle:[NSString stringWithFormat:TJLoc(@"notify.reset_title"), q.displayName]
                                            message:[NSString stringWithFormat:TJLoc(@"notify.reset_body"), newPct.doubleValue]];
                }
                if (newPct) {
                    self.lastFiveHourPct[q.poolId] = newPct;
                }
            }
            self.pools = results;
            self.watches = watches;
            [self syncAutoKeepAwake];
            self.lastUpdated = [NSDate date];
            self.isRefreshing = NO;
            [self updateUI];
            [self checkWatchesInBackgroundIfNeeded];
        });
    });
}

- (void)showActionMessage:(nullable NSString *)message autoDismiss:(BOOL)autoDismiss {
    [self.actionBannerTimer invalidate];
    self.actionBannerTimer = nil;
    self.actionMessage = message;
    [self updateUI];
    if (autoDismiss && message.length > 0) {
        __weak typeof(self) weakSelf = self;
        self.actionBannerTimer = [NSTimer scheduledTimerWithTimeInterval:4.5 repeats:NO block:^(NSTimer * _Nonnull timer) {
            weakSelf.actionMessage = nil;
            weakSelf.actionBannerTimer = nil;
            [weakSelf updateUI];
        }];
    }
}

- (void)notifyWatchTickOutput:(NSString *)output previousWatches:(NSArray<TJWatchSummary *> *)prevWatches {
    if (output.length == 0) return;
    NSMutableDictionary<NSString *, NSString *> *titlesById = [NSMutableDictionary dictionary];
    for (TJWatchSummary *w in prevWatches) {
        if (w.watchId.length > 0 && w.sessionTitle.length > 0) {
            titlesById[w.watchId] = w.sessionTitle;
        }
    }
    NSArray<NSString *> *lines = [output componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]];
    for (NSString *line in lines) {
        BOOL completed = [line containsString:@"watch_completed"];
        BOOL failed = [line containsString:@"watch_failed"];
        BOOL rateLimited = [line containsString:@"watch_rate_limited"];
        if (!completed && !failed && !rateLimited) continue;

        NSString *matchedTitle = TJLoc(@"notify.default_session");
        for (NSString *wid in titlesById) {
            if ([line containsString:wid]) {
                matchedTitle = titlesById[wid];
                break;
            }
        }
        if (completed) {
            [self sendNotificationWithTitle:TJLoc(@"notify.done_title")
                                    message:[NSString stringWithFormat:TJLoc(@"notify.done_body"), matchedTitle]];
        } else if (failed) {
            [self sendNotificationWithTitle:TJLoc(@"notify.fail_title")
                                    message:[NSString stringWithFormat:TJLoc(@"notify.fail_body"), matchedTitle]];
        } else if (rateLimited) {
            [self sendNotificationWithTitle:TJLoc(@"notify.rl_title")
                                    message:[NSString stringWithFormat:TJLoc(@"notify.rl_body"), matchedTitle]];
        }
    }
}

- (void)checkWatchesInBackgroundIfNeeded {
    if (self.isCheckingWatches) return;
    BOOL hasPending = NO;
    for (TJWatchSummary *w in self.watches) {
        if ([w.status isEqualToString:@"waiting_reset"]) {
            hasPending = YES;
            break;
        }
    }
    if (!hasPending) return;

    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-tick"]];
    if (!t) return;
    NSArray<TJWatchSummary *> *prevWatches = [self.watches copy];
    self.isCheckingWatches = YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSPipe *outPipe = [NSPipe pipe];
        t.standardOutput = outPipe;
        t.standardError = [NSFileHandle fileHandleWithNullDevice];
        NSString *outStr = @"";
        @try {
            if ([t launchAndReturnError:nil]) {
                [t waitUntilExit];
                NSData *data = [outPipe.fileHandleForReading readDataToEndOfFile];
                if (data.length > 0) {
                    outStr = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding] ?: @"";
                }
            }
        } @catch (NSException *ignored) {}
        NSArray<TJWatchSummary *> *updatedWatches = TJLoadActiveWatches();
        dispatch_async(dispatch_get_main_queue(), ^{
            self.watches = updatedWatches;
            [self syncAutoKeepAwake];
            self.isCheckingWatches = NO;
            [self updateUI];
            [self notifyWatchTickOutput:outStr previousWatches:prevWatches];
        });
    });
}

- (void)togglePopover:(id)sender {
    if (self.popover.isShown) {
        [self.popover performClose:sender];
    } else if (self.statusItem.button) {
        self.languageSetting = TJLoadLanguageSetting();
        [self updateUI];
        [self.popover showRelativeToRect:self.statusItem.button.bounds
                                  ofView:self.statusItem.button
                           preferredEdge:NSRectEdgeMinY];
        [NSApp activateIgnoringOtherApps:YES];
    }
}

#pragma mark - TJPopoverDelegate

- (void)popoverDidRequestRefresh {
    [self refreshQuotas];
}

- (void)popoverDidChangeDisplayMode:(TJDisplayMode)mode {
    self.displayMode = mode;
    [[NSUserDefaults standardUserDefaults] setInteger:(NSInteger)mode forKey:@"tj_display_mode"];
    [self updateUI];
}

- (void)popoverDidChangeRefreshInterval:(NSInteger)seconds {
    self.refreshInterval = seconds;
    [[NSUserDefaults standardUserDefaults] setInteger:seconds forKey:@"tj_refresh_interval"];
    [self scheduleTimer];
    [self updateUI];
}

- (void)popoverDidChangeLanguage:(NSString *)languageSetting {
    TJSaveLanguageSetting(languageSetting);
    self.languageSetting = TJLoadLanguageSetting();
    [self updateUI];
}

- (void)setKeepAwake:(BOOL)enabled persist:(BOOL)persist {
    if (self.caffeinateTask) {
        if (self.caffeinateTask.isRunning) [self.caffeinateTask terminate];
        self.caffeinateTask = nil;
    }
    self.keepAwake = NO;
    if (enabled) {
        // -i: no idle sleep, -s: no system sleep on AC. Display may still turn off and the Mac stays locked.
        NSTask *t = [[NSTask alloc] init];
        t.executableURL = [NSURL fileURLWithPath:@"/usr/bin/caffeinate"];
        t.arguments = @[@"-i", @"-s"];
        NSError *err = nil;
        if ([t launchAndReturnError:&err]) {
            self.caffeinateTask = t;
            self.keepAwake = YES;
        }
    }
    if (persist) {
        [[NSUserDefaults standardUserDefaults] setBool:self.keepAwake forKey:@"tj_keep_awake"];
    }
}

- (void)syncAutoKeepAwake {
    BOOL hasActiveWatches = (self.watches.count > 0);
    if (hasActiveWatches) {
        if (!self.keepAwake) {
            [self setKeepAwake:YES persist:NO];
            if (self.keepAwake) {
                self.autoKeepAwake = YES;
            }
        }
    } else if (self.autoKeepAwake && !self.manualKeepAwake) {
        [self setKeepAwake:NO persist:NO];
        self.autoKeepAwake = NO;
    }
}

- (void)popoverDidToggleKeepAwake:(BOOL)enabled {
    self.autoKeepAwake = NO;
    [self setKeepAwake:enabled persist:YES];
    self.manualKeepAwake = self.keepAwake;
    [self showActionMessage:(self.keepAwake ? TJLoc(@"msg.awake_on") : TJLoc(@"msg.awake_off"))
                autoDismiss:YES];
}

- (void)applicationWillTerminate:(NSNotification *)notification {
    [self.actionBannerTimer invalidate];
    if (self.caffeinateTask.isRunning) [self.caffeinateTask terminate];
}

- (void)popoverDidToggleLaunchAtLogin:(BOOL)enabled {
    self.launchAtLogin = enabled;
    NSString *path = [self launchAgentPath];
    NSFileManager *fm = [NSFileManager defaultManager];

    if (!enabled) {
        NSTask *t = [[NSTask alloc] init];
        t.executableURL = [NSURL fileURLWithPath:@"/bin/launchctl"];
        t.arguments = @[@"unload", path];
        @try { [t launchAndReturnError:nil]; [t waitUntilExit]; } @catch (NSException *ignored) {}
        [fm removeItemAtPath:path error:nil];
        [self showActionMessage:TJLoc(@"msg.launch_off") autoDismiss:YES];
        return;
    }

    NSString *execPath = NSBundle.mainBundle.executablePath ?: @"/Applications/TokenJuicer.app/Contents/MacOS/TokenJuicerBar";
    NSString *plist = [NSString stringWithFormat:
        @"<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        @"<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" \"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n"
        @"<plist version=\"1.0\">\n<dict>\n"
        @"  <key>Label</key>\n  <string>com.tokenjuicer.menubar</string>\n"
        @"  <key>ProgramArguments</key>\n  <array>\n    <string>%@</string>\n  </array>\n"
        @"  <key>RunAtLoad</key>\n  <true/>\n"
        @"</dict>\n</plist>\n", execPath];
    [fm createDirectoryAtPath:[path stringByDeletingLastPathComponent] withIntermediateDirectories:YES attributes:nil error:nil];
    [plist writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:nil];

    NSTask *t = [[NSTask alloc] init];
    t.executableURL = [NSURL fileURLWithPath:@"/bin/launchctl"];
    t.arguments = @[@"load", @"-w", path];
    @try { [t launchAndReturnError:nil]; [t waitUntilExit]; } @catch (NSException *ignored) {}
    [self showActionMessage:TJLoc(@"msg.launch_on") autoDismiss:YES];
}

static BOOL TJFocusExistingDashboardTab(NSURL *dashURL,
                                        NSString * _Nullable * _Nullable outBundleId,
                                        NSURL * _Nullable * _Nullable outAppURL) {
    NSURL *appURL = [[NSWorkspace sharedWorkspace] URLForApplicationToOpenURL:dashURL];
    if (!appURL) return NO;
    NSBundle *appBundle = [NSBundle bundleWithURL:appURL];
    NSString *bid = appBundle.bundleIdentifier;
    if (bid.length == 0) return NO;
    if ([NSRunningApplication runningApplicationsWithBundleIdentifier:bid].count == 0) {
        return NO;
    }

    NSString *script = nil;
    if ([bid isEqualToString:@"com.apple.Safari"]) {
        script =
            @"tell application \"Safari\"\n"
            @"  repeat with w in windows\n"
            @"    repeat with t in tabs of w\n"
            @"      set u to URL of t\n"
            @"      if u starts with \"http://127.0.0.1:8765\" or u starts with \"http://localhost:8765\" then\n"
            @"        set current tab of w to t\n"
            @"        try\n"
            @"          set miniaturized of w to false\n"
            @"        end try\n"
            @"        set index of w to 1\n"
            @"        activate\n"
            @"        return \"FOUND\"\n"
            @"      end if\n"
            @"    end repeat\n"
            @"  end repeat\n"
            @"end tell\n"
            @"return \"NOT_FOUND\"";
    } else if ([bid isEqualToString:@"company.thebrowser.Browser"]) {
        script =
            @"tell application \"Arc\"\n"
            @"  repeat with w in windows\n"
            @"    repeat with t in tabs of w\n"
            @"      set u to URL of t\n"
            @"      if u starts with \"http://127.0.0.1:8765\" or u starts with \"http://localhost:8765\" then\n"
            @"        tell t to select\n"
            @"        try\n"
            @"          set minimized of w to false\n"
            @"        end try\n"
            @"        set index of w to 1\n"
            @"        activate\n"
            @"        return \"FOUND\"\n"
            @"      end if\n"
            @"    end repeat\n"
            @"  end repeat\n"
            @"end tell\n"
            @"return \"NOT_FOUND\"";
    } else {
        NSDictionary<NSString *, NSString *> *chromiumApps = @{
            @"com.google.Chrome": @"Google Chrome",
            @"com.google.Chrome.canary": @"Google Chrome Canary",
            @"com.microsoft.edgemac": @"Microsoft Edge",
            @"com.brave.Browser": @"Brave Browser",
            @"com.vivaldi.Vivaldi": @"Vivaldi",
            @"org.chromium.Chromium": @"Chromium",
        };
        NSString *appName = chromiumApps[bid];
        if (appName.length > 0) {
            script = [NSString stringWithFormat:
                @"tell application \"%@\"\n"
                @"  repeat with w in windows\n"
                @"    set i to 1\n"
                @"    repeat with t in tabs of w\n"
                @"      set u to URL of t\n"
                @"      if u starts with \"http://127.0.0.1:8765\" or u starts with \"http://localhost:8765\" then\n"
                @"        set active tab index of w to i\n"
                @"        try\n"
                @"          set minimized of w to false\n"
                @"        end try\n"
                @"        set index of w to 1\n"
                @"        activate\n"
                @"        return \"FOUND\"\n"
                @"      end if\n"
                @"      set i to i + 1\n"
                @"    end repeat\n"
                @"  end repeat\n"
                @"end tell\n"
                @"return \"NOT_FOUND\"", appName];
        }
    }
    if (script.length == 0) return NO;

    NSTask *osa = [[NSTask alloc] init];
    osa.executableURL = [NSURL fileURLWithPath:@"/usr/bin/osascript"];
    osa.arguments = @[@"-e", script];
    NSPipe *outPipe = [NSPipe pipe];
    osa.standardOutput = outPipe;
    osa.standardError = [NSFileHandle fileHandleWithNullDevice];
    @try {
        if (![osa launchAndReturnError:nil]) return NO;
    } @catch (NSException *ignored) {
        return NO;
    }
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    osa.terminationHandler = ^(NSTask *task) {
        dispatch_semaphore_signal(done);
    };
    if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(4.0 * NSEC_PER_SEC))) != 0) {
        @try { [osa terminate]; } @catch (NSException *ignored) {}
        return NO;
    }
    if (osa.terminationStatus != 0) return NO;
    NSData *data = [outPipe.fileHandleForReading readDataToEndOfFile];
    NSString *out = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
    BOOL found = [[out stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] isEqualToString:@"FOUND"];
    if (found) {
        if (outBundleId) *outBundleId = bid;
        if (outAppURL) *outAppURL = appURL;
    }
    return found;
}

- (void)popoverDidRequestOpenWeb {
    if (self.isOpeningWeb) {
        return;
    }
    self.isOpeningWeb = YES;
    NSURL *dashURL = [NSURL URLWithString:@"http://127.0.0.1:8765"];
    NSURL *probeURL = [NSURL URLWithString:@"http://127.0.0.1:8765/api/watches"];
    self.actionMessage = TJLoc(@"msg.opening_web");
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        __block BOOL reachable = NO;
        dispatch_semaphore_t sem = dispatch_semaphore_create(0);
        [[NSURLSession.sharedSession dataTaskWithURL:probeURL completionHandler:^(NSData *d, NSURLResponse *r, NSError *e) {
            if ([r isKindOfClass:[NSHTTPURLResponse class]] && ((NSHTTPURLResponse *)r).statusCode == 200) {
                reachable = YES;
            }
            dispatch_semaphore_signal(sem);
        }] resume];
        dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.8 * NSEC_PER_SEC)));

        NSTask *web = reachable ? nil : [self makeJuicerTaskWithArguments:@[@"web"]];
        if (!reachable && web) {
            NSTask *killOld = [[NSTask alloc] init];
            killOld.executableURL = [NSURL fileURLWithPath:@"/usr/bin/pkill"];
            killOld.arguments = @[@"-f", @"juicer web"];
            @try { [killOld launchAndReturnError:nil]; [killOld waitUntilExit]; } @catch (NSException *ignored) {}

            web.standardOutput = [NSFileHandle fileHandleWithNullDevice];
            web.standardError = [NSFileHandle fileHandleWithNullDevice];
            @try { [web launchAndReturnError:nil]; } @catch (NSException *ignored) {}

            // Poll up to 12s until bundled PyInstaller `juicer web` finishes unpacking & binds :8765
            NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:12.0];
            while (!reachable && [deadline timeIntervalSinceNow] > 0) {
                [NSThread sleepForTimeInterval:0.4];
                dispatch_semaphore_t psem = dispatch_semaphore_create(0);
                [[NSURLSession.sharedSession dataTaskWithURL:probeURL completionHandler:^(NSData *d, NSURLResponse *r, NSError *e) {
                    if ([r isKindOfClass:[NSHTTPURLResponse class]] && ((NSHTTPURLResponse *)r).statusCode == 200) {
                        reachable = YES;
                    }
                    dispatch_semaphore_signal(psem);
                }] resume];
                dispatch_semaphore_wait(psem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.6 * NSEC_PER_SEC)));
            }
        }

        NSString *browserBid = nil;
        NSURL *browserAppURL = nil;
        BOOL focusedExisting = TJFocusExistingDashboardTab(dashURL, &browserBid, &browserAppURL);
        dispatch_async(dispatch_get_main_queue(), ^{
            self.isOpeningWeb = NO;
            if (self.popover.isShown) {
                [self.popover performClose:nil];
            }
            if (focusedExisting) {
                if (browserBid.length > 0) {
                    NSRunningApplication *app = [NSRunningApplication runningApplicationsWithBundleIdentifier:browserBid].firstObject;
                    if (app) {
                        [app unhide];
                        [app activateWithOptions:(NSApplicationActivateAllWindows | NSApplicationActivateIgnoringOtherApps)];
                    }
                }
                if (browserAppURL) {
                    NSWorkspaceOpenConfiguration *cfg = [NSWorkspaceOpenConfiguration configuration];
                    cfg.activates = YES;
                    [[NSWorkspace sharedWorkspace] openApplicationAtURL:browserAppURL configuration:cfg completionHandler:nil];
                }
            } else {
                [[NSWorkspace sharedWorkspace] openURL:dashURL];
            }
            [self showActionMessage:TJLoc(@"msg.opened_web") autoDismiss:YES];
        });
    });
}

- (void)popoverDidRequestRunTick {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-tick"]];
    if (!t) {
        self.actionMessage = TJLoc(@"msg.no_juicer");
        [self updateUI];
        return;
    }
    self.actionMessage = TJLoc(@"msg.checking_watches");
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = p;
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        BOOL ok = launched && (t.terminationStatus == 0);
        dispatch_async(dispatch_get_main_queue(), ^{
            [self showActionMessage:(ok ? TJLoc(@"msg.tick_ok") : TJLoc(@"msg.tick_fail")) autoDismiss:YES];
            [self refreshQuotas];
        });
    });
}

- (void)popoverDidRequestQuickWatch {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-quick", @"--json"]];
    if (!t) {
        [self showActionMessage:TJLoc(@"msg.no_juicer") autoDismiss:YES];
        return;
    }
    [self showActionMessage:TJLoc(@"msg.quick_watching") autoDismiss:NO];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = [NSFileHandle fileHandleWithNullDevice];
        NSData *data = nil;
        BOOL launched = NO;
        @try {
            launched = [t launchAndReturnError:nil];
            if (launched) {
                [t waitUntilExit];
                data = [p.fileHandleForReading readDataToEndOfFile];
            }
        } @catch (NSException *ignored) {}
        NSDictionary *res = data.length > 0 ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        BOOL ok = launched && (t.terminationStatus == 0) && [res isKindOfClass:[NSDictionary class]];
        BOOL added = ok && [res[@"ok"] boolValue];
        NSString *title = nil;
        if (added && [res[@"watch"] isKindOfClass:[NSDictionary class]]) {
            id rawTitle = res[@"watch"][@"session_title"];
            if ([rawTitle isKindOfClass:[NSString class]]) {
                title = (NSString *)rawTitle;
            }
        }
        NSArray<TJWatchSummary *> *updatedWatches = TJLoadActiveWatches();
        dispatch_async(dispatch_get_main_queue(), ^{
            self.watches = updatedWatches;
            [self syncAutoKeepAwake];
            if (!ok) {
                [self showActionMessage:TJLoc(@"msg.quick_watch_fail") autoDismiss:YES];
            } else if (added) {
                NSString *displayTitle = title.length > 0 ? title : TJLoc(@"notify.default_session");
                [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.quick_watch_ok"), displayTitle] autoDismiss:YES];
            } else {
                [self showActionMessage:TJLoc(@"msg.quick_watch_empty") autoDismiss:YES];
            }
        });
    });
}

- (void)sendNotificationWithTitle:(NSString *)title message:(NSString *)message {
    NSString *t = [title stringByReplacingOccurrencesOfString:@"\"" withString:@"'"];
    NSString *m = [message stringByReplacingOccurrencesOfString:@"\"" withString:@"'"];
    NSString *script = [NSString stringWithFormat:@"display notification \"%@\" with title \"%@\"", m, t];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        NSTask *task = [[NSTask alloc] init];
        task.executableURL = [NSURL fileURLWithPath:@"/usr/bin/osascript"];
        task.arguments = @[@"-e", script];
        @try { [task launchAndReturnError:nil]; } @catch (NSException *ignored) {}
    });
}

- (void)popoverDidRequestRunWatchNow:(NSString *)watchId {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-tick", @"--watch-id", watchId]];
    if (!t) {
        self.actionMessage = TJLoc(@"msg.no_juicer");
        [self updateUI];
        return;
    }
    self.actionMessage = [NSString stringWithFormat:TJLoc(@"msg.running_watch"), watchId];
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = p;
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        BOOL ok = launched && (t.terminationStatus == 0);
        dispatch_async(dispatch_get_main_queue(), ^{
            [self showActionMessage:(ok ? TJLoc(@"msg.run_ok") : TJLoc(@"msg.run_fail")) autoDismiss:YES];
            [self refreshQuotas];
        });
    });
}

- (void)popoverDidRequestPauseWatch:(NSString *)watchId {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-pause", watchId]];
    if (!t) {
        self.actionMessage = TJLoc(@"msg.no_juicer");
        [self updateUI];
        return;
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        dispatch_async(dispatch_get_main_queue(), ^{
            self.watches = TJLoadActiveWatches();
            [self syncAutoKeepAwake];
            [self showActionMessage:TJLoc(@"msg.paused_watch") autoDismiss:YES];
        });
    });
}

- (void)performConfirmedSelfUpdateForTag:(NSString *)latTag version:(NSString *)latVer releaseURL:(NSString *)relUrl {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"update", @"--yes", @"--json", @"--tag", latTag]];
    if (!t) {
        [self showActionMessage:TJLoc(@"msg.no_juicer_open_release") autoDismiss:YES];
        NSURL *u = [NSURL URLWithString:relUrl];
        if (u) [[NSWorkspace sharedWorkspace] openURL:u];
        return;
    }
    NSMutableDictionary *env = [t.environment mutableCopy] ?: [NSMutableDictionary dictionary];
    NSString *bundlePath = NSBundle.mainBundle.bundlePath;
    if ([bundlePath hasSuffix:@".app"] && ![bundlePath containsString:@"/AppTranslocation/"]) {
        env[@"TOKEN_JUICER_APP_PATH"] = bundlePath;
    }
    t.environment = env;

    [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.downloading_update"), latVer] autoDismiss:NO];
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = [NSFileHandle fileHandleWithNullDevice];
        NSData *data = nil;
        @try {
            if ([t launchAndReturnError:nil]) {
                [t waitUntilExit];
                data = [p.fileHandleForReading readDataToEndOfFile];
            }
        } @catch (NSException *ignored) {}
        NSDictionary *res = data.length > 0 ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        BOOL ok = [res isKindOfClass:[NSDictionary class]] && [res[@"ok"] boolValue];
        NSString *errMsg = ([res isKindOfClass:[NSDictionary class]] && [res[@"error"] isKindOfClass:[NSString class]])
            ? res[@"error"]
            : TJLoc(@"msg.update_fail_default");

        dispatch_async(dispatch_get_main_queue(), ^{
            if (ok) {
                [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.update_restarting"), latVer] autoDismiss:NO];
            } else {
                [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.update_fail_fmt"), errMsg] autoDismiss:YES];
            }
        });
    });
}

- (void)popoverDidRequestCheckUpdates {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"check-update", @"--json"]];
    if (!t) {
        [self showActionMessage:TJLoc(@"msg.no_juicer") autoDismiss:YES];
        return;
    }
    [self showActionMessage:TJLoc(@"msg.checking_update") autoDismiss:NO];
    NSString *bundleVer = NSBundle.mainBundle.infoDictionary[@"CFBundleShortVersionString"];
    NSString *fallbackVer = (bundleVer.length > 0) ? bundleVer : @"0.4.1";

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        NSPipe *errPipe = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = errPipe;
        NSData *data = nil;
        NSData *errData = nil;
        NSError *launchErr = nil;
        @try {
            if ([t launchAndReturnError:&launchErr]) {
                [t waitUntilExit];
                data = [p.fileHandleForReading readDataToEndOfFile];
                errData = [errPipe.fileHandleForReading readDataToEndOfFile];
            }
        } @catch (NSException *ignored) {}
        NSDictionary *info = data.length > 0 ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        BOOL hasUpdate = [info isKindOfClass:[NSDictionary class]] && [info[@"has_update"] boolValue];
        NSString *curVer = [info isKindOfClass:[NSDictionary class]] ? (info[@"current_version"] ?: fallbackVer) : fallbackVer;
        NSString *latVer = [info isKindOfClass:[NSDictionary class]] ? (info[@"latest_version"] ?: curVer) : curVer;
        NSString *latTag = [info isKindOfClass:[NSDictionary class]] ? (info[@"latest_tag"] ?: [@"v" stringByAppendingString:latVer]) : [@"v" stringByAppendingString:latVer];
        NSString *relUrl = [info isKindOfClass:[NSDictionary class]] ? (info[@"release_url"] ?: @"") : @"";
        BOOL hasErr = ![info isKindOfClass:[NSDictionary class]] || (info[@"error"] && ![info[@"error"] isKindOfClass:[NSNull class]]);

        if (hasErr) {
            NSString *errDetail = nil;
            if ([info isKindOfClass:[NSDictionary class]] && [info[@"error"] isKindOfClass:[NSString class]]) {
                errDetail = info[@"error"];
            } else if (launchErr) {
                errDetail = launchErr.localizedDescription;
            } else if (errData.length > 0) {
                errDetail = [[NSString alloc] initWithData:errData encoding:NSUTF8StringEncoding];
            } else if (data.length > 0) {
                errDetail = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
            } else {
                errDetail = [NSString stringWithFormat:@"exit=%d empty output", t.terminationStatus];
            }
            NSString *logDir = [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer"];
            [[NSFileManager defaultManager] createDirectoryAtPath:logDir withIntermediateDirectories:YES attributes:nil error:nil];
            NSString *logPath = [logDir stringByAppendingPathComponent:@"update.log"];
            NSString *line = [NSString stringWithFormat:@"[menubar-check-update] %@\n", errDetail ?: @"unknown"];
            NSFileHandle *fh = [NSFileHandle fileHandleForWritingAtPath:logPath];
            if (fh) {
                [fh seekToEndOfFile];
                [fh writeData:[line dataUsingEncoding:NSUTF8StringEncoding]];
                [fh closeFile];
            } else {
                [line writeToFile:logPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
            }
        }

        dispatch_async(dispatch_get_main_queue(), ^{
            if (hasUpdate) {
                [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.found_update"), latVer, curVer] autoDismiss:YES];
                [NSApp activateIgnoringOtherApps:YES];
                NSAlert *alert = [[NSAlert alloc] init];
                alert.alertStyle = NSAlertStyleInformational;
                alert.messageText = [NSString stringWithFormat:TJLoc(@"alert.update_title"), latVer];
                alert.informativeText = [NSString stringWithFormat:TJLoc(@"alert.update_body"), curVer, latVer];
                [alert addButtonWithTitle:TJLoc(@"alert.btn_update")];
                [alert addButtonWithTitle:TJLoc(@"alert.btn_releases")];
                [alert addButtonWithTitle:TJLoc(@"alert.btn_later")];
                NSModalResponse resp = [alert runModal];
                if (resp == NSAlertFirstButtonReturn) {
                    [self performConfirmedSelfUpdateForTag:latTag version:latVer releaseURL:relUrl];
                } else if (resp == NSAlertSecondButtonReturn) {
                    NSURL *u = [NSURL URLWithString:relUrl];
                    if (u) [[NSWorkspace sharedWorkspace] openURL:u];
                }
            } else if (hasErr) {
                [self showActionMessage:TJLoc(@"msg.check_update_fail") autoDismiss:YES];
            } else {
                [self showActionMessage:[NSString stringWithFormat:TJLoc(@"msg.up_to_date"), curVer] autoDismiss:YES];
            }
        });
    });
}

- (void)popoverDidRequestQuit {
    [NSApp terminate:nil];
}

@end

int main(int argc, const char * argv[]) {
    @autoreleasepool {
        for (int i = 1; i < argc; i++) {
            if (strcmp(argv[i], "--probe-once") == 0) {
                NSArray<TJPoolQuota *> *quotas = TJProbeAllPools();
                NSMutableArray *arr = [NSMutableArray array];
                for (TJPoolQuota *q in quotas) {
                    [arr addObject:[q toDictionary]];
                }
                NSData *json = [NSJSONSerialization dataWithJSONObject:arr
                                                               options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys
                                                                 error:nil];
                if (json) {
                    NSString *str = [[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding];
                    printf("%s\n", str.UTF8String);
                }
                return 0;
            }
        }

        NSApplication *app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyAccessory];
        TJAppDelegate *delegate = [[TJAppDelegate alloc] init];
        app.delegate = delegate;
        [app run];
    }
    return 0;
}
