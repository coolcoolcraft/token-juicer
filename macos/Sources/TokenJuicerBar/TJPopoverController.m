#import "TJPopoverController.h"

NSImage *TJRenderMenuBarMeterIcon(NSArray<TJPoolQuota *> *pools) {
    NSSize size = NSMakeSize(18.0, 18.0);
    NSImage *image = [NSImage imageWithSize:size flipped:NO drawingHandler:^BOOL(NSRect dstRect) {
        // Compute average effective 5h quota across available pools for liquid level
        double totalPct = 0.0;
        NSInteger count = 0;
        for (TJPoolQuota *q in pools) {
            NSNumber *pct = [q effectiveFiveHourRemainingPct];
            if (pct) {
                totalPct += MAX(0.0, MIN(100.0, pct.doubleValue));
                count++;
            }
        }
        double avgFrac = (count > 0) ? (totalPct / (count * 100.0)) : 0.65;

        [[NSColor blackColor] setStroke];
        [[NSColor blackColor] setFill];

        // Straw extending from inside the glass to top-right
        NSBezierPath *straw = [NSBezierPath bezierPath];
        straw.lineWidth = 1.4;
        straw.lineCapStyle = NSLineCapStyleRound;
        straw.lineJoinStyle = NSLineJoinStyleRound;
        [straw moveToPoint:NSMakePoint(9.6, 10.6)];
        [straw lineToPoint:NSMakePoint(12.8, 15.8)];
        [straw lineToPoint:NSMakePoint(15.2, 16.0)];
        [straw stroke];

        // Cocktail / juice glass bowl outline
        CGFloat cx = 8.6;
        CGFloat apexY = 7.0;
        CGFloat rimY = 13.6;
        CGFloat halfRimW = 5.8;
        NSBezierPath *bowl = [NSBezierPath bezierPath];
        bowl.lineWidth = 1.5;
        bowl.lineCapStyle = NSLineCapStyleRound;
        bowl.lineJoinStyle = NSLineJoinStyleRound;
        [bowl moveToPoint:NSMakePoint(cx - halfRimW, rimY)];
        [bowl lineToPoint:NSMakePoint(cx, apexY)];
        [bowl lineToPoint:NSMakePoint(cx + halfRimW, rimY)];
        [bowl closePath];
        [bowl stroke];

        // Liquid fill inside bowl (always visible, scales smoothly with quota)
        CGFloat fillFrac = 0.42 + 0.44 * (CGFloat)avgFrac;
        CGFloat liquidY = apexY + (rimY - apexY) * fillFrac;
        CGFloat halfLiquidW = MAX(1.2, halfRimW * fillFrac - 0.85);
        NSBezierPath *liquid = [NSBezierPath bezierPath];
        [liquid moveToPoint:NSMakePoint(cx, apexY + 0.8)];
        [liquid lineToPoint:NSMakePoint(cx - halfLiquidW, liquidY)];
        [liquid lineToPoint:NSMakePoint(cx + halfLiquidW, liquidY)];
        [liquid closePath];
        [liquid fill];

        // Stem and base
        NSBezierPath *stem = [NSBezierPath bezierPath];
        stem.lineWidth = 1.5;
        stem.lineCapStyle = NSLineCapStyleRound;
        [stem moveToPoint:NSMakePoint(cx, apexY)];
        [stem lineToPoint:NSMakePoint(cx, 2.2)];
        [stem moveToPoint:NSMakePoint(cx - 3.3, 2.2)];
        [stem lineToPoint:NSMakePoint(cx + 3.3, 2.2)];
        [stem stroke];

        return YES;
    }];
    image.template = YES;
    return image;
}

@interface TJProgressBarView : NSView
@property (nonatomic, assign) double fraction;
@property (nonatomic, strong) NSColor *fillColor;
@end

@implementation TJProgressBarView

- (instancetype)initWithFrame:(NSRect)frameRect {
    self = [super initWithFrame:frameRect];
    if (self) {
        _fraction = 0.0;
        _fillColor = [NSColor systemGreenColor];
        self.translatesAutoresizingMaskIntoConstraints = NO;
    }
    return self;
}

- (NSSize)intrinsicContentSize {
    return NSMakeSize(NSViewNoIntrinsicMetric, 5.0);
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
    NSRect bounds = self.bounds;
    CGFloat radius = bounds.size.height / 2.0;

    NSBezierPath *track = [NSBezierPath bezierPathWithRoundedRect:bounds xRadius:radius yRadius:radius];
    [[NSColor.labelColor colorWithAlphaComponent:0.09] setFill];
    [track fill];

    double clamped = MAX(0.0, MIN(1.0, self.fraction));
    if (clamped > 0.0) {
        NSRect fillRect = NSMakeRect(0, 0, MAX(bounds.size.height, bounds.size.width * clamped), bounds.size.height);
        NSBezierPath *fillPath = [NSBezierPath bezierPathWithRoundedRect:fillRect xRadius:radius yRadius:radius];
        [self.fillColor setFill];
        [fillPath fill];
    }
}

@end

