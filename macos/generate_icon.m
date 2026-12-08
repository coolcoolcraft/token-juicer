#import <Cocoa/Cocoa.h>

static void DrawAppIcon(CGFloat size) {
    NSRect full = NSMakeRect(0, 0, size, size);
    CGFloat pad = size * 0.085;
    NSRect tile = NSInsetRect(full, pad, pad);
    CGFloat radius = tile.size.width * 0.225;

    // 1. macOS squircle-like rounded tile with rich deep slate-indigo gradient
    NSBezierPath *tilePath = [NSBezierPath bezierPathWithRoundedRect:tile xRadius:radius yRadius:radius];
    [NSGraphicsContext saveGraphicsState];
    [tilePath addClip];

    NSGradient *bgGrad = [[NSGradient alloc] initWithColors:@[
        [NSColor colorWithSRGBRed:0.10 green:0.12 blue:0.20 alpha:1.0],
        [NSColor colorWithSRGBRed:0.06 green:0.07 blue:0.13 alpha:1.0],
    ]];
    [bgGrad drawInRect:tile angle:-90.0];

    // Warm ambient glow behind the glass
    NSGradient *glow = [[NSGradient alloc] initWithStartingColor:[NSColor colorWithSRGBRed:1.0 green:0.58 blue:0.16 alpha:0.34]
                                                     endingColor:[NSColor colorWithSRGBRed:1.0 green:0.35 blue:0.12 alpha:0.0]];
    NSPoint glowCenter = NSMakePoint(size * 0.50, size * 0.54);
    [glow drawFromCenter:glowCenter radius:0.0 toCenter:glowCenter radius:size * 0.40 options:0];

    // Subtle top specular sheen
    NSGradient *sheen = [[NSGradient alloc] initWithStartingColor:[NSColor colorWithWhite:1.0 alpha:0.12]
                                                      endingColor:[NSColor colorWithWhite:1.0 alpha:0.0]];
    [sheen drawInRect:NSMakeRect(tile.origin.x, tile.origin.y + tile.size.height * 0.58, tile.size.width, tile.size.height * 0.42) angle:-90.0];

    [NSGraphicsContext restoreGraphicsState];

    // Subtle inner border
    [[NSColor colorWithWhite:1.0 alpha:0.14] setStroke];
    tilePath.lineWidth = size * 0.008;
    [tilePath stroke];

    CGFloat cx = size * 0.49;
    CGFloat rimY = size * 0.67;
    CGFloat apexY = size * 0.38;
    CGFloat halfRim = size * 0.235;
    CGFloat baseY = size * 0.205;

    // 2. Citrus slice on top-left rim
    NSPoint citrusCenter = NSMakePoint(cx - halfRim * 0.88, rimY + size * 0.01);
    CGFloat citrusR = size * 0.095;
    NSBezierPath *citrusOuter = [NSBezierPath bezierPathWithOvalInRect:
        NSMakeRect(citrusCenter.x - citrusR, citrusCenter.y - citrusR, citrusR * 2, citrusR * 2)];
    [[NSColor colorWithSRGBRed:1.0 green:0.74 blue:0.18 alpha:1.0] setFill];
    [citrusOuter fill];

    CGFloat citrusInnerR = citrusR * 0.78;
    NSBezierPath *citrusInner = [NSBezierPath bezierPathWithOvalInRect:
        NSMakeRect(citrusCenter.x - citrusInnerR, citrusCenter.y - citrusInnerR, citrusInnerR * 2, citrusInnerR * 2)];
    [[NSColor colorWithSRGBRed:1.0 green:0.90 blue:0.45 alpha:1.0] setFill];
    [citrusInner fill];

    // 3. Bent straw (crisp white with slight teal tint)
    NSBezierPath *straw = [NSBezierPath bezierPath];
    straw.lineWidth = size * 0.036;
    straw.lineCapStyle = NSLineCapStyleRound;
    straw.lineJoinStyle = NSLineJoinStyleRound;
    [straw moveToPoint:NSMakePoint(cx + size * 0.02, apexY + size * 0.14)];
    [straw lineToPoint:NSMakePoint(cx + size * 0.15, size * 0.78)];
    [straw lineToPoint:NSMakePoint(cx + size * 0.245, size * 0.805)];
    [[NSColor colorWithSRGBRed:0.95 green:0.97 blue:1.0 alpha:0.95] setStroke];
    [straw stroke];

    // 4. Liquid inside glass bowl (vibrant amber -> coral-orange juice gradient)
    NSBezierPath *liquid = [NSBezierPath bezierPath];
    CGFloat liqFrac = 0.76;
    CGFloat liqY = apexY + (rimY - apexY) * liqFrac;
    CGFloat liqHalfW = halfRim * liqFrac - size * 0.018;
    [liquid moveToPoint:NSMakePoint(cx, apexY + size * 0.025)];
    [liquid lineToPoint:NSMakePoint(cx - liqHalfW, liqY)];
    [liquid lineToPoint:NSMakePoint(cx + liqHalfW, liqY)];
    [liquid closePath];

    [NSGraphicsContext saveGraphicsState];
    [liquid addClip];
    NSGradient *juiceGrad = [[NSGradient alloc] initWithColors:@[
        [NSColor colorWithSRGBRed:1.00 green:0.80 blue:0.20 alpha:1.0],
        [NSColor colorWithSRGBRed:1.00 green:0.48 blue:0.14 alpha:1.0],
        [NSColor colorWithSRGBRed:0.95 green:0.26 blue:0.28 alpha:1.0],
    ]];
    [juiceGrad drawInRect:NSMakeRect(cx - halfRim, apexY, halfRim * 2, rimY - apexY) angle:-90.0];

    // Three subtle glowing bubbles inside the juice (3 pools motif)
    [[NSColor colorWithWhite:1.0 alpha:0.50] setFill];
    CGFloat b1 = size * 0.024, b2 = size * 0.018, b3 = size * 0.015;
    [[NSBezierPath bezierPathWithOvalInRect:NSMakeRect(cx - size * 0.06, liqY - size * 0.07, b1, b1)] fill];
    [[NSBezierPath bezierPathWithOvalInRect:NSMakeRect(cx + size * 0.03, liqY - size * 0.095, b2, b2)] fill];
    [[NSBezierPath bezierPathWithOvalInRect:NSMakeRect(cx - size * 0.01, liqY - size * 0.14, b3, b3)] fill];
    [NSGraphicsContext restoreGraphicsState];

    // 5. Glass bowl outline + stem + base (crisp frosted white)
    NSBezierPath *glass = [NSBezierPath bezierPath];
    glass.lineWidth = size * 0.034;
    glass.lineCapStyle = NSLineCapStyleRound;
    glass.lineJoinStyle = NSLineJoinStyleRound;
    [glass moveToPoint:NSMakePoint(cx - halfRim, rimY)];
    [glass lineToPoint:NSMakePoint(cx, apexY)];
    [glass lineToPoint:NSMakePoint(cx + halfRim, rimY)];
    [glass closePath];
    [[NSColor colorWithWhite:1.0 alpha:0.96] setStroke];
    [glass stroke];

    NSBezierPath *stem = [NSBezierPath bezierPath];
    stem.lineWidth = size * 0.034;
    stem.lineCapStyle = NSLineCapStyleRound;
    [stem moveToPoint:NSMakePoint(cx, apexY)];
    [stem lineToPoint:NSMakePoint(cx, baseY)];
    [stem moveToPoint:NSMakePoint(cx - size * 0.125, baseY)];
    [stem lineToPoint:NSMakePoint(cx + size * 0.125, baseY)];
    [[NSColor colorWithWhite:1.0 alpha:0.96] setStroke];
    [stem stroke];
}

