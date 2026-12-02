# THVF selected voice long-form gate

## User decision (2026-12-03)

The user selected **V06 / Qwen3-TTS 0.6B CustomVoice / Dylan / Q4 / 1.35x** as the default voice for new narration. **Fallback:** Edge TTS Yunxi zh-CN-YunxiNeural, rate +35%, with same-stream WordBoundary. See config/voice-policy.json and config/edge-fallback-135.json.

The user decision does not authorize changing frozen projects. Existing RC15-S1.1 and RC15-S2 audio/SRT/word/cue hashes remain untouched. The old config/voice.json remains Yunxi +50% for the historical RC7 workflow.

## Evidence

Both V02 and V06 received the same 783-Chinese-character, 11-segment narration, fixed seed 42, Q4 quantization and pinned qwentts.cpp image. V06 is the user-selected result. Its preserved run produced 189.36s raw audio, 140.26s at 1.35x, TTS inference 332.51s, and total measured compute 352.51s. The second run also succeeded and produced the same V06 audio hash. 1.35x ASR diagnostic CER was 3.82%.

## Production gate

Qwen long-form generation is demonstrated; production word/character-level alignment is not. Whisper ASR word timestamps in the experiment are diagnostic only, not forced alignment. Never reuse 1.0x timing after atempo=1.35. For a THVF production requiring authoritative SRT/words/cues/line_cues, use V06 only when a validated alignment source can generate those artifacts against the exact final 1.35x waveform. Otherwise route to Yunxi +35% fallback, preserving same-stream WordBoundary.

This remains an isolated implementation branch until the voice router and timeline integration pass actual production regression. No paid GPU/API, no frozen asset changes, and no main merge.