# THVF selected voice long-form gate

User-selected shortlist: V02 = 1.7B VoiceDesign warm host; V06 = 0.6B CustomVoice Dylan. Both receive the exact same original 783-Chinese-character, 11-segment knowledge narration, fixed seed 42, Q4 quantization, pinned qwentts.cpp image, resident stream-by-line generation. V02 reuses the approved warm-host voice description; V06 uses the approved Dylan speaker. No other voice or model changes.

Each variant produces the raw 1.0x and pitch-preserving FFmpeg atempo=1.35x full audio, plus copies mastered through the existing THVF loudness gate. Measure model+codec download/image pull, resident TTS wall time, raw and sped-up durations, post-process time, loudness mastering time, RTF and per-segment duration. Model preparation is separated from inference. ASR independently audits both speeds against the exact source; Whisper timestamps are diagnostic only and not production forced alignment.

This remains an isolated public-fixture experiment. No production voice switch, no paid GPU/API, no private manuscript content. Acceptance requires human listening for long-form fatigue, consistent timbre across segment joins, pronunciation, pauses, 1.35x artifacts, ASR diagnostics, and total cold/warm generation cost.