int main(int argc, const char * argv[]) {
    @autoreleasepool {
        if (argc < 3) {
            fprintf(stderr, "Usage: generate_icon <size> <output.png>\n");
            return 1;
        }
        NSInteger px = atoi(argv[1]);
        NSString *outPath = [NSString stringWithUTF8String:argv[2]];

        NSBitmapImageRep *rep = [[NSBitmapImageRep alloc]
            initWithBitmapDataPlanes:NULL
                          pixelsWide:px
                          pixelsHigh:px
                       bitsPerSample:8
                     samplesPerPixel:4
                            hasAlpha:YES
                            isPlanar:NO
                      colorSpaceName:NSDeviceRGBColorSpace
                         bytesPerRow:0
                        bitsPerPixel:0];
        rep.size = NSMakeSize((CGFloat)px, (CGFloat)px);

        [NSGraphicsContext saveGraphicsState];
        NSGraphicsContext *ctx = [NSGraphicsContext graphicsContextWithBitmapImageRep:rep];
        [NSGraphicsContext setCurrentContext:ctx];
        ctx.shouldAntialias = YES;
        ctx.imageInterpolation = NSImageInterpolationHigh;
        DrawAppIcon((CGFloat)px);
        [NSGraphicsContext restoreGraphicsState];

        NSData *png = [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
        if (![png writeToFile:outPath atomically:YES]) {
            fprintf(stderr, "Failed to write %s\n", outPath.UTF8String);
            return 1;
        }
    }
    return 0;
}
