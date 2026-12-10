#import "TJProbes.h"
#import <signal.h>
#import <sqlite3.h>

NSDictionary<NSString *, NSString *> *TJEnrichedEnvironment(void) {
    NSMutableDictionary<NSString *, NSString *> *env =
        [NSMutableDictionary dictionaryWithDictionary:NSProcessInfo.processInfo.environment];
    NSString *home = NSHomeDirectory();
    NSString *current = env[@"PATH"] ?: @"/usr/bin:/bin:/usr/sbin:/sbin";
    NSArray<NSString *> *extraDirs = @[
        @"/opt/homebrew/bin",
        @"/usr/local/bin",
        [home stringByAppendingPathComponent:@".local/bin"],
        [home stringByAppendingPathComponent:@".volta/bin"],
        [home stringByAppendingPathComponent:@".bun/bin"],
        [home stringByAppendingPathComponent:@"Library/pnpm"],
        [home stringByAppendingPathComponent:@".local/share/pnpm"],
        [home stringByAppendingPathComponent:@".local/share/mise/shims"],
        [home stringByAppendingPathComponent:@".asdf/shims"],
        [home stringByAppendingPathComponent:@".npm-global/bin"],
    ];
    NSString *prefix = [extraDirs componentsJoinedByString:@":"];
    env[@"PATH"] = [NSString stringWithFormat:@"%@:%@", prefix, current];
    return env;
}

static NSString * _Nullable TJFirstExecutable(NSArray<NSString *> *candidates) {
    NSFileManager *fm = [NSFileManager defaultManager];
    for (NSString *raw in candidates) {
        if (raw.length == 0) continue;
        NSString *expanded = [raw stringByExpandingTildeInPath];
        BOOL isDir = NO;
        if ([fm fileExistsAtPath:expanded isDirectory:&isDir] && !isDir && [fm isExecutableFileAtPath:expanded]) {
            return expanded;
        }
    }
    return nil;
}

static NSString * _Nullable TJReadConfigTomlString(NSString *key) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *homeDir = env[@"TOKEN_JUICER_HOME"];
    NSString *cfgPath = (homeDir.length > 0)
        ? [[homeDir stringByExpandingTildeInPath] stringByAppendingPathComponent:@"config.toml"]
        : [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer/config.toml"];
    NSString *content = [NSString stringWithContentsOfFile:cfgPath encoding:NSUTF8StringEncoding error:nil];
    if (content.length == 0) return nil;

    NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
    for (NSString *rawLine in [content componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
        NSString *line = [rawLine stringByTrimmingCharactersInSet:ws];
        if (line.length == 0 || [line hasPrefix:@"#"] || [line hasPrefix:@"["]) continue;
        NSRange eq = [line rangeOfString:@"="];
        if (eq.location == NSNotFound) continue;
        NSString *k = [[line substringToIndex:eq.location] stringByTrimmingCharactersInSet:ws];
        if (![k isEqualToString:key]) continue;
        NSString *val = [[line substringFromIndex:eq.location + 1] stringByTrimmingCharactersInSet:ws];
        if (val.length >= 2 && ([val hasPrefix:@"\""] || [val hasPrefix:@"'"])) {
            unichar quote = [val characterAtIndex:0];
            BOOL doubleQuoted = (quote == '"');
            NSMutableString *parsed = [NSMutableString string];
            BOOL closed = NO;
            for (NSUInteger i = 1; i < val.length; i++) {
                unichar ch = [val characterAtIndex:i];
                if (doubleQuoted && ch == '\\' && i + 1 < val.length) {
                    unichar next = [val characterAtIndex:++i];
                    [parsed appendFormat:@"%C", next];
                    continue;
                }
                if (ch == quote) {
                    closed = YES;
                    break;
                }
                [parsed appendFormat:@"%C", ch];
            }
            NSString *trimmed = [parsed stringByTrimmingCharactersInSet:ws];
            if (closed && trimmed.length > 0) return trimmed;
        }
    }
    return nil;
}

static NSArray<NSString *> *TJNodeManagerBins(NSString *binaryName) {
    NSString *home = NSHomeDirectory();
    NSMutableArray<NSString *> *out = [NSMutableArray arrayWithArray:@[
        [@"/opt/homebrew/bin" stringByAppendingPathComponent:binaryName],
        [@"/usr/local/bin" stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".local/bin"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".volta/bin"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".bun/bin"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@"Library/pnpm"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".local/share/pnpm"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".local/share/mise/shims"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".asdf/shims"] stringByAppendingPathComponent:binaryName],
        [[home stringByAppendingPathComponent:@".npm-global/bin"] stringByAppendingPathComponent:binaryName],
    ]];
    NSString *nvmDir = [home stringByAppendingPathComponent:@".nvm/versions/node"];
    NSArray<NSString *> *versions = [[NSFileManager defaultManager] contentsOfDirectoryAtPath:nvmDir error:nil];
    if (versions.count > 0) {
        NSArray<NSString *> *sorted = [versions sortedArrayUsingComparator:^NSComparisonResult(NSString *a, NSString *b) {
            return [b compare:a options:NSNumericSearch];
        }];
        for (NSString *v in sorted) {
            [out addObject:[[[nvmDir stringByAppendingPathComponent:v] stringByAppendingPathComponent:@"bin"] stringByAppendingPathComponent:binaryName]];
        }
    }
    return out;
}

