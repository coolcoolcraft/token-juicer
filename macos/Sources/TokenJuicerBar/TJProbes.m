#import "TJProbes.h"
#import <signal.h>
#import <sqlite3.h>

NSDictionary<NSString *, NSString *> *TJEnrichedEnvironment(void) {
    NSMutableDictionary<NSString *, NSString *> *env =
        [NSMutableDictionary dictionaryWithDictionary:NSProcessInfo.processInfo.environment];
    // Strip stale PyInstaller _MEI / Python env vars (e.g. inherited after self-update)
    // so bundled `Contents/Helpers/juicer` always unpacks cleanly.
    for (NSString *key in [env.allKeys copy]) {
        if ([key hasPrefix:@"_PYI_"] ||
            [key hasPrefix:@"_MEIPASS"] ||
            [key isEqualToString:@"PYTHONHOME"] ||
            [key isEqualToString:@"PYTHONPATH"] ||
            [key isEqualToString:@"DYLD_LIBRARY_PATH"] ||
            [key isEqualToString:@"DYLD_FALLBACK_LIBRARY_PATH"]) {
            [env removeObjectForKey:key];
        }
    }
    env[@"PYINSTALLER_RESET_ENVIRONMENT"] = @"1";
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

@interface TJLoopbackTrustDelegate : NSObject <NSURLSessionDelegate>
@end

@implementation TJLoopbackTrustDelegate
- (void)URLSession:(NSURLSession *)session
didReceiveChallenge:(NSURLAuthenticationChallenge *)challenge
  completionHandler:(void (^)(NSURLSessionAuthChallengeDisposition, NSURLCredential * _Nullable))completionHandler {
    if ([challenge.protectionSpace.authenticationMethod isEqualToString:NSURLAuthenticationMethodServerTrust] &&
        ([challenge.protectionSpace.host isEqualToString:@"127.0.0.1"] ||
         [challenge.protectionSpace.host isEqualToString:@"localhost"]) &&
        challenge.protectionSpace.serverTrust != NULL) {
        completionHandler(NSURLSessionAuthChallengeUseCredential,
                          [NSURLCredential credentialForTrust:challenge.protectionSpace.serverTrust]);
        return;
    }
    completionHandler(NSURLSessionAuthChallengePerformDefaultHandling, nil);
}
@end

static NSDictionary * _Nullable TJPostAntigravityLocalRPC(
    NSInteger port,
    NSString *method,
    NSDictionary *payload,
    NSString * _Nullable csrfToken,
    NSTimeInterval timeout
) {
    NSData *body = [NSJSONSerialization dataWithJSONObject:payload options:0 error:nil];
    if (!body) return nil;

    NSURLSessionConfiguration *cfg = [NSURLSessionConfiguration ephemeralSessionConfiguration];
    cfg.timeoutIntervalForRequest = timeout;
    cfg.timeoutIntervalForResource = timeout;
    cfg.connectionProxyDictionary = @{};
    TJLoopbackTrustDelegate *delegate = [[TJLoopbackTrustDelegate alloc] init];
    NSURLSession *session = [NSURLSession sessionWithConfiguration:cfg delegate:delegate delegateQueue:nil];

    NSDictionary *result = nil;
    for (NSString *scheme in @[@"https", @"http"]) {
        NSString *urlStr = [NSString stringWithFormat:@"%@://127.0.0.1:%ld/exa.language_server_pb.LanguageServerService/%@",
                            scheme, (long)port, method];
        NSMutableURLRequest *req = [NSMutableURLRequest requestWithURL:[NSURL URLWithString:urlStr]];
        req.HTTPMethod = @"POST";
        req.HTTPBody = body;
        [req setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
        [req setValue:@"1" forHTTPHeaderField:@"Connect-Protocol-Version"];
        if (csrfToken.length > 0) {
            [req setValue:csrfToken forHTTPHeaderField:@"X-Codeium-Csrf-Token"];
        }

        __block NSData *respData = nil;
        __block NSInteger statusCode = 0;
        dispatch_semaphore_t sem = dispatch_semaphore_create(0);
        [[session dataTaskWithRequest:req completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
            if (!error && [response isKindOfClass:[NSHTTPURLResponse class]]) {
                statusCode = [(NSHTTPURLResponse *)response statusCode];
                respData = data;
            }
            dispatch_semaphore_signal(sem);
        }] resume];
        dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, (int64_t)((timeout + 0.5) * NSEC_PER_SEC)));

        if (statusCode == 200 && respData.length > 0) {
            id obj = [NSJSONSerialization JSONObjectWithData:respData options:0 error:nil];
            if ([obj isKindOfClass:[NSDictionary class]]) {
                result = (NSDictionary *)obj;
                break;
            }
        }
    }
    [session invalidateAndCancel];
    return result;
}

