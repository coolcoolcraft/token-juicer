#import "TJModels.h"

static NSString *TJConfigTomlPath(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *homeDir = env[@"TOKEN_JUICER_HOME"];
    if (homeDir.length > 0) {
        return [[homeDir stringByExpandingTildeInPath] stringByAppendingPathComponent:@"config.toml"];
    }
    return [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer/config.toml"];
}

static NSString *TJNormalizeLanguageSetting(NSString * _Nullable raw) {
    NSString *low = [[raw ?: @"" stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]] lowercaseString];
    if ([low isEqualToString:@"zh"] || [low hasPrefix:@"zh-"] || [low hasPrefix:@"zh_"]) return @"zh";
    if ([low isEqualToString:@"en"] || [low hasPrefix:@"en-"] || [low hasPrefix:@"en_"]) return @"en";
    return @"auto";
}

NSString *TJLoadLanguageSetting(void) {
    NSString *content = [NSString stringWithContentsOfFile:TJConfigTomlPath() encoding:NSUTF8StringEncoding error:nil];
    if (content.length == 0) return @"auto";

    NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
    for (NSString *rawLine in [content componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
        NSString *line = [rawLine stringByTrimmingCharactersInSet:ws];
        if (line.length == 0 || [line hasPrefix:@"#"]) continue;
        if ([line hasPrefix:@"["]) break; // Stop at first TOML section
        NSRange eq = [line rangeOfString:@"="];
        if (eq.location == NSNotFound) continue;
        NSString *k = [[line substringToIndex:eq.location] stringByTrimmingCharactersInSet:ws];
        if (![k isEqualToString:@"language"]) continue;
        NSString *val = [[line substringFromIndex:eq.location + 1] stringByTrimmingCharactersInSet:ws];
        if (val.length >= 2 && ([val hasPrefix:@"\""] || [val hasPrefix:@"'"])) {
            unichar q = [val characterAtIndex:0];
            NSRange endRange = [val rangeOfString:[NSString stringWithFormat:@"%C", q] options:0 range:NSMakeRange(1, val.length - 1)];
            if (endRange.location != NSNotFound) {
                NSString *inner = [val substringWithRange:NSMakeRange(1, endRange.location - 1)];
                return TJNormalizeLanguageSetting(inner);
            }
        }
        return TJNormalizeLanguageSetting(val);
    }
    return @"auto";
}

BOOL TJSaveLanguageSetting(NSString *langSetting) {
    NSString *norm = TJNormalizeLanguageSetting(langSetting);
    NSString *cfgPath = TJConfigTomlPath();
    NSString *dirPath = [cfgPath stringByDeletingLastPathComponent];
    [[NSFileManager defaultManager] createDirectoryAtPath:dirPath withIntermediateDirectories:YES attributes:nil error:nil];

    NSString *existing = [NSString stringWithContentsOfFile:cfgPath encoding:NSUTF8StringEncoding error:nil] ?: @"";
    NSArray<NSString *> *rawLines = existing.length > 0
        ? [existing componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]
        : @[];

    NSMutableArray<NSString *> *kept = [NSMutableArray array];
    NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
    BOOL inSection = NO;
    NSUInteger firstSectionIdx = NSNotFound;

    for (NSString *rawLine in rawLines) {
        NSString *trimmed = [rawLine stringByTrimmingCharactersInSet:ws];
        if ([trimmed hasPrefix:@"["]) {
            if (!inSection) {
                inSection = YES;
                firstSectionIdx = kept.count;
            }
            [kept addObject:rawLine];
            continue;
        }
        if (!inSection && trimmed.length > 0 && ![trimmed hasPrefix:@"#"]) {
            NSRange eq = [trimmed rangeOfString:@"="];
            if (eq.location != NSNotFound) {
                NSString *k = [[trimmed substringToIndex:eq.location] stringByTrimmingCharactersInSet:ws];
                if ([k isEqualToString:@"language"]) {
                    continue; // Drop old top-level language line
                }
            }
        }
        [kept addObject:rawLine];
    }

    while (kept.count > 0 && [[kept.lastObject stringByTrimmingCharactersInSet:ws] length] == 0) {
        [kept removeLastObject];
    }

    if (![norm isEqualToString:@"auto"]) {
        NSString *newLine = [NSString stringWithFormat:@"language = \"%@\"", norm];
        if (firstSectionIdx != NSNotFound && firstSectionIdx <= kept.count) {
            [kept insertObject:newLine atIndex:firstSectionIdx];
        } else {
            [kept addObject:newLine];
        }
    }

    NSString *output = kept.count > 0 ? [[kept componentsJoinedByString:@"\n"] stringByAppendingString:@"\n"] : @"";
    return [output writeToFile:cfgPath atomically:YES encoding:NSUTF8StringEncoding error:nil];
}

NSString *TJEffectiveLanguage(void) {
    NSString *setting = TJLoadLanguageSetting();
    if ([setting isEqualToString:@"zh"] || [setting isEqualToString:@"en"]) {
        return setting;
    }
    NSString *pref = [[NSLocale preferredLanguages].firstObject lowercaseString] ?: @"";
    if ([pref hasPrefix:@"zh"]) {
        return @"zh";
    }
    return @"en";
}

NSString *TJLoc(NSString *key) {
    static NSDictionary<NSString *, NSString *> *zh = nil;
    static NSDictionary<NSString *, NSString *> *en = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        zh = @{
            @"status.disconnected": @"未连接",
            @"status.undetected": @"未识别",
            @"status.weekly_clamped": @"🔒 周耗尽钳位",
            @"status.low": @"偏低",
            @"status.reserve": @"保留线",
            @"status.not_started": @"满额",
            @"status.ok": @"充裕",
            @"card.undetected_hint": @"未检测到客户端或实时额度，运行后自动同步",
            @"countdown.not_started": @"未使用",
            @"countdown.soon": @"即将重置",
            @"watch.ready": @"就绪待续跑",
            @"src.local_probe": @"本地探针",
            @"src.local_api": @"本地 API",
            @"src.local_est": @"本地估算",
            @"card.win_5h": @"5h 窗口",
            @"card.win_7d": @"7d 周限",
            @"header.syncing": @"正在同步...",
            @"header.updated_at": @"更新于 %@",
            @"header.refresh_tip": @"立即刷新额度",
            @"watches.title": @"⏳ 续跑托管",
            @"watches.empty": @"暂无托管续跑会话（点下方打开管理台选择会话）",
            @"watches.run_tip": @"立即续跑",
            @"watches.pause_tip": @"暂停托管",
            @"watches.quick_watch": @"⚡ 一键托管",
            @"watches.quick_watch_tip": @"一键托管最近活跃会话",
            @"settings.display": @"状态栏显示",
            @"settings.display.bars_pct": @"图标 + 百分比",
            @"settings.display.bars_only": @"仅图标",
            @"settings.display.compact": @"紧凑文字",
            @"settings.refresh": @"自动刷新",
            @"settings.interval.1m": @"1 分钟",
            @"settings.interval.3m": @"3 分钟",
            @"settings.interval.5m": @"5 分钟",
            @"settings.interval.15m": @"15 分钟",
            @"settings.language": @"界面语言",
            @"settings.lang.auto": @"跟随系统",
            @"settings.lang.zh": @"中文",
            @"settings.lang.en": @"English",
            @"settings.launch": @"登录时自动启动",
            @"settings.awake": @"🌙 过夜值守（防休眠·照常锁屏）",
            @"footer.web": @"会话续跑台",
            @"footer.tick": @"检查续跑",
            @"footer.update": @"更新",
            @"footer.update_tip": @"检查 GitHub 新版本",
            @"footer.quit": @"退出",
            @"msg.awake_on": @"过夜值守已开启：插电时 Mac 不会深度休眠，屏幕照常可锁",
            @"msg.awake_off": @"过夜值守已关闭",
            @"msg.launch_on": @"已启用登录自启",
            @"msg.launch_off": @"已关闭登录自启",
            @"msg.opening_web": @"正在打开本地 Web 仪表盘...",
            @"msg.opened_web": @"已打开 http://127.0.0.1:8765",
            @"msg.no_juicer": @"未找到内置 juicer 或 uv 命令",
            @"msg.checking_watches": @"正在检查续跑队列...",
            @"msg.tick_ok": @"续跑检查完成",
            @"msg.tick_fail": @"续跑检查失败",
            @"msg.running_watch": @"正在立即续跑 %@...",
            @"msg.run_ok": @"立即续跑已执行",
            @"msg.run_fail": @"立即续跑失败",
            @"msg.paused_watch": @"已暂停该会话托管",
            @"msg.quick_watching": @"正在托管最近活跃会话...",
            @"msg.quick_watch_ok": @"已托管：%@",
            @"msg.quick_watch_empty": @"暂无新的可托管会话",
            @"msg.quick_watch_fail": @"一键托管失败",
            @"msg.no_juicer_open_release": @"未找到内置 juicer 命令，正在打开发布页",
            @"msg.downloading_update": @"正在下载并校验 v%@，请稍候...",
            @"msg.update_restarting": @"校验完成，正在替换为 v%@ 并重启...",
            @"msg.update_fail_default": @"自动更新失败，请前往发布页手动下载",
            @"msg.update_fail_fmt": @"更新失败：%@",
            @"msg.checking_update": @"正在检查新版本...",
            @"msg.found_update": @"发现新版本 v%@（当前 v%@）",
            @"msg.check_update_fail": @"检查更新失败，请稍后重试",
            @"msg.up_to_date": @"当前已是最新版本 (v%@)",
            @"alert.update_title": @"发现新版本 v%@",
            @"alert.update_body": @"当前版本：v%@\n最新版本：v%@\n\n是否立即下载、SHA256 校验并自动替换更新？\n更新完成后将自动重启 TokenJuicer。",
            @"alert.btn_update": @"立即下载并更新",
            @"alert.btn_releases": @"打开 GitHub 发布页",
            @"alert.btn_later": @"稍后",
            @"notify.reset_title": @"🍹 %@ 5h 额度已重置",
            @"notify.reset_body": @"当前剩余 %.0f%%，可继续运行任务",
            @"notify.default_session": @"托管会话",
            @"notify.done_title": @"✅ TokenJuicer 续跑完成",
            @"notify.done_body": @"已自动续跑：%@",
            @"notify.fail_title": @"⚠️ TokenJuicer 续跑失败",
            @"notify.fail_body": @"%@ 续跑失败，请打开控制台查看",
            @"notify.rl_title": @"⏳ TokenJuicer 再次触发限流",
            @"notify.rl_body": @"%@ 已自动延后等待下次额度重置",
        };
        en = @{
            @"status.disconnected": @"Offline",
            @"status.undetected": @"Not Detected",
            @"status.weekly_clamped": @"🔒 7d Depleted",
            @"status.low": @"Low",
            @"status.reserve": @"Reserve",
            @"status.not_started": @"Full",
            @"status.ok": @"Healthy",
            @"card.undetected_hint": @"Client or live quota not detected yet",
            @"countdown.not_started": @"Unused",
            @"countdown.soon": @"Resetting",
            @"watch.ready": @"Ready",
            @"src.local_probe": @"Local",
            @"src.local_api": @"Local API",
            @"src.local_est": @"Estimate",
            @"card.win_5h": @"5h Window",
            @"card.win_7d": @"7d Weekly",
            @"header.syncing": @"Syncing...",
            @"header.updated_at": @"Updated %@",
            @"header.refresh_tip": @"Refresh quotas now",
            @"watches.title": @"⏳ Auto-Resume",
            @"watches.empty": @"No active watches (open Dashboard to add)",
            @"watches.run_tip": @"Resume now",
            @"watches.pause_tip": @"Pause watch",
            @"watches.quick_watch": @"⚡ Quick Watch",
            @"watches.quick_watch_tip": @"Watch latest active session in 1 click",
            @"settings.display": @"Menu Bar",
            @"settings.display.bars_pct": @"Icon + %",
            @"settings.display.bars_only": @"Icon Only",
            @"settings.display.compact": @"Compact Text",
            @"settings.refresh": @"Auto Refresh",
            @"settings.interval.1m": @"1 min",
            @"settings.interval.3m": @"3 min",
            @"settings.interval.5m": @"5 min",
            @"settings.interval.15m": @"15 min",
            @"settings.language": @"Language",
            @"settings.lang.auto": @"Auto",
            @"settings.lang.zh": @"中文",
            @"settings.lang.en": @"English",
            @"settings.launch": @"Launch at Login",
            @"settings.awake": @"🌙 Keep Awake (Lock OK)",
            @"footer.web": @"Dashboard",
            @"footer.tick": @"Check",
            @"footer.update": @"Update",
            @"footer.update_tip": @"Check GitHub for updates",
            @"footer.quit": @"Quit",
            @"msg.awake_on": @"Keep Awake on: no sleep on AC; screen locks normally",
            @"msg.awake_off": @"Keep Awake disabled",
            @"msg.launch_on": @"Launch at Login enabled",
            @"msg.launch_off": @"Launch at Login disabled",
            @"msg.opening_web": @"Opening local Web Dashboard...",
            @"msg.opened_web": @"Opened http://127.0.0.1:8765",
            @"msg.no_juicer": @"juicer / uv command not found",
            @"msg.checking_watches": @"Checking auto-resume queue...",
            @"msg.tick_ok": @"Auto-resume check completed",
            @"msg.tick_fail": @"Auto-resume check failed",
            @"msg.running_watch": @"Triggering resume for %@...",
            @"msg.run_ok": @"Resume triggered",
            @"msg.run_fail": @"Resume trigger failed",
            @"msg.paused_watch": @"Watch paused",
            @"msg.quick_watching": @"Watching latest active session...",
            @"msg.quick_watch_ok": @"Watching: %@",
            @"msg.quick_watch_empty": @"No new active session to watch",
            @"msg.quick_watch_fail": @"Quick watch failed",
            @"msg.no_juicer_open_release": @"juicer not found, opening Releases page",
            @"msg.downloading_update": @"Downloading & verifying v%@...",
            @"msg.update_restarting": @"Verified! Installing v%@ and restarting...",
            @"msg.update_fail_default": @"Update failed; download manually from Releases",
            @"msg.update_fail_fmt": @"Update failed: %@",
            @"msg.checking_update": @"Checking for updates...",
            @"msg.found_update": @"New version v%@ available (current v%@)",
            @"msg.check_update_fail": @"Update check failed, please retry",
            @"msg.up_to_date": @"Already up to date (v%@)",
            @"alert.update_title": @"New Version v%@ Available",
            @"alert.update_body": @"Current: v%@\nLatest: v%@\n\nDownload, verify SHA256, and update automatically?\nTokenJuicer will restart when done.",
            @"alert.btn_update": @"Download & Update",
            @"alert.btn_releases": @"Open GitHub Releases",
            @"alert.btn_later": @"Later",
            @"notify.reset_title": @"🍹 %@ 5h Quota Reset",
            @"notify.reset_body": @"%.0f%% remaining — ready to continue",
            @"notify.default_session": @"Watched session",
            @"notify.done_title": @"✅ TokenJuicer Resume Complete",
            @"notify.done_body": @"Auto-resumed: %@",
            @"notify.fail_title": @"⚠️ TokenJuicer Resume Failed",
            @"notify.fail_body": @"Resume failed for %@ — check Dashboard",
            @"notify.rl_title": @"⏳ TokenJuicer Rate-Limited Again",
            @"notify.rl_body": @"%@ deferred until next quota reset",
        };
    });
    BOOL isEn = [TJEffectiveLanguage() isEqualToString:@"en"];
    return (isEn ? en[key] : zh[key]) ?: key;
}