static NSString * _Nullable TJRunQuickCommand(NSString *launchPath, NSArray<NSString *> *args, NSTimeInterval timeout) {
    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:launchPath];
    task.arguments = args;
    NSPipe *outPipe = [NSPipe pipe];
    task.standardOutput = outPipe;
    task.standardError = [NSPipe pipe];

    if (![task launchAndReturnError:nil]) return nil;

    __block NSData *data = [NSData data];
    dispatch_semaphore_t readSem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        @try {
            data = [outPipe.fileHandleForReading readDataToEndOfFile];
        } @catch (NSException *ignored) {}
        dispatch_semaphore_signal(readSem);
    });

    dispatch_semaphore_t waitSem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{
        [task waitUntilExit];
        dispatch_semaphore_signal(waitSem);
    });

    BOOL timedOut = (dispatch_semaphore_wait(waitSem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(timeout * NSEC_PER_SEC))) != 0);
    if (timedOut && task.isRunning) {
        [task terminate];
    }
    dispatch_semaphore_wait(readSem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.8 * NSEC_PER_SEC)));
    @try {
        [outPipe.fileHandleForReading closeFile];
    } @catch (NSException *ignored) {}
    if (timedOut || task.terminationStatus != 0 || data.length == 0) return nil;
    return [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
}

static NSString * _Nullable TJLoginShellWhich(NSString *cmdName) {
    static NSMutableDictionary<NSString *, id> *cache = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{ cache = [NSMutableDictionary dictionary]; });

    @synchronized (cache) {
        id cached = cache[cmdName];
        if (cached) return (cached == [NSNull null]) ? nil : (NSString *)cached;
    }

    NSString *shell = NSProcessInfo.processInfo.environment[@"SHELL"];
    if (shell.length == 0 || ![[NSFileManager defaultManager] isExecutableFileAtPath:shell]) {
        shell = @"/bin/zsh";
    }
    NSString *out = TJRunQuickCommand(shell, @[@"-lc", [NSString stringWithFormat:@"command -v %@ 2>/dev/null", cmdName]], 2.5);
    NSString *found = nil;
    if (out.length > 0) {
        NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
        for (NSString *raw in [out componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
            NSString *line = [raw stringByTrimmingCharactersInSet:ws];
            if ([line hasPrefix:@"/"] && [[NSFileManager defaultManager] isExecutableFileAtPath:line]) {
                found = line;
                break;
            }
        }
    }
    @synchronized (cache) {
        cache[cmdName] = found ?: [NSNull null];
    }
    return found;
}

static NSArray<NSString *> *TJMdfindAppBundles(NSString *appName) {
    static NSMutableDictionary<NSString *, NSArray<NSString *> *> *cache = nil;
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{ cache = [NSMutableDictionary dictionary]; });

    @synchronized (cache) {
        NSArray<NSString *> *cached = cache[appName];
        if (cached) return cached;
    }

    NSString *query = [NSString stringWithFormat:@"kMDItemFSName == '%@' && kMDItemContentType == 'com.apple.application-bundle'", appName];
    NSString *out = TJRunQuickCommand(@"/usr/bin/mdfind", @[query], 3.0);
    NSMutableArray<NSString *> *results = [NSMutableArray array];
    if (out.length > 0) {
        NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
        for (NSString *raw in [out componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
            NSString *line = [raw stringByTrimmingCharactersInSet:ws];
            if (line.length > 0 && [line hasSuffix:@".app"]) {
                [results addObject:line];
            }
        }
    }
    @synchronized (cache) {
        cache[appName] = results;
    }
    return results;
}

