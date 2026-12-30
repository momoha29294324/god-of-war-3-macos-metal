// Shared compass-style stick geometry.
#pragma once
#include <CoreGraphics/CoreGraphics.h>
#include <math.h>
/*
MIT License

Copyright (c) 2025 Chaos

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
static inline CGPathRef CF_RETURNS_RETAINED dm_pad_compass_arrow_path(CGPoint center, CGFloat height, CGFloat angle) {
    CGMutablePathRef path = CGPathCreateMutable();
    CGAffineTransform transform = CGAffineTransformMakeTranslation(center.x, center.y);
    transform = CGAffineTransformRotate(transform, angle);
    transform = CGAffineTransformScale(transform, height / 18, height / 18);
    transform = CGAffineTransformTranslate(transform, -5, -9);
    CGPathMoveToPoint(path, &transform, 9.43536, 10.3304);
    CGPathAddLineToPoint(path, &transform, 0.651995, 17.9138);
    CGPathAddCurveToPoint(path, &transform, 0.275566, 18.1799, -0.100864, 17.7808, 0.0246125, 17.3817);
    CGPathAddLineToPoint(path, &transform, 2.00173, 12.7766);
    CGPathAddCurveToPoint(path, &transform, 3.12324, 10.1644, 3.07997, 7.19835, 1.88273, 4.61997);
    CGPathAddLineToPoint(path, &transform, 0.0246125, 0.618326);
    CGPathAddCurveToPoint(path, &transform, 0.0174314, 0.595483, 0.0118941, 0.572641, 0.00790677, 0.549923);
    CGPathAddCurveToPoint(path, &transform, -0.057777, 0.175692, 0.297109, -0.164701, 0.651995, 0.0861556);
    CGPathAddLineToPoint(path, &transform, 9.43536, 7.66958);
    CGPathAddCurveToPoint(path, &transform, 10.1882, 8.46783, 10.1882, 9.66521, 9.43536, 10.3304);
    CGPathCloseSubpath(path);
    return path;
}

static inline CGPathRef CF_RETURNS_RETAINED dm_pad_four_arrows_path(CGPoint center, CGFloat offset, CGFloat height) {
    CGMutablePathRef path = CGPathCreateMutable();
    for (int i = 0; i < 4; i++) {
        CGFloat angle = i * M_PI_2;
        CGPoint at = CGPointMake(center.x + offset * cos(angle), center.y + offset * sin(angle));
        CGPathRef arrow = dm_pad_compass_arrow_path(at, height, angle);
        CGPathAddPath(path, NULL, arrow); CGPathRelease(arrow);
    }
    return path;
}

static inline CGPathRef CF_RETURNS_RETAINED dm_pad_stick_direction_path(CGPoint origin, CGPoint touch,
                                                     CGFloat radius, CGFloat unit, CGFloat ring_width) {
    CGFloat dx = touch.x - origin.x, dy = touch.y - origin.y, distance = hypot(dx, dy);
    if (!(distance > 0)) return NULL;
    // The arrow's inner edge meets the ring's outer edge, rather than
    // straddling the perimeter.
    CGFloat height = 22 * unit;
    radius += height * 5 / 18 + ring_width * .5;
    CGPoint at = CGPointMake(origin.x + radius * dx / distance, origin.y + radius * dy / distance);
    return dm_pad_compass_arrow_path(at, height, atan2(dy, dx));
}
