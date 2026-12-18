/* Universal macOS 11.0+ (arm64 + x86_64) on-device Speech helper for DropSort Voice Agent.
 * Uses Apple's modern Speech.framework (SFSpeechRecognizer + AVAudioEngine) so macOS Sequoia
 * uses the on-device speech engine without triggering legacy 390 MB NSSpeechRecognizer downloads.
 */

#import <AVFoundation/AVFoundation.h>
#import <Foundation/Foundation.h>
#import <Speech/Speech.h>

#include <dispatch/dispatch.h>
#include <errno.h>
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
@property (nonatomic, strong) NSTimer *rotateTimer;
@property (nonatomic, strong) NSTimer *watchdogTimer;
@property (nonatomic, strong) dispatch_queue_t writeQueue;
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

- (void)beginAudioCapture {
    if (self.stopping) {
        return;
    }
    self.audioEngine = [[AVAudioEngine alloc] init];
    AVAudioInputNode *inputNode = [self.audioEngine inputNode];
    AVAudioFormat *format = [inputNode outputFormatForBus:0];
    if (!format || format.channelCount == 0 || format.sampleRate <= 0) {
        [self emitStatus:@"error"
                  detail:@"No active microphone input device detected."
                onDevice:self.recognizer.supportsOnDeviceRecognition];
        [self shutdownWithCode:4];
        return;
    }

    __weak typeof(self) weakSelf = self;
    [inputNode removeTapOnBus:0];
    [inputNode installTapOnBus:0 bufferSize:1024 format:format block:^(AVAudioPCMBuffer * _Nonnull buffer, AVAudioTime * _Nonnull when) {
        __strong typeof(weakSelf) s = weakSelf;
        if (s && s.request && !s.stopping) {
            [s.request appendAudioPCMBuffer:buffer];
        }
    }];

    NSError *err = nil;
    [self.audioEngine prepare];
    if (![self.audioEngine startAndReturnError:&err]) {
        [self emitStatus:@"error"
                  detail:(err.localizedDescription ?: @"Could not start microphone audio capture.")
                onDevice:self.recognizer.supportsOnDeviceRecognition];
        [self shutdownWithCode:5];
        return;
    }

    [self startRecognitionSession];
    [self emitStatus:@"listening"
              detail:@"Listening offline for 'drop …' commands"
            onDevice:self.recognizer.supportsOnDeviceRecognition];

    [self.rotateTimer invalidate];
    self.rotateTimer = [NSTimer scheduledTimerWithTimeInterval:52.0 repeats:YES block:^(NSTimer * _Nonnull timer) {
        __strong typeof(weakSelf) s = weakSelf;
        if (s && !s.stopping) {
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
    req.contextualStrings = @[
        @"drop", @"drop sort", @"drop pause", @"drop resume",
        @"drop organize", @"drop undo", @"drop status", @"drop open", @"drop clean"
    ];
    self.request = req;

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
                    [s emitJSON:@{
                        @"type": @"transcript",
                        @"text": txt,
                        @"final": @(result.isFinal),
                    }];
                }
                if (result.isFinal) {
                    [s startRecognitionSession];
                    return;
                }
            }
            if (error && !s.stopping) {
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
        pid_t parentPid = 0;
        for (int i = 1; i < argc; i++) {
            if (strcmp(argv[i], "--out") == 0 && i + 1 < argc) {
                outPath = [NSString stringWithUTF8String:argv[++i]];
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
        [gController start];
        [[NSRunLoop mainRunLoop] run];
    }
    return 0;
}