@implementation TJPoolQuota

+ (instancetype)placeholderForPoolId:(NSString *)poolId {
    TJPoolQuota *q = [[TJPoolQuota alloc] init];
    q.poolId = poolId;
    q.source = @"pending";
    if ([poolId isEqualToString:@"codex_5h"]) {
        q.shortLabel = @"C";
        q.displayName = @"Codex";
        q.subtitle = @"OpenAI";
    } else if ([poolId isEqualToString:@"antigravity_gemini"]) {
        q.shortLabel = @"G";
        q.displayName = @"Antigravity Gemini";
        q.subtitle = @"Google";
    } else {
        q.shortLabel = @"3P";
        q.displayName = @"Antigravity Claude/GPT";
        q.subtitle = @"Google";
    }
    return q;
}

- (BOOL)isClampedByWeekly {
    if (!self.weeklyRemainingPct) {
        return NO;
    }
    return self.weeklyRemainingPct.doubleValue <= 0.0;
}

- (nullable NSNumber *)effectiveFiveHourRemainingPct {
    if ([self.source isEqualToString:@"local"]) {
        return nil;
    }
    if ([self isClampedByWeekly]) {
        return @(0.0);
    }
    return self.fiveHourRemainingPct;
}

- (NSString *)statusLabel {
    if ([self.source isEqualToString:@"local"]) {
        return TJLoc(@"status.undetected");
    }
    if (self.errorMessage && !self.fiveHourRemainingPct) {
        return TJLoc(@"status.disconnected");
    }
    if ([self isClampedByWeekly]) {
        return TJLoc(@"status.weekly_clamped");
    }
    NSNumber *eff = [self effectiveFiveHourRemainingPct];
    double val = eff ? eff.doubleValue : 100.0;
    if (val <= 20.0) {
        return TJLoc(@"status.low");
    }
    if (val <= 50.0) {
        return TJLoc(@"status.reserve");
    }
    if (!self.fiveHourResetAt && val >= 99.9) {
        return TJLoc(@"status.not_started");
    }
    return TJLoc(@"status.ok");
}

