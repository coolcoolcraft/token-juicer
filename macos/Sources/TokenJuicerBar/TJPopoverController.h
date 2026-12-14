#import <Cocoa/Cocoa.h>
#import "TJModels.h"

NS_ASSUME_NONNULL_BEGIN

NSImage *TJRenderMenuBarMeterIcon(NSArray<TJPoolQuota *> *pools);

@protocol TJPopoverDelegate <NSObject>
- (void)popoverDidRequestRefresh;
- (void)popoverDidChangeDisplayMode:(TJDisplayMode)mode;
- (void)popoverDidChangeRefreshInterval:(NSInteger)seconds;
- (void)popoverDidChangeLanguage:(NSString *)languageSetting;
- (void)popoverDidToggleLaunchAtLogin:(BOOL)enabled;
- (void)popoverDidToggleKeepAwake:(BOOL)enabled;
- (void)popoverDidRequestOpenWeb;
- (void)popoverDidRequestRunTick;
- (void)popoverDidRequestQuickWatch;
- (void)popoverDidRequestRunWatchNow:(NSString *)watchId;
- (void)popoverDidRequestPauseWatch:(NSString *)watchId;
- (void)popoverDidRequestCheckUpdates;
- (void)popoverDidRequestQuit;
@end

@interface TJPopoverController : NSViewController

@property (nonatomic, weak, nullable) id<TJPopoverDelegate> delegate;
@property (nonatomic, assign) BOOL keepAwake;

- (void)updateWithPools:(NSArray<TJPoolQuota *> *)pools
            watches:(NSArray<TJWatchSummary *> *)watches
         refreshing:(BOOL)refreshing
        lastUpdated:(nullable NSDate *)lastUpdated
      actionMessage:(nullable NSString *)actionMessage
        displayMode:(TJDisplayMode)displayMode
    refreshInterval:(NSInteger)refreshInterval
    languageSetting:(NSString *)languageSetting
      launchAtLogin:(BOOL)launchAtLogin;

@end

NS_ASSUME_NONNULL_END
