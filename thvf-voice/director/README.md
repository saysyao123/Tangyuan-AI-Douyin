# THVF Voice Director P0 — experimental, not production
Parent: RC7 cloud voice branch. Original tts.py, config and workflow remain unchanged. This directory is an independently testable adapter, not a replacement for Master/S01–S09.

## Contract
- New, explicitly authorized test script only; public repository, no private book text, personal recordings or secrets. Standard Ubuntu runner, bounded runtime, no paid API or GPU.
- A: existing Yunxi +50%, one stream. B: Yunxi per sentence with a director plan, bounded speed and explicit additional silence. Baseline remains authoritative.
- Per-line cache keyed by exact text, voice, rate and pinned Edge version; verified before reuse. Use a new output directory for each assembly. No silent fallback or overwrites. Existing audio-locked projects must not regenerate.
- Decode each source MP3 to 24 kHz mono PCM; offset original WordBoundary by actual preceding PCM frame counts and inserted silence. Do not estimate from characters. No tempo modification after time alignment. Loudness processing must preserve PCM length. Target -16 ±1 LUFS and ≤ -1 dBTP. Fail closed on mismatch.
- Output voice.wav, captions.srt, words.json, cues.json, line_cues.json, voice.json, narration.txt and QA evidence. Candidate WAV contract is intentionally separate from RC7 MP3; downstream acceptance and adapter remain pending. Audio/source/plan and timing file hashes recorded.
- WordBoundary equality checks source metadata, NOT audible pronunciation. ASR and human listening are pending gates. Never label machine alignment as proof of correct pronunciation. Commercial rights remain pending; no production promotion until license/service and real listening, repeatability and end-to-end gates pass.

## Run
Install pinned requirements from ../tts/requirements.txt and FFmpeg.
From repo root:
```sh
python -m unittest discover -s thvf-voice/director -p 'test_*.py' -v
python thvf-voice/director/director.py thvf-voice/director/fixture.json /tmp/voice-B --cache /tmp/voice-cache
```
A baseline uses the same narration.txt produced from the fixture, via RC7 tts.py.
Cache reuse after changing one line must be demonstrated by receipts. For production, regenerate downstream SRT/word/event timeline after any audio change. Do not reuse old timing hashes.

## Distillation / next stages
Kaikou: narration direction, selective candidate sampling only for stochastic engines, pronunciation/listening and copy feedback. ShengMo: sentence-level repair and audio asset organization. Speech Studio: engine interface and model capability/rights registry. No copied third-party implementation.
P0: run baseline A/B, test cache and timing, listen, ASR (not yet implemented). P1: separate bounded CPU model benchmark, verify upstream license of engine and weights, no private text. P2: router/rights/ASR. P3: integrate in actual latest private THVF package and verify full video, cold restart, local repair and three successful runs. Do not promote this branch without those gates.
