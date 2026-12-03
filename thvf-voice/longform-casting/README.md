# THVF Qwen3 10-voice long-form + Kazi comparison

Isolated experiment branch. Does not modify the approved V06 production default or frozen assets.

## Selected voices

S02 Dylan 1.7B CustomVoice; S04 Uncle_Fu 0.6B CustomVoice; S09 friend-designed 1.7B VoiceDesign; S13 Serena 0.6B CustomVoice; S12 insight-designed 1.7B VoiceDesign; S15 warm-female-designed 1.7B VoiceDesign; S18 clear-female-designed 1.7B VoiceDesign; S20 Aiden 1.7B CustomVoice; S23 Sohee 0.6B CustomVoice; S24 Sohee 1.7B CustomVoice.

## Controlled comparison

- Same locked 783-character / 11-paragraph script: `longform/script.json`.
- Same 5 semantic groups, same group-specific emotional arc, same seed set 42/43/44, temperature 0.60, and 1.35x pitch-preserving atempo.
- Three candidates per semantic group (15 per voice); select a whole sequence using ASR CER, per-voice speaker embedding consistency, pitch-contour deviation, transition continuity, tail-cut and clipping checks.
- Match group active levels, insert the same four meaning-based group pauses, then master through the existing THVF loudness gate.
- Kazi-derived principles from syydaniel/kazi pinned commit `1a4654c76bb6c1b2b21f6b473814ff067db7c151`: one keyword per short phrase, exact final-audio character alignment using Qwen3-ForcedAligner, 16-character caption segmentation, SRT and keyword timing map. No timing is estimated from character count.
- The 76 phrase annotations reconstruct the original narration exactly. Video card-hit rate is not claimed because this experiment outputs audio and timing, not rendered video.

## Emotional arc (identical for every voice)

1. Curious and empathetic opening; recognize the viewer's tired evening.
2. Quietly serious diagnosis of fragmented attention.
3. Vivid but restrained car-and-road-sign analogy.
4. Clear, confident and friendly practical guidance.
5. Warm reflective conclusion with a gently encouraging finish.

## Acceptance

Each voice must have a full non-truncated final MP3, exact source hash, final 1.35x ASR audit, loudness/true-peak gate, exact MP3-decode alignment, full character coverage, monotonic timestamps, every keyword mapped, and generated captions/SRT. Machine checks do not replace the user's blind listening.

## Runtime and cost

GitHub Actions standard CPU runners only; no paid GPU/API or new subscription. Candidate WAVs are discarded after selection; hashes, scores, transcripts and selected chunks remain for audit. Artifacts retain for 7 days.

## Upstream

- Kazi: https://github.com/syydaniel/kazi/tree/1a4654c76bb6c1b2b21f6b473814ff067db7c151
- THVF C/D combination pipeline: `thvf-voice/combo/generate.py`
- Qwen3 ForcedAligner: https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B
