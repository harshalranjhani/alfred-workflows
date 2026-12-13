#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonDigest.h>
#import <fcntl.h>
#import <spawn.h>

extern char **environ;

// One binary, three roles, all talking to Cider's local RPC API (http://localhost:10767):
//   cider filter <query>                 Alfred Script Filter JSON for the `cider` keyword
//   cider run <action>                   perform an action, print the notification text
//   cider ui <command> <track> <tab> <line> [selection]   JSON updates for the Alfred 6 panel

typedef NS_ENUM(NSInteger, CiderError) { CiderOffline = 1, CiderUnauthorized, CiderBadResponse };
static NSString *const kDomain = @"cider";
#define B(x) ((x) ? @YES : @NO)  // real JSON booleans

#pragma mark - Small helpers

static NSString *env(NSString *key, NSString *fallback) {
    NSString *value = NSProcessInfo.processInfo.environment[key];
    return value.length ? value : fallback;
}
static NSString *token(void) {
    return [env(@"cider_token", @"") stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet];
}
static NSString *cacheDir(NSString *sub) {
    NSString *root = env(@"CIDER_CACHE_DIR", [NSHomeDirectory() stringByAppendingPathComponent:@"Library/Caches/local.harshal.cider"]);
    NSString *dir = sub ? [root stringByAppendingPathComponent:sub] : root;
    [NSFileManager.defaultManager createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil];
    return dir;
}
static NSString *str(id value) { return [value isKindOfClass:NSString.class] ? value : nil; }
static NSNumber *num(id value) { return [value isKindOfClass:NSNumber.class] ? value : nil; }
static NSDictionary *dict(id value) { return [value isKindOfClass:NSDictionary.class] ? value : nil; }
static NSArray *array(id value) { return [value isKindOfClass:NSArray.class] ? value : nil; }

static NSString *timestamp(double seconds) {
    long s = (long)MAX(0, floor(seconds));
    if (s >= 3600) return [NSString stringWithFormat:@"%ld:%02ld:%02ld", s / 3600, s / 60 % 60, s % 60];
    return [NSString stringWithFormat:@"%ld:%02ld", s / 60, s % 60];
}
static NSString *joined(NSArray *parts, NSString *separator) {
    NSMutableArray *kept = [NSMutableArray array];
    for (id part in parts) if ([part isKindOfClass:NSString.class] && [part length]) [kept addObject:part];
    return [kept componentsJoinedByString:separator];
}
static NSString *sha1(NSString *text) {
    unsigned char digest[CC_SHA1_DIGEST_LENGTH];
    NSData *data = [text dataUsingEncoding:NSUTF8StringEncoding];
    CC_SHA1(data.bytes, (CC_LONG)data.length, digest);
    NSMutableString *hex = [NSMutableString string];
    for (int i = 0; i < 10; i++) [hex appendFormat:@"%02x", digest[i]];
    return hex;
}
static void printJSON(id object) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:object options:0 error:nil];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
}

#pragma mark - Cider API

static NSURLSession *session(void) {
    static NSURLSession *shared;
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        NSURLSessionConfiguration *config = NSURLSessionConfiguration.ephemeralSessionConfiguration;
        config.timeoutIntervalForRequest = 1.5;  // each request also sets its own timeout
        config.timeoutIntervalForResource = 8;
        config.connectionProxyDictionary = @{};
        config.HTTPMaximumConnectionsPerHost = 8;
        shared = [NSURLSession sessionWithConfiguration:config];
    });
    return shared;
}
static NSData *load(NSURLRequest *request, NSInteger *status) {
    __block NSData *result;
    __block NSInteger code = 0;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    [[session() dataTaskWithRequest:request completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        if (!error) result = data ?: [NSData data];
        code = [response isKindOfClass:NSHTTPURLResponse.class] ? ((NSHTTPURLResponse *)response).statusCode : 0;
        dispatch_semaphore_signal(done);
    }] resume];
    dispatch_semaphore_wait(done, DISPATCH_TIME_FOREVER);
    if (status) *status = code;
    return result;
}
// Calls Cider and returns parsed JSON, or nil with a CiderError code. Cider answers locally in
// milliseconds, so a short timeout keeps a hung Cider from stalling Alfred.
static id apiWithTimeout(NSString *method, NSString *path, NSDictionary *body, NSTimeInterval timeout, NSError **error) {
    NSURL *url = [NSURL URLWithString:[env(@"CIDER_URL", @"http://localhost:10767") stringByAppendingString:path]];
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url];
    request.HTTPMethod = method;
    request.timeoutInterval = timeout;
    [request setValue:token() forHTTPHeaderField:@"apptoken"];
    if (body) {
        request.HTTPBody = [NSJSONSerialization dataWithJSONObject:body options:0 error:nil];
        [request setValue:@"application/json" forHTTPHeaderField:@"Content-Type"];
    }
    NSInteger status = 0;
    NSData *data = load(request, &status);
    if (!data) {
        if (error) *error = [NSError errorWithDomain:kDomain code:CiderOffline userInfo:nil];
        return nil;
    }
    id json = data.length ? [NSJSONSerialization JSONObjectWithData:data options:NSJSONReadingFragmentsAllowed error:nil] : nil;
    if (status == 401 || status == 403 || [str(dict(json)[@"error"]) isEqualToString:@"UNAUTHORIZED_APP_TOKEN"]) {
        if (error) *error = [NSError errorWithDomain:kDomain code:CiderUnauthorized userInfo:nil];
        return nil;
    }
    if (status >= 400 || !json) {
        if (error) *error = [NSError errorWithDomain:kDomain code:CiderBadResponse userInfo:nil];
        return nil;
    }
    return json;
}
static id api(NSString *method, NSString *path, NSDictionary *body, NSError **error) {
    return apiWithTimeout(method, path, body, 1.5, error);
}
static id playback(NSString *method, NSString *path, NSDictionary *body, NSError **error) {
    return api(method, [@"/api/v1/playback" stringByAppendingString:path], body, error);
}

// Current track (nil when nothing is loaded), play state and toggles, fetched in parallel.
// Shuffle and repeat come with now-playing. `slow` also reads volume and autoplay, which the
// panel checks every few seconds instead of on every tick.
static NSDictionary *playerState(BOOL slow, NSError **error) {
    NSArray *paths = slow ? @[@"/now-playing", @"/is-playing", @"/volume", @"/autoplay"] : @[@"/now-playing", @"/is-playing"];
    NSMutableArray *results = [NSMutableArray array];
    for (NSUInteger i = 0; i < paths.count; i++) [results addObject:NSNull.null];
    __block NSError *failure;
    dispatch_apply(paths.count, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t i) {
        NSError *e;
        id json = playback(@"GET", paths[i], nil, &e);
        @synchronized (results) {
            if (json) results[i] = json;
            else if (i == 0 || e.code == CiderUnauthorized) failure = failure.code == CiderUnauthorized ? failure : e;
        }
    });
    if (failure) {
        if (error) *error = failure;
        return nil;
    }
    NSDictionary *info = dict(dict(results[0])[@"info"]);
    NSNumber *shuffle = num(info[@"shuffleMode"]), *repeat = num(info[@"repeatMode"]);
    if (!shuffle || !repeat) {  // nothing loaded, or an older Cider without these fields
        shuffle = num(dict(playback(@"GET", @"/shuffle-mode", nil, nil))[@"value"]);
        repeat = num(dict(playback(@"GET", @"/repeat-mode", nil, nil))[@"value"]);
    }
    if (!dict(info[@"playParams"])) info = nil;
    NSMutableDictionary *state = [NSMutableDictionary dictionary];
    if (info) state[@"info"] = info;
    state[@"playing"] = B(info && [num(dict(results[1])[@"is_playing"]) boolValue]);
    state[@"shuffle"] = shuffle ?: @0;
    state[@"repeat"] = repeat ?: @0;
    if (slow) {
        NSNumber *volume = num(dict(results[2])[@"volume"]);
        if (volume) state[@"volume"] = volume;
        state[@"autoplay"] = B([num(dict(results[3])[@"value"]) boolValue]);
    }
    return state;
}

