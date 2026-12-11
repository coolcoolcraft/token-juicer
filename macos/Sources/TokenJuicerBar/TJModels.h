#import <Cocoa/Cocoa.h>

NS_ASSUME_NONNULL_BEGIN

typedef NS_ENUM(NSInteger, TJDisplayMode) {
    TJDisplayModeBarsAndPct = 0,
    TJDisplayModeBarsOnly = 1,
    TJDisplayModeCompactText = 2,
};

NSString *TJLoadLanguageSetting(void);
BOOL TJSaveLanguageSetting(NSString *langSetting);
NSString *TJEffectiveLanguage(void);
NSString *TJLoc(NSString *key);

@interface TJPoolQuota : NSObject

@property (nonatomic, copy) NSString *poolId;
@property (nonatomic, copy) NSString *shortLabel;
@property (nonatomic, copy) NSString *displayName;
@property (nonatomic, copy) NSString *subtitle;
@property (nonatomic, copy) NSString *source;

@property (nonatomic, strong, nullable) NSNumber *fiveHourRemainingPct;
@property (nonatomic, strong, nullable) NSDate *fiveHourResetAt;
@property (nonatomic, strong, nullable) NSNumber *weeklyRemainingPct;
@property (nonatomic, strong, nullable) NSDate *weeklyResetAt;

@property (nonatomic, copy, nullable) NSString *planNote;
@property (nonatomic, copy, nullable) NSString *errorMessage;

+ (instancetype)placeholderForPoolId:(NSString *)poolId;

- (BOOL)isClampedByWeekly;
- (nullable NSNumber *)effectiveFiveHourRemainingPct;
- (NSString *)statusLabel;
- (NSColor *)statusColor;
- (NSDictionary<NSString *, id> *)toDictionary;

@end

@interface TJWatchSummary : NSObject
@property (nonatomic, copy) NSString *watchId;
@property (nonatomic, copy) NSString *poolId;
@property (nonatomic, copy) NSString *sessionTitle;
@property (nonatomic, copy) NSString *status;
@property (nonatomic, strong, nullable) NSDate *waitUntil;
@property (nonatomic, assign) NSInteger resumeCount;
@property (nonatomic, assign) NSInteger maxResumes;
- (NSString *)shortPoolTag;
- (NSString *)displayLine;
@end

NSString *TJFormatCountdown(NSDate * _Nullable date, BOOL includeClock);

NS_ASSUME_NONNULL_END