NSString * _Nullable TJFindCodexBinary(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *home = NSHomeDirectory();
    NSMutableArray<NSString *> *candidates = [NSMutableArray arrayWithArray:@[
        env[@"TOKEN_JUICER_CODEX_BIN"] ?: @"",
        env[@"CODEX_BIN"] ?: @"",
        TJReadConfigTomlString(@"codex_bin") ?: @"",
        @"/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex",
        [home stringByAppendingPathComponent:@"Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex"],
        @"/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
        @"/Applications/Codex.app/Contents/Resources/codex",
        [home stringByAppendingPathComponent:@"Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"],
        [home stringByAppendingPathComponent:@"Applications/Codex.app/Contents/Resources/codex"],
    ]];
    [candidates addObjectsFromArray:TJNodeManagerBins(@"codex")];
    NSString *fast = TJFirstExecutable(candidates);
    if (fast) return fast;

    NSString *shellHit = TJLoginShellWhich(@"codex");
    if (shellHit) return shellHit;

    NSMutableArray<NSString *> *spotCandidates = [NSMutableArray array];
    for (NSString *appName in @[@"Codex.app", @"ChatGPT.app"]) {
        for (NSString *bundle in TJMdfindAppBundles(appName)) {
            [spotCandidates addObject:[bundle stringByAppendingPathComponent:@"Contents/Resources/codex-cli/bin/codex"]];
            [spotCandidates addObject:[bundle stringByAppendingPathComponent:@"Contents/Resources/codex"]];
        }
    }
    return TJFirstExecutable(spotCandidates);
}

NSString * _Nullable TJFindAgyBinary(void) {
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSMutableArray<NSString *> *candidates = [NSMutableArray arrayWithArray:@[
        env[@"TOKEN_JUICER_AGY_BIN"] ?: @"",
        env[@"AGY_BIN"] ?: @"",
        TJReadConfigTomlString(@"agy_bin") ?: @"",
    ]];
    [candidates addObjectsFromArray:TJNodeManagerBins(@"agy")];
    NSString *fast = TJFirstExecutable(candidates);
    if (fast) return fast;

    return TJLoginShellWhich(@"agy");
}

NSString * _Nullable TJFindUvBinary(void) {
    NSString *fast = TJFirstExecutable(TJNodeManagerBins(@"uv"));
    if (fast) return fast;
    return TJLoginShellWhich(@"uv");
}