static NSString *trackID(NSDictionary *info) {
    NSDictionary *params = dict(info[@"playParams"]) ?: dict(dict(info[@"attributes"])[@"playParams"]);
    id value = params[@"catalogId"] ?: params[@"id"];
    return [value isKindOfClass:NSNumber.class] ? [value stringValue] : str(value);
}
static double position(NSDictionary *info) { return [num(info[@"currentPlaybackTime"]) doubleValue]; }
static double duration(NSDictionary *info) { return [num(info[@"durationInMillis"]) doubleValue] / 1000; }

#pragma mark - Artwork and lyrics cache

static NSString *artworkURL(NSDictionary *artwork, int size) {
    NSString *url = str(artwork[@"url"]);
    if (!url.length) return nil;
    NSString *dims = [NSString stringWithFormat:@"%dx%d", size, size];
    url = [url stringByReplacingOccurrencesOfString:@"{w}x{h}" withString:dims];
    return [url stringByReplacingOccurrencesOfString:@"{w}" withString:@(size).stringValue];
}
// Returns a local file for the artwork, downloading it once. Nil if it cannot be fetched.
static NSString *artworkFile(NSDictionary *artwork, int size, NSTimeInterval download) {
    NSString *url = artworkURL(artwork, size);
    if (![url hasPrefix:@"https://"]) return nil;
    NSString *path = [cacheDir(@"art") stringByAppendingPathComponent:[sha1(url) stringByAppendingPathExtension:@"png"]];
    if ([NSFileManager.defaultManager fileExistsAtPath:path]) return path;
    if (!download) return nil;
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:[NSURL URLWithString:url]];
    request.timeoutInterval = download;
    NSInteger status = 0;
    NSData *data = load(request, &status);
    if (status != 200 || data.length < 100) return nil;
    return [data writeToFile:path atomically:YES] ? path : nil;
}
// Keeps the artwork cache small: removes the oldest files beyond 300.
static void pruneArtwork(void) {
    NSString *dir = cacheDir(@"art");
    NSArray *keys = @[NSURLContentModificationDateKey];
    NSArray *files = [NSFileManager.defaultManager contentsOfDirectoryAtURL:[NSURL fileURLWithPath:dir] includingPropertiesForKeys:keys options:0 error:nil];
    if (files.count <= 300) return;
    files = [files sortedArrayUsingComparator:^NSComparisonResult(NSURL *a, NSURL *b) {
        NSDate *x, *y;
        [a getResourceValue:&x forKey:NSURLContentModificationDateKey error:nil];
        [b getResourceValue:&y forKey:NSURLContentModificationDateKey error:nil];
        return [x compare:y];
    }];
    for (NSUInteger i = 0; i + 300 < files.count; i++) [NSFileManager.defaultManager removeItemAtURL:files[i] error:nil];
}

// Synced lyric lines [{start, text}], cached per track. Empty when the track has none.
// Without `fetch`, returns nil when the lyrics aren't cached yet.
static NSArray *lyricsFor(NSString *track, BOOL fetch) {
    if (!track.length || [track rangeOfString:@"^[A-Za-z0-9._-]+$" options:NSRegularExpressionSearch].location == NSNotFound) return @[];
    NSString *path = [cacheDir(@"lyrics") stringByAppendingPathComponent:[track stringByAppendingPathExtension:@"json"]];
    NSDictionary *attrs = [NSFileManager.defaultManager attributesOfItemAtPath:path error:nil];
    NSArray *cached = array([NSJSONSerialization JSONObjectWithData:[NSData dataWithContentsOfFile:path] ?: [NSData data] options:0 error:nil]);
    // Tracks without lyrics are retried after ten minutes.
    if (cached && (cached.count || -[attrs.fileModificationDate timeIntervalSinceNow] < 600)) return cached;
    if (!fetch) return nil;

    // Cider may have to fetch these from Apple, so allow longer than for playback calls.
    NSError *error;
    id json = apiWithTimeout(@"GET", [@"/api/v2/lyrics/" stringByAppendingString:track], nil, 5, &error);
    NSArray *raw = array(dict(dict(json)[@"data"])[@"lines"]);
    if (!raw) raw = array(apiWithTimeout(@"GET", [@"/api/v1/lyrics/" stringByAppendingString:track], nil, 5, nil));  // older Cider builds
    if (!raw && error.code == CiderOffline) return @[];
    NSMutableArray *lines = [NSMutableArray array];
    for (NSDictionary *line in raw ?: @[]) {
        NSNumber *start = num(dict(line)[@"start"]);
        if (!start) continue;
        NSString *text = [str(line[@"text"]) stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet] ?: @"";
        [lines addObject:@{@"start": start, @"text": text}];
    }
    [[NSJSONSerialization dataWithJSONObject:lines options:0 error:nil] writeToFile:path atomically:YES];
    return lines;
}
static NSArray *lyrics(NSString *track) { return lyricsFor(track, YES); }
// Index of the line being sung at `time`, or -1 before the first line.
static NSInteger lyricIndex(NSArray *lines, double time) {
    NSInteger index = -1;
    for (NSUInteger i = 0; i < lines.count; i++) {
        if ([lines[i][@"start"] doubleValue] <= time + 0.25) index = (NSInteger)i;
        else break;
    }
    return index;
}

static NSArray *queue(NSError **error) { return array(playback(@"GET", @"/queue", nil, error)); }
static NSDictionary *queueAttributes(NSDictionary *item) { return dict(item[@"attributes"]) ?: @{}; }
static NSInteger currentQueueIndex(NSArray *items, NSString *track) {
    for (NSUInteger i = 0; i < items.count; i++) {
        NSString *ident = str(items[i][@"id"]);
        if (track && ([ident isEqualToString:track] || [trackID(items[i]) isEqualToString:track])) return (NSInteger)i;
    }
    return -1;
}
// Downloads missing queue thumbnails in parallel for at most `limit` seconds.
static void prefetchThumbnails(NSArray *items, NSTimeInterval limit) {
    dispatch_group_t group = dispatch_group_create();
    for (NSDictionary *item in items) {
        NSDictionary *artwork = dict(queueAttributes(item)[@"artwork"]);
        if (!artwork || artworkFile(artwork, 120, 0)) continue;
        dispatch_group_async(group, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0), ^{ artworkFile(artwork, 120, limit); });
    }
    dispatch_group_wait(group, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(limit * NSEC_PER_SEC)));
}

#pragma mark - Actions

static NSString *repeatLabel(NSInteger mode) { return mode == 1 ? @"One" : mode == 2 ? @"All" : @"Off"; }

