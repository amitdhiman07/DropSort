/* Universal macOS 11.0+ (arm64 + x86_64) on-device Speech helper for DropSort Voice Agent.
 * Uses Apple's modern Speech.framework (SFSpeechRecognizer + AVAudioEngine) so macOS Sequoia
 * uses the on-device speech engine without triggering legacy 390 MB NSSpeechRecognizer downloads.
 *
 * Build (from this folder), then sign the helper first and DropSort.app second:
 *   clang -fobjc-arc -Os -arch arm64 -arch x86_64 -mmacosx-version-min=11.0 -framework Foundation \
 *     -framework AVFoundation -framework Speech -framework CoreAudio macos_speech_helper.m -o DropSortSpeech
 */

#import <AVFoundation/AVFoundation.h>
#import <CoreAudio/CoreAudio.h>
#import <Foundation/Foundation.h>
#import <Speech/Speech.h>

#include <dispatch/dispatch.h>
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

@interface DropSortSpeechController : NSObject <SFSpeechRecognizerDelegate>
@property (nonatomic, strong) SFSpeechRecognizer *recognizer;
@property (nonatomic, strong) AVAudioEngine *audioEngine;
@property (nonatomic, strong) SFSpeechAudioBufferRecognitionRequest *request;
@property (nonatomic, strong) SFSpeechRecognitionTask *task;
@property (nonatomic, copy) NSString *outPath;
@property (nonatomic, assign) pid_t parentPid;
@property (nonatomic, assign) BOOL stopping;
@property (nonatomic, assign) BOOL isHearing;
@property (nonatomic, assign) double noiseFloor;
@property (nonatomic, assign) NSTimeInterval lastHearingEmitTs;
@property (nonatomic, assign) NSTimeInterval lastLoudTs;
@property (nonatomic, strong) NSTimer *rotateTimer;
@property (nonatomic, strong) NSTimer *watchdogTimer;
@property (nonatomic, strong) dispatch_queue_t writeQueue;
@property (nonatomic, copy) NSArray<NSString *> *vocab;
@property (nonatomic, assign) NSInteger sessionId;
@property (nonatomic, assign) NSTimeInterval sessionStartTs;
@property (nonatomic, assign) NSTimeInterval lastTranscriptTs;
@property (atomic, assign) NSTimeInterval lastBufferTs;
@property (nonatomic, assign) NSTimeInterval lastAudioStartTs;
@property (nonatomic, assign) NSInteger restartToken;
@end

@implementation DropSortSpeechController

- (void)emitJSON:(NSDictionary *)obj {
    if (!obj || self.outPath.length == 0) {
        return;
    }
    NSData *data = [NSJSONSerialization dataWithJSONObject:obj options:0 error:nil];
    if (!data) {
        return;
    }
    NSMutableData *line = [data mutableCopy];
    [line appendBytes:"\n" length:1];
    dispatch_sync(self.writeQueue, ^{
        FILE *fp = fopen(self.outPath.UTF8String, "ab");
        if (fp) {
            fwrite(line.bytes, 1, line.length, fp);
            fflush(fp);
            fclose(fp);
        }
    });
}

- (void)emitStatus:(NSString *)state detail:(NSString *)detail onDevice:(BOOL)onDevice {
    [self emitJSON:@{
        @"type": @"status",
        @"state": state ?: @"error",
        @"detail": detail ?: @"",
        @"on_device": @(onDevice),
    }];
}

- (void)shutdownWithCode:(int)code {
    self.stopping = YES;
    [self.rotateTimer invalidate];
    self.rotateTimer = nil;
    [self.watchdogTimer invalidate];
    self.watchdogTimer = nil;
    if (self.task) {
        [self.task cancel];
        self.task = nil;
    }
    if (self.request) {
        [self.request endAudio];
        self.request = nil;
    }
    if (self.audioEngine.isRunning) {
        [self.audioEngine stop];
        [[self.audioEngine inputNode] removeTapOnBus:0];
    }
    exit(code);
}