static NSDate * _Nullable TJParseDateHint(id _Nullable raw) {
    if (!raw || raw == [NSNull null]) return nil;
    if ([raw isKindOfClass:[NSNumber class]]) {
        double sec = [(NSNumber *)raw doubleValue];
        if (sec > 1e12) sec /= 1000.0;
        if (sec <= 86400.0) return nil;
        return [NSDate dateWithTimeIntervalSince1970:sec];
    }
    if ([raw isKindOfClass:[NSString class]]) {
        NSString *trimmed = [(NSString *)raw stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
        if (trimmed.length == 0) return nil;

        NSISO8601DateFormatter *isoFrac = [[NSISO8601DateFormatter alloc] init];
        isoFrac.formatOptions = NSISO8601DateFormatWithInternetDateTime | NSISO8601DateFormatWithFractionalSeconds;
        NSDate *d = [isoFrac dateFromString:trimmed];
        if (!d) {
            NSISO8601DateFormatter *iso = [[NSISO8601DateFormatter alloc] init];
            iso.formatOptions = NSISO8601DateFormatWithInternetDateTime;
            d = [iso dateFromString:trimmed];
        }
        if (d && d.timeIntervalSince1970 > 86400.0) {
            return d;
        }
    }
    return nil;
}

static NSNumber * _Nullable TJDoubleFrom(id _Nullable raw) {
    if (!raw || raw == [NSNull null]) return nil;
    if ([raw isKindOfClass:[NSNumber class]]) return (NSNumber *)raw;
    if ([raw isKindOfClass:[NSString class]]) {
        double val = [(NSString *)raw doubleValue];
        return @(val);
    }
    return nil;
}

static void TJTerminateTaskCleanly(NSTask *task) {
    if (task.isRunning) {
        [task terminate];
        NSDate *deadline = [NSDate dateWithTimeIntervalSinceNow:0.35];
        while (task.isRunning && [deadline timeIntervalSinceNow] > 0) {
            [NSThread sleepForTimeInterval:0.05];
        }
        if (task.isRunning) {
            kill(task.processIdentifier, SIGKILL);
        }
    }
}

static TJPoolQuota *TJParseCodexRPCJSON(NSDictionary *payload) {
    TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
    q.source = @"codex_rpc";

    NSDictionary *result = [payload[@"result"] isKindOfClass:[NSDictionary class]] ? payload[@"result"] : payload;
    NSDictionary *rl = [result[@"rateLimits"] isKindOfClass:[NSDictionary class]] ? result[@"rateLimits"] : result;
    NSDictionary *primary = [rl[@"primary"] isKindOfClass:[NSDictionary class]] ? rl[@"primary"] : @{};
    NSDictionary *secondary = [rl[@"secondary"] isKindOfClass:[NSDictionary class]] ? rl[@"secondary"] : @{};

    NSNumber *(^remPct)(NSDictionary *) = ^NSNumber *(NSDictionary *bucket) {
        NSNumber *used = TJDoubleFrom(bucket[@"usedPercent"] ?: bucket[@"used_percent"]);
        if (used) {
            double rem = MAX(0.0, MIN(100.0, 100.0 - used.doubleValue));
            return @(rem);
        }
        NSNumber *rem = TJDoubleFrom(bucket[@"remainingPercent"] ?: bucket[@"remaining_percent"]);
        if (rem) {
            return @(MAX(0.0, MIN(100.0, rem.doubleValue)));
        }
        return nil;
    };

    q.fiveHourRemainingPct = remPct(primary);
    q.weeklyRemainingPct = remPct(secondary);
    q.fiveHourResetAt = TJParseDateHint(primary[@"resetsAt"] ?: primary[@"resetAt"]);
    q.weeklyResetAt = TJParseDateHint(secondary[@"resetsAt"] ?: secondary[@"resetAt"]);
    if ([rl[@"planType"] isKindOfClass:[NSString class]]) {
        q.planNote = rl[@"planType"];
    }
    if (!q.fiveHourRemainingPct && !q.weeklyRemainingPct) {
        q.errorMessage = @"Codex 返回空配额数据";
    }
    return q;
}

TJPoolQuota *TJProbeCodexRPC(NSTimeInterval timeout) {
    NSString *binary = TJFindCodexBinary();
    if (!binary) {
        TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
        q.source = @"unavailable";
        q.errorMessage = @"未检测到 ChatGPT 桌面端或 codex CLI";
        return q;
    }

    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:binary];
    task.arguments = @[@"app-server"];
    task.environment = TJEnrichedEnvironment();

    NSPipe *stdinPipe = [NSPipe pipe];
    NSPipe *stdoutPipe = [NSPipe pipe];
    NSPipe *stderrPipe = [NSPipe pipe];
    task.standardInput = stdinPipe;
    task.standardOutput = stdoutPipe;
    task.standardError = stderrPipe;

    NSError *launchErr = nil;
    if (![task launchAndReturnError:&launchErr]) {
        TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
        q.source = @"unavailable";
        q.errorMessage = [NSString stringWithFormat:@"启动 codex 失败: %@", launchErr.localizedDescription ?: @""];
        return q;
    }

    void (^sendJSON)(NSDictionary *) = ^(NSDictionary *obj) {
        NSData *json = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
        if (!json) return;
        NSMutableData *line = [NSMutableData dataWithData:json];
        const uint8_t nl = '\n';
        [line appendBytes:&nl length:1];
        @try {
            [stdinPipe.fileHandleForWriting writeData:line];
        } @catch (NSException *ignored) {
        }
    };

    dispatch_semaphore_t sem = dispatch_semaphore_create(0);
    __block TJPoolQuota *parsedResult = nil;
    __block BOOL sentRateLimits = NO;

    dispatch_queue_t readerQ = dispatch_queue_create("com.tokenjuicer.codex.rpc.reader", DISPATCH_QUEUE_SERIAL);
    dispatch_async(readerQ, ^{
        NSFileHandle *handle = stdoutPipe.fileHandleForReading;
        NSMutableData *buffer = [NSMutableData data];
        NSData *nlData = [NSData dataWithBytes:"\n" length:1];

        while (YES) {
            NSData *chunk = nil;
            @try {
                chunk = handle.availableData;
            } @catch (NSException *ignored) {
                break;
            }
            if (!chunk || chunk.length == 0) break;
            [buffer appendData:chunk];

            while (YES) {
                NSRange r = [buffer rangeOfData:nlData options:0 range:NSMakeRange(0, buffer.length)];
                if (r.location == NSNotFound) break;

                NSData *lineData = [buffer subdataWithRange:NSMakeRange(0, r.location)];
                [buffer replaceBytesInRange:NSMakeRange(0, r.location + 1) withBytes:NULL length:0];
                if (lineData.length == 0) continue;

                id obj = [NSJSONSerialization JSONObjectWithData:lineData options:0 error:nil];
                if (![obj isKindOfClass:[NSDictionary class]]) continue;
                NSDictionary *msg = (NSDictionary *)obj;
                id msgId = msg[@"id"];
                if ([msgId isKindOfClass:[NSNumber class]]) {
                    NSInteger num = [(NSNumber *)msgId integerValue];
                    if (num == 1 && !sentRateLimits) {
                        sentRateLimits = YES;
                        sendJSON(@{@"jsonrpc": @"2.0", @"method": @"initialized", @"params": @{}});
                        sendJSON(@{@"jsonrpc": @"2.0", @"id": @2, @"method": @"account/rateLimits/read", @"params": @{}});
                    } else if (num == 2) {
                        parsedResult = TJParseCodexRPCJSON(msg);
                        dispatch_semaphore_signal(sem);
                        return;
                    }
                }
            }
        }
        dispatch_semaphore_signal(sem);
    });

    sendJSON(@{
        @"jsonrpc": @"2.0",
        @"id": @1,
        @"method": @"initialize",
        @"params": @{
            @"clientInfo": @{@"name": @"token-juicer-bar", @"version": @"0.1.0"},
            @"capabilities": @{},
        },
    });

    dispatch_time_t waitUntil = dispatch_time(DISPATCH_TIME_NOW, (int64_t)(timeout * NSEC_PER_SEC));
    dispatch_semaphore_wait(sem, waitUntil);

    @try {
        [stdinPipe.fileHandleForWriting closeFile];
    } @catch (NSException *ignored) {
    }
    TJTerminateTaskCleanly(task);
    @try {
        [stdoutPipe.fileHandleForReading closeFile];
        [stderrPipe.fileHandleForReading closeFile];
    } @catch (NSException *ignored) {
    }

    if (parsedResult) {
        return parsedResult;
    }
    TJPoolQuota *fallback = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
    fallback.source = @"codex_rpc";
    fallback.errorMessage = @"读取 Codex 水位超时或未登录";
    return fallback;
}

