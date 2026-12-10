// Host tests for the protocol input checks. Run: make -C firmware/test
#include <math.h>
#include <stdio.h>
#include <string.h>

#include "proto.h"

static int failures;

static void check(const char *what, int ok)
{
    if (!ok) {
        printf("FAIL: %s\n", what);
        failures++;
    }
}

#define CHECK(expr) check(#expr, (expr))

// Each known error code maps to its own sound, and nothing else maps to one.
static void check_error_sounds(void)
{
    static const char *const codes[] = {"no_speech",    "stt_failed",   "llm_failed",
                                        "rate_limited", "tts_failed",   "too_many_turns",
                                        "tool_timeout", "confirm_timeout", "internal"};
    int seen[SOUND_COUNT] = {0};
    for (size_t i = 0; i < sizeof(codes) / sizeof(codes[0]); i++) {
        error_sound_t sound = proto_error_sound(codes[i]);
        CHECK(sound == (error_sound_t)i);  // the codes list follows the enum order
        if (sound >= 0 && sound < SOUND_COUNT) {
            seen[sound]++;
        }
    }
    for (int i = 0; i < SOUND_UNKNOWN; i++) {
        CHECK(seen[i] == 1);
    }

    char long_code[301];
    memset(long_code, 'a', sizeof(long_code) - 1);
    long_code[sizeof(long_code) - 1] = '\0';
    char long_known[301];
    memset(long_known, 'x', sizeof(long_known) - 1);
    memcpy(long_known, "no_speech", strlen("no_speech"));
    long_known[sizeof(long_known) - 1] = '\0';
    CHECK(proto_error_sound(NULL) == SOUND_UNKNOWN);
    CHECK(proto_error_sound("") == SOUND_UNKNOWN);
    CHECK(proto_error_sound("no_speech_x") == SOUND_UNKNOWN);
    CHECK(proto_error_sound("no_spee") == SOUND_UNKNOWN);
    CHECK(proto_error_sound(long_code) == SOUND_UNKNOWN);
    CHECK(proto_error_sound(long_known) == SOUND_UNKNOWN);
    CHECK(proto_error_sound("NO_SPEECH") == SOUND_UNKNOWN);   // exact match only
    CHECK(proto_error_sound("no_speech ") == SOUND_UNKNOWN);
    CHECK(proto_error_sound("disk_on_fire") == SOUND_UNKNOWN);  // a newer server's code
}

static int shallow(const char *s)
{
    return proto_shallow(s, (int)strlen(s));
}

int main(void)
{
    check_error_sounds();
    CHECK(shallow("{\"type\":\"hello\",\"proto\":1}"));
    CHECK(shallow("{\"a\":[{\"b\":[1]}]}"));         // depth 4
    CHECK(!shallow("{\"a\":[{\"b\":[{}]}]}"));       // depth 5
    CHECK(!shallow("[[[[[[[[[[[[[[[[[[[[[[[["));
    CHECK(shallow("{}{}{}{}{}{}"));                  // siblings do not add depth
    CHECK(shallow(""));
    CHECK(proto_shallow("[[[[[", 4));                // only `len` bytes count
    CHECK(shallow("{\"a\":\"[[[[[[[[\"}"));             // brackets in a string do not count
    CHECK(!shallow("[\"]]]]]]]]\",[[[[[[[[[[["));         // closers in a string do not hide depth
    CHECK(!shallow("[\"\\\"]]]]]]\",[[[[[[[[["));      // nor after an escaped quote

    CHECK(proto_turn(0) == 0);
    CHECK(proto_turn(255) == 255);
    CHECK(proto_turn(256) == -1);
    CHECK(proto_turn(-1) == -1);
    CHECK(proto_turn(1.5) == -1);
    CHECK(proto_turn(NAN) == -1);
    CHECK(proto_turn(INFINITY) == -1);
    CHECK(proto_turn(1e300) == -1);

    CHECK(proto_volume(0) == 0);
    CHECK(proto_volume(100) == 100);
    CHECK(proto_volume(101) == -1);
    CHECK(proto_volume(-0.5) == -1);

    // The server numbers tool calls 1, 2, 3, ... per session (an integer, not a string).
    CHECK(proto_tool_id(1) == 1);
    CHECK(proto_tool_id(PROTO_MAX_TOOL_ID) == PROTO_MAX_TOOL_ID);
    CHECK(proto_tool_id(0) == -1);
    CHECK(proto_tool_id(PROTO_MAX_TOOL_ID + 1.0) == -1);
    CHECK(proto_tool_id(2.5) == -1);
    CHECK(proto_tool_id(NAN) == -1);

    // set_face names, in the order of face_t (server: hub/device_source.py FACES).
    CHECK(proto_face("idle") == 0);
    CHECK(proto_face("listening") == 1);
    CHECK(proto_face("thinking") == 2);
    CHECK(proto_face("speaking") == 3);
    CHECK(proto_face("offline") == 4);
    CHECK(proto_face("error") == 5);
    CHECK(proto_face("confirm") == -1);  // the server owns this face
    CHECK(proto_face("") == -1);
    CHECK(proto_face("Idle") == -1);

    printf("%s (%d failures)\n", failures ? "FAILED" : "OK", failures);
    return failures ? 1 : 0;
}
