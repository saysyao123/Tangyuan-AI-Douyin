# THVF V06 Combo Audio Director — Experiment only

This branch tests a Kaikou/Juzu-inspired combination against the frozen V06 Buffett narration.

## Locked inputs
- Qwen3-TTS 0.6B CustomVoice Q4_K_M, speaker Dylan
- Temperature 0.60; three fixed seeds: 42, 43, 44
- CPU-only GitHub Actions; no paid inference API or GPU
- Tempo 1.35x; final master target -16 LUFS / -1.5 dBTP
- Exact historical narration SHA-256: 603d02b59021f5c10b4376161fe64c89b9aca99acfbf240855b1deb15e34e452

## Test design
1. Five semantic chunks containing 3/3/3/3/2 source sentences.
2. Three candidate generations per chunk (15 candidates total).
3. Candidate scoring: independent Whisper CER, Chinese 3D-Speaker ERes2Net-base cosine similarity against the corresponding aligned V06 baseline chunk, pitch-median/spread deviation, tail-cut suspicion, and clipping.
4. Viterbi selection adds a low-weight adjacent pitch-contour consistency penalty.
5. Selected chunks receive conservative active-RMS matching, then are assembled with explicit semantic boundary pauses and mastered.
6. The exact final MP3 decode is independently ASR-audited and aligned with Qwen3-ForcedAligner.

## Model provenance
- Speaker model: damo/speech_eres2net_base_sv_zh-cn_3dspeaker_16k, mirrored as the official sherpa-onnx release asset; Apache-2.0 model license. Official release SHA-256 is pinned in generate.py (f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498).
- ASR: Systran/faster-whisper-small, pinned revision 536b0662742c02347bc0e980a01041f333bce120.
- Qwen GGUF and container use the same pinned artifacts and weight hashes already recorded by thvf-voice/qwen-capability/probe.py.
- This test does not assess downstream commercial/publication rights for every model, voice, or generated asset.

## Promotion gates
This branch is isolated. It does not modify stable V06, the production router, or any frozen video. Automated checks do not replace blind human listening. No promotion is authorized by this experiment.
