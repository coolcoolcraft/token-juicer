#import "TJModels.h"

@implementation TJPoolQuota

+ (instancetype)placeholderForPoolId:(NSString *)poolId {
    TJPoolQuota *q = [[TJPoolQuota alloc] init];
    q.poolId = poolId;
    q.source = @"pending";
    if ([poolId isEqualToString:@"codex_5h"]) {
        q.shortLabel = @"C";
        q.displayName = @"Codex";
        q.subtitle = @"ChatGPT Plus";
    } else if ([poolId isEqualToString:@"antigravity_gemini"]) {
        q.shortLabel = @"G";
        q.displayName = @"Antigravity Gemini";
        q.subtitle = @"Google AI Pro";
    } else {
        q.shortLabel = @"3P";
        q.displayName = @"Antigravity Claude/GPT";
        q.subtitle = @"Google AI Pro";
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
    if ([self isClampedByWeekly]) {
        return @(0.0);
    }
    return self.fiveHourRemainingPct;
}

- (NSString *)statusLabel {
    if (self.errorMessage && !self.fiveHourRemainingPct) {
        return @"未连接";
    }
    if ([self isClampedByWeekly]) {
        return @"🔒 周耗尽钳位";
    }
    NSNumber *eff = [self effectiveFiveHourRemainingPct];
    double val = eff ? eff.doubleValue : 100.0;
    if (val <= 20.0) {
        return @"偏低";
    }
    if (val <= 50.0) {
        return @"保留线";
    }
    if (!self.fiveHourResetAt && val >= 99.9) {
        return @"未开窗";
    }
    return @"充裕";
}

- (NSColor *)statusColor {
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
    return [NSString stringWithFormat:@"%@ [%@] %@ · 就绪待续跑 (%ld/%ld)",
            icon, [self shortPoolTag], title, (long)self.resumeCount, (long)self.maxResumes];
}

@end

NSString *TJFormatCountdown(NSDate * _Nullable date, BOOL includeClock) {
    if (!date) {
        return @"未开窗";
    }
    NSTimeInterval delta = [date timeIntervalSinceNow];
    if (delta <= 0) {
        return @"即将重置";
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
