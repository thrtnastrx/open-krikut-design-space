// Native macOS classic Bluetooth helper. Runs separately from Python.
#import <Foundation/Foundation.h>
#import <IOBluetooth/IOBluetooth.h>
#include <errno.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

static const uint32_t MaxFrame = 1024 * 1024;

static void pump(double seconds) {
    @autoreleasepool {
        [[NSRunLoop currentRunLoop] runMode:NSDefaultRunLoopMode
                                 beforeDate:[NSDate dateWithTimeIntervalSinceNow:seconds]];
    }
}

static double now(void) { return [NSProcessInfo processInfo].systemUptime; }

static BOOL writeAll(int fd, const void *buffer, size_t length) {
    const unsigned char *p = buffer;
    while (length) {
        ssize_t n = write(fd, p, length);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return NO;
        p += n;
        length -= (size_t)n;
    }
    return YES;
}

static BOOL readAll(int fd, void *buffer, size_t length) {
    unsigned char *p = buffer;
    while (length) {
        ssize_t n = read(fd, p, length);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return NO;
        p += n;
        length -= (size_t)n;
    }
    return YES;
}

static BOOL sendFrame(char type, NSData *data) {
    uint32_t length = (uint32_t)data.length;
    unsigned char header[5] = {
        (unsigned char)type,
        (unsigned char)(length >> 24),
        (unsigned char)(length >> 16),
        (unsigned char)(length >> 8),
        (unsigned char)length
    };
    return writeAll(STDOUT_FILENO, header, sizeof(header)) &&
           writeAll(STDOUT_FILENO, data.bytes, data.length);
}

static int fail(NSString *message, int code) {
    fprintf(stderr, "%s\n", message.UTF8String);
    return code;
}

static NSString *ioError(NSString *action, IOReturn status) {
    return [NSString stringWithFormat:
        @"macOS Bluetooth %@ failed (0x%08x). Check printer power, Bluetooth pairing, "
         "and other apps using the printer.", action, (unsigned int)status];
}

static int printJSON(id value) {
    NSError *error = nil;
    NSData *data = [NSJSONSerialization dataWithJSONObject:value options:0 error:&error];
    if (!data) return fail(@"Cannot encode Bluetooth helper response.", 1);
    if (!writeAll(STDOUT_FILENO, data.bytes, data.length)) return 1;
    return 0;
}

static IOBluetoothDevice *deviceFor(NSString *address) {
    NSString *normalized = [[address stringByReplacingOccurrencesOfString:@":" withString:@"-"] uppercaseString];
    NSRegularExpression *regex = [NSRegularExpression
        regularExpressionWithPattern:@"^([0-9A-F]{2}-){5}[0-9A-F]{2}$" options:0 error:nil];
    if ([regex numberOfMatchesInString:normalized options:0
                                 range:NSMakeRange(0, normalized.length)] != 1) return nil;
    return [IOBluetoothDevice deviceWithAddressString:normalized];
}

@interface CrycutDelegate : NSObject <IOBluetoothRFCOMMChannelDelegate>
@property BOOL sdpDone;
@property IOReturn sdpStatus;
@property BOOL closed;
@property BOOL outputFailed;
@end

@implementation CrycutDelegate
- (void)sdpQueryComplete:(IOBluetoothDevice *)device status:(IOReturn)status {
    self.sdpStatus = status;
    self.sdpDone = YES;
}
- (void)rfcommChannelData:(IOBluetoothRFCOMMChannel *)channel data:(void *)data length:(size_t)length {
    if (!sendFrame('D', [NSData dataWithBytes:data length:length])) self.outputFailed = YES;
}
- (void)rfcommChannelClosed:(IOBluetoothRFCOMMChannel *)channel {
    self.closed = YES;
}
@end

static void collect(NSArray<IOBluetoothDevice *> *devices, NSMutableDictionary<NSString *, NSString *> *result) {
    for (IOBluetoothDevice *device in devices) {
        NSString *address = [[device.addressString stringByReplacingOccurrencesOfString:@"-" withString:@":"] uppercaseString];
        if (address.length) result[address] = device.name ?: @"";
    }
}