static NSArray<TJPoolQuota *> * _Nullable TJParseLocalQuotaSummary(NSDictionary *root) {
    NSDictionary *inner = root;
    for (NSString *wrapKey in @[@"response", @"result", @"summary"]) {
        if ([root[wrapKey] isKindOfClass:[NSDictionary class]]) {
            inner = root[wrapKey];
            break;
        }
    }
    NSArray *groups = [inner[@"groups"] isKindOfClass:[NSArray class]] ? inner[@"groups"] : nil;
    if (!groups && [inner[@"quotaGroups"] isKindOfClass:[NSArray class]]) groups = inner[@"quotaGroups"];
    if (!groups && [inner[@"quota_groups"] isKindOfClass:[NSArray class]]) groups = inner[@"quota_groups"];
    if (!groups && [root[@"groups"] isKindOfClass:[NSArray class]]) groups = root[@"groups"];
    if (!groups || groups.count == 0) return nil;

    NSMutableDictionary<NSString *, TJPoolQuota *> *byId = [NSMutableDictionary dictionary];
    for (id item in groups) {
        if (![item isKindOfClass:[NSDictionary class]]) continue;
        NSDictionary *grp = (NSDictionary *)item;
        NSString *name = [grp[@"displayName"] isKindOfClass:[NSString class]] ? grp[@"displayName"] :
            ([grp[@"name"] isKindOfClass:[NSString class]] ? grp[@"name"] : @"");
        NSArray *buckets = [grp[@"buckets"] isKindOfClass:[NSArray class]] ? grp[@"buckets"] : nil;
        if (!buckets || buckets.count == 0) continue;

        NSNumber *fiveRem = nil;
        NSDate *fiveReset = nil;
        NSNumber *weekRem = nil;
        NSDate *weekReset = nil;
        BOOL has3P = NO;
        BOOL hasGemini = NO;

        for (id bObj in buckets) {
            if (![bObj isKindOfClass:[NSDictionary class]]) continue;
            NSDictionary *b = (NSDictionary *)bObj;
            NSString *bid = [(b[@"bucketId"] ?: b[@"bucket_id"] ?: b[@"id"] ?: @"") description].lowercaseString;
            if ([bid hasPrefix:@"3p"] || [bid containsString:@"claude"] || [bid containsString:@"gpt"]) has3P = YES;
            if ([bid containsString:@"gemini"]) hasGemini = YES;
            NSString *win = [(b[@"window"] ?: b[@"windowType"] ?: bid) description].lowercaseString;
            NSNumber *frac = TJDoubleFrom(b[@"remainingFraction"] ?: b[@"remaining_fraction"]);
            if (!frac) continue;
            double pct = MAX(0.0, MIN(100.0, frac.doubleValue * 100.0));
            NSDate *reset = TJParseDateHint(b[@"resetTime"] ?: b[@"reset_time"]);
            if ([win containsString:@"5h"] || [win containsString:@"five"] || [win containsString:@"session"]) {
                fiveRem = @(pct);
                fiveReset = reset;
            } else if ([win containsString:@"week"] || [win containsString:@"7d"]) {
                weekRem = @(pct);
                weekReset = reset;
            }
        }

        NSString *lname = name.lowercaseString;
        NSString *poolId = nil;
        if ([lname containsString:@"gemini"] || (lname.length == 0 && hasGemini)) {
            poolId = @"antigravity_gemini";
        } else if ([lname containsString:@"claude"] || [lname containsString:@"gpt"] || has3P) {
            poolId = @"antigravity_3p";
        } else {
            continue;
        }

        TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:poolId];
        q.source = @"antigravity_local";
        q.fiveHourRemainingPct = fiveRem;
        q.fiveHourResetAt = fiveReset;
        q.weeklyRemainingPct = weekRem;
        q.weeklyResetAt = weekReset;
        q.planNote = name.length > 0 ? name : poolId;
        byId[poolId] = q;
    }

    if (byId.count == 0) return nil;
    TJPoolQuota *gem = byId[@"antigravity_gemini"] ?: [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
    TJPoolQuota *p3 = byId[@"antigravity_3p"] ?: [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
    return @[gem, p3];
}

static NSArray<TJPoolQuota *> * _Nullable TJParseLocalUserStatus(NSDictionary *root) {
    NSDictionary *us = [root[@"userStatus"] isKindOfClass:[NSDictionary class]] ? root[@"userStatus"] : root;
    NSDictionary *cascade = [us[@"cascadeModelConfigData"] isKindOfClass:[NSDictionary class]] ? us[@"cascadeModelConfigData"] : nil;
    NSArray *configs = [cascade[@"clientModelConfigs"] isKindOfClass:[NSArray class]] ? cascade[@"clientModelConfigs"] : nil;
    if (!configs || configs.count == 0) return nil;

    NSNumber *gemMin = nil;
    NSDate *gemReset = nil;
    NSNumber *p3Min = nil;
    NSDate *p3Reset = nil;

    for (id item in configs) {
        if (![item isKindOfClass:[NSDictionary class]]) continue;
        NSDictionary *cfg = (NSDictionary *)item;
        NSString *label = [cfg[@"label"] isKindOfClass:[NSString class]] ? cfg[@"label"] : @"";
        NSDictionary *quota = [cfg[@"quotaInfo"] isKindOfClass:[NSDictionary class]] ? cfg[@"quotaInfo"] : nil;
        if (!quota) continue;
        NSNumber *frac = TJDoubleFrom(quota[@"remainingFraction"] ?: quota[@"remaining_fraction"]);
        if (!frac) continue;
        double pct = MAX(0.0, MIN(100.0, frac.doubleValue * 100.0));
        NSDate *reset = TJParseDateHint(quota[@"resetTime"] ?: quota[@"reset_time"]);
        NSString *low = label.lowercaseString;
        if ([low containsString:@"gemini"]) {
            if (!gemMin || pct < gemMin.doubleValue) gemMin = @(pct);
            if (reset && (!gemReset || [reset compare:gemReset] == NSOrderedAscending)) gemReset = reset;
        } else if ([low containsString:@"claude"] || [low containsString:@"gpt"]) {
            if (!p3Min || pct < p3Min.doubleValue) p3Min = @(pct);
            if (reset && (!p3Reset || [reset compare:p3Reset] == NSOrderedAscending)) p3Reset = reset;
        }
    }

    if (!gemMin && !p3Min) return nil;
    TJPoolQuota *gem = [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
    if (gemMin) {
        gem.source = @"antigravity_local";
        gem.fiveHourRemainingPct = gemMin;
        gem.fiveHourResetAt = gemReset;
    }
    TJPoolQuota *p3 = [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
    if (p3Min) {
        p3.source = @"antigravity_local";
        p3.fiveHourRemainingPct = p3Min;
        p3.fiveHourResetAt = p3Reset;
    }
    return @[gem, p3];
}

static NSArray<TJPoolQuota *> * _Nullable TJProbeAntigravityLocal(NSTimeInterval timeout) {
    NSDictionary *statusPayload = @{@"metadata": @{@"ideName": @"antigravity", @"extensionName": @"antigravity", @"locale": @"en"}};
    NSArray<TJPoolQuota *> *bestFallback = nil;

    // Phase 1: Antigravity 2.34+ / 2.35+ Hub discovery files (~/.gemini/antigravity/daemon/hub_*.json)
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *daemonDir = [NSHomeDirectory() stringByAppendingPathComponent:@".gemini/antigravity/daemon"];
    NSArray<NSString *> *entries = [fm contentsOfDirectoryAtPath:daemonDir error:nil];
    if (entries.count > 0) {
        NSMutableArray<NSDictionary *> *hubFiles = [NSMutableArray array];
        for (NSString *name in entries) {
            NSString *low = name.lowercaseString;
            if ([low hasPrefix:@"hub_"] && [low hasSuffix:@".json"]) {
                NSString *full = [daemonDir stringByAppendingPathComponent:name];
                NSDictionary *attrs = [fm attributesOfItemAtPath:full error:nil];
                NSDate *mtime = attrs[NSFileModificationDate] ?: [NSDate distantPast];
                [hubFiles addObject:@{@"path": full, @"mtime": mtime}];
            }
        }
        [hubFiles sortUsingComparator:^NSComparisonResult(NSDictionary *a, NSDictionary *b) {
            return [b[@"mtime"] compare:a[@"mtime"]];
        }];
        for (NSDictionary *item in hubFiles) {
            NSData *raw = [NSData dataWithContentsOfFile:item[@"path"]];
            if (raw.length == 0) continue;
            id obj = [NSJSONSerialization JSONObjectWithData:raw options:0 error:nil];
            if (![obj isKindOfClass:[NSDictionary class]]) continue;
            NSDictionary *hub = (NSDictionary *)obj;
            pid_t pid = (pid_t)[(hub[@"pid"] ?: @0) integerValue];
            if (pid > 0 && kill(pid, 0) != 0 && errno != EPERM) {
                continue;
            }
            NSString *csrf = [hub[@"csrfToken"] isKindOfClass:[NSString class]] ? hub[@"csrfToken"] :
                ([hub[@"csrf_token"] isKindOfClass:[NSString class]] ? hub[@"csrf_token"] : nil);
            NSMutableArray<NSNumber *> *ports = [NSMutableArray array];
            for (NSString *key in @[@"httpsPort", @"https_port", @"httpPort", @"http_port"]) {
                NSInteger p = [(hub[key] ?: @0) integerValue];
                if (p >= 1024 && p <= 65535 && ![ports containsObject:@(p)]) {
                    [ports addObject:@(p)];
                }
            }
            for (NSNumber *pNum in ports) {
                NSDictionary *summary = TJPostAntigravityLocalRPC(pNum.integerValue, @"RetrieveUserQuotaSummary", @{}, csrf, timeout);
                if (summary) {
                    NSArray<TJPoolQuota *> *parsed = TJParseLocalQuotaSummary(summary);
                    if (parsed) return parsed;
                }
                NSDictionary *status = TJPostAntigravityLocalRPC(pNum.integerValue, @"GetUserStatus", statusPayload, csrf, timeout);
                if (status && !bestFallback) {
                    bestFallback = TJParseLocalUserStatus(status);
                }
            }
        }
    }

    // Phase 2: Legacy process cmdline (--csrf_token) + macOS ANTIGRAVITY_SERVER_CSRF_TOKEN env fallback
    NSString *psOut = TJRunQuickCommand(@"/bin/ps", @[@"-ax", @"-o", @"pid=,command="], 2.5);
    if (psOut.length == 0) return bestFallback;

    NSRegularExpression *csrfRe = [NSRegularExpression regularExpressionWithPattern:@"--csrf_token(?:=|\\s+)([^\\s\"']+)" options:0 error:nil];
    NSRegularExpression *envCsrfRe = [NSRegularExpression regularExpressionWithPattern:@"\\bANTIGRAVITY_SERVER_CSRF_TOKEN=([^\\s]+)" options:0 error:nil];
    NSRegularExpression *portRe = [NSRegularExpression regularExpressionWithPattern:@"(?:127\\.0\\.0\\.1|\\[::1\\]|localhost|\\*):(\\d+)\\s*\\(LISTEN\\)" options:0 error:nil];
    NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];

    for (NSString *rawLine in [psOut componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
        NSString *line = [rawLine stringByTrimmingCharactersInSet:ws];
        NSString *low = line.lowercaseString;
        if (![low containsString:@"language_server"]) continue;
        if (![low containsString:@"antigravity"]) continue;

        NSRange sp = [line rangeOfCharacterFromSet:[NSCharacterSet whitespaceCharacterSet]];
        if (sp.location == NSNotFound) continue;
        NSString *pidStr = [line substringToIndex:sp.location];
        if (pidStr.integerValue <= 0) continue;

        NSString *csrf = nil;
        NSTextCheckingResult *cm = [csrfRe firstMatchInString:line options:0 range:NSMakeRange(0, line.length)];
        if (cm && cm.numberOfRanges > 1) {
            csrf = [line substringWithRange:[cm rangeAtIndex:1]];
        }
        if (csrf.length == 0) {
            NSString *envOut = TJRunQuickCommand(@"/bin/ps", @[@"eww", @"-p", pidStr, @"-o", @"command="], 2.0);
            if (envOut.length > 0) {
                NSTextCheckingResult *em = [envCsrfRe firstMatchInString:envOut options:0 range:NSMakeRange(0, envOut.length)];
                if (em && em.numberOfRanges > 1) {
                    csrf = [envOut substringWithRange:[em rangeAtIndex:1]];
                }
            }
        }

        NSString *lsofOut = TJRunQuickCommand(@"/usr/sbin/lsof", @[@"-nP", @"-a", @"-p", pidStr, @"-iTCP", @"-sTCP:LISTEN"], 2.5);
        if (lsofOut.length == 0) continue;

        NSMutableArray<NSNumber *> *ports = [NSMutableArray array];
        for (NSTextCheckingResult *pm in [portRe matchesInString:lsofOut options:0 range:NSMakeRange(0, lsofOut.length)]) {
            if (pm.numberOfRanges > 1) {
                NSInteger p = [[lsofOut substringWithRange:[pm rangeAtIndex:1]] integerValue];
                if (p >= 1024 && p <= 65535 && ![ports containsObject:@(p)]) {
                    [ports addObject:@(p)];
                }
            }
        }

        for (NSNumber *pNum in ports) {
            NSDictionary *summary = TJPostAntigravityLocalRPC(pNum.integerValue, @"RetrieveUserQuotaSummary", @{}, csrf, timeout);
            if (summary) {
                NSArray<TJPoolQuota *> *parsed = TJParseLocalQuotaSummary(summary);
                if (parsed) return parsed;
            }
            NSDictionary *status = TJPostAntigravityLocalRPC(pNum.integerValue, @"GetUserStatus", statusPayload, csrf, timeout);
            if (status && !bestFallback) {
                bestFallback = TJParseLocalUserStatus(status);
            }
        }
    }
    return bestFallback;
}

NSArray<NSString *> *TJLoadVisiblePoolIds(void) {
    NSArray<NSString *> *allIds = @[@"codex_5h", @"antigravity_gemini", @"antigravity_3p"];
    NSDictionary *env = NSProcessInfo.processInfo.environment;
    NSString *homeDir = env[@"TOKEN_JUICER_HOME"];
    NSString *cfgPath = (homeDir.length > 0)
        ? [[homeDir stringByExpandingTildeInPath] stringByAppendingPathComponent:@"config.toml"]
        : [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer/config.toml"];
    NSString *content = [NSString stringWithContentsOfFile:cfgPath encoding:NSUTF8StringEncoding error:nil];
    if (content.length == 0) return allIds;

    NSCharacterSet *ws = [NSCharacterSet whitespaceAndNewlineCharacterSet];
    for (NSString *rawLine in [content componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
        NSString *line = [rawLine stringByTrimmingCharactersInSet:ws];
        if (line.length == 0 || [line hasPrefix:@"#"] || [line hasPrefix:@"["]) continue;
        NSRange eq = [line rangeOfString:@"="];
        if (eq.location == NSNotFound) continue;
        NSString *k = [[line substringToIndex:eq.location] stringByTrimmingCharactersInSet:ws];
        if (![k isEqualToString:@"visible_pools"]) continue;
        NSString *val = [[line substringFromIndex:eq.location + 1] stringByTrimmingCharactersInSet:ws];
        if (![val hasPrefix:@"["]) return allIds;
        NSRegularExpression *re = [NSRegularExpression regularExpressionWithPattern:@"\"([^\"]+)\"|'([^']+)'" options:0 error:nil];
        NSMutableSet<NSString *> *wanted = [NSMutableSet set];
        for (NSTextCheckingResult *m in [re matchesInString:val options:0 range:NSMakeRange(0, val.length)]) {
            NSRange r1 = [m rangeAtIndex:1];
            NSRange r2 = [m rangeAtIndex:2];
            NSString *token = nil;
            if (r1.location != NSNotFound) token = [val substringWithRange:r1];
            else if (r2.location != NSNotFound) token = [val substringWithRange:r2];
            if (token.length > 0) [wanted addObject:token];
        }
        NSMutableArray<NSString *> *filtered = [NSMutableArray array];
        for (NSString *pid in allIds) {
            if ([wanted containsObject:pid]) [filtered addObject:pid];
        }
        return filtered.count > 0 ? filtered : allIds;
    }
    return allIds;
}

static NSString * _Nullable TJFindStandaloneJuicerBinary(void) {
    NSString *bundleHelper = [NSBundle.mainBundle.bundlePath stringByAppendingPathComponent:@"Contents/Helpers/juicer"];
    NSString *home = NSHomeDirectory();
    return TJFirstExecutable(@[
        bundleHelper ?: @"",
        [home stringByAppendingPathComponent:@".local/bin/juicer"],
        @"/opt/homebrew/bin/juicer",
        @"/usr/local/bin/juicer",
    ]);
}

static NSArray<TJPoolQuota *> * _Nullable TJProbeAllPoolsViaJuicerCLI(NSTimeInterval timeout) {
    NSString *juicerBin = TJFindStandaloneJuicerBinary();
    if (!juicerBin) return nil;

    NSTask *task = [[NSTask alloc] init];
    task.executableURL = [NSURL fileURLWithPath:juicerBin];
    task.arguments = @[@"status", @"--probe", @"--json"];
    task.environment = TJEnrichedEnvironment();

    NSPipe *stdoutPipe = [NSPipe pipe];
    NSPipe *stderrPipe = [NSPipe pipe];
    task.standardOutput = stdoutPipe;
    task.standardError = stderrPipe;

    if (![task launchAndReturnError:nil]) {
        return nil;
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

    if (timedOut || task.terminationStatus != 0 || outData.length == 0) {
        return nil;
    }

    id rootObj = [NSJSONSerialization JSONObjectWithData:outData options:0 error:nil];
    if (![rootObj isKindOfClass:[NSDictionary class]]) return nil;
    NSDictionary *root = (NSDictionary *)rootObj;
    NSArray *pools = [root[@"pools"] isKindOfClass:[NSArray class]] ? root[@"pools"] : nil;
    if (!pools || pools.count == 0) return nil;

    NSMutableDictionary<NSString *, TJPoolQuota *> *byId = [NSMutableDictionary dictionary];
    NSMutableArray<NSString *> *fallbackOrder = [NSMutableArray array];
    BOOL hasValidValue = NO;

    for (id item in pools) {
        if (![item isKindOfClass:[NSDictionary class]]) continue;
        NSDictionary *p = (NSDictionary *)item;
        NSString *poolId = [p[@"pool_id"] isKindOfClass:[NSString class]] ? p[@"pool_id"] : nil;
        if (poolId.length == 0) continue;

        TJPoolQuota *q = [TJPoolQuota placeholderForPoolId:poolId];
        BOOL isKnownPool = ([poolId isEqualToString:@"codex_5h"] ||
                            [poolId isEqualToString:@"antigravity_gemini"] ||
                            [poolId isEqualToString:@"antigravity_3p"]);
        if (!isKnownPool && [p[@"display_name"] isKindOfClass:[NSString class]]) {
            NSString *disp = [(NSString *)p[@"display_name"] componentsSeparatedByString:@" ("].firstObject;
            if (disp.length > 0) {
                q.displayName = disp;
                q.shortLabel = [[disp substringToIndex:MIN(2, disp.length)] uppercaseString];
            }
        }
        if ([p[@"probe_source"] isKindOfClass:[NSString class]] && [(NSString *)p[@"probe_source"] length] > 0) {
            q.source = p[@"probe_source"];
        } else {
            q.source = @"juicer_cli";
        }
        q.fiveHourRemainingPct = TJDoubleFrom(p[@"window_remaining_pct"]);
        q.weeklyRemainingPct = TJDoubleFrom(p[@"weekly_remaining_pct"]);
        if ([p[@"clamped_by_weekly"] respondsToSelector:@selector(boolValue)] &&
            [p[@"clamped_by_weekly"] boolValue] && !q.weeklyRemainingPct) {
            q.weeklyRemainingPct = @(0.0);
        }
        q.fiveHourResetAt = TJParseDateHint(p[@"window_reset_at"]);
        q.weeklyResetAt = TJParseDateHint(p[@"weekly_reset_at"]);
        if (q.fiveHourRemainingPct != nil || q.weeklyRemainingPct != nil) {
            hasValidValue = YES;
        }
        byId[poolId] = q;
        [fallbackOrder addObject:poolId];
    }

    if (!hasValidValue || byId.count == 0) return nil;

    NSArray *visiblePools = [root[@"visible_pools"] isKindOfClass:[NSArray class]] ? root[@"visible_pools"] : nil;
    NSArray *order = (visiblePools.count > 0) ? visiblePools : fallbackOrder;
    NSMutableArray<TJPoolQuota *> *out = [NSMutableArray array];
    for (id rawPid in order) {
        if (![rawPid isKindOfClass:[NSString class]]) continue;
        TJPoolQuota *q = byId[(NSString *)rawPid];
        if (q) [out addObject:q];
    }
    if (out.count == 0) {
        for (NSString *pid in fallbackOrder) {
            TJPoolQuota *q = byId[pid];
            if (q) [out addObject:q];
        }
    }
    return out.count > 0 ? out : nil;
}

NSArray<TJPoolQuota *> *TJProbeAllPools(void) {
    NSArray<TJPoolQuota *> *cliPools = TJProbeAllPoolsViaJuicerCLI(15.0);
    if (cliPools.count > 0) {
        return cliPools;
    }

    NSArray<NSString *> *visibleIds = TJLoadVisiblePoolIds();
    BOOL needCodex = [visibleIds containsObject:@"codex_5h"];
    BOOL needAgy = [visibleIds containsObject:@"antigravity_gemini"] || [visibleIds containsObject:@"antigravity_3p"];

    dispatch_group_t group = dispatch_group_create();
    __block TJPoolQuota *codexQ = [TJPoolQuota placeholderForPoolId:@"codex_5h"];
    __block NSArray<TJPoolQuota *> *agyQs = @[
        [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"],
        [TJPoolQuota placeholderForPoolId:@"antigravity_3p"],
    ];

    if (needCodex) {
        dispatch_group_enter(group);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            codexQ = TJProbeCodexRPC(10.0);
            dispatch_group_leave(group);
        });
    }

    if (needAgy) {
        dispatch_group_enter(group);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            NSArray<TJPoolQuota *> *localQs = TJProbeAntigravityLocal(2.5);
            BOOL localHasWeekly = (localQs.count == 2 &&
                                   localQs[0].weeklyRemainingPct != nil &&
                                   localQs[1].weeklyRemainingPct != nil);
            if (localHasWeekly) {
                agyQs = localQs;
            } else {
                NSArray<TJPoolQuota *> *cliQs = TJProbeAgyCLI(18.0);
                BOOL cliOk = (cliQs.count == 2 &&
                              (cliQs[0].fiveHourRemainingPct != nil || cliQs[0].weeklyRemainingPct != nil ||
                               cliQs[1].fiveHourRemainingPct != nil || cliQs[1].weeklyRemainingPct != nil));
                agyQs = (cliOk || !localQs) ? cliQs : localQs;
            }
            dispatch_group_leave(group);
        });
    }

    dispatch_group_wait(group, DISPATCH_TIME_FOREVER);

    TJPoolQuota *gemQ = agyQs.count > 0 ? agyQs[0] : [TJPoolQuota placeholderForPoolId:@"antigravity_gemini"];
    TJPoolQuota *p3Q = agyQs.count > 1 ? agyQs[1] : [TJPoolQuota placeholderForPoolId:@"antigravity_3p"];
    NSDictionary<NSString *, TJPoolQuota *> *byId = @{
        @"codex_5h": codexQ,
        @"antigravity_gemini": gemQ,
        @"antigravity_3p": p3Q,
    };
    NSMutableArray<TJPoolQuota *> *out = [NSMutableArray array];
    for (NSString *pid in visibleIds) {
        TJPoolQuota *q = byId[pid];
        if (q) [out addObject:q];
    }
    return out;
}

NSArray<TJWatchSummary *> *TJLoadActiveWatches(void) {
    NSString *dbPath = [NSHomeDirectory() stringByAppendingPathComponent:@".token_juicer/juicer.db"];
    if (![[NSFileManager defaultManager] fileExistsAtPath:dbPath]) {
        return @[];
    }
    sqlite3 *db = NULL;
    if (sqlite3_open_v2(dbPath.UTF8String, &db, SQLITE_OPEN_READWRITE, NULL) != SQLITE_OK) {
        if (db) sqlite3_close(db);
        return @[];
    }
    const char *sql =
        "SELECT watch_id, pool_id, session_title, status, wait_until, resume_count, max_resumes "
        "FROM session_watches WHERE status IN ('waiting_reset', 'observing', 'needs_attention', 'running') "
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
