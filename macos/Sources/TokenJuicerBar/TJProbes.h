#import <Foundation/Foundation.h>
#import "TJModels.h"

NS_ASSUME_NONNULL_BEGIN

NSDictionary<NSString *, NSString *> *TJEnrichedEnvironment(void);
NSString * _Nullable TJFindCodexBinary(void);
NSString * _Nullable TJFindAgyBinary(void);
NSString * _Nullable TJFindUvBinary(void);

NSArray<NSString *> *TJLoadVisiblePoolIds(void);
TJPoolQuota *TJProbeCodexRPC(NSTimeInterval timeout);
NSArray<TJPoolQuota *> *TJProbeAgyCLI(NSTimeInterval timeout);
NSArray<TJPoolQuota *> *TJProbeAllPools(void);
NSArray<TJWatchSummary *> *TJLoadActiveWatches(void);

NS_ASSUME_NONNULL_END
