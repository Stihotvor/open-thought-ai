// Host test: the embedded earcon files have the right names, format and size.
#include <stdio.h>
#include <string.h>

#ifndef SOUNDS_DIR
#define SOUNDS_DIR "../main/sounds"
#endif

#define MAX_CLIP_BYTES 16000L
#define MAX_TOTAL_BYTES 200000L

static const char *const NAMES[] = {
    "no_speech", "stt_failed", "llm_failed", "rate_limited", "tts_failed",
    "too_many_turns", "tool_timeout", "confirm_timeout", "internal", "unknown",
};
#define COUNT ((int)(sizeof NAMES / sizeof NAMES[0]))

static int failures;

static void check(int ok, const char *what, const char *name) {
  if (!ok) {
    printf("FAIL: %s (%s)\n", what, name);
    failures++;
  }
}

static long file_size(const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  fseek(f, 0, SEEK_END);
  long n = ftell(f);
  fclose(f);
  return n;
}

int main(void) {
  long total = 0;
  for (int i = 0; i < COUNT; i++) {
    char path[256];
    snprintf(path, sizeof path, "%s/%s.pcm", SOUNDS_DIR, NAMES[i]);
    long n = file_size(path);
    check(n > 0, "file exists and is not empty", path);
    check(n % 2 == 0, "even byte count", path);
    check(n <= MAX_CLIP_BYTES, "at most 16000 bytes", path);
    if (n > 0) total += n;
  }
  check(COUNT == 10, "exactly 10 clips", "count");
  check(total < MAX_TOTAL_BYTES, "total under 200000 bytes", "total");
  printf("test_sounds: %d clips, %ld bytes, %d failure(s)\n", COUNT, total, failures);
  return failures ? 1 : 0;
}