static int discover(double timeout) {
    IOBluetoothHostController *controller = [IOBluetoothHostController defaultController];
    if (!controller) return fail(@"No Bluetooth adapter available.", 1);
    if (controller.powerState != kBluetoothHCIPowerStateON)
        return fail(@"Bluetooth is off or unavailable. Turn it on and allow Bluetooth access "
                     "for this terminal in System Settings > Privacy & Security > Bluetooth.", 1);

    NSMutableDictionary<NSString *, NSString *> *result = [NSMutableDictionary dictionary];
    collect([IOBluetoothDevice pairedDevices], result);
    CrycutDelegate *delegate = [CrycutDelegate new];
    IOBluetoothDeviceInquiry *inquiry = [IOBluetoothDeviceInquiry inquiryWithDelegate:delegate];
    if (!inquiry) return fail(@"Cannot start macOS Bluetooth discovery.", 1);
    inquiry.inquiryLength = (uint8_t)timeout;
    IOReturn status = [inquiry start];
    if (status != kIOReturnSuccess) {
        inquiry.delegate = nil;
        return fail(ioError(@"discovery", status), 1);
    }
    double deadline = now() + timeout;
    while (now() < deadline) pump(0.05);
    collect([inquiry foundDevices], result);
    [inquiry stop];
    inquiry.delegate = nil;

    NSMutableArray *items = [NSMutableArray array];
    for (NSString *address in result)
        [items addObject:@{@"address": address, @"name": result[address]}];
    return printJSON(items);
}

static BOOL isSerial(IOBluetoothSDPDataElement *element, IOBluetoothSDPUUID *serial) {
    if (!element) return NO;
    if ([element getTypeDescriptor] == kBluetoothSDPDataElementTypeUUID)
        return [[element getUUIDValue] isEqualToUUID:serial];
    if ([element getTypeDescriptor] == kBluetoothSDPDataElementTypeDataElementSequence ||
        [element getTypeDescriptor] == kBluetoothSDPDataElementTypeDataElementAlternative) {
        for (IOBluetoothSDPDataElement *child in [element getArrayValue])
            if (isSerial(child, serial)) return YES;
    }
    return NO;
}

static void addSerialChannel(NSMutableSet<NSNumber *> *channels,
                             IOBluetoothSDPServiceRecord *service,
                             IOBluetoothSDPUUID *serial) {
    if (!service || !isSerial([service getAttributeDataElement:1], serial)) return;
    BluetoothRFCOMMChannelID channel = 0;
    if ([service getRFCOMMChannelID:&channel] == kIOReturnSuccess &&
        channel >= 1 && channel <= 30)
        [channels addObject:@(channel)];
}

static NSSet<NSNumber *> *serialChannels(IOBluetoothDevice *device) {
    IOBluetoothSDPUUID *serial = [IOBluetoothSDPUUID uuid16:0x1101];
    NSMutableSet<NSNumber *> *channels = [NSMutableSet set];
    for (IOBluetoothSDPServiceRecord *service in device.services)
        addSerialChannel(channels, service, serial);
    if (channels.count == 0)
        addSerialChannel(channels, [device getServiceRecordForUUID:serial], serial);
    return channels;
}

static int resolve(IOBluetoothDevice *device, double timeout) {
    CrycutDelegate *delegate = [CrycutDelegate new];
    IOReturn status = [device performSDPQuery:delegate];
    if (status != kIOReturnSuccess) return fail(ioError(@"service lookup", status), 1);

    // macOS can update the service timestamp before Serial Port records arrive,
    // and the query callback may never fire. Wait until the channel is present
    // or the lookup times out.
    double deadline = now() + timeout;
    while (!delegate.sdpDone && serialChannels(device).count == 0 && now() < deadline)
        pump(0.02);
    if (delegate.sdpDone && delegate.sdpStatus != kIOReturnSuccess)
        return fail(ioError(@"service lookup", delegate.sdpStatus), 1);

    NSSet<NSNumber *> *channels = serialChannels(device);
    if (channels.count != 1) {
        if (channels.count == 0 && !delegate.sdpDone && now() >= deadline)
            return fail(@"Bluetooth service lookup timed out.", 3);
        return fail([NSString stringWithFormat:
            @"Expected one advertised Serial Port channel, found %lu; use --channel explicitly",
            (unsigned long)channels.count], 2);
    }
    return printJSON(@{@"channel": channels.anyObject});
}