// Parses "1:30", "90", "+15" or "-10" into an absolute position. NAN if invalid.
static double parseSeek(NSString *text, double current) {
    text = [text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    NSRegularExpression *re = [NSRegularExpression regularExpressionWithPattern:@"^([+-])?(?:(\\d{1,2}):)?(\\d{1,4})$" options:0 error:nil];
    NSTextCheckingResult *m = [re firstMatchInString:text options:0 range:NSMakeRange(0, text.length)];
    if (!m) return NAN;
    NSString *sign = [m rangeAtIndex:1].location != NSNotFound ? [text substringWithRange:[m rangeAtIndex:1]] : @"";
    BOOL hasMinutes = [m rangeAtIndex:2].location != NSNotFound;
    double minutes = hasMinutes ? [[text substringWithRange:[m rangeAtIndex:2]] doubleValue] : 0;
    double seconds = [[text substringWithRange:[m rangeAtIndex:3]] doubleValue];
    if (hasMinutes && seconds >= 60) return NAN;
    double value = minutes * 60 + seconds;
    if ([sign isEqualToString:@"+"]) return current + value;
    if ([sign isEqualToString:@"-"]) return MAX(0, current - value);
    return value;
}
// Parses "40", "+10" or "-10" into a 0-100 volume. -1 if invalid.
static long parseVolume(NSString *text, double current) {
    text = [text stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    if ([text rangeOfString:@"^[+-]?\\d{1,3}$" options:NSRegularExpressionSearch].location == NSNotFound) return -1;
    long value = text.integerValue;
    if ([text hasPrefix:@"+"] || [text hasPrefix:@"-"]) return MIN(100, MAX(0, lround(current * 100) + value));
    return value <= 100 ? value : -1;
}

// Performs one action. Returns the message to show, or nil with an error message in `failure`.
static NSString *perform(NSString *action, NSString **failure) {
    NSArray *parts = [action componentsSeparatedByString:@":"];
    NSString *name = parts.firstObject, *arg = parts.count > 1 ? parts[1] : @"";
    NSDictionary *simple = @{
        @"playpause": @[@"/playpause", @"Toggled play/pause"], @"play": @[@"/play", @"Playing"],
        @"pause": @[@"/pause", @"Paused"], @"next": @[@"/next", @"Skipped to the next track"],
        @"previous": @[@"/previous", @"Back to the previous track"], @"stop": @[@"/stop", @"Stopped playback"],
        @"library": @[@"/add-to-library", @"Added to your library"], @"queue-clear": @[@"/queue/clear-queue", @"Cleared the queue"],
    };
    NSError *error;
    id ok = nil;
    NSString *message = nil;
    if (simple[name] && parts.count == 1) {
        ok = playback(@"POST", simple[name][0], nil, &error);
        message = simple[name][1];
    } else if ([name isEqualToString:@"favorite"] && parts.count == 1) {
        if ((ok = playback(@"POST", @"/add-to-library", nil, &error))) ok = playback(@"POST", @"/set-rating", @{@"rating": @1}, &error);
        message = @"Added to favorites";
    } else if ([name isEqualToString:@"autoplay"] || [name isEqualToString:@"shuffle"] || [name isEqualToString:@"repeat"]) {
        NSString *path = [@"/toggle-" stringByAppendingString:name];
        if ((ok = playback(@"POST", path, nil, &error))) {
            usleep(150000);
            NSString *getter = [name isEqualToString:@"autoplay"] ? @"/autoplay" : [name stringByAppendingString:@"-mode"];
            if (![getter hasPrefix:@"/"]) getter = [@"/" stringByAppendingString:getter];
            NSInteger value = [num(dict(playback(@"GET", getter, nil, nil))[@"value"]) integerValue];
            NSString *title = [name isEqualToString:@"autoplay"] ? @"Autoplay" : [name capitalizedString];
            message = [name isEqualToString:@"repeat"] ? [NSString stringWithFormat:@"Repeat: %@", repeatLabel(value)]
                                                       : [NSString stringWithFormat:@"%@ %@", title, value ? @"on" : @"off"];
        }
    } else if ([name isEqualToString:@"volume"] && parts.count == 2) {
        double current = [num(dict(playback(@"GET", @"/volume", nil, &error))[@"volume"]) doubleValue];
        long volume = error ? -1 : parseVolume(arg, current);
        if (error) { /* reported below */ }
        else if (volume < 0) { *failure = @"Volume must be a whole number from 0 to 100"; return nil; }
        else {
            ok = playback(@"POST", @"/volume", @{@"volume": @(volume / 100.0)}, &error);
            message = [NSString stringWithFormat:@"Volume %ld%%", volume];
        }
    } else if ([name isEqualToString:@"seek"] && parts.count >= 2) {
        // Arrives as seek:1:30 too, so rejoin everything after the first colon.
        NSString *time = [[parts subarrayWithRange:NSMakeRange(1, parts.count - 1)] componentsJoinedByString:@":"];
        NSDictionary *info = dict(dict(playback(@"GET", @"/now-playing", nil, &error))[@"info"]);
        if (!error && !dict(info[@"playParams"])) { *failure = @"Nothing is playing"; return nil; }
        double target = error ? 0 : parseSeek(time, position(info));
        if (error) { /* reported below */ }
        else if (isnan(target)) { *failure = @"Use a time like 1:30, 90 or +15"; return nil; }
        else if (target >= duration(info)) { *failure = [NSString stringWithFormat:@"The track is only %@ long", timestamp(duration(info))]; return nil; }
        else {
            ok = playback(@"POST", @"/seek", @{@"position": @(target)}, &error);
            message = [NSString stringWithFormat:@"Jumped to %@", timestamp(target)];
        }
    } else if ([name isEqualToString:@"lyric"] && parts.count == 2 && [arg rangeOfString:@"^\\d+(\\.\\d+)?$" options:NSRegularExpressionSearch].location != NSNotFound) {
        ok = playback(@"POST", @"/seek", @{@"position": @(MAX(0, arg.doubleValue - 0.25))}, &error);
        message = [NSString stringWithFormat:@"Jumped to %@", timestamp(arg.doubleValue)];
    } else if ([@[@"queue-play", @"queue-remove", @"queue-up", @"queue-down"] containsObject:name] && parts.count == 3) {
        // queue-<op>:<index>:<track id>; the id guards against the queue changing since it was listed.
        NSInteger index = [arg integerValue];
        NSArray *items = queue(&error);
        if (error) { /* reported below */ }
        else if ([arg rangeOfString:@"^\\d{1,5}$" options:NSRegularExpressionSearch].location == NSNotFound || index >= (NSInteger)items.count ||
                 ![str(items[index][@"id"]) isEqualToString:parts[2]]) {
            *failure = @"The queue changed. Open it again and retry.";
            return nil;
        } else if ([name isEqualToString:@"queue-play"]) {
            ok = playback(@"POST", @"/queue/change-to-index", @{@"index": @(index)}, &error);
            message = [NSString stringWithFormat:@"Playing %@", str(queueAttributes(items[index])[@"name"]) ?: @"track"];
        } else if ([name isEqualToString:@"queue-remove"]) {
            ok = playback(@"POST", @"/queue/remove-by-index", @{@"index": @(index)}, &error);
            message = [NSString stringWithFormat:@"Removed %@ from the queue", str(queueAttributes(items[index])[@"name"]) ?: @"track"];
        } else {
            NSInteger destination = index + ([name isEqualToString:@"queue-up"] ? -1 : 1);
            if (destination < 0 || destination >= (NSInteger)items.count) { *failure = @"Can't move the track further"; return nil; }
            ok = playback(@"POST", @"/queue/move-to-position", @{@"startIndex": @(index), @"destinationIndex": @(destination)}, &error);
            message = [name isEqualToString:@"queue-up"] ? @"Moved up" : @"Moved down";
        }
    } else {
        *failure = [NSString stringWithFormat:@"Unknown action: %@", action];
        return nil;
    }
    if (ok) return message;
    *failure = error.code == CiderUnauthorized ? @"Cider rejected the API token. Update it in the workflow configuration."
             : error.code == CiderOffline ? @"Couldn't connect to Cider. Make sure it's running."
             : @"Cider couldn't do that right now";
    return nil;
}

#pragma mark - Script Filter

static NSMutableDictionary *item(NSString *title, NSString *subtitle, NSString *icon, NSString *arg) {
    NSMutableDictionary *result = [@{@"title": title, @"subtitle": subtitle ?: @"", @"valid": B(arg != nil)} mutableCopy];
    if (arg) result[@"arg"] = arg;
    if (icon) result[@"icon"] = @{@"path": [icon hasPrefix:@"/"] ? icon : [NSString stringWithFormat:@"icons/%@.png", icon]};
    return result;
}
static NSMutableDictionary *panelItem(NSString *title, NSString *subtitle, NSString *icon, NSString *tab) {
    NSMutableDictionary *result = item(title, subtitle, icon, tab);
    result[@"variables"] = @{@"route": @"panel"};
    return result;
}
static NSArray *errorItems(NSError *error) {
    if (error.code == CiderUnauthorized) {
        NSMutableDictionary *i = item(@"Cider rejected the API token", @"↩ Open the workflow configuration and paste a token from Cider → Settings → Connectivity", @"key", @"config");
        return @[i];
    }
    if (error.code == CiderOffline) return @[item(@"Cider isn't running", @"↩ Open Cider, then try again", @"power", @"open-cider")];
    return @[item(@"Cider didn't answer as expected", @"Update Cider, then try again", @"warning", nil)];
}

// Words in the query must each prefix a word in the item's title or keywords.
static BOOL matches(NSString *query, NSString *haystack) {
    NSArray *words = [haystack.lowercaseString componentsSeparatedByCharactersInSet:NSCharacterSet.alphanumericCharacterSet.invertedSet];
    for (NSString *q in [query componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceCharacterSet]) {
        if (!q.length) continue;
        BOOL found = NO;
        for (NSString *w in words) if ([w hasPrefix:q]) { found = YES; break; }
        if (!found) return NO;
    }
    return YES;
}

static NSArray *menu(NSDictionary *state, NSString *query) {
    NSDictionary *info = state[@"info"];
    BOOL playing = [state[@"playing"] boolValue];
    NSMutableArray *items = [NSMutableArray array];
    if (!query.length) {
        if (info) {
            NSString *time = [NSString stringWithFormat:@"%@ / %@", timestamp(position(info)), timestamp(duration(info))];
            NSString *subtitle = joined(@[playing ? @"▶︎" : @"❚❚", joined(@[str(info[@"artistName"]), str(info[@"albumName"])], @" · "), time], @"  ");
            NSMutableDictionary *card = panelItem(str(info[@"name"]) ?: @"Unknown title", subtitle,
                                                  artworkFile(dict(info[@"artwork"]), 200, 1.5) ?: @"nowplaying", @"lyrics");
            card[@"mods"] = @{@"cmd": @{@"valid": @YES, @"arg": @"playpause", @"subtitle": playing ? @"Pause" : @"Play", @"variables": @{@"route": @"run"}},
                              @"alt": @{@"valid": @YES, @"arg": @"info", @"subtitle": @"Open the player on track details"}};
            NSString *share = joined(@[str(info[@"name"]), str(info[@"artistName"])], @" — ");
            card[@"text"] = @{@"copy": str(info[@"url"]) ?: share, @"largetype": share};
            if (str(info[@"url"])) card[@"quicklookurl"] = info[@"url"];
            [items addObject:card];
        } else {
            [items addObject:panelItem(@"Nothing playing", @"Start something in Cider · ↩ opens the player", @"nowplaying", @"lyrics")];
        }
    }
    NSString *volume = state[@"volume"] ? [NSString stringWithFormat:@"%ld%%", lround([state[@"volume"] doubleValue] * 100)] : @"—";
    BOOL inLibrary = [num(info[@"inLibrary"]) boolValue], loved = [num(info[@"inFavorites"]) boolValue];
    BOOL shuffle = [state[@"shuffle"] integerValue] != 0, autoplay = [state[@"autoplay"] boolValue];
    NSInteger repeat = [state[@"repeat"] integerValue];
    // key, title, subtitle, icon, arg (nil: autocomplete only), extra keywords
    NSArray *commands = @[
        @[@"playpause", playing ? @"Pause" : @"Play", @"Toggle play/pause", playing ? @"pause" : @"play", @"playpause", @"play pause resume toggle"],
        @[@"next", @"Next Track", @"Skip to the next track", @"next", @"next", @"skip forward"],
        @[@"previous", @"Previous Track", @"Go back to the previous track", @"previous", @"previous", @"back prev"],
        @[@"volume", [NSString stringWithFormat:@"Volume · %@", volume], @"Type vol 0–100, vol +10 or vol -10", @"volume", @"", @"vol sound loud"],
        @[@"seek", @"Seek", @"Type seek 1:30, seek 90 or seek +15", @"seek", @"", @"jump time position"],
        @[@"shuffle", [NSString stringWithFormat:@"Shuffle · %@", shuffle ? @"On" : @"Off"], @"Toggle shuffle", shuffle ? @"shuffle-on" : @"shuffle", @"shuffle", @"random"],
        @[@"repeat", [NSString stringWithFormat:@"Repeat · %@", repeatLabel(repeat)], @"Cycle repeat off, one and all", repeat ? @"repeat-on" : @"repeat", @"repeat", @"loop"],
        @[@"autoplay", [NSString stringWithFormat:@"Autoplay · %@", autoplay ? @"On" : @"Off"], @"Keep playing similar music when the queue ends", autoplay ? @"autoplay-on" : @"autoplay", @"autoplay", @"infinity continue"],
        @[@"library", inLibrary ? @"In Library" : @"Add to Library", inLibrary ? @"The current track is already in your library" : @"Add the current track to your library", inLibrary ? @"library-on" : @"library", @"library", @"add save"],
        @[@"favorite", loved ? @"Favorited" : @"Favorite Track", loved ? @"The current track is already a favorite" : @"Love the current track and add it to your library", loved ? @"favorite-on" : @"favorite", @"favorite", @"love heart like favourite star"],
        @[@"stop", @"Stop Playback", @"Stop playing completely", @"stop", @"stop", @"halt end"],
        @[@"queue", @"Queue", @"↩ Open in the player · ⇥ list here", @"queue", @"queue", @"up next list"],
        @[@"lyrics", @"Synced Lyrics", @"↩ Open in the player · ⇥ list here", @"lyrics", @"lyrics", @"words sing karaoke"],
        @[@"nowplaying", @"Now Playing", @"Open the player", @"nowplaying", @"info", @"player panel details current"],
    ];
    for (NSArray *c in commands) {
        if (query.length && !matches(query, [NSString stringWithFormat:@"%@ %@", c[1], c[5]])) continue;
        if (!query.length && [c[0] isEqualToString:@"nowplaying"]) continue;  // the card above covers it
        BOOL panel = [@[@"queue", @"lyrics", @"nowplaying"] containsObject:c[0]];
        NSString *arg = [c[4] length] ? c[4] : nil;
        NSMutableDictionary *i = panel ? panelItem(c[1], c[2], c[3], arg) : item(c[1], c[2], c[3], arg);
        if (!arg) i[@"autocomplete"] = [NSString stringWithFormat:@"%@ ", [c[0] isEqualToString:@"volume"] ? @"vol" : c[0]];
        if (panel && ![c[0] isEqualToString:@"nowplaying"]) i[@"autocomplete"] = [c[0] stringByAppendingString:@" "];
        if (!info && [@[@"library", @"favorite", @"seek"] containsObject:c[0]]) {
            i[@"valid"] = @NO;
            i[@"subtitle"] = @"Nothing is playing";
        }
        [items addObject:i];
    }
    if (!items.count) [items addObject:item(@"No matching Cider command", @"Try play, next, vol 50, seek 1:30, queue or lyrics", @"warning", nil)];
    return items;
}

static NSArray *volumeItems(NSDictionary *state, NSString *arg) {
    double current = [state[@"volume"] doubleValue];
    NSString *now = state[@"volume"] ? [NSString stringWithFormat:@"Currently %ld%%", lround(current * 100)] : @"";
    if (!arg.length) {
        NSMutableArray *items = [NSMutableArray array];
        for (NSNumber *preset in @[@0, @25, @50, @75, @100])
            [items addObject:item([NSString stringWithFormat:@"Set volume to %@%%", preset], now, preset.intValue ? @"volume" : @"mute",
                                  [NSString stringWithFormat:@"volume:%@", preset])];
        [items insertObject:item(@"Volume +10%", now, @"volume", @"volume:+10") atIndex:0];
        [items insertObject:item(@"Volume −10%", now, @"volume", @"volume:-10") atIndex:1];
        return items;
    }
    long volume = parseVolume(arg, current);
    if (volume < 0) return @[item(@"Volume must be 0–100", @"Examples: vol 40, vol +10, vol -10", @"warning", nil)];
    return @[item([NSString stringWithFormat:@"Set volume to %ld%%", volume], now, volume ? @"volume" : @"mute",
                  [NSString stringWithFormat:@"volume:%@", arg])];
}

static NSArray *seekItems(NSDictionary *state, NSString *arg) {
    NSDictionary *info = state[@"info"];
    if (!info) return @[item(@"Nothing is playing", @"Start a track in Cider first", @"warning", nil)];
    NSString *now = [NSString stringWithFormat:@"%@ of %@ · %@", timestamp(position(info)), timestamp(duration(info)), str(info[@"name"]) ?: @""];
    if (!arg.length) return @[item(@"Seek to a time", [NSString stringWithFormat:@"Type 1:30, 90, +15 or -10 · %@", now], @"seek", nil)];
    double target = parseSeek(arg, position(info));
    if (isnan(target)) return @[item(@"Invalid time", @"Use m:ss (1:30), seconds (90) or a jump (+15, -10)", @"warning", nil)];
    if (target >= duration(info)) return @[item(@"That's past the end of the track", now, @"warning", nil)];
    return @[item([NSString stringWithFormat:@"Seek to %@", timestamp(target)], now, @"seek", [@"seek:" stringByAppendingString:arg])];
}

static NSArray *queueItems(NSDictionary *state, NSString *filter, NSError **error) {
    NSArray *items = queue(error);
    if (!items) return nil;
    NSString *track = trackID(state[@"info"]);
    NSInteger current = currentQueueIndex(items, track);
    prefetchThumbnails(items, 1.5);
    NSMutableArray *rows = [NSMutableArray array];
    for (NSUInteger i = 0; i < items.count; i++) {
        NSDictionary *a = queueAttributes(items[i]);
        NSString *name = str(a[@"name"]) ?: @"Unknown title", *ident = str(items[i][@"id"]) ?: @"";
        NSString *meta = joined(@[str(a[@"artistName"]), str(a[@"albumName"])], @" · ");
        if (filter.length && !matches(filter, [NSString stringWithFormat:@"%@ %@", name, meta])) continue;
        NSString *label = (NSInteger)i == current ? @"Now playing" : (NSInteger)i < current ? @"Played" : nil;
        NSString *subtitle = joined(@[label ?: @"", meta, timestamp([num(a[@"durationInMillis"]) doubleValue] / 1000)], @" · ");
        NSString *suffix = [NSString stringWithFormat:@"%lu:%@", (unsigned long)i, ident];
        NSMutableDictionary *row = item(name, subtitle, artworkFile(dict(a[@"artwork"]), 120, 0) ?: @"note", [@"queue-play:" stringByAppendingString:suffix]);
        row[@"uid"] = ident;
        row[@"mods"] = @{
            @"cmd": @{@"valid": @YES, @"arg": [@"queue-remove:" stringByAppendingString:suffix], @"subtitle": @"Remove from the queue"},
            @"alt": @{@"valid": B(i > 0), @"arg": [@"queue-up:" stringByAppendingString:suffix], @"subtitle": @"Move up"},
            @"ctrl": @{@"valid": B(i + 1 < items.count), @"arg": [@"queue-down:" stringByAppendingString:suffix], @"subtitle": @"Move down"},
        };
        row[@"text"] = @{@"copy": joined(@[name, str(a[@"artistName"])], @" — ")};
        [rows addObject:row];
    }
    if (!items.count) return @[item(@"The queue is empty", @"Cider couldn't share the queue, or nothing is queued", @"queue", nil)];
    if (!rows.count) return @[item(@"No matching tracks in the queue", filter, @"queue", nil)];
    if (!filter.length) [rows addObject:item(@"Clear Queue", [NSString stringWithFormat:@"Remove all %lu tracks", (unsigned long)items.count], @"trash", @"queue-clear")];
    return rows;
}

static NSArray *lyricItems(NSDictionary *state, NSString *filter) {
    NSDictionary *info = state[@"info"];
    if (!info) return @[item(@"Nothing is playing", @"Start a track in Cider first", @"warning", nil)];
    NSArray *lines = lyrics(trackID(info));
    if (!lines.count) return @[item(@"No synced lyrics for this track", str(info[@"name"]), @"lyrics", nil)];
    NSInteger current = lyricIndex(lines, position(info));
    NSMutableArray *rows = [NSMutableArray array];
    for (NSUInteger i = 0; i < lines.count; i++) {
        NSString *text = lines[i][@"text"];
        if (!text.length || (filter.length && !matches(filter, text))) continue;
        BOOL now = (NSInteger)i == current;
        NSString *at = timestamp([lines[i][@"start"] doubleValue]);
        NSMutableDictionary *row = item(text, now ? [@"▶︎ Now · " stringByAppendingString:at] : at, now ? @"lyric-now" : @"lyric",
                                        [NSString stringWithFormat:@"lyric:%.3f", [lines[i][@"start"] doubleValue]]);
        row[@"text"] = @{@"copy": text, @"largetype": text};
        row[@"subtitle"] = [row[@"subtitle"] stringByAppendingString:@" · ↩ jump here · ⌘C copy"];
        [rows addObject:row];
    }
    if (!rows.count) return @[item(@"No matching lyrics", filter, @"lyrics", nil)];
    return rows;
}

static void filter(NSString *rawQuery) {
    NSString *query = [rawQuery.lowercaseString stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    NSError *error;
    NSDictionary *state = playerState(YES, &error);
    if (!state) {
        printJSON(@{@"items": errorItems(error), @"rerun": @1, @"skipknowledge": @YES});
        return;
    }
    NSArray *words = [query componentsSeparatedByString:@" "];
    NSString *head = words.firstObject, *rest = [[query substringFromIndex:MIN(query.length, head.length)] stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    BOOL spaced = query.length > head.length || [rawQuery hasSuffix:@" "];
    NSArray *items;
    NSNumber *rerun = nil;
    if (([head isEqualToString:@"vol"] || [head isEqualToString:@"volume"]) && spaced) items = volumeItems(state, rest);
    else if ([head isEqualToString:@"seek"] && spaced) items = seekItems(state, rest);
    else if ([head isEqualToString:@"queue"] && spaced) items = queueItems(state, rest, &error) ?: errorItems(error);
    else if ([head isEqualToString:@"lyrics"] && spaced) { items = lyricItems(state, rest); rerun = @0.5; }
    else { items = menu(state, query); if (!query.length) rerun = @1; }
    NSMutableDictionary *output = [@{@"items": items, @"skipknowledge": @YES} mutableCopy];
    if (rerun) output[@"rerun"] = rerun;
    printJSON(output);
    pruneArtwork();
}

#pragma mark - Alfred 6 panel

static NSDictionary *symbol(NSString *name) { return @{@"type": @"symbol", @"src": name}; }
static NSString *const kAccent = @"systemPinkColor";
// Controls whose look changes rarely. Ticks resend them only when they differ from last time.
static NSArray *controlIDs(void) {
    return @[@"shuffle", @"prev", @"play", @"next", @"repeat", @"volDown", @"volUp", @"autoplay", @"stop", @"library", @"favorite",
             @"volume", @"volLabel", @"tabLyrics", @"tabQueue", @"tabInfo", @"lyricsPane", @"queuePane", @"infoPane"];
}

// Claims the right to fetch a track's artwork and lyrics for 20 s, so ticks don't start duplicate downloads.
static NSString *fetchMarker(NSString *track) {
    return [cacheDir(@"lyrics") stringByAppendingPathComponent:[track stringByAppendingPathExtension:@"fetching"]];
}
static BOOL claimFetch(NSString *track) {
    if (!track.length) return NO;
    NSString *marker = fetchMarker(track);
    NSDate *claimed = [[NSFileManager.defaultManager attributesOfItemAtPath:marker error:nil] fileModificationDate];
    if (claimed && -claimed.timeIntervalSinceNow < 20) return NO;
    return [NSData.data writeToFile:marker atomically:NO];
}

// Fetches into the cache from a detached `cider prefetch`, so a tick never waits on the network.
static void fetchInBackground(NSString *track) {
    if (!claimFetch(track)) return;
    NSString *exe = NSBundle.mainBundle.executablePath;
    if (!exe) return;
    posix_spawn_file_actions_t files;
    posix_spawn_file_actions_init(&files);
    for (int fd = 0; fd <= 2; fd++) posix_spawn_file_actions_addopen(&files, fd, "/dev/null", fd ? O_WRONLY : O_RDONLY, 0);
    posix_spawnattr_t attrs;
    posix_spawnattr_init(&attrs);
    posix_spawnattr_setflags(&attrs, POSIX_SPAWN_SETSID);
    char *argv[] = {(char *)exe.fileSystemRepresentation, "prefetch", (char *)track.UTF8String, NULL};
    pid_t pid;
    posix_spawn(&pid, argv[0], &files, &attrs, argv, environ);
    posix_spawn_file_actions_destroy(&files);
    posix_spawnattr_destroy(&attrs);
}

// `cider prefetch <track>`: artwork, lyrics and queue thumbnails for the playing track.
static void prefetch(NSString *track) {
    NSDictionary *info = dict(dict(playback(@"GET", @"/now-playing", nil, nil))[@"info"]);
    if (![trackID(info) isEqualToString:track]) return;
    artworkFile(dict(info[@"artwork"]), 600, 6);
    lyrics(track);
    prefetchThumbnails(queue(nil) ?: @[], 4);
    [NSFileManager.defaultManager removeItemAtPath:fetchMarker(track) error:nil];
}

// What one panel response should contain.
typedef struct {
    BOOL details;   // resend title, artwork, details and lyric rows
    BOOL queue;     // resend queue rows
    BOOL fetch;     // may wait on artwork and lyrics downloads (only `load`, which runs asynchronously)
    NSTimeInterval thumbs;  // how long to wait on queue thumbnail downloads
} PanelParts;

// Panel state that round-trips through Alfred variables between calls.
typedef struct {
    NSString *command, *track, *tab, *line, *sig, *selection;
    NSString *have;      // what the panel shows for `track`: "a" artwork, "l" lyrics
    double stamp;        // when volume and autoplay were last read
    NSString *volume, *autoplay;
    NSInteger pace;      // current pulse interval
} PanelArgs;

static NSDictionary *detailsMarkdown(NSDictionary *info) {
    if (!info) return @{@"text": @"Nothing is playing in Cider."};
    NSMutableString *md = [NSMutableString stringWithFormat:@"## %@\n\n", str(info[@"name"]) ?: @"Unknown title"];
    NSMutableArray *genres = [NSMutableArray array], *audio = [NSMutableArray array], *lines = [NSMutableArray array];
    for (id name in array(info[@"genreNames"])) if ([name isKindOfClass:NSString.class] && ![name isEqualToString:@"Music"]) [genres addObject:name];
    NSDictionary *traitNames = @{@"lossless": @"Lossless", @"hi-res-lossless": @"Hi-Res Lossless", @"atmos": @"Dolby Atmos", @"spatial": @"Spatial Audio"};
    for (NSString *t in array(info[@"audioTraits"])) if ([t isKindOfClass:NSString.class] && traitNames[t]) [audio addObject:traitNames[t]];
    double length = duration(info);
    NSArray *rows = @[
        @[@"Artist", str(info[@"artistName"]) ?: @""], @[@"Album", str(info[@"albumName"]) ?: @""],
        @[@"Genre", [genres componentsJoinedByString:@", "]], @[@"Released", str(info[@"releaseDate"]) ?: @""],
        @[@"Duration", length > 0 ? timestamp(length) : @""],
        @[@"Track", num(info[@"trackNumber"]) ? [info[@"trackNumber"] stringValue] : @""],
        @[@"Audio", [audio componentsJoinedByString:@" · "]],
        @[@"Tempo", num(info[@"bpm"]) ? [NSString stringWithFormat:@"%@ BPM%@", info[@"bpm"], str(info[@"key"]) ? [@" · key " stringByAppendingString:info[@"key"]] : @""] : @""],
        @[@"Composer", str(info[@"composerName"]) ?: @""],
    ];
    for (NSArray *r in rows) if ([r[1] length]) [lines addObject:[NSString stringWithFormat:@"**%@** · %@", r[0], r[1]]];
    [md appendString:[lines componentsJoinedByString:@"  \n"]];
    if (str(info[@"url"])) [md appendFormat:@"\n\n[Open in Apple Music](%@)\n", info[@"url"]];
    return @{@"text": md};
}

static NSArray *lyricRows(NSArray *lines) {
    NSMutableArray *rows = [NSMutableArray array];
    for (NSUInteger i = 0; i < lines.count; i++)
        [rows addObject:@{@"uid": [NSString stringWithFormat:@"l%lu", (unsigned long)i], @"lyricText.text": [lines[i][@"text"] length] ? lines[i][@"text"] : @"♪"}];
    return rows;
}

// Queue rows, after downloading missing thumbnails for at most `thumbs` seconds.
static void addQueue(NSMutableDictionary *ids, PanelArgs a, NSString *current, NSTimeInterval thumbs, BOOL selectCurrent) {
    NSArray *items = queue(nil) ?: @[];
    if (thumbs > 0) prefetchThumbnails(items, thumbs);
    NSInteger currentIndex = currentQueueIndex(items, current);
    NSMutableArray *rows = [NSMutableArray array];
    for (NSUInteger i = 0; i < items.count; i++) {
        NSDictionary *attrs = queueAttributes(items[i]);
        NSString *art = artworkFile(dict(attrs[@"artwork"]), 120, 0);
        NSString *meta = joined(@[(NSInteger)i == currentIndex ? @"Now playing" : @"", str(attrs[@"artistName"]),
                                  timestamp([num(attrs[@"durationInMillis"]) doubleValue] / 1000)], @" · ");
        [rows addObject:@{
            @"uid": [NSString stringWithFormat:@"%lu:%@", (unsigned long)i, str(items[i][@"id"]) ?: @""],
            @"queueTitle.text": str(attrs[@"name"]) ?: @"Unknown title",
            @"queueMeta.text": meta,
            @"queueTitle.colour": (NSInteger)i < currentIndex ? @"secondaryLabelColor" : @"labelColor",
            @"queueThumb.image": art ? @{@"type": @"file", @"src": art} : symbol(@"music.note"),
            @"queueNow.hidden": B((NSInteger)i != currentIndex),
        }];
    }
    // Select the playing track when the queue opens; after an edit keep the edited row selected.
    NSInteger select = selectCurrent ? currentIndex : -1;
    if ([a.command hasPrefix:@"queue-"] && a.selection.length) {
        NSInteger was = a.selection.integerValue;
        select = [a.command isEqualToString:@"queue-up"] ? was - 1 : [a.command isEqualToString:@"queue-down"] ? was + 1
               : [a.command isEqualToString:@"queue-clear"] ? -1 : was;
        select = MIN(select, (NSInteger)rows.count - 1);
    }
    ids[@"queueList"] = select >= 0 ? @{@"data": @{@"src": rows}, @"select": rows[select][@"uid"]} : @{@"data": @{@"src": rows}};
    ids[@"queueCount"] = @{@"text": items.count ? [NSString stringWithFormat:@"%lu tracks", (unsigned long)items.count] : @""};
}

// Builds the panel update for the current Cider state.
static NSDictionary *panel(PanelArgs a, PanelParts parts, NSDictionary *state, NSError *error, NSString *status) {
    NSMutableDictionary *ids = [NSMutableDictionary dictionary];
    NSMutableDictionary *variables = [NSMutableDictionary dictionary];
    NSString *tab = [@[@"lyrics", @"queue", @"info"] containsObject:a.tab] ? a.tab : @"lyrics";
    NSDictionary *info = state[@"info"];
    NSString *current = trackID(info) ?: @"";
    // A new track: refresh everything (init already sends what it needs).
    if (![current isEqualToString:a.track ?: @""] && ![a.command isEqualToString:@"init"]) parts.details = parts.queue = YES;
    variables[@"track"] = current;
    variables[@"tab"] = tab;
    BOOL playing = [state[@"playing"] boolValue];
    // Tick every second while playing; slower when paused or when Cider is closed.
    NSInteger pace = !state ? 5 : playing ? 1 : 3;
    variables[@"pace"] = [@(pace) stringValue];

    BOOL controls = state != nil;
    for (NSString *key in @[@"shuffle", @"prev", @"play", @"next", @"repeat", @"volDown", @"volUp", @"autoplay", @"stop"]) ids[key] = [@{@"enabled": B(controls)} mutableCopy];
    for (NSString *key in @[@"library", @"favorite"]) ids[key] = [@{@"enabled": B(info != nil)} mutableCopy];

    if (!state) {
        NSString *title = error.code == CiderUnauthorized ? @"Cider rejected the token" : error.code == CiderOffline ? @"Cider isn't running" : @"Cider isn't responding";
        NSString *hint = error.code == CiderUnauthorized ? @"Paste a token from Cider → Settings → Connectivity into the workflow configuration."
                       : error.code == CiderOffline ? @"Open Cider and this panel will connect automatically." : @"Update Cider and try again.";
        [ids addEntriesFromDictionary:@{
            @"title": @{@"text": title}, @"artist": @{@"text": hint}, @"album": @{@"text": @""},
            @"art": @{@"image": symbol(error.code == CiderUnauthorized ? @"key.fill" : @"bolt.horizontal.circle")},
            @"progress": @{@"progress": @0}, @"elapsed": @{@"text": @"0:00"}, @"remaining": @{@"text": @"0:00"},
            @"status": @{@"text": status ?: title, @"colour": @"systemRedColor"},
        }];
        variables[@"track"] = @"";
        variables[@"sig"] = @"";
        variables[@"have"] = @"";
        NSMutableDictionary *out = [@{@"update": @{@"ids": ids}, @"variables": variables} mutableCopy];
        if (pace != a.pace) out[@"pulse"] = @{@"interval": @(pace)};
        return out;
    }

    double pos = position(info), length = duration(info);
    ids[@"play"][@"image"] = symbol(playing ? @"pause.fill" : @"play.fill");
    ids[@"play"][@"tooltip"] = playing ? @"Pause · Space" : @"Play · Space";
    ids[@"progress"] = @{@"progress": @(length > 0 ? MIN(1, pos / length) : 0)};
    ids[@"elapsed"] = @{@"text": timestamp(pos)};
    ids[@"remaining"] = @{@"text": length > 0 ? [@"-" stringByAppendingString:timestamp(length - pos)] : @"0:00"};
    double volume = [state[@"volume"] doubleValue];
    ids[@"volume"] = @{@"progress": @(volume)};
    ids[@"volLabel"] = @{@"text": [NSString stringWithFormat:@"%ld%%", lround(volume * 100)]};
    ids[@"volDown"][@"image"] = symbol(volume <= 0.001 ? @"speaker.slash.fill" : @"speaker.fill");
    BOOL shuffle = [state[@"shuffle"] integerValue] != 0, autoplay = [state[@"autoplay"] boolValue];
    NSInteger repeat = [state[@"repeat"] integerValue];
    ids[@"shuffle"][@"contenttintcolour"] = shuffle ? kAccent : @"secondaryLabelColor";
    ids[@"shuffle"][@"tooltip"] = shuffle ? @"Shuffle is on" : @"Shuffle is off";
    ids[@"repeat"][@"contenttintcolour"] = repeat ? kAccent : @"secondaryLabelColor";
    ids[@"repeat"][@"image"] = symbol(repeat == 1 ? @"repeat.1" : @"repeat");
    ids[@"repeat"][@"tooltip"] = [@"Repeat: " stringByAppendingString:repeatLabel(repeat)];
    ids[@"autoplay"][@"contenttintcolour"] = autoplay ? kAccent : @"secondaryLabelColor";
    ids[@"autoplay"][@"tooltip"] = autoplay ? @"Autoplay is on" : @"Autoplay is off";
    BOOL inLibrary = [num(info[@"inLibrary"]) boolValue], loved = [num(info[@"inFavorites"]) boolValue];
    ids[@"library"][@"image"] = symbol(inLibrary ? @"checkmark" : @"plus");
    ids[@"library"][@"contenttintcolour"] = inLibrary ? kAccent : @"secondaryLabelColor";
    ids[@"library"][@"tooltip"] = inLibrary ? @"In your library" : @"Add to Library";
    ids[@"favorite"][@"image"] = symbol(loved ? @"heart.fill" : @"heart");
    ids[@"favorite"][@"contenttintcolour"] = loved ? kAccent : @"secondaryLabelColor";
    ids[@"favorite"][@"tooltip"] = loved ? @"Favorited" : @"Favorite";
    NSDictionary *tabs = @{@"lyrics": @"tabLyrics", @"queue": @"tabQueue", @"info": @"tabInfo"};
    for (NSString *t in tabs) ids[tabs[t]] = @{@"effect": [t isEqualToString:tab] ? @"glass" : @"none", @"bordered": B([t isEqualToString:tab]),
                                               @"contenttintcolour": [t isEqualToString:tab] ? @"labelColor" : @"secondaryLabelColor"};
    ids[@"lyricsPane"] = @{@"hidden": B(![tab isEqualToString:@"lyrics"])};
    ids[@"queuePane"] = @{@"hidden": B(![tab isEqualToString:@"queue"])};
    ids[@"infoPane"] = @{@"hidden": B(![tab isEqualToString:@"info"])};
    if (status) ids[@"status"] = @{@"text": status, @"colour": @"secondaryLabelColor"};
    else if (parts.details) ids[@"status"] = @{@"text": @""};

    // Artwork and lyrics appear as soon as they're cached: `have` records what the panel already shows.
    NSMutableString *have = [NSMutableString stringWithString:parts.details ? @"" : (a.have ?: @"")];
    if (![have containsString:@"a"]) {
        NSDictionary *artwork = dict(info[@"artwork"]);
        NSString *art = info ? artworkFile(artwork, 600, parts.fetch ? 6 : 0) : nil;
        BOOL none = !info || ![artworkURL(artwork, 600) hasPrefix:@"https://"];
        if (art || none) [have appendString:@"a"];
        if (art || parts.details) ids[@"art"] = @{@"image": art ? @{@"type": @"file", @"src": art} : symbol(@"music.note")};
    }
    NSArray *lines = info ? lyricsFor(current, NO) : @[];
    if (!lines && parts.fetch) lines = lyrics(current);
    NSInteger index = lyricIndex(lines ?: @[], pos);
    NSString *lineID = lines.count ? [NSString stringWithFormat:@"l%ld", (long)MAX(0, index)] : @"";
    variables[@"line"] = lineID;
    if (![have containsString:@"l"]) {
        if (lines) [have appendString:@"l"];
        if (lines.count) ids[@"lyricsList"] = @{@"data": @{@"src": lyricRows(lines)}, @"select": lineID};
        else if (lines || parts.details)
            ids[@"lyricsList"] = @{@"data": @{@"src": @[]}, @"placeholder": !info ? @"Nothing playing" : lines ? @"No synced lyrics for this track" : @"Loading lyrics…"};
    } else if (lines.count && [tab isEqualToString:@"lyrics"] && ![lineID isEqualToString:a.line ?: @""]) {
        ids[@"lyricsList"] = @{@"select": lineID};
    }
    variables[@"have"] = have;
    // Still missing: fetch in the background. `init` leaves this to `load`, which starts right after.
    if (have.length < 2 && !parts.fetch && ![a.command isEqualToString:@"init"]) fetchInBackground(current);

    if (parts.details) {
        NSString *year = [str(info[@"releaseDate"]) length] >= 4 ? [info[@"releaseDate"] substringToIndex:4] : nil;
        ids[@"title"] = @{@"text": info ? (str(info[@"name"]) ?: @"Unknown title") : @"Nothing playing"};
        ids[@"artist"] = @{@"text": info ? (str(info[@"artistName"]) ?: @"") : @"Start something in Cider"};
        ids[@"album"] = @{@"text": joined(@[str(info[@"albumName"]), year], @" · ")};
        ids[@"infoText"] = detailsMarkdown(info);
    }
    if (parts.queue) addQueue(ids, a, current, parts.thumbs, parts.details || [a.command isEqualToString:@"tab:queue"]);

    // Skip unchanged controls on ticks; Alfred then only redraws the progress and the lyric line.
    NSMutableDictionary *controlState = [NSMutableDictionary dictionary];
    for (NSString *key in controlIDs()) if (ids[key]) controlState[key] = ids[key];
    NSData *json = [NSJSONSerialization dataWithJSONObject:controlState options:NSJSONWritingSortedKeys error:nil];
    NSString *sig = sha1([[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding]);
    if (!parts.details && [sig isEqualToString:a.sig ?: @""]) [ids removeObjectsForKeys:controlIDs()];
    variables[@"sig"] = sig;

    NSMutableDictionary *out = [@{@"update": @{@"ids": ids}, @"variables": variables} mutableCopy];
    if (pace != a.pace) out[@"pulse"] = @{@"interval": @(pace)};
    return out;
}

// ui <command> <track> <tab> <line> <stamp> <volume> <autoplay> <sig> <pace> <have> <selection>
static void ui(NSArray *args) {
    NSString *(^arg)(NSUInteger) = ^NSString *(NSUInteger i) { return args.count > i ? args[i] : @""; };
    PanelArgs a = {.command = arg(0).length ? arg(0) : @"poll", .track = arg(1), .tab = arg(2), .line = arg(3), .stamp = arg(4).doubleValue,
                   .volume = arg(5), .autoplay = arg(6), .sig = arg(7), .pace = arg(8).integerValue, .have = arg(9), .selection = arg(10)};
    NSString *command = a.command, *status = nil, *failure = nil;
    PanelParts parts = {NO, NO, NO, 0};
    if ([command isEqualToString:@"init"]) {
        // Runs before the window appears: use only what is cached, never wait on the network.
        parts.details = YES;
        if ([@[@"lyrics", @"queue", @"info"] containsObject:a.selection]) a.tab = a.selection;
        parts.queue = [a.tab isEqualToString:@"queue"];
    } else if ([command isEqualToString:@"load"]) {
        // Runs right after the window appears: download whatever init had to leave out, then the queue thumbnails.
        parts.queue = YES;
        parts.fetch = claimFetch(a.track);
        parts.thumbs = 4;
    } else if ([command hasPrefix:@"tab:"]) {
        a.tab = [command substringFromIndex:4];
        parts.queue = [a.tab isEqualToString:@"queue"];
        parts.thumbs = 1.5;
        if ([a.tab isEqualToString:@"lyrics"]) a.line = @"";  // reselect the current line
    } else if ([command isEqualToString:@"copy-lyric"]) {
        NSArray *lines = lyricsFor(a.track, NO) ?: @[];
        NSInteger i = [a.selection hasPrefix:@"l"] ? [[a.selection substringFromIndex:1] integerValue] : -1;
        if (i >= 0 && i < (NSInteger)lines.count && [lines[i][@"text"] length]) {
            printJSON(@{@"copy": @{@"type": @"text", @"src": lines[i][@"text"]}, @"update": @{@"ids": @{@"status": @{@"text": @"Copied the lyric", @"colour": @"secondaryLabelColor"}}}});
        } else {
            printJSON(@{@"update": @{@"ids": @{@"status": @{@"text": @"Select a lyric line first", @"colour": @"secondaryLabelColor"}}}});
        }
        return;
    } else if (![command isEqualToString:@"poll"]) {
        NSString *action = command;
        if ([command isEqualToString:@"voldown"] || [command isEqualToString:@"volup"]) action = [command isEqualToString:@"voldown"] ? @"volume:-10" : @"volume:+10";
        if ([command isEqualToString:@"lyric"]) {
            NSArray *lines = lyricsFor(a.track, NO) ?: @[];
            NSInteger i = [a.selection hasPrefix:@"l"] ? [[a.selection substringFromIndex:1] integerValue] : -1;
            action = i >= 0 && i < (NSInteger)lines.count ? [NSString stringWithFormat:@"lyric:%.3f", [lines[i][@"start"] doubleValue]] : @"";
        }
        if ([command hasPrefix:@"queue-"] && ![command isEqualToString:@"queue-clear"])
            action = [a.selection rangeOfString:@"^\\d+:[A-Za-z0-9._-]+$" options:NSRegularExpressionSearch].location != NSNotFound
                   ? [NSString stringWithFormat:@"%@:%@", command, a.selection] : @"";
        parts.queue = [command hasPrefix:@"queue-"];
        if (!action.length) failure = [command hasPrefix:@"queue"] ? @"Select a track in the queue first" : @"Select a lyric line first";
        else status = perform(action, &failure);
        // Give Cider a moment to switch tracks or apply the change before reading it back.
        if (status) usleep([@[@"next", @"previous", @"queue-play", @"lyric"] containsObject:command] ? 450000 : 200000);
    }

    // Volume and autoplay rarely change outside the panel, so ticks reuse the last values for 5 s.
    double now = NSDate.date.timeIntervalSince1970;
    BOOL slow = ![command isEqualToString:@"poll"] || now - a.stamp >= 5 || !a.volume.length;
    NSError *error;
    NSMutableDictionary *state = [playerState(slow, &error) mutableCopy];
    if (state && !slow) {
        state[@"volume"] = @(a.volume.doubleValue);
        state[@"autoplay"] = B([a.autoplay isEqualToString:@"1"]);
    }
    NSMutableDictionary *view = [panel(a, parts, state, error, failure ?: status) mutableCopy];
    NSMutableDictionary *variables = [view[@"variables"] mutableCopy];
    if (state) {
        variables[@"stamp"] = slow ? [NSString stringWithFormat:@"%.0f", now] : arg(4);
        variables[@"vol"] = [state[@"volume"] stringValue] ?: @"";
        variables[@"auto"] = [state[@"autoplay"] boolValue] ? @"1" : @"0";
    }
    view[@"variables"] = variables;
    if (parts.fetch) [NSFileManager.defaultManager removeItemAtPath:fetchMarker(a.track) error:nil];
    if (failure && state) {
        NSMutableDictionary *ids = [view[@"update"][@"ids"] mutableCopy];
        ids[@"status"] = @{@"text": failure, @"colour": @"systemOrangeColor"};
        view[@"update"] = @{@"ids": ids};
    }
    printJSON(view);
}

#pragma mark - Entry point

static int launch(NSString *tool, NSArray *arguments) {
    NSTask *task = [NSTask launchedTaskWithLaunchPath:tool arguments:arguments];
    [task waitUntilExit];
    return task.terminationStatus;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSMutableArray *args = [NSMutableArray array];
        for (int i = 1; i < argc; i++) [args addObject:@(argv[i])];
        NSString *command = args.firstObject ?: @"";
        if ([command isEqualToString:@"filter"]) {
            filter(args.count > 1 ? args[1] : @"");
        } else if ([command isEqualToString:@"run"] && args.count > 1) {
            if ([args[1] isEqualToString:@"open-cider"]) return launch(@"/usr/bin/open", @[@"-b", @"sh.cider.genten.mac"]);
            if ([args[1] isEqualToString:@"config"])
                return launch(@"/usr/bin/osascript", @[@"-e", @"tell application id \"com.runningwithcrayons.Alfred\" to reveal workflow \"local.harshal.cider\""]);
            NSString *failure = nil, *message = perform(args[1], &failure);
            if (!message) {
                // Exit 0 so Alfred still passes the text on to the notification.
                fprintf(stderr, "error: %s\n", failure.UTF8String);
                printf("%s", failure.UTF8String);
                return 0;
            }
            if (![env(@"notify", @"1") isEqualToString:@"0"]) printf("%s", message.UTF8String);
        } else if ([command isEqualToString:@"ui"]) {
            ui([args subarrayWithRange:NSMakeRange(1, args.count - 1)]);
        } else if ([command isEqualToString:@"prefetch"] && args.count > 1) {
            prefetch(args[1]);
        } else {
            fprintf(stderr, "usage: cider filter <query> | run <action> | ui <command> <state…> | prefetch <track>\n");
            return 2;
        }
    }
    return 0;
}
