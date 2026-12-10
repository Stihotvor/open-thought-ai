#include "sounds.h"

#include <stddef.h>
#include <stdint.h>

#include "audio.h"

// The start and end symbols that EMBED_FILES makes for main/sounds/<name>.pcm.
#define CLIP(name)                                               \
    extern const uint8_t _binary_##name##_pcm_start[];           \
    extern const uint8_t _binary_##name##_pcm_end[]
CLIP(no_speech);
CLIP(stt_failed);
CLIP(llm_failed);
CLIP(rate_limited);
CLIP(tts_failed);
CLIP(too_many_turns);
CLIP(tool_timeout);
CLIP(confirm_timeout);
CLIP(internal);
CLIP(unknown);

typedef struct {
    const uint8_t *start;
    const uint8_t *end;
} clip_t;

#define ENTRY(name) {_binary_##name##_pcm_start, _binary_##name##_pcm_end}

// Indexed by error_sound_t (proto.h).
static const clip_t s_clips[SOUND_COUNT] = {
    [SOUND_NO_SPEECH] = ENTRY(no_speech),
    [SOUND_STT_FAILED] = ENTRY(stt_failed),
    [SOUND_LLM_FAILED] = ENTRY(llm_failed),
    [SOUND_RATE_LIMITED] = ENTRY(rate_limited),
    [SOUND_TTS_FAILED] = ENTRY(tts_failed),
    [SOUND_TOO_MANY_TURNS] = ENTRY(too_many_turns),
    [SOUND_TOOL_TIMEOUT] = ENTRY(tool_timeout),
    [SOUND_CONFIRM_TIMEOUT] = ENTRY(confirm_timeout),
    [SOUND_INTERNAL] = ENTRY(internal),
    [SOUND_UNKNOWN] = ENTRY(unknown),
};

void sounds_play(error_sound_t sound)
{
    if (sound < 0 || sound >= SOUND_COUNT) {
        sound = SOUND_UNKNOWN;
    }
    const clip_t *clip = &s_clips[sound];
    // The linker aligns each embedded file to 4 bytes, and gen_sounds.py writes an
    // even byte count, so the bytes read as whole int16_t samples.
    audio_play((const int16_t *)clip->start, (size_t)(clip->end - clip->start) / sizeof(int16_t));
}