- (void)start {
    self.writeQueue = dispatch_queue_create("com.dropsort.speech.write", DISPATCH_QUEUE_SERIAL);
    [self emitJSON:@{@"type": @"pid", @"pid": @((long long)getpid())}];
    self.recognizer = [[SFSpeechRecognizer alloc] initWithLocale:[NSLocale localeWithLocaleIdentifier:@"en-US"]];
    if (!self.recognizer) {
        self.recognizer = [[SFSpeechRecognizer alloc] init];
    }
    if (!self.recognizer) {
        [self emitStatus:@"error" detail:@"macOS Speech Recognition is unavailable for this locale." onDevice:NO];
        [self shutdownWithCode:1];
        return;
    }
    self.recognizer.delegate = self;

    __weak typeof(self) weakSelf = self;
    if (self.parentPid > 1) {
        self.watchdogTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 repeats:YES block:^(NSTimer * _Nonnull timer) {
            __strong typeof(weakSelf) s = weakSelf;
            if (!s) {
                return;
            }
            if (kill(s.parentPid, 0) != 0 && errno == ESRCH) {
                [s shutdownWithCode:0];
            }
        }];
    }

    [SFSpeechRecognizer requestAuthorization:^(SFSpeechRecognizerAuthorizationStatus speechStatus) {
        dispatch_async(dispatch_get_main_queue(), ^{
            __strong typeof(weakSelf) s = weakSelf;
            if (!s || s.stopping) {
                return;
            }
            if (speechStatus != SFSpeechRecognizerAuthorizationStatusAuthorized) {
                [s emitStatus:@"denied"
                       detail:@"Enable DropSort Voice in System Settings → Privacy & Security → Speech Recognition (and Microphone), then click Restart."
                     onDevice:s.recognizer.supportsOnDeviceRecognition];
                [s shutdownWithCode:2];
                return;
            }
            [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL micGranted) {
                dispatch_async(dispatch_get_main_queue(), ^{
                    __strong typeof(weakSelf) ss = weakSelf;
                    if (!ss || ss.stopping) {
                        return;
                    }
                    if (!micGranted) {
                        [ss emitStatus:@"denied"
                                detail:@"Enable DropSort Voice in System Settings → Privacy & Security → Microphone, then click Restart."
                              onDevice:ss.recognizer.supportsOnDeviceRecognition];
                        [ss shutdownWithCode:3];
                        return;
                    }
                    [ss beginAudioCapture];
                });
            }];
        });
    }];
}

/* Start capturing from the current default microphone. Returns nil when it works, else what went wrong. */
- (NSString *)startAudioEngine {
    self.lastAudioStartTs = [[NSDate date] timeIntervalSince1970];
    self.lastBufferTs = self.lastAudioStartTs;
    self.audioEngine = [[AVAudioEngine alloc] init];
    AVAudioInputNode *inputNode = [self.audioEngine inputNode];
    AVAudioFormat *format = [inputNode outputFormatForBus:0];
    if (!format || format.channelCount == 0 || format.sampleRate <= 0) {
        self.audioEngine = nil;
        return @"No active microphone input device detected.";
    }

    __weak typeof(self) weakSelf = self;
    [inputNode removeTapOnBus:0];
    [inputNode installTapOnBus:0 bufferSize:1024 format:format block:^(AVAudioPCMBuffer * _Nonnull buffer, AVAudioTime * _Nonnull when) {
        __strong typeof(weakSelf) s = weakSelf;
        if (!s || s.stopping) {
            return;
        }
        s.lastBufferTs = [[NSDate date] timeIntervalSince1970];
        if (s.request) {
            [s.request appendAudioPCMBuffer:buffer];
        }
        // Adaptive ambient noise-floor calibration so room fan stays calm and only speech triggers hearing blinks
        AVAudioFrameCount frames = buffer.frameLength;
        float *const *chData = buffer.floatChannelData;
        if (frames > 0 && chData && chData[0]) {
            float *samples = chData[0];
            double sumSq = 0.0;
            for (AVAudioFrameCount i = 0; i < frames; i++) {
                double v = (double)samples[i];
                sumSq += v * v;
            }
            double rms = sqrt(sumSq / (double)frames);
            if (s.noiseFloor <= 0.0) {
                s.noiseFloor = fmax(0.008, fmin(0.045, rms));
            }
            double thresh = fmax(0.030, s.noiseFloor * 1.90);
            NSTimeInterval now = [[NSDate date] timeIntervalSince1970];
            BOOL loud = rms >= thresh;
            if (!loud) {
                s.noiseFloor = fmax(0.008, fmin(0.045, s.noiseFloor * 0.94 + rms * 0.06));
            } else {
                s.lastLoudTs = now;
            }
            BOOL active = loud || (now - s.lastLoudTs) < 0.40;
            if (active != s.isHearing || (active && (now - s.lastHearingEmitTs) >= 0.16)) {
                s.isHearing = active;
                s.lastHearingEmitTs = now;
                double norm = active ? fmin(1.0, (rms - thresh * 0.6) / fmax(0.02, thresh * 1.6)) : 0.0;
                [s emitJSON:@{
                    @"type": @"hearing",
                    @"active": @(active),
                    @"level": @(fmax(0.0, norm)),
                }];
            }
        }
    }];

    NSError *err = nil;
    [self.audioEngine prepare];
    if (![self.audioEngine startAndReturnError:&err]) {
        [inputNode removeTapOnBus:0];
        self.audioEngine = nil;
        return err.localizedDescription ?: @"Could not start microphone audio capture.";
    }
    return nil;
}

