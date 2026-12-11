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
@property (nonatomic, strong, nullable) NSDate *lastUpdated;
@property (nonatomic, copy, nullable) NSString *actionMessage;
@property (nonatomic, assign) TJDisplayMode displayMode;
@property (nonatomic, assign) NSInteger refreshInterval;
@property (nonatomic, assign) BOOL launchAtLogin;
@property (nonatomic, strong, nullable) NSTimer *refreshTimer;
@property (nonatomic, strong, nullable) NSTimer *actionBannerTimer;
@property (nonatomic, strong, nullable) NSTask *caffeinateTask;
@property (nonatomic, assign) BOOL keepAwake;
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
    self.launchAtLogin = [[NSFileManager defaultManager] fileExistsAtPath:[self launchAgentPath]];
    if ([ud boolForKey:@"tj_keep_awake"]) {
        [self setKeepAwake:YES persist:NO];
    }

    NSMutableArray<TJPoolQuota *> *initialPools = [NSMutableArray array];
    for (NSString *pid in TJLoadVisiblePoolIds()) {
        [initialPools addObject:[TJPoolQuota placeholderForPoolId:pid]];
    }
    self.pools = initialPools;
    self.watches = TJLoadActiveWatches();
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
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSArray<TJPoolQuota *> *results = TJProbeAllPools();
        NSArray<TJWatchSummary *> *watches = TJLoadActiveWatches();
        dispatch_async(dispatch_get_main_queue(), ^{
            for (TJPoolQuota *q in results) {
                NSNumber *newPct = [q effectiveFiveHourRemainingPct];
                NSNumber *oldPct = self.lastFiveHourPct[q.poolId];
                if (oldPct && newPct && oldPct.doubleValue <= 15.0 && newPct.doubleValue >= 50.0) {
                    [self sendNotificationWithTitle:[NSString stringWithFormat:@"🍹 %@ 5h 额度已重置", q.displayName]
                                            message:[NSString stringWithFormat:@"当前剩余 %.0f%%，可继续运行任务", newPct.doubleValue]];
                }
                if (newPct) {
                    self.lastFiveHourPct[q.poolId] = newPct;
                }
            }
            self.pools = results;
            self.watches = watches;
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

        NSString *matchedTitle = @"托管会话";
        for (NSString *wid in titlesById) {
            if ([line containsString:wid]) {
                matchedTitle = titlesById[wid];
                break;
            }
        }
        if (completed) {
            [self sendNotificationWithTitle:@"✅ TokenJuicer 续跑完成"
                                    message:[NSString stringWithFormat:@"已自动续跑：%@", matchedTitle]];
        } else if (failed) {
            [self sendNotificationWithTitle:@"⚠️ TokenJuicer 续跑失败"
                                    message:[NSString stringWithFormat:@"%@ 续跑失败，请打开控制台查看", matchedTitle]];
        } else if (rateLimited) {
            [self sendNotificationWithTitle:@"⏳ TokenJuicer 再次触发限流"
                                    message:[NSString stringWithFormat:@"%@ 已自动延后等待下次额度重置", matchedTitle]];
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

- (void)popoverDidToggleKeepAwake:(BOOL)enabled {
    [self setKeepAwake:enabled persist:YES];
    [self showActionMessage:(self.keepAwake ? @"过夜值守已开启：插电时 Mac 不会深度休眠，屏幕照常可锁" : @"过夜值守已关闭")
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
        self.actionMessage = @"已关闭登录自启";
        [self updateUI];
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
    self.actionMessage = @"已启用登录自启";
    [self updateUI];
}

- (void)popoverDidRequestOpenWeb {
    NSURL *dashURL = [NSURL URLWithString:@"http://127.0.0.1:8765"];
    NSURL *probeURL = [NSURL URLWithString:@"http://127.0.0.1:8765/api/watches"];
    self.actionMessage = @"正在打开本地 Web 仪表盘...";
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
            [NSThread sleepForTimeInterval:1.2];
        }

        dispatch_async(dispatch_get_main_queue(), ^{
            [[NSWorkspace sharedWorkspace] openURL:dashURL];
            [self showActionMessage:@"已打开 http://127.0.0.1:8765" autoDismiss:YES];
        });
    });
}

- (void)popoverDidRequestRunTick {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-tick"]];
    if (!t) {
        self.actionMessage = @"未找到内置 juicer 或 uv 命令";
        [self updateUI];
        return;
    }
    self.actionMessage = @"正在检查续跑队列...";
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = p;
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        BOOL ok = launched && (t.terminationStatus == 0);
        dispatch_async(dispatch_get_main_queue(), ^{
            [self showActionMessage:(ok ? @"续跑检查完成" : @"续跑检查失败") autoDismiss:YES];
            [self refreshQuotas];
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
        self.actionMessage = @"未找到内置 juicer 或 uv 命令";
        [self updateUI];
        return;
    }
    self.actionMessage = [NSString stringWithFormat:@"正在立即续跑 %@...", watchId];
    [self updateUI];

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        NSPipe *p = [NSPipe pipe];
        t.standardOutput = p;
        t.standardError = p;
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        BOOL ok = launched && (t.terminationStatus == 0);
        dispatch_async(dispatch_get_main_queue(), ^{
            [self showActionMessage:(ok ? @"立即续跑已执行" : @"立即续跑失败") autoDismiss:YES];
            [self refreshQuotas];
        });
    });
}