@interface TJPoolCardView : NSView
@property (nonatomic, strong) NSTextField *titleLabel;
@property (nonatomic, strong) NSTextField *subtitleLabel;
@property (nonatomic, strong) NSTextField *sourcePill;
@property (nonatomic, strong) NSTextField *statusPill;
@property (nonatomic, strong) NSView *metersContainer;
@property (nonatomic, strong) NSTextField *fiveTitleLabel;
@property (nonatomic, strong) NSTextField *fivePctLabel;
@property (nonatomic, strong) NSTextField *fiveResetLabel;
@property (nonatomic, strong) TJProgressBarView *fiveBar;
@property (nonatomic, strong) NSTextField *weekTitleLabel;
@property (nonatomic, strong) NSTextField *weekPctLabel;
@property (nonatomic, strong) NSTextField *weekResetLabel;
@property (nonatomic, strong) TJProgressBarView *weekBar;
@property (nonatomic, strong) NSTextField *errorLabel;
- (void)applyQuota:(TJPoolQuota *)quota;
@end

static NSTextField *TJMakeLabel(NSString *text, CGFloat size, NSFontWeight weight, NSColor *color) {
    NSTextField *tf = [NSTextField labelWithString:text];
    tf.translatesAutoresizingMaskIntoConstraints = NO;
    tf.font = [NSFont systemFontOfSize:size weight:weight];
    tf.textColor = color;
    tf.lineBreakMode = NSLineBreakByTruncatingTail;
    return tf;
}

@implementation TJPoolCardView