/* The microphone changed or went quiet (AirPods connected, headset unplugged, Mac woke up): reopen it.
 * If no microphone is ready yet, the one-second timer keeps trying. */
- (void)restartAudio {
    if (self.stopping) {
        return;
    }
    if (self.audioEngine) {
        [[self.audioEngine inputNode] removeTapOnBus:0];
        [self.audioEngine stop];
        self.audioEngine = nil;
    }
    self.noiseFloor = 0.0;  // a different microphone has a different background level
    if (self.isHearing) {
        self.isHearing = NO;
        [self emitJSON:@{@"type": @"hearing", @"active": @NO, @"level": @0.0}];
    }
    if ([self startAudioEngine] == nil) {
        [self startRecognitionSession];  // the new microphone may use another audio format
    }
}

/* Devices announce a change several times in a row: act once, when it has settled. */
- (void)scheduleAudioRestart {
    NSInteger token = ++self.restartToken;
    __weak typeof(self) weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.6 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        __strong typeof(weakSelf) s = weakSelf;
        if (s && token == s.restartToken) {
            [s restartAudio];
        }
    });
}

- (void)watchAudioDevices {
    __weak typeof(self) weakSelf = self;
    [[NSNotificationCenter defaultCenter] addObserverForName:AVAudioEngineConfigurationChangeNotification
                                                      object:nil
                                                       queue:[NSOperationQueue mainQueue]
                                                  usingBlock:^(NSNotification * _Nonnull note) {
        __strong typeof(weakSelf) s = weakSelf;
        if (s && note.object == s.audioEngine && !s.audioEngine.isRunning) {
            [s scheduleAudioRestart];
        }
    }];
    AudioObjectPropertyAddress addr = {
        kAudioHardwarePropertyDefaultInputDevice, kAudioObjectPropertyScopeGlobal, 0 /* main element */
    };
    AudioObjectAddPropertyListenerBlock(kAudioObjectSystemObject, &addr, dispatch_get_main_queue(),
                                        ^(UInt32 count, const AudioObjectPropertyAddress * _Nonnull changed) {
        (void)count;
        (void)changed;
        [weakSelf scheduleAudioRestart];
    });
}

- (void)beginAudioCapture {
    if (self.stopping) {
        return;
    }
    NSString *problem = [self startAudioEngine];
    if (problem) {
        [self emitStatus:@"error" detail:problem onDevice:self.recognizer.supportsOnDeviceRecognition];
        [self shutdownWithCode:4];
        return;
    }
    [self watchAudioDevices];

    __weak typeof(self) weakSelf = self;
    [self startRecognitionSession];
    [self emitStatus:@"listening"
              detail:@"Listening offline for 'drop …' commands"
            onDevice:self.recognizer.supportsOnDeviceRecognition];

    // Recognition sessions are limited to ~1 minute. Rotate only while the room is quiet so a
    // sentence is never cut in half; force a rotation at 58 s as a last resort.
    [self.rotateTimer invalidate];
    self.rotateTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 repeats:YES block:^(NSTimer * _Nonnull timer) {
        __strong typeof(weakSelf) s = weakSelf;
        if (!s || s.stopping) {
            return;
        }
        NSTimeInterval now = [[NSDate date] timeIntervalSince1970];
        // Safety net for changes macOS doesn't announce: capture stopped, or no sound data arriving
        BOOL dead = !s.audioEngine.isRunning || (now - s.lastBufferTs) > 4.0;
        if (dead && (now - s.lastAudioStartTs) > 4.0) {
            [s restartAudio];
            return;
        }
        NSTimeInterval age = now - s.sessionStartTs;
        BOOL quiet = !s.isHearing && (now - s.lastTranscriptTs) > 1.5;
        if ((age >= 45.0 && quiet) || age >= 58.0) {
            [s startRecognitionSession];
        }
    }];
}