- (void)popoverDidRequestPauseWatch:(NSString *)watchId {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"watch-pause", watchId]];
    if (!t) {
        self.actionMessage = @"未找到内置 juicer 或 uv 命令";
        [self updateUI];
        return;
    }
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        BOOL launched = [t launchAndReturnError:nil];
        if (launched) [t waitUntilExit];
        dispatch_async(dispatch_get_main_queue(), ^{
            self.watches = TJLoadActiveWatches();
            [self showActionMessage:@"已暂停该会话托管" autoDismiss:YES];
        });
    });
}

- (void)performConfirmedSelfUpdateForTag:(NSString *)latTag version:(NSString *)latVer releaseURL:(NSString *)relUrl {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"update", @"--yes", @"--json", @"--tag", latTag]];
    if (!t) {
        [self showActionMessage:@"未找到内置 juicer 命令，正在打开发布页" autoDismiss:YES];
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

    [self showActionMessage:[NSString stringWithFormat:@"正在下载并校验 v%@，请稍候...", latVer] autoDismiss:NO];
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
            : @"自动更新失败，请前往发布页手动下载";

        dispatch_async(dispatch_get_main_queue(), ^{
            if (ok) {
                [self showActionMessage:[NSString stringWithFormat:@"校验完成，正在替换为 v%@ 并重启...", latVer] autoDismiss:NO];
            } else {
                [self showActionMessage:[NSString stringWithFormat:@"更新失败：%@", errMsg] autoDismiss:YES];
            }
        });
    });
}

- (void)popoverDidRequestCheckUpdates {
    NSTask *t = [self makeJuicerTaskWithArguments:@[@"check-update", @"--json"]];
    if (!t) {
        [self showActionMessage:@"未找到内置 juicer 命令" autoDismiss:YES];
        return;
    }
    [self showActionMessage:@"正在检查新版本..." autoDismiss:NO];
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
        NSDictionary *info = data.length > 0 ? [NSJSONSerialization JSONObjectWithData:data options:0 error:nil] : nil;
        BOOL hasUpdate = [info isKindOfClass:[NSDictionary class]] && [info[@"has_update"] boolValue];
        NSString *curVer = [info isKindOfClass:[NSDictionary class]] ? (info[@"current_version"] ?: @"0.2.11") : @"0.2.11";
        NSString *latVer = [info isKindOfClass:[NSDictionary class]] ? (info[@"latest_version"] ?: curVer) : curVer;
        NSString *latTag = [info isKindOfClass:[NSDictionary class]] ? (info[@"latest_tag"] ?: [@"v" stringByAppendingString:latVer]) : [@"v" stringByAppendingString:latVer];
        NSString *relUrl = [info isKindOfClass:[NSDictionary class]] ? (info[@"release_url"] ?: @"") : @"";
        BOOL hasErr = ![info isKindOfClass:[NSDictionary class]] || (info[@"error"] && ![info[@"error"] isKindOfClass:[NSNull class]]);

        dispatch_async(dispatch_get_main_queue(), ^{
            if (hasUpdate) {
                [self showActionMessage:[NSString stringWithFormat:@"发现新版本 v%@（当前 v%@）", latVer, curVer] autoDismiss:YES];
                [NSApp activateIgnoringOtherApps:YES];
                NSAlert *alert = [[NSAlert alloc] init];
                alert.alertStyle = NSAlertStyleInformational;
                alert.messageText = [NSString stringWithFormat:@"发现新版本 v%@", latVer];
                alert.informativeText = [NSString stringWithFormat:@"当前版本：v%@\n最新版本：v%@\n\n是否立即下载、SHA256 校验并自动替换更新？\n更新完成后将自动重启 TokenJuicer。", curVer, latVer];
                [alert addButtonWithTitle:@"立即下载并更新"];
                [alert addButtonWithTitle:@"打开 GitHub 发布页"];
                [alert addButtonWithTitle:@"稍后"];
                NSModalResponse resp = [alert runModal];
                if (resp == NSAlertFirstButtonReturn) {
                    [self performConfirmedSelfUpdateForTag:latTag version:latVer releaseURL:relUrl];
                } else if (resp == NSAlertSecondButtonReturn) {
                    NSURL *u = [NSURL URLWithString:relUrl];
                    if (u) [[NSWorkspace sharedWorkspace] openURL:u];
                }
            } else if (hasErr) {
                [self showActionMessage:@"检查更新失败，请稍后重试" autoDismiss:YES];
            } else {
                [self showActionMessage:[NSString stringWithFormat:@"当前已是最新版本 (v%@)", curVer] autoDismiss:YES];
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