static NSArray<TJPoolQuota *> *TJParseAgyUsageData(NSData *data) {
    id rootObj = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    if (![rootObj isKindOfClass:[NSDictionary class]]) {
        TJPoolQuota *g = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        g.source = @"agy_cli";
        g.errorMessage = @"agy usage --json 解析失败";
        TJPoolQuota *p = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p.source = @"agy_cli";
        p.errorMessage = g.errorMessage;
        return @[g, p];
    }
    NSDictionary *root = (NSDictionary *)rootObj;
    NSDictionary *cmd = [root[@"command"] isKindOfClass:[NSDictionary class]] ? root[@"command"] : nil;
    NSDictionary *cmdData = [cmd[@"data"] isKindOfClass:[NSDictionary class]] ? cmd[@"data"] : nil;
    NSArray *groups = [cmdData[@"groups"] isKindOfClass:[NSArray class]] ? cmdData[@"groups"] : nil;
    if (!groups) {
        TJPoolQuota *g = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        g.source = @"agy_cli";
        g.errorMessage = @"agy usage 缺少 groups 字段";
        TJPoolQuota *p = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p.source = @"agy_cli";
        p.errorMessage = g.errorMessage;
        return @[g, p];
    }

    NSMutableDictionary<NSString *, TJPoolQuota *> *byId = [NSMutableDictionary dictionary];

    for (id item in groups) {
        if (![item isKindOfClass:[NSDictionary class]]) continue;
        NSDictionary *grp = (NSDictionary *)item;
        NSString *name = [grp[@"name"] isKindOfClass:[NSString class]]
            ? [(NSString *)grp[@"name"] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]]
            : @"";
        NSArray *buckets = [grp[@"buckets"] isKindOfClass:[NSArray class]] ? grp[@"buckets"] : nil;
        if (name.length == 0 || !buckets) continue;

        NSNumber *fiveRem = nil;
        NSDate *fiveReset = nil;
        NSNumber *weekRem = nil;
        NSDate *weekReset = nil;
        BOOL has3P = NO;

        for (id bObj in buckets) {
            if (![bObj isKindOfClass:[NSDictionary class]]) continue;
            NSDictionary *b = (NSDictionary *)bObj;
            NSString *bid = [b[@"id"] isKindOfClass:[NSString class]] ? [(NSString *)b[@"id"] lowercaseString] : @"";
            if ([bid hasPrefix:@"3p"]) has3P = YES;
            NSString *win = [b[@"window"] isKindOfClass:[NSString class]] ? [(NSString *)b[@"window"] lowercaseString] : @"";
            NSNumber *frac = TJDoubleFrom(b[@"remaining_fraction"]);
            if (!frac) continue;
            double pct = MAX(0.0, MIN(100.0, frac.doubleValue * 100.0));
            NSDate *reset = TJParseDateHint(b[@"reset_time"]);
            if ([win isEqualToString:@"5h"]) {
                fiveRem = @(pct);
                fiveReset = reset;
            } else if ([win isEqualToString:@"weekly"]) {
                weekRem = @(pct);
                weekReset = reset;
            }
        }

        NSString *lname = name.lowercaseString;
        NSString *poolId = nil;
        if ([lname containsString:@"gemini"]) {
            poolId = @"antigravity_gemini";
        } else if ([lname containsString:@"claude"] || [lname containsString:@"gpt"] || has3P) {
            poolId = @"antigravity_3p";
        } else {
            continue;
        }

        TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:poolId];
        q.source = @"agy_cli";
        q.fiveHourRemainingPct = fiveRem;
        q.fiveHourResetAt = fiveReset;
        q.weeklyRemainingPct = weekRem;
        q.weeklyResetAt = weekReset;
        q.planNote = name;
        byId[poolId] = q;
    }

    TJPoolQuota *gem = byId[@"antigravity_gemini"];
    if (!gem) {
        gem = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        gem.source = @"agy_cli";
        gem.errorMessage = @"未返回 Gemini 额度组";
    }
    TJPoolQuota *p3 = byId[@"antigravity_3p"];
    if (!p3) {
        p3 = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p3.source = @"agy_cli";
        p3.errorMessage = @"未返回 Claude/GPT 额度组";
    }
    return @[gem, p3];
}