- (void)startRecognitionSession {
    if (self.stopping || !self.recognizer) {
        return;
    }
    if (self.task) {
        [self.task cancel];
        self.task = nil;
    }
    if (self.request) {
        [self.request endAudio];
        self.request = nil;
    }

    SFSpeechAudioBufferRecognitionRequest *req = [[SFSpeechAudioBufferRecognitionRequest alloc] init];
    req.shouldReportPartialResults = YES;
    if (self.recognizer.supportsOnDeviceRecognition) {
        req.requiresOnDeviceRecognition = YES;
    }
    if (@available(macOS 13.0, *)) {
        req.addsPunctuation = NO;
    }
    NSArray<NSString *> *base = @[
        @"drop", @"drop folder", @"hey drop", @"dropsort",
        @"drop sort", @"drop pause", @"drop resume", @"drop organize", @"drop undo",
        @"drop status", @"drop open", @"drop clean", @"drop find", @"drop move", @"drop help"
    ];
    NSMutableArray<NSString *> *ctx = [base mutableCopy];
    for (NSString *v in self.vocab) {
        if (v.length > 0 && ![ctx containsObject:v] && ctx.count < 100) {
            [ctx addObject:v];
        }
    }
    req.contextualStrings = ctx;
    self.request = req;
    self.sessionId += 1;
    self.sessionStartTs = [[NSDate date] timeIntervalSince1970];
    NSInteger sid = self.sessionId;

    __weak typeof(self) weakSelf = self;
    self.task = [self.recognizer recognitionTaskWithRequest:req resultHandler:^(SFSpeechRecognitionResult * _Nullable result, NSError * _Nullable error) {
        dispatch_async(dispatch_get_main_queue(), ^{
            __strong typeof(weakSelf) s = weakSelf;
            if (!s || s.stopping) {
                return;
            }
            if (result) {
                NSString *txt = result.bestTranscription.formattedString ?: @"";
                if (txt.length > 0) {
                    if (sid != s.sessionId) {
                        return;  // late result from a session we already rotated away from
                    }
                    s.lastTranscriptTs = [[NSDate date] timeIntervalSince1970];
                    [s emitJSON:@{
                        @"type": @"transcript",
                        @"text": txt,
                        @"final": @(result.isFinal),
                        @"session": @(sid),
                    }];
                }
                if (result.isFinal && sid == s.sessionId) {
                    [s startRecognitionSession];
                    return;
                }
            }
            if (error && !s.stopping && sid == s.sessionId) {
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.35 * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
                    __strong typeof(weakSelf) ss = weakSelf;
                    if (ss && !ss.stopping) {
                        [ss startRecognitionSession];
                    }
                });
            }
        });
    }];
}

@end

static DropSortSpeechController *gController = nil;

static void handleSignal(int sig) {
    (void)sig;
    dispatch_async(dispatch_get_main_queue(), ^{
        if (gController) {
            [gController shutdownWithCode:0];
        } else {
            exit(0);
        }
    });
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSString *outPath = nil;
        NSString *vocabPath = nil;
        pid_t parentPid = 0;
        for (int i = 1; i < argc; i++) {
            if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
                outPath = [NSString stringWithUTF8String:argv[++i]];
            } else if (strcmp(argv[i], "--vocab") == 0 && i + 1 < argc) {
                vocabPath = [NSString stringWithUTF8String:argv[++i]];
            } else if (strcmp(argv[i], "--parent-pid") == 0 && i + 1 < argc) {
                parentPid = (pid_t)atoi(argv[++i]);
            }
        }
        if (outPath.length == 0) {
            return 1;
        }

        signal(SIGTERM, handleSignal);
        signal(SIGINT, handleSignal);

        gController = [[DropSortSpeechController alloc] init];
        gController.outPath = outPath;
        gController.parentPid = parentPid;
        if (vocabPath.length > 0) {
            NSString *raw = [NSString stringWithContentsOfFile:vocabPath encoding:NSUTF8StringEncoding error:nil];
            NSMutableArray<NSString *> *items = [NSMutableArray array];
            for (NSString *line in [raw componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]]) {
                NSString *t = [line stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceCharacterSet]];
                if (t.length > 0) {
                    [items addObject:t];
                }
            }
            gController.vocab = items;
        }
        [gController start];
        [[NSRunLoop mainRunLoop] run];
    }
    return 0;
}
