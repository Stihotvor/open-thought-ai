// Host tests for the embedded earcon files: names, format and size. Run: make -C firmware/test
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#ifndef SOUNDS_DIR
#define SOUNDS_DIR "../main/sounds"
#endif

#define MAX_CLIP_BYTES 16000L  // 0.5 s of 16 kHz 16-bit mono
#define MAX_TOTAL_BYTES 200000L

static const char *const NAMES[] = {
    "no_speech",    "stt_failed",   "llm_failed",      "rate_limited", "tts_failed",
    "too_many_turns", "tool_timeout", "confirm_timeout", "internal",     "unknown",
};
#define COUNT ((int)(sizeof NAMES / sizeof NAMES[0]))

static int failures;

static void check(bool ok, const char *what, const char *name)
{
    if (!ok) {
        printf("FAIL: %s (%s)\n", what, name);
        failures++;
    }
}

static long file_size(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return -1;
    }
    fseek(f, 0, SEEK_END);
    long n = ftell(f);
    fclose(f);
    return n;
}

// A clip is valid when it has whole 16-bit samples and lasts 0.5 s at most.
static bool clip_size_ok(long bytes)
{
    return bytes > 0 && bytes % 2 == 0 && bytes <= MAX_CLIP_BYTES;
}

// The rule itself: it must refuse odd, empty and too long clips.
static void check_size_rule(void)
{
    check(clip_size_ok(16000), "16000 bytes is valid", "rule");
    check(clip_size_ok(2), "2 bytes is valid", "rule");
    check(!clip_size_ok(9001), "9001 bytes (odd) is refused", "rule");
    check(!clip_size_ok(16002), "16002 bytes (too long) is refused", "rule");
    check(!clip_size_ok(0), "an empty clip is refused", "rule");
    check(!clip_size_ok(-1), "a missing clip is refused", "rule");
}

int main(void)
{
    check_size_rule();
    long total = 0;
    for (int i = 0; i < COUNT; i++) {
        char path[256];
        snprintf(path, sizeof path, "%s/%s.pcm", SOUNDS_DIR, NAMES[i]);
        long n = file_size(path);
        check(clip_size_ok(n), "exists, even byte count, at most 16000 bytes", path);
        if (n > 0) {
            total += n;
        }
    }
    check(COUNT == 10, "exactly 10 clips", "count");
    check(total < MAX_TOTAL_BYTES, "total under 200000 bytes", "total");
    printf("test_sounds: %d clips, %ld bytes, %d failure(s)\n", COUNT, total, failures);
    return failures ? 1 : 0;
}