NSArray<TJPoolQuota *> *TJProbeAgyCLI(NSTimeInterval timeout) {
    NSString *binary = TJFindAgyBinary();
    if (!binary) {
        NSString *msg = @"未检测到 agy CLI（brew install --cask antigravity-cli）";
        TJPoolQuota *g = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        g.source = @"unavailable";
        g.errorMessage = msg;
        TJPoolQuota *p = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p.source = @"unavailable";
        p.errorMessage = msg;
        return @[g, p];
    }

    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:binary];
    task.arguments = @[@"usage", @"--json"];
    task.environment = TJEnrichedEnvironment();

    NSPipe *stdoutPipe = [NSPipe pipe];
    NSPipe *stderrPipe = [NSPipe pipe];
    task.standardOutput = stdoutPipe;
    task.standardError = stderrPipe;

    NSError *launchErr = nil;
    if (![task launchAndReturnError:&launchErr]) {
        NSString *msg = [NSString stringWithFormat:@"启动 agy 失败: %@", launchErr.localizedDescription ?: @""];
        TJPoolQuota *g = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        g.source = @"unavailable";
        g.errorMessage = msg;
        TJPoolQuota *p = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p.source = @"unavailable";
        p.errorMessage = msg;
        return @[g, p];
    }

    __block NSData *outData = [NSData data];
    dispatch_semaphore_t readSem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        @try {
            outData = [stdoutPipe.fileHandleForReading readDataToEndOfFile];
        } @catch (NSException *ignored) {
        }
        dispatch_semaphore_signal(readSem);
    });

    dispatch_semaphore_t waitSem = dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        [task waitUntilExit];
        dispatch_semaphore_signal(waitSem);
    });

    dispatch_time_t waitUntil = dispatch_time(DISPATCH_TIME_NOW, (int64_t)(timeout * NSEC_PER_SEC));
    BOOL timedOut = (dispatch_semaphore_wait(waitSem, waitUntil) != 0);
    if (timedOut) {
        TJTerminateTaskCleanly(task);
    }
    dispatch_semaphore_wait(readSem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2.0 * NSEC_PER_SEC)));

    @try {
        [stdoutPipe.fileHandleForReading closeFile];
        [stderrPipe.fileHandleForReading closeFile];
    } @catch (NSException *ignored) {
    }

    if (timedOut || task.terminationStatus != 0) {
        NSString *msg = timedOut
            ? @"agy usage 查询超时"
            : [NSString stringWithFormat:@"agy usage 执行失败 (code %d)", task.terminationStatus];
        TJPoolQuota *g = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
        g.source = @"agy_cli";
        g.errorMessage = msg;
        TJPoolQuota *p = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
        p.source = @"agy_cli";
        p.errorMessage = msg;
        return @[g, p];
    }

    return TJParseAgyUsageData(outData);
}