- (NSColor *)statusColor {
    if ([self.source isEqualToString:@"local"]) {
        return [NSColor secondaryLabelColor];
    }
    if (self.errorMessage && !self.fiveHourRemainingPct) {
        return [NSColor secondaryLabelColor];
    }
    if ([self isClampedByWeekly]) {
        return [NSColor systemRedColor];
    }
    NSNumber *eff = [self effectiveFiveHourRemainingPct];
    double val = eff ? eff.doubleValue : 100.0;
    if (val <= 20.0) {
        return [NSColor systemRedColor];
    }
    if (val <= 50.0) {
        return [NSColor systemOrangeColor];
    }
    return [NSColor systemGreenColor];
}

- (NSDictionary<NSString *, id> *)toDictionary {
    NSISO8601DateFormatter *iso = [[NSISO8601DateFormatter alloc] init];
    NSMutableDictionary *d = [NSMutableDictionary dictionary];
    d[@"pool_id"] = self.poolId ?: @"";
    d[@"display_name"] = self.displayName ?: @"";
    d[@"source"] = self.source ?: @"";
    d[@"clamped_by_weekly"] = @([self isClampedByWeekly]);
    NSNumber *eff = [self effectiveFiveHourRemainingPct];
    if (eff) d[@"five_hour_remaining_pct"] = eff;
    if (self.fiveHourResetAt) d[@"five_hour_reset_at"] = [iso stringFromDate:self.fiveHourResetAt];
    if (self.weeklyRemainingPct) d[@"weekly_remaining_pct"] = self.weeklyRemainingPct;
    if (self.weeklyResetAt) d[@"weekly_reset_at"] = [iso stringFromDate:self.weeklyResetAt];
    if (self.planNote) d[@"plan_note"] = self.planNote;
    if (self.errorMessage) d[@"error_message"] = self.errorMessage;
    return d;
}

