#import <CoreGraphics/CoreGraphics.h>
#import <CoreVideo/CoreVideo.h>
#import <Foundation/Foundation.h>
#import <ImageIO/ImageIO.h>
#import <Vision/Vision.h>
#include <math.h>
#include <stdio.h>

static int fail(NSString *message) {
    fprintf(stderr, "%s\n", message.UTF8String ?: "Background removal failed.");
    return 1;
}

static int writeMask(CVPixelBufferRef buffer, NSString *path) {
    if (!buffer) return fail(@"Apple Vision did not return a mask.");
    OSType format = CVPixelBufferGetPixelFormatType(buffer);
    if (format != kCVPixelFormatType_OneComponent32Float &&
        format != kCVPixelFormatType_OneComponent8) {
        return fail(@"Apple Vision returned an unsupported mask format.");
    }
    if (CVPixelBufferLockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly) != kCVReturnSuccess) {
        return fail(@"Could not read the Apple Vision mask.");
    }
    size_t width = CVPixelBufferGetWidth(buffer);
    size_t height = CVPixelBufferGetHeight(buffer);
    size_t stride = CVPixelBufferGetBytesPerRow(buffer);
    const uint8_t *base = CVPixelBufferGetBaseAddress(buffer);
    NSMutableData *data = [NSMutableData dataWithLength:width * height];
    uint8_t *out = data.mutableBytes;
    if (base) {
        for (size_t y = 0; y < height; y++) {
            const uint8_t *row = base + y * stride;
            for (size_t x = 0; x < width; x++) {
                if (format == kCVPixelFormatType_OneComponent8) {
                    out[y * width + x] = row[x];
                } else {
                    float value = ((const float *)row)[x];
                    if (!isfinite(value)) value = 0;
                    value = fminf(1, fmaxf(0, value));
                    out[y * width + x] = (uint8_t)lroundf(value * 255);
                }
            }
        }
    }
    CVPixelBufferUnlockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly);
    if (!base) return fail(@"Could not read the Apple Vision mask.");
    NSError *error = nil;
    if (![data writeToFile:path options:NSDataWritingAtomic error:&error]) {
        return fail(error.localizedDescription);
    }
    return 0;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        if (argc != 3) return fail(@"Expected an input image and an output directory.");
        if (@available(macOS 14.0, *)) {
            @try {
                NSString *input = [NSString stringWithUTF8String:argv[1]];
                NSString *output = [NSString stringWithUTF8String:argv[2]];
                NSURL *url = [NSURL fileURLWithPath:input];
                CGImageSourceRef source = CGImageSourceCreateWithURL((__bridge CFURLRef)url, NULL);
                if (!source) return fail(@"Could not open the image.");
                CGImageRef image = CGImageSourceCreateImageAtIndex(source, 0, NULL);
                CFRelease(source);
                if (!image) return fail(@"Could not read the image.");

                VNImageRequestHandler *handler =
                    [[VNImageRequestHandler alloc] initWithCGImage:image options:@{}];
                VNGenerateForegroundInstanceMaskRequest *request =
                    [[VNGenerateForegroundInstanceMaskRequest alloc] init];
                NSError *error = nil;
                BOOL ok = [handler performRequests:@[request] error:&error];
                if (!ok) {
                    CGImageRelease(image);
                    return fail(error.localizedDescription ?: @"Apple Vision could not process the image.");
                }
                VNInstanceMaskObservation *observation = request.results.firstObject;
                NSMutableArray *subjects = [NSMutableArray array];
                size_t width = CGImageGetWidth(image), height = CGImageGetHeight(image);
                if (observation && observation.allInstances.count) {
                    // Limit individual masks for images with many subjects; the
                    // combined mask always includes every detected subject.
                    NSMutableArray<NSIndexSet *> *groups = [NSMutableArray array];
                    [groups addObject:observation.allInstances];
                    if (observation.allInstances.count > 1 && observation.allInstances.count <= 12) {
                        [observation.allInstances enumerateIndexesUsingBlock:^(NSUInteger index, BOOL *stop) {
                            [groups addObject:[NSIndexSet indexSetWithIndex:index]];
                        }];
                    }
                    for (NSUInteger i = 0; i < groups.count; i++) {
                        CVPixelBufferRef mask =
                            [observation generateScaledMaskForImageForInstances:groups[i]
                                                             fromRequestHandler:handler
                                                                          error:&error];
                        if (!mask) {
                            CGImageRelease(image);
                            return fail(error.localizedDescription ?: @"Apple Vision did not return a mask.");
                        }
                        width = CVPixelBufferGetWidth(mask);
                        height = CVPixelBufferGetHeight(mask);
                        NSString *path = [output stringByAppendingPathComponent:
                                          [NSString stringWithFormat:@"mask-%lu.raw", (unsigned long)i]];
                        int result = writeMask(mask, path);
                        CVPixelBufferRelease(mask);
                        if (result) {
                            CGImageRelease(image);
                            return result;
                        }
                        [subjects addObject:@(i)];
                    }
                }
                CGImageRelease(image);
                NSDictionary *result = @{
                    @"width": @(width),
                    @"height": @(height),
                    @"count": @(subjects.count),
                    @"detected": @(observation ? observation.allInstances.count : 0)
                };
                NSData *json = [NSJSONSerialization dataWithJSONObject:result options:0 error:&error];
                if (!json) return fail(@"Could not return the Apple Vision result.");
                fwrite(json.bytes, 1, json.length, stdout);
                return 0;
            } @catch (NSException *exception) {
                return fail(exception.reason ?: @"Apple Vision could not process the image.");
            }
        }
        return fail(@"Automatic background removal requires macOS 14 or later.");
    }
}