NSArray<TJPoolQuota *> *TJProbeAllPools(void) {
    dispatch_group_t group = dispatch_group_create();
    __block TJPoolQuota *codexQ = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
    __block NSArray<TJPoolQuota *> *agyQs = @[
        [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"],
        [TJPoolQuota placeholderForPoolId:@"antigravity_3p"],
    ];

    dispatch_group_enter(group);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        codexQ = TJProbeCodexRPC(10.0);
        dispatch_group_leave(group);
    });

    dispatch_group_enter(group);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        agyQs = TJProbeAgyCLI(18.0);
        dispatch_group_leave(group);
    });

    dispatch_group_wait(group, DISPATCH_TIME_FOREVER);

    TJPoolQuota *gemQ = agyQs.count > 0 ? agyQs[0] : [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
    TJPoolQuota *p3Q = agyQs.count > 1 ? agyQs[1] : [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
    return @[codexQ, gemQ, p3Q];
}

NSArray<TJWatchSummary *> *TJLoadActiveWatches(void) {
    NSString *dbPath = [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer/juicer.db"];
    if (![[NSFileManager defaultManager] fileExistsAtPath:dbPath]) {
        return @[];
    }
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(dbPath.UTF8String, &db, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK) {
        if (db) sqlite3_close(db);
        return @[];
    }
    const char *sql =
        "SELECT watch_id, pool_id, session_title, status, wait_until, resume_count, max_resumes "
        "FROM session_watches WHERE status IN ('waiting_reset', 'running') "
        "ORDER BY updated_at DESC LIMIT 3";
    sqlite3_stmt *stmt = NULL;
    NSMutableArray<TJWatchSummary *> *items = [NSMutableArray array];
    if (sqlite3_prepare_v2(db, sql, -1, &stmt, NULL) == SQLITE_OK) {
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            TJWatchSummary *w = [[TJWatchSummary alloc] init];
            const unsigned char *c0 = sqlite3_column_text(stmt, 0);
            const unsigned char *c1 = sqlite3_column_text(stmt, 1);
            const unsigned char *c2 = sqlite3_column_text(stmt, 2);
            const unsigned char *c3 = sqlite3_column_text(stmt, 3);
            const unsigned char *c4 = sqlite3_column_text(stmt, 4);
            w.watchId = c0 ? [NSString stringWithUTF8String:(const char *)c0] : @"";
            w.poolId = c1 ? [NSString stringWithUTF8String:(const char *)c1] : @"";
            w.sessionTitle = c2 ? [NSString stringWithUTF8String:(const char *)c2] : @"";
            w.status = c3 ? [NSString stringWithUTF8String:(const char *)c3] : @"waiting_reset";
            w.waitUntil = c4 ? TJParseDateHint([NSString stringWithUTF8String:(const char *)c4]) : nil;
            w.resumeCount = sqlite3_column_int(stmt, 5);
            w.maxResumes = sqlite3_column_int(stmt, 6);
            [items addObject:w];
        }
        sqlite3_finalize(stmt);
    }
    sqlite3_close(db);
    return items;
}
