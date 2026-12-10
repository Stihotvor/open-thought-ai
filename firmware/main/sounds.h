// Local error earcons: 16 kHz mono 16-bit PCM clips embedded in the app (main/sounds,
// made by tools/gen_sounds.py). They play without the server, so they work when TTS is down.
#pragma once

#include "proto.h"

// Play the clip of one error sound and return when it is in the DMA buffers (0.5 s at
// most). Call from the app task, like audio_tone().
void sounds_play(error_sound_t sound);