- (instancetype)initWithFrame:(NSRect)frameRect {
    self = [super initWithFrame:frameRect];
    if (self) {
        self.translatesAutoresizingMaskIntoConstraints = NO;
        self.wantsLayer = YES;
        self.layer.cornerRadius = 8.0;
        self.layer.borderWidth = 1.0;

        _titleLabel = TJMakeLabel(@"", 12.5, NSFontWeightSemibold, [NSColor labelColor]);
        _subtitleLabel = TJMakeLabel(@"", 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);

        _sourcePill = TJMakeLabel(@"", 9.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        _sourcePill.font = [NSFont monospacedSystemFontOfSize:9.5 weight:NSFontWeightRegular];
        _sourcePill.wantsLayer = YES;
        _sourcePill.layer.cornerRadius = 4.0;

        _statusPill = TJMakeLabel(@"", 10.0, NSFontWeightMedium, [NSColor systemGreenColor]);
        _statusPill.wantsLayer = YES;
        _statusPill.layer.cornerRadius = 4.0;

        _metersContainer = [[NSView alloc] init];
        _metersContainer.translatesAutoresizingMaskIntoConstraints = NO;

        _fiveTitleLabel = TJMakeLabel(TJLoc(@"card.win_5h"), 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        _fivePctLabel = TJMakeLabel(@"--", 11.0, NSFontWeightSemibold, [NSColor labelColor]);
        _fivePctLabel.font = [NSFont monospacedDigitSystemFontOfSize:11.0 weight:NSFontWeightSemibold];
        _fiveResetLabel = TJMakeLabel([NSString stringWithFormat:@"· %@", TJLoc(@"countdown.not_started")], 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        _fiveResetLabel.font = [NSFont monospacedDigitSystemFontOfSize:10.5 weight:NSFontWeightRegular];
        _fiveBar = [[TJProgressBarView alloc] initWithFrame:NSZeroRect];

        _weekTitleLabel = TJMakeLabel(TJLoc(@"card.win_7d"), 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        _weekPctLabel = TJMakeLabel(@"--", 11.0, NSFontWeightSemibold, [NSColor labelColor]);
        _weekPctLabel.font = [NSFont monospacedDigitSystemFontOfSize:11.0 weight:NSFontWeightSemibold];
        _weekResetLabel = TJMakeLabel([NSString stringWithFormat:@"· %@", TJLoc(@"countdown.not_started")], 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        _weekResetLabel.font = [NSFont monospacedDigitSystemFontOfSize:10.5 weight:NSFontWeightRegular];
        _weekBar = [[TJProgressBarView alloc] initWithFrame:NSZeroRect];

        _errorLabel = TJMakeLabel(@"", 11.0, NSFontWeightRegular, [NSColor systemOrangeColor]);
        _errorLabel.maximumNumberOfLines = 2;
        _errorLabel.hidden = YES;

        for (NSView *v in @[_titleLabel, _subtitleLabel, _sourcePill, _statusPill, _metersContainer, _errorLabel]) {
            [self addSubview:v];
        }
        for (NSView *v in @[_fiveTitleLabel, _fivePctLabel, _fiveResetLabel, _fiveBar,
                             _weekTitleLabel, _weekPctLabel, _weekResetLabel, _weekBar]) {
            [_metersContainer addSubview:v];
        }

        [_sourcePill setContentCompressionResistancePriority:NSLayoutPriorityRequired forOrientation:NSLayoutConstraintOrientationHorizontal];
        [_statusPill setContentCompressionResistancePriority:NSLayoutPriorityRequired forOrientation:NSLayoutConstraintOrientationHorizontal];
        [_sourcePill setContentHuggingPriority:NSLayoutPriorityRequired forOrientation:NSLayoutConstraintOrientationHorizontal];
        [_statusPill setContentHuggingPriority:NSLayoutPriorityRequired forOrientation:NSLayoutConstraintOrientationHorizontal];
        [_titleLabel setContentCompressionResistancePriority:NSLayoutPriorityDefaultHigh forOrientation:NSLayoutConstraintOrientationHorizontal];
        [_subtitleLabel setContentCompressionResistancePriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];

        [NSLayoutConstraint activateConstraints:@[
            [_titleLabel.topAnchor constraintEqualToAnchor:self.topAnchor constant:9],
            [_titleLabel.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:10],

            [_subtitleLabel.firstBaselineAnchor constraintEqualToAnchor:_titleLabel.firstBaselineAnchor],
            [_subtitleLabel.leadingAnchor constraintEqualToAnchor:_titleLabel.trailingAnchor constant:5],
            [_subtitleLabel.trailingAnchor constraintLessThanOrEqualToAnchor:_sourcePill.leadingAnchor constant:-6],

            [_statusPill.centerYAnchor constraintEqualToAnchor:_titleLabel.centerYAnchor],
            [_statusPill.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-10],

            [_sourcePill.centerYAnchor constraintEqualToAnchor:_titleLabel.centerYAnchor],
            [_sourcePill.trailingAnchor constraintEqualToAnchor:_statusPill.leadingAnchor constant:-6],

            [_metersContainer.topAnchor constraintEqualToAnchor:_titleLabel.bottomAnchor constant:7],
            [_metersContainer.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:10],
            [_metersContainer.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-10],
            [_metersContainer.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-9],

            [_fiveTitleLabel.topAnchor constraintEqualToAnchor:_metersContainer.topAnchor],
            [_fiveTitleLabel.leadingAnchor constraintEqualToAnchor:_metersContainer.leadingAnchor],
            [_fiveResetLabel.firstBaselineAnchor constraintEqualToAnchor:_fiveTitleLabel.firstBaselineAnchor],
            [_fiveResetLabel.trailingAnchor constraintEqualToAnchor:_metersContainer.trailingAnchor],
            [_fivePctLabel.firstBaselineAnchor constraintEqualToAnchor:_fiveTitleLabel.firstBaselineAnchor],
            [_fivePctLabel.trailingAnchor constraintEqualToAnchor:_fiveResetLabel.leadingAnchor constant:-3],

            [_fiveBar.topAnchor constraintEqualToAnchor:_fiveTitleLabel.bottomAnchor constant:3],
            [_fiveBar.leadingAnchor constraintEqualToAnchor:_metersContainer.leadingAnchor],
            [_fiveBar.trailingAnchor constraintEqualToAnchor:_metersContainer.trailingAnchor],

            [_weekTitleLabel.topAnchor constraintEqualToAnchor:_fiveBar.bottomAnchor constant:6],
            [_weekTitleLabel.leadingAnchor constraintEqualToAnchor:_metersContainer.leadingAnchor],
            [_weekResetLabel.firstBaselineAnchor constraintEqualToAnchor:_weekTitleLabel.firstBaselineAnchor],
            [_weekResetLabel.trailingAnchor constraintEqualToAnchor:_metersContainer.trailingAnchor],
            [_weekPctLabel.firstBaselineAnchor constraintEqualToAnchor:_weekTitleLabel.firstBaselineAnchor],
            [_weekPctLabel.trailingAnchor constraintEqualToAnchor:_weekResetLabel.leadingAnchor constant:-3],

            [_weekBar.topAnchor constraintEqualToAnchor:_weekTitleLabel.bottomAnchor constant:3],
            [_weekBar.leadingAnchor constraintEqualToAnchor:_metersContainer.leadingAnchor],
            [_weekBar.trailingAnchor constraintEqualToAnchor:_metersContainer.trailingAnchor],
            [_weekBar.bottomAnchor constraintEqualToAnchor:_metersContainer.bottomAnchor],

            [_errorLabel.topAnchor constraintEqualToAnchor:_titleLabel.bottomAnchor constant:7],
            [_errorLabel.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:10],
            [_errorLabel.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-10],
        ]];
    }
    return self;
}

- (void)updateLayer {
    [super updateLayer];
    self.layer.backgroundColor = [[NSColor controlBackgroundColor] colorWithAlphaComponent:0.55].CGColor;
    self.layer.borderColor = [[NSColor labelColor] colorWithAlphaComponent:0.09].CGColor;
    self.sourcePill.layer.backgroundColor = [[NSColor secondaryLabelColor] colorWithAlphaComponent:0.12].CGColor;
}

- (NSColor *)colorForPct:(NSNumber *)pct {
    if (!pct) return [NSColor secondaryLabelColor];
    double v = pct.doubleValue;
    if (v <= 20.0) return [NSColor systemRedColor];
    if (v <= 50.0) return [NSColor systemOrangeColor];
    return [NSColor systemGreenColor];
}

+ (NSString *)shortSourceLabel:(NSString *)raw {
    if ([raw isEqualToString:@"codex_rpc"]) return @"RPC";
    if ([raw isEqualToString:@"codex_cli"]) return @"CLI";
    if ([raw isEqualToString:@"antigravity_local"]) return TJLoc(@"src.local_probe");
    if ([raw isEqualToString:@"antigravity_api"]) return TJLoc(@"src.local_api");
    if ([raw isEqualToString:@"agy_cli"]) return @"agy CLI";
    if ([raw isEqualToString:@"local"]) return TJLoc(@"src.local_est");
    return raw ?: @"";
}

- (void)applyQuota:(TJPoolQuota *)quota {
    self.fiveTitleLabel.stringValue = TJLoc(@"card.win_5h");
    self.weekTitleLabel.stringValue = TJLoc(@"card.win_7d");
    self.titleLabel.stringValue = quota.displayName ?: @"";
    self.subtitleLabel.stringValue = quota.subtitle ?: @"";

    BOOL isLocalEst = [quota.source isEqualToString:@"local"];
    self.sourcePill.hidden = isLocalEst;
    if (!isLocalEst) {
        self.sourcePill.stringValue = [NSString stringWithFormat:@" %@ ", [TJPoolCardView shortSourceLabel:quota.source]];
    }

    NSColor *stColor = [quota statusColor];
    self.statusPill.stringValue = [NSString stringWithFormat:@" %@ ", [quota statusLabel]];
    self.statusPill.textColor = stColor;
    self.statusPill.layer.backgroundColor = [stColor colorWithAlphaComponent:0.15].CGColor;

    if (isLocalEst) {
        self.metersContainer.hidden = YES;
        self.errorLabel.hidden = NO;
        self.errorLabel.textColor = [NSColor secondaryLabelColor];
        self.errorLabel.stringValue = TJLoc(@"card.undetected_hint");
        return;
    }

    if (quota.errorMessage && !quota.fiveHourRemainingPct) {
        self.metersContainer.hidden = YES;
        self.errorLabel.hidden = NO;
        self.errorLabel.textColor = [NSColor systemOrangeColor];
        self.errorLabel.stringValue = quota.errorMessage;
        return;
    }

    self.metersContainer.hidden = NO;
    self.errorLabel.hidden = YES;

    NSNumber *fiveEff = [quota effectiveFiveHourRemainingPct];
    self.fivePctLabel.stringValue = fiveEff ? [NSString stringWithFormat:@"%.0f%%", fiveEff.doubleValue] : @"--";
    self.fiveResetLabel.stringValue = [NSString stringWithFormat:@"· %@", TJFormatCountdown(quota.fiveHourResetAt, YES)];
    self.fiveBar.fraction = fiveEff ? (fiveEff.doubleValue / 100.0) : 0.0;
    self.fiveBar.fillColor = [self colorForPct:fiveEff];
    [self.fiveBar setNeedsDisplay:YES];

    NSNumber *wk = quota.weeklyRemainingPct;
    self.weekPctLabel.stringValue = wk ? [NSString stringWithFormat:@"%.0f%%", wk.doubleValue] : @"--";
    self.weekResetLabel.stringValue = [NSString stringWithFormat:@"· %@", TJFormatCountdown(quota.weeklyResetAt, NO)];
    self.weekBar.fraction = wk ? (wk.doubleValue / 100.0) : 0.0;
    self.weekBar.fillColor = [self colorForPct:wk];
    [self.weekBar setNeedsDisplay:YES];
}

@end

@interface TJPopoverController ()
@property (nonatomic, strong) NSTextField *updatedLabel;
@property (nonatomic, strong) NSButton *refreshBtn;
@property (nonatomic, strong) NSArray<TJPoolCardView *> *cards;
@property (nonatomic, strong) NSTextField *watchHeaderLabel;
@property (nonatomic, strong) NSButton *quickWatchBtn;
@property (nonatomic, strong) NSStackView *watchesStack;
@property (nonatomic, strong) NSTextField *actionBanner;
@property (nonatomic, strong) NSTextField *displayRowLabel;
@property (nonatomic, strong) NSPopUpButton *displayPopup;
@property (nonatomic, strong) NSTextField *intervalRowLabel;
@property (nonatomic, strong) NSPopUpButton *intervalPopup;
@property (nonatomic, strong) NSTextField *languageRowLabel;
@property (nonatomic, strong) NSPopUpButton *languagePopup;
@property (nonatomic, strong) NSTextField *launchRowLabel;
@property (nonatomic, strong) NSSwitch *launchSwitch;
@property (nonatomic, strong) NSTextField *awakeRowLabel;
@property (nonatomic, strong) NSSwitch *awakeSwitch;
@property (nonatomic, strong) NSButton *webBtn;
@property (nonatomic, strong) NSButton *tickBtn;
@property (nonatomic, strong) NSButton *updateBtn;
@property (nonatomic, strong) NSButton *quitBtn;
@end

@implementation TJPopoverController

- (void)loadView {
    NSVisualEffectView *root = [[NSVisualEffectView alloc] initWithFrame:NSMakeRect(0, 0, 356, 488)];
    root.material = NSVisualEffectMaterialPopover;
    root.blendingMode = NSVisualEffectBlendingModeBehindWindow;
    root.state = NSVisualEffectStateActive;
    self.view = root;

    NSStackView *stack = [[NSStackView alloc] init];
    stack.translatesAutoresizingMaskIntoConstraints = NO;
    stack.orientation = NSUserInterfaceLayoutOrientationVertical;
    stack.alignment = NSLayoutAttributeLeading;
    stack.spacing = 9.0;
    [root addSubview:stack];

    [NSLayoutConstraint activateConstraints:@[
        [stack.topAnchor constraintEqualToAnchor:root.topAnchor constant:12],
        [stack.leadingAnchor constraintEqualToAnchor:root.leadingAnchor constant:12],
        [stack.trailingAnchor constraintEqualToAnchor:root.trailingAnchor constant:-12],
        [stack.bottomAnchor constraintEqualToAnchor:root.bottomAnchor constant:-12],
        [root.widthAnchor constraintEqualToConstant:356],
    ]];

    // Header
    NSView *header = [[NSView alloc] init];
    header.translatesAutoresizingMaskIntoConstraints = NO;
    NSTextField *emoji = TJMakeLabel(@"🍹", 20, NSFontWeightRegular, [NSColor labelColor]);
    NSTextField *title = TJMakeLabel(@"TokenJuicer", 14, NSFontWeightBold, [NSColor labelColor]);
    _updatedLabel = TJMakeLabel(TJLoc(@"header.syncing"), 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
    _refreshBtn = [NSButton buttonWithImage:[NSImage imageWithSystemSymbolName:@"arrow.clockwise" accessibilityDescription:@"Refresh"]
                                     target:self
                                     action:@selector(onRefresh:)];
    _refreshBtn.translatesAutoresizingMaskIntoConstraints = NO;
    _refreshBtn.bordered = NO;
    _refreshBtn.toolTip = TJLoc(@"header.refresh_tip");

    for (NSView *v in @[emoji, title, _updatedLabel, _refreshBtn]) {
        [header addSubview:v];
    }
    [NSLayoutConstraint activateConstraints:@[
        [emoji.leadingAnchor constraintEqualToAnchor:header.leadingAnchor],
        [emoji.centerYAnchor constraintEqualToAnchor:header.centerYAnchor],
        [title.topAnchor constraintEqualToAnchor:header.topAnchor],
        [title.leadingAnchor constraintEqualToAnchor:emoji.trailingAnchor constant:7],
        [_updatedLabel.topAnchor constraintEqualToAnchor:title.bottomAnchor constant:1],
        [_updatedLabel.leadingAnchor constraintEqualToAnchor:title.leadingAnchor],
        [_updatedLabel.bottomAnchor constraintEqualToAnchor:header.bottomAnchor],
        [_refreshBtn.trailingAnchor constraintEqualToAnchor:header.trailingAnchor],
        [_refreshBtn.centerYAnchor constraintEqualToAnchor:header.centerYAnchor],
    ]];
    [stack addArrangedSubview:header];
    [header.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // Divider 1
    NSBox *sep1 = [[NSBox alloc] init];
    sep1.boxType = NSBoxSeparator;
    [stack addArrangedSubview:sep1];
    [sep1.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // 3 Pool Cards
    NSMutableArray *cards = [NSMutableArray array];
    for (NSInteger i = 0; i < 3; i++) {
        TJPoolCardView *card = [[TJPoolCardView alloc] initWithFrame:NSZeroRect];
        [stack addArrangedSubview:card];
        [card.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
        [cards addObject:card];
    }
    _cards = cards;

    // Active Watches Summary Box
    NSView *watchBox = [[NSView alloc] init];
    watchBox.translatesAutoresizingMaskIntoConstraints = NO;
    watchBox.wantsLayer = YES;
    watchBox.layer.cornerRadius = 7.0;
    watchBox.layer.borderWidth = 1.0;
    watchBox.layer.borderColor = [[NSColor labelColor] colorWithAlphaComponent:0.08].CGColor;
    watchBox.layer.backgroundColor = [[NSColor controlBackgroundColor] colorWithAlphaComponent:0.45].CGColor;

    _watchHeaderLabel = TJMakeLabel(TJLoc(@"watches.title"), 11.0, NSFontWeightSemibold, [NSColor labelColor]);
    _quickWatchBtn = [NSButton buttonWithTitle:TJLoc(@"watches.quick_watch") target:self action:@selector(onQuickWatch:)];
    _quickWatchBtn.translatesAutoresizingMaskIntoConstraints = NO;
    _quickWatchBtn.controlSize = NSControlSizeMini;
    _quickWatchBtn.bezelStyle = NSBezelStyleRounded;
    _quickWatchBtn.toolTip = TJLoc(@"watches.quick_watch_tip");
    _watchesStack = [[NSStackView alloc] init];
    _watchesStack.translatesAutoresizingMaskIntoConstraints = NO;
    _watchesStack.orientation = NSUserInterfaceLayoutOrientationVertical;
    _watchesStack.alignment = NSLayoutAttributeLeading;
    _watchesStack.spacing = 4.0;

    [watchBox addSubview:_watchHeaderLabel];
    [watchBox addSubview:_quickWatchBtn];
    [watchBox addSubview:_watchesStack];
    [NSLayoutConstraint activateConstraints:@[
        [_watchHeaderLabel.topAnchor constraintEqualToAnchor:watchBox.topAnchor constant:7],
        [_watchHeaderLabel.leadingAnchor constraintEqualToAnchor:watchBox.leadingAnchor constant:9],
        [_quickWatchBtn.centerYAnchor constraintEqualToAnchor:_watchHeaderLabel.centerYAnchor],
        [_quickWatchBtn.trailingAnchor constraintEqualToAnchor:watchBox.trailingAnchor constant:-9],
        [_watchHeaderLabel.trailingAnchor constraintLessThanOrEqualToAnchor:_quickWatchBtn.leadingAnchor constant:-6],
        [_watchesStack.topAnchor constraintEqualToAnchor:_watchHeaderLabel.bottomAnchor constant:5],
        [_watchesStack.leadingAnchor constraintEqualToAnchor:watchBox.leadingAnchor constant:9],
        [_watchesStack.trailingAnchor constraintEqualToAnchor:watchBox.trailingAnchor constant:-9],
        [_watchesStack.bottomAnchor constraintEqualToAnchor:watchBox.bottomAnchor constant:-7],
    ]];
    [stack addArrangedSubview:watchBox];
    [watchBox.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // Action Banner
    _actionBanner = TJMakeLabel(@"", 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
    _actionBanner.hidden = YES;
    [stack addArrangedSubview:_actionBanner];

    // Divider 2
    NSBox *sep2 = [[NSBox alloc] init];
    sep2.boxType = NSBoxSeparator;
    [stack addArrangedSubview:sep2];
    [sep2.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // Settings rows
    _displayPopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    _displayPopup.controlSize = NSControlSizeSmall;
    [_displayPopup addItemsWithTitles:@[
        TJLoc(@"settings.display.bars_pct"),
        TJLoc(@"settings.display.bars_only"),
        TJLoc(@"settings.display.compact"),
    ]];
    _displayPopup.target = self;
    _displayPopup.action = @selector(onDisplayChanged:);

    _intervalPopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    _intervalPopup.controlSize = NSControlSizeSmall;
    [_intervalPopup addItemsWithTitles:@[
        TJLoc(@"settings.interval.1m"),
        TJLoc(@"settings.interval.3m"),
        TJLoc(@"settings.interval.5m"),
        TJLoc(@"settings.interval.15m"),
    ]];
    _intervalPopup.target = self;
    _intervalPopup.action = @selector(onIntervalChanged:);

    _languagePopup = [[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO];
    _languagePopup.controlSize = NSControlSizeSmall;
    [_languagePopup addItemsWithTitles:@[
        TJLoc(@"settings.lang.auto"),
        TJLoc(@"settings.lang.zh"),
        TJLoc(@"settings.lang.en"),
    ]];
    _languagePopup.target = self;
    _languagePopup.action = @selector(onLanguageChanged:);

    _launchSwitch = [[NSSwitch alloc] init];
    _launchSwitch.controlSize = NSControlSizeSmall;
    _launchSwitch.target = self;
    _launchSwitch.action = @selector(onLaunchSwitchChanged:);

    _awakeSwitch = [[NSSwitch alloc] init];
    _awakeSwitch.controlSize = NSControlSizeSmall;
    _awakeSwitch.target = self;
    _awakeSwitch.action = @selector(onAwakeSwitchChanged:);

    NSTextField *lbl1 = nil, *lbl2 = nil, *lblLang = nil, *lbl3 = nil, *lbl4 = nil;
    NSStackView *row1 = [self settingRow:TJLoc(@"settings.display") control:_displayPopup outLabel:&lbl1];
    NSStackView *row2 = [self settingRow:TJLoc(@"settings.refresh") control:_intervalPopup outLabel:&lbl2];
    NSStackView *rowLang = [self settingRow:TJLoc(@"settings.language") control:_languagePopup outLabel:&lblLang];
    NSStackView *row3 = [self settingRow:TJLoc(@"settings.launch") control:_launchSwitch outLabel:&lbl3];
    NSStackView *row4 = [self settingRow:TJLoc(@"settings.awake") control:_awakeSwitch outLabel:&lbl4];
    _displayRowLabel = lbl1;
    _intervalRowLabel = lbl2;
    _languageRowLabel = lblLang;
    _launchRowLabel = lbl3;
    _awakeRowLabel = lbl4;

    [stack addArrangedSubview:row1];
    [stack addArrangedSubview:row2];
    [stack addArrangedSubview:rowLang];
    [stack addArrangedSubview:row3];
    [stack addArrangedSubview:row4];
    [row1.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
    [row2.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
    [rowLang.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
    [row3.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
    [row4.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // Divider 3
    NSBox *sep3 = [[NSBox alloc] init];
    sep3.boxType = NSBoxSeparator;
    [stack addArrangedSubview:sep3];
    [sep3.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;

    // Footer buttons
    NSStackView *footer = [[NSStackView alloc] init];
    footer.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    footer.spacing = 8.0;

    _webBtn = [NSButton buttonWithTitle:TJLoc(@"footer.web") target:self action:@selector(onOpenWeb:)];
    _webBtn.controlSize = NSControlSizeSmall;
    _webBtn.bezelStyle = NSBezelStyleRounded;

    _tickBtn = [NSButton buttonWithTitle:TJLoc(@"footer.tick") target:self action:@selector(onRunTick:)];
    _tickBtn.controlSize = NSControlSizeSmall;
    _tickBtn.bezelStyle = NSBezelStyleRounded;

    NSView *spacer = [[NSView alloc] init];
    [spacer setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];

    _updateBtn = [NSButton buttonWithTitle:TJLoc(@"footer.update") target:self action:@selector(onCheckUpdates:)];
    _updateBtn.controlSize = NSControlSizeSmall;
    _updateBtn.bordered = NO;
    _updateBtn.toolTip = TJLoc(@"footer.update_tip");

    _quitBtn = [NSButton buttonWithTitle:TJLoc(@"footer.quit") target:self action:@selector(onQuit:)];
    _quitBtn.controlSize = NSControlSizeSmall;
    _quitBtn.bordered = NO;

    [footer addArrangedSubview:_webBtn];
    [footer addArrangedSubview:_tickBtn];
    [footer addArrangedSubview:spacer];
    [footer addArrangedSubview:_updateBtn];
    [footer addArrangedSubview:_quitBtn];
    [stack addArrangedSubview:footer];
    [footer.widthAnchor constraintEqualToAnchor:stack.widthAnchor].active = YES;
}

- (NSStackView *)settingRow:(NSString *)title control:(NSView *)control outLabel:(NSTextField * _Nullable * _Nullable)outLabel {
    NSStackView *row = [[NSStackView alloc] init];
    row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
    NSTextField *lbl = TJMakeLabel(title, 11.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
    if (outLabel) *outLabel = lbl;
    NSView *spacer = [[NSView alloc] init];
    [spacer setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];
    [row addArrangedSubview:lbl];
    [row addArrangedSubview:spacer];
    [row addArrangedSubview:control];
    return row;
}

- (void)reapplyLocalizedStaticChrome {
    self.refreshBtn.toolTip = TJLoc(@"header.refresh_tip");
    self.watchHeaderLabel.stringValue = TJLoc(@"watches.title");
    self.quickWatchBtn.title = TJLoc(@"watches.quick_watch");
    self.quickWatchBtn.toolTip = TJLoc(@"watches.quick_watch_tip");
    self.displayRowLabel.stringValue = TJLoc(@"settings.display");
    self.intervalRowLabel.stringValue = TJLoc(@"settings.refresh");
    self.languageRowLabel.stringValue = TJLoc(@"settings.language");
    self.launchRowLabel.stringValue = TJLoc(@"settings.launch");
    self.awakeRowLabel.stringValue = TJLoc(@"settings.awake");
    self.webBtn.title = TJLoc(@"footer.web");
    self.tickBtn.title = TJLoc(@"footer.tick");
    self.updateBtn.title = TJLoc(@"footer.update");
    self.updateBtn.toolTip = TJLoc(@"footer.update_tip");
    self.quitBtn.title = TJLoc(@"footer.quit");

    NSArray<NSString *> *dispTitles = @[
        TJLoc(@"settings.display.bars_pct"),
        TJLoc(@"settings.display.bars_only"),
        TJLoc(@"settings.display.compact"),
    ];
    for (NSUInteger i = 0; i < dispTitles.count && i < (NSUInteger)self.displayPopup.numberOfItems; i++) {
        [self.displayPopup itemAtIndex:(NSInteger)i].title = dispTitles[i];
    }

    NSArray<NSString *> *intTitles = @[
        TJLoc(@"settings.interval.1m"),
        TJLoc(@"settings.interval.3m"),
        TJLoc(@"settings.interval.5m"),
        TJLoc(@"settings.interval.15m"),
    ];
    for (NSUInteger i = 0; i < intTitles.count && i < (NSUInteger)self.intervalPopup.numberOfItems; i++) {
        [self.intervalPopup itemAtIndex:(NSInteger)i].title = intTitles[i];
    }

    NSArray<NSString *> *langTitles = @[
        TJLoc(@"settings.lang.auto"),
        TJLoc(@"settings.lang.zh"),
        TJLoc(@"settings.lang.en"),
    ];
    for (NSUInteger i = 0; i < langTitles.count && i < (NSUInteger)self.languagePopup.numberOfItems; i++) {
        [self.languagePopup itemAtIndex:(NSInteger)i].title = langTitles[i];
    }
}

- (void)updateWithPools:(NSArray<TJPoolQuota *> *)pools
            watches:(NSArray<TJWatchSummary *> *)watches
         refreshing:(BOOL)refreshing
        lastUpdated:(nullable NSDate *)lastUpdated
      actionMessage:(nullable NSString *)actionMessage
        displayMode:(TJDisplayMode)displayMode
    refreshInterval:(NSInteger)refreshInterval
    languageSetting:(NSString *)languageSetting
      launchAtLogin:(BOOL)launchAtLogin {
    if (!self.isViewLoaded) {
        [self view];
    }

    [self reapplyLocalizedStaticChrome];

    for (NSUInteger i = 0; i < self.cards.count; i++) {
        if (i < pools.count) {
            self.cards[i].hidden = NO;
            [self.cards[i] applyQuota:pools[i]];
        } else {
            self.cards[i].hidden = YES;
        }
    }

    for (NSView *sub in [self.watchesStack.arrangedSubviews copy]) {
        [self.watchesStack removeArrangedSubview:sub];
        [sub removeFromSuperview];
    }

    if (watches.count > 0) {
        for (TJWatchSummary *w in watches) {
            NSStackView *row = [[NSStackView alloc] init];
            row.orientation = NSUserInterfaceLayoutOrientationHorizontal;
            row.spacing = 4.0;

            NSTextField *lbl = TJMakeLabel([w displayLine], 10.5, NSFontWeightRegular, [NSColor labelColor]);
            lbl.font = [NSFont monospacedDigitSystemFontOfSize:10.5 weight:NSFontWeightRegular];

            NSView *spacer = [[NSView alloc] init];
            [spacer setContentHuggingPriority:NSLayoutPriorityDefaultLow forOrientation:NSLayoutConstraintOrientationHorizontal];

            NSButton *runBtn = [NSButton buttonWithTitle:@"⚡" target:self action:@selector(onRunWatchNow:)];
            runBtn.identifier = w.watchId;
            runBtn.bordered = NO;
            runBtn.controlSize = NSControlSizeMini;
            runBtn.toolTip = TJLoc(@"watches.run_tip");

            NSButton *pauseBtn = [NSButton buttonWithTitle:@"⏸" target:self action:@selector(onPauseWatch:)];
            pauseBtn.identifier = w.watchId;
            pauseBtn.bordered = NO;
            pauseBtn.controlSize = NSControlSizeMini;
            pauseBtn.toolTip = TJLoc(@"watches.pause_tip");

            [row addArrangedSubview:lbl];
            [row addArrangedSubview:spacer];
            [row addArrangedSubview:runBtn];
            [row addArrangedSubview:pauseBtn];
            [self.watchesStack addArrangedSubview:row];
            [row.widthAnchor constraintEqualToAnchor:self.watchesStack.widthAnchor].active = YES;
        }
    } else {
        NSTextField *emptyLbl = TJMakeLabel(TJLoc(@"watches.empty"), 10.5, NSFontWeightRegular, [NSColor secondaryLabelColor]);
        [self.watchesStack addArrangedSubview:emptyLbl];
    }

    self.refreshBtn.enabled = !refreshing;
    self.refreshBtn.alphaValue = refreshing ? 0.45 : 1.0;

    if (lastUpdated) {
        NSDateFormatter *fmt = [[NSDateFormatter alloc] init];
        fmt.dateFormat = @"HH:mm:ss";
        self.updatedLabel.stringValue = [NSString stringWithFormat:TJLoc(@"header.updated_at"), [fmt stringFromDate:lastUpdated]];
    } else {
        self.updatedLabel.stringValue = TJLoc(@"header.syncing");
    }

    if (actionMessage.length > 0) {
        self.actionBanner.stringValue = actionMessage;
        self.actionBanner.hidden = NO;
    } else {
        self.actionBanner.hidden = YES;
    }

    [self.displayPopup selectItemAtIndex:(NSInteger)displayMode];

    NSInteger idx = 1;
    if (refreshInterval == 60) idx = 0;
    else if (refreshInterval == 180) idx = 1;
    else if (refreshInterval == 300) idx = 2;
    else if (refreshInterval == 900) idx = 3;
    [self.intervalPopup selectItemAtIndex:idx];

    NSInteger langIdx = 0;
    if ([languageSetting isEqualToString:@"zh"]) langIdx = 1;
    else if ([languageSetting isEqualToString:@"en"]) langIdx = 2;
    [self.languagePopup selectItemAtIndex:langIdx];

    self.launchSwitch.state = launchAtLogin ? NSControlStateValueOn : NSControlStateValueOff;
    self.awakeSwitch.state = self.keepAwake ? NSControlStateValueOn : NSControlStateValueOff;
}

- (void)onRefresh:(id)sender { [self.delegate popoverDidRequestRefresh]; }
- (void)onDisplayChanged:(id)sender { [self.delegate popoverDidChangeDisplayMode:(TJDisplayMode)self.displayPopup.indexOfSelectedItem]; }
- (void)onIntervalChanged:(id)sender {
    NSInteger map[] = {60, 180, 300, 900};
    NSInteger idx = MAX(0, MIN(3, self.intervalPopup.indexOfSelectedItem));
    [self.delegate popoverDidChangeRefreshInterval:map[idx]];
}
- (void)onLanguageChanged:(id)sender {
    NSArray<NSString *> *map = @[@"auto", @"zh", @"en"];
    NSInteger idx = MAX(0, MIN(2, self.languagePopup.indexOfSelectedItem));
    [self.delegate popoverDidChangeLanguage:map[(NSUInteger)idx]];
}
- (void)onAwakeSwitchChanged:(id)sender { [self.delegate popoverDidToggleKeepAwake:(self.awakeSwitch.state == NSControlStateValueOn)]; }
- (void)onLaunchSwitchChanged:(id)sender { [self.delegate popoverDidToggleLaunchAtLogin:(self.launchSwitch.state == NSControlStateValueOn)]; }
- (void)onOpenWeb:(id)sender { [self.delegate popoverDidRequestOpenWeb]; }
- (void)onRunTick:(id)sender { [self.delegate popoverDidRequestRunTick]; }
- (void)onQuickWatch:(id)sender { [self.delegate popoverDidRequestQuickWatch]; }
- (void)onRunWatchNow:(NSButton *)sender {
    if (sender.identifier.length > 0) [self.delegate popoverDidRequestRunWatchNow:sender.identifier];
}
- (void)onPauseWatch:(NSButton *)sender {
    if (sender.identifier.length > 0) [self.delegate popoverDidRequestPauseWatch:sender.identifier];
}
- (void)onCheckUpdates:(id)sender { [self.delegate popoverDidRequestCheckUpdates]; }
- (void)onQuit:(id)sender { [self.delegate popoverDidRequestQuit]; }

@end