static int connectDevice(IOBluetoothDevice *device, int channelID) {
    CrycutDelegate *delegate = [CrycutDelegate new];
    IOBluetoothRFCOMMChannel *channel = nil;
    IOReturn status = [device openRFCOMMChannelSync:&channel
                                      withChannelID:(BluetoothRFCOMMChannelID)channelID
                                           delegate:delegate];
    if (status != kIOReturnSuccess || !channel)
        return fail(ioError(@"connection", status ? status : kIOReturnError), 1);

    __block BOOL finished = NO;
    __block int result = 0;
    sendFrame('R', [NSData data]);

    dispatch_async(dispatch_get_global_queue(QOS_CLASS_DEFAULT, 0), ^{
        while (YES) {
            @autoreleasepool {
                unsigned char header[5];
                if (!readAll(STDIN_FILENO, header, sizeof(header))) break;
                uint32_t length = ((uint32_t)header[1] << 24) | ((uint32_t)header[2] << 16) |
                                  ((uint32_t)header[3] << 8) | (uint32_t)header[4];
                if (header[0] != 'D' || length > MaxFrame) break;
                NSMutableData *data = [NSMutableData dataWithLength:length];
                if (length && !readAll(STDIN_FILENO, data.mutableBytes, length)) break;
                dispatch_async(dispatch_get_main_queue(), ^{
                    @autoreleasepool {
                        if (finished) return;
                        if (delegate.closed) {
                            sendFrame('E', [@"Printer closed the Bluetooth connection." dataUsingEncoding:NSUTF8StringEncoding]);
                            finished = YES;
                            result = 1;
                            return;
                        }
                        BluetoothRFCOMMMTU mtu = [channel getMTU];
                        if (!mtu) {
                            sendFrame('E', [@"Bluetooth channel reported an invalid packet size." dataUsingEncoding:NSUTF8StringEncoding]);
                            finished = YES;
                            result = 1;
                            return;
                        }
                        NSUInteger offset = 0;
                        while (offset < data.length) {
                            NSUInteger count = MIN((NSUInteger)mtu, data.length - offset);
                            IOReturn written = [channel writeSync:(unsigned char *)data.mutableBytes + offset
                                                          length:(UInt16)count];
                            if (written != kIOReturnSuccess) {
                                sendFrame('E', [ioError(@"write", written) dataUsingEncoding:NSUTF8StringEncoding]);
                                finished = YES;
                                result = 1;
                                return;
                            }
                            offset += count;
                        }
                        sendFrame('W', [NSData data]);
                    }
                });
            }
        }
        dispatch_async(dispatch_get_main_queue(), ^{ finished = YES; });
    });

    while (!finished && !delegate.closed && !delegate.outputFailed) pump(0.05);

    if (!delegate.closed) [channel closeChannel];
    double deadline = now() + 0.5;
    while (!delegate.closed && now() < deadline) pump(0.02);
    [channel setDelegate:nil];
    finished = YES;
    sendFrame('C', [NSData data]);
    return result;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        signal(SIGPIPE, SIG_IGN);
        NSMutableArray<NSString *> *args = [NSMutableArray array];
        for (int i = 1; i < argc; i++) [args addObject:[NSString stringWithUTF8String:argv[i]]];
        if (args.count == 1 && [args[0] isEqualToString:@"self-test"]) {
            // Offline check of the framing protocol; does not access Bluetooth.
            sendFrame('R', [NSData data]);
            unsigned char header[5];
            while (readAll(STDIN_FILENO, header, sizeof(header))) {
                @autoreleasepool {
                    uint32_t length = ((uint32_t)header[1] << 24) | ((uint32_t)header[2] << 16) |
                                      ((uint32_t)header[3] << 8) | (uint32_t)header[4];
                    if (header[0] != 'D' || length > MaxFrame) return 1;
                    NSMutableData *data = [NSMutableData dataWithLength:length];
                    if (length && !readAll(STDIN_FILENO, data.mutableBytes, length)) return 1;
                    sendFrame('W', [NSData data]);
                    sendFrame('D', data);
                }
            }
            sendFrame('C', [NSData data]);
            return 0;
        }
        if (args.count == 2 && [args[0] isEqualToString:@"discover"]) {
            int timeout = args[1].intValue;
            if (timeout < 1 || timeout > 60) return fail(@"Invalid discovery timeout.", 2);
            return discover(timeout);
        }
        if (args.count == 3 && [args[0] isEqualToString:@"resolve"]) {
            IOBluetoothDevice *device = deviceFor(args[1]);
            double timeout = args[2].doubleValue;
            if (!device || !(timeout > 0)) return fail(@"Invalid Bluetooth address or timeout.", 2);
            return resolve(device, timeout);
        }
        if (args.count == 3 && [args[0] isEqualToString:@"connect"]) {
            IOBluetoothDevice *device = deviceFor(args[1]);
            int channel = args[2].intValue;
            if (!device || channel < 1 || channel > 30)
                return fail(@"Invalid Bluetooth address or RFCOMM channel.", 2);
            return connectDevice(device, channel);
        }
        return fail(@"Invalid Open Krikut Design Space Bluetooth helper arguments.", 2);
    }
}
