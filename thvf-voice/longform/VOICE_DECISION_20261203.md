# THVF voice decision · 2026-12-03

## User-approved default for new narration

**Primary:** Qwen3-TTS 0.6B CustomVoice, Q4_K_M, speaker Dylan, fixed seed 42, pinned qwentts.cpp container, generated at native speed and converted to **1.35x** with pitch-preserving FFmpeg atempo=1.35.

**Fallback:** Edge TTS zh-CN-YunxiNeural, Edge TTS 7.4.1, rate +35% (service-side target corresponding to approximately 1.35x), with WordBoundary captured from the same synthesis stream.

## Evidence behind the choice

The user selected V06 1.35x after listening to the 18-clip audition and the same-script 783-character / 11-segment long-form comparison. V06 is the preferred everyday sound. The preserved long-form run generated 189.36s raw audio and 140.26s at 1.35x; TTS inference was 332.51s in that run. A repeat run generated the same V06 audio hash and completed successfully. The 1.35x ASR diagnostic CER was 3.82%; this is diagnostic, not proof of pronunciation accuracy.

## Fallback is a production gate, not a voice preference switch

Try V06 first for every new narration. Fall back to Yunxi +35% only if Qwen generation fails, audio QA/listening fails, or a validated production timeline cannot be generated for the exact final 1.35x audio.

**Important:** Qwen long-form audio generation is verified, but its production word/character-level alignment is not yet verified. The Whisper timestamps from the experiment are diagnostic only and must not be treated as forced alignment. Until a validated aligner/timing path emits matching SRT, words, cues and line_cues for the final 1.35x waveform, use the Yunxi fallback for a THVF production that requires those artifacts. Do not fake timestamps or reuse 1.0x timestamps after tempo conversion.

## Preservation

- Applies to new narration jobs only.
- Do not regenerate or modify any frozen RC15-S1.1 / RC15-S2 audio, narration, SRT, words, cues, or hashes.
- Keep the existing legacy config/voice.json unchanged; it remains a historical Yunxi +50% configuration used by the old RC7 workflow.
- The new fallback configuration is separate: config/edge-fallback-135.json.
- No paid GPU/API, new subscription, public manuscript upload, or main-branch merge.
- This is a user-approved voice-selection decision, not a claim that the Qwen timeline adapter or the complete production Skill has already been promoted.