@end

@implementation TJWatchSummary

- (NSString *)shortPoolTag {
    if ([self.poolId isEqualToString:@"codex_5h"]) return @"C";
    if ([self.poolId isEqualToString:@"antigravity_gemini"]) return @"G";
    return @"3P";
}

- (NSString *)displayLine {
    NSString *icon = [self.status isEqualToString:@"running"] ? @"▶" : @"⏸";
    NSString *title = self.sessionTitle.length > 18
        ? [[self.sessionTitle substringToIndex:18] stringByAppendingString:@"…"]
        : self.sessionTitle;
    if (self.waitUntil) {
        return [NSString stringWithFormat:@"%@ [%@] %@ · %@ (%ld/%ld)",
                icon, [self shortPoolTag], title, TJFormatCountdown(self.waitUntil, YES),
                (long)self.resumeCount, (long)self.maxResumes];
    }
    return [NSString stringWithFormat:@"%@ [%@] %@ · %@ (%ld/%ld)",
            icon, [self shortPoolTag], title, TJLoc(@"watch.ready"), (long)self.resumeCount, (long)self.maxResumes];
}

@end

NSString *TJFormatCountdown(NSDate * _Nullable date, BOOL includeClock) {
    if (!date) {
        return TJLoc(@"countdown.not_started");
    }
    NSTimeInterval delta = [date timeIntervalSinceNow];
    if (delta <= 0) {
        return TJLoc(@"countdown.soon");
    }
    NSInteger sec = (NSInteger)delta;
    NSInteger days = sec / 86400;
    NSInteger hours = (sec % 86400) / 3600;
    NSInteger mins = (sec % 3600) / 60;
    NSString *rel = days > 0
        ? [NSString stringWithFormat:@"%ldd %ldh", (long)days, (long)hours]
        : [NSString stringWithFormat:@"%ldh %ldm", (long)hours, (long)mins];
    if (includeClock && days == 0) {
        static NSDateFormatter *clockFmt = nil;
        static dispatch_once_t onceToken;
        dispatch_once(&onceToken, ^{
            clockFmt = [[NSDateFormatter alloc] init];
            clockFmt.dateFormat = @"HH:mm";
        });
        return [NSString stringWithFormat:@"%@ · %@", rel, [clockFmt stringFromDate:date]];
    }
    return rel;
}
