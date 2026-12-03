#!/usr/bin/env python3
"""THVF V06 combination test: 2-3 sentence chunks, 3 candidates, ASR + Chinese speaker embedding + pitch + tail QC."""
import hashlib, json, math, os, subprocess, sys, time, unicodedata, urllib.request, wave
from pathlib import Path
import imageio_ffmpeg
import librosa
import numpy as np
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from opencc import OpenCC

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "qwen-capability"))
import probe
sys.path.insert(0, str(ROOT / "director"))
import director

SR, SCORE_SR, TEMPO, TEMP = 24000, 16000, 1.35, 0.60
SEEDS, MAX_NEW = (42, 43, 44), 900
SOURCE_SHA = "603d02b59021f5c10b4376161fe64c89b9aca99acfbf240855b1deb15e34e452"
ASR_REPO = "Systran/faster-whisper-small"
ASR_REV = "536b0662742c02347bc0e980a01041f333bce120"
SPEAKER_MODEL_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
SPEAKER_MODEL_SHA = "f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498"
GROUPS = [(0, 3), (3, 6), (6, 9), (9, 12), (12, 14)]
BOUNDARY_PAUSES = (0.28, 0.42, 0.36, 0.48)
CC = OpenCC("t2s")

def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()

def norm(text):
    return "".join(c for c in unicodedata.normalize("NFKC", CC.convert(text)) if c.isalnum())

def edit_distance(a, b):
    if len(a) < len(b):
        a, b = b, a
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        nxt = [i]
        for j, cb in enumerate(b, 1):
            nxt.append(min(row[j] + 1, nxt[-1] + 1, row[j - 1] + (ca != cb)))
        row = nxt
    return row[-1]

def cer(reference, hypothesis):
    a, b = norm(reference), norm(hypothesis)
    return edit_distance(a, b) / max(1, len(a))

def read_wav(path, expected_sr=SR):
    with wave.open(str(path), "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, expected_sr):
            raise ValueError(f"Unexpected WAV format: {path}")
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype="<i2").copy()

def write_wav(path, samples, sample_rate=SR):
    x = np.asarray(samples, dtype="<i2")
    with wave.open(str(path), "wb") as w:
        w.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        w.writeframes(x.tobytes())

def group_texts(lines):
    return ["".join(lines[a:b]) for a, b in GROUPS]

def map_line_intervals(lines, aligned_words):
    intervals, cursor = [], 0
    for line in lines:
        target, found, start, end = norm(line), "", None, None
        while len(found) < len(target) and cursor < len(aligned_words):
            word = aligned_words[cursor]
            cursor += 1
            token = norm(word["text"])
            if token:
                if start is None:
                    start = float(word["start"])
                found += token
                end = float(word["end"])
        if found != target or start is None or end is None:
            raise ValueError(f"Could not map baseline alignment line: {line!r}; got {found!r}")
        intervals.append((start, end))
    if cursor != len(aligned_words):
        unused = "".join(norm(x["text"]) for x in aligned_words[cursor:])
        if unused:
            raise ValueError("Unconsumed baseline alignment tokens: " + unused[:40])
    return intervals

def rms_frames(samples, sample_rate, frame_ms=10):
    hop = max(1, int(sample_rate * frame_ms / 1000))
    x = np.asarray(samples, dtype=np.float32)
    n = len(x) // hop
    if n == 0:
        return np.array([], dtype=np.float32), hop
    frames = x[:n * hop].reshape(n, hop)
    return np.sqrt(np.mean(frames * frames, axis=1)), hop

def tail_metrics(samples):
    rms, hop = rms_frames(samples, SR, 10)
    if not len(rms):
        raise ValueError("Empty audio")
    threshold = 32768 * (10 ** (-48 / 20))
    active = np.flatnonzero(rms > threshold)
    if not len(active):
        raise ValueError("Silent audio")
    last = int(active[-1])
    tail_silence = max(0.0, (len(samples) - (last + 1) * hop) / SR)
    last_db = 20 * math.log10(max(float(rms[last]) / 32768, 1e-9))
    suspect = tail_silence < 0.04 and last_db > -35
    clipped = int(np.count_nonzero(np.abs(np.asarray(samples, dtype=np.int32)) >= 32760))
    return {"tail_silence_sec": round(tail_silence, 4), "last_active_frame_dbfs": round(last_db, 2),
            "tail_cut_suspect": bool(suspect), "clipped_samples": clipped}

def pitch_features(samples_16k):
    y = np.asarray(samples_16k, dtype=np.float32) / 32768.0
    if len(y) < 2048:
        return {"median_hz": None, "p10_hz": None, "p90_hz": None, "spread_hz": None}
    f0 = librosa.yin(y, fmin=75, fmax=350, sr=SCORE_SR, frame_length=1024, hop_length=160)
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=160, center=True)[0]
    n = min(len(f0), len(rms))
    voiced = f0[:n][(rms[:n] > 0.01) & np.isfinite(f0[:n]) & (f0[:n] >= 75) & (f0[:n] <= 350)]
    if len(voiced) < 5:
        return {"median_hz": None, "p10_hz": None, "p90_hz": None, "spread_hz": None}
    p10, median, p90 = np.percentile(voiced, [10, 50, 90])
    return {"median_hz": round(float(median), 2), "p10_hz": round(float(p10), 2),
            "p90_hz": round(float(p90), 2), "spread_hz": round(float(p90 - p10), 2)}

def semitone_delta(a, b):
    if not a or not b or a <= 0 or b <= 0:
        return None
    return abs(12 * math.log2(a / b))

def download_verified(url, dest, expected_sha):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and sha(dest) == expected_sha:
        return
    req = urllib.request.Request(url, headers={"User-Agent": "THVF-V06-Combo/1"})
    with urllib.request.urlopen(req, timeout=60) as response, dest.open("wb") as out:
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            out.write(block)
    if sha(dest) != expected_sha:
        raise ValueError("Speaker model SHA-256 mismatch")

def make_embedder(model_path):
    import sherpa_onnx
    cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
        model=str(model_path), num_threads=2, debug=False, provider="cpu"
    )
    if not cfg.validate():
        raise ValueError("Invalid 3D-Speaker extractor config")
    return sherpa_onnx.SpeakerEmbeddingExtractor(cfg)

def embedding(extractor, samples_16k):
    x = np.ascontiguousarray(np.asarray(samples_16k, dtype=np.float32) / 32768.0)
    stream = extractor.create_stream()
    stream.accept_waveform(sample_rate=SCORE_SR, waveform=x)
    stream.input_finished()
    if not extractor.is_ready(stream):
        raise ValueError("Not enough speech for speaker embedding")
    vector = np.asarray(extractor.compute(stream), dtype=np.float32).reshape(-1)
    length = float(np.linalg.norm(vector))
    if not np.isfinite(length) or length == 0:
        raise ValueError("Invalid speaker embedding")
    return vector / length

def cosine(a, b):
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))

def decode_tempo_16k(path, ffmpeg):
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-af", f"atempo={TEMPO}",
         "-ar", str(SCORE_SR), "-ac", "1", "-f", "s16le", "-"],
        capture_output=True, check=True, timeout=90
    )
    if not result.stdout or len(result.stdout) % 2:
        raise ValueError("Invalid tempo-decoded candidate")
    return np.frombuffer(result.stdout, dtype="<i2").copy()

def decode_tempo_24k(path, ffmpeg):
    result = subprocess.run(
        [ffmpeg, "-nostdin", "-v", "error", "-i", str(path), "-af", f"atempo={TEMPO}",
         "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"],
        capture_output=True, check=True, timeout=90
    )
    if not result.stdout or len(result.stdout) % 2:
        raise ValueError("Invalid 24 kHz tempo-decoded selected chunk")
    return np.frombuffer(result.stdout, dtype="<i2").copy()

def candidate_score(row):
    cer_cost = float(row["cer"]) * 100.0
    speaker_cost = (1.0 - float(row["speaker_cosine"])) * 6.0
    pitch_cost = min(float(row["pitch_diff_semitones"] or 0), 12.0) * 0.12
    spread_cost = min(float(row["pitch_spread_diff_hz"] or 0), 80.0) * 0.015
    tail_cost = 2.0 if row["tail_cut_suspect"] else 0.0
    clip_cost = 2.0 if row["clipped_samples"] else 0.0
    return round(cer_cost + speaker_cost + pitch_cost + spread_cost + tail_cost + clip_cost, 5)

def transition_cost(prev, current, ref_prev_hz, ref_current_hz):
    a, b = prev.get("pitch_median_hz"), current.get("pitch_median_hz")
    if not a or not b or not ref_prev_hz or not ref_current_hz:
        return 0.0
    candidate_delta = 12 * math.log2(b / a)
    reference_delta = 12 * math.log2(ref_current_hz / ref_prev_hz)
    return max(0.0, abs(candidate_delta - reference_delta) - 2.0) * 0.08

def choose_sequence(candidate_groups, reference_pitch):
    if not candidate_groups or any(not g for g in candidate_groups):
        raise ValueError("Every semantic chunk needs at least one valid candidate")
    costs = [[float("inf")] * len(g) for g in candidate_groups]
    back = [[None] * len(g) for g in candidate_groups]
    for j, row in enumerate(candidate_groups[0]):
        costs[0][j] = row["score"]
    for i in range(1, len(candidate_groups)):
        ref_prev, ref_now = reference_pitch[i - 1]["median_hz"], reference_pitch[i]["median_hz"]
        for j, row in enumerate(candidate_groups[i]):
            options = [(costs[i - 1][k] + transition_cost(prev, row, ref_prev, ref_now), k)
                       for k, prev in enumerate(candidate_groups[i - 1])]
            best_cost, best_k = min(options)
            costs[i][j], back[i][j] = best_cost + row["score"], best_k
    index = min(range(len(costs[-1])), key=lambda j: costs[-1][j])
    selected = [None] * len(candidate_groups)
    for i in range(len(candidate_groups) - 1, -1, -1):
        selected[i] = candidate_groups[i][index]
        if i:
            index = back[i][index]
    return selected

def trim_edges(samples):
    x = np.asarray(samples, dtype=np.int16)
    rms, hop = rms_frames(x, SR, 10)
    active = np.flatnonzero(rms > 32768 * (10 ** (-48 / 20)))
    if not len(active):
        raise ValueError("Cannot trim a silent chunk")
    start = max(0, int(active[0]) * hop - int(0.10 * SR))
    end = min(len(x), (int(active[-1]) + 1) * hop + int(0.18 * SR))
    return x[start:end].copy(), {"trim_head_sec": round(start / SR, 4), "trim_tail_sec": round((len(x) - end) / SR, 4)}

def active_level_dbfs(samples):
    rms, _ = rms_frames(samples, SR, 10)
    active = rms[rms > 32768 * (10 ** (-48 / 20))]
    if not len(active):
        raise ValueError("No active speech for loudness matching")
    return 20 * math.log10(float(np.sqrt(np.mean(active * active))) / 32768 + 1e-12)

def load_baseline(lines, baseline_audio, baseline_alignment, extractor):
    align = json.loads(baseline_alignment.read_text(encoding="utf-8"))
    if sha(baseline_audio / "voice.mp3") != align["audio_sha256"]:
        raise ValueError("Baseline MP3 hash differs from its alignment receipt")
    if sha(baseline_audio / "final-16k.wav") != align["alignment_wav_sha256"]:
        raise ValueError("Baseline alignment WAV hash mismatch")
    audio = read_wav(baseline_audio / "final-16k.wav", SCORE_SR)
    intervals = map_line_intervals(lines, align["words"])
    refs, ref_pitch = [], []
    for first, last in GROUPS:
        start = max(0, int((intervals[first][0] - 0.12) * SCORE_SR))
        end = min(len(audio), int((intervals[last - 1][1] + 0.18) * SCORE_SR))
        clip = audio[start:end]
        if len(clip) < SCORE_SR * 2:
            raise ValueError("Baseline reference chunk is too short")
        refs.append(embedding(extractor, clip))
        ref_pitch.append(pitch_features(clip))
    return refs, ref_pitch, {
        "audio_sha256": sha(baseline_audio / "voice.mp3"),
        "alignment_wav_sha256": sha(baseline_audio / "final-16k.wav"),
        "alignment_model": align["model"], "alignment_revision": align["revision"],
    }

def main():
    source = Path("historical/thvf-voice/tts/narration.txt")
    if sha(source) != SOURCE_SHA:
        raise ValueError("Historical narration hash differs from the locked source")
    lines = [x.strip() for x in source.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(lines) != 14:
        raise ValueError(f"Expected 14 locked source lines, got {len(lines)}")

    out = Path(os.environ["RUNNER_TEMP"]) / "thvf-v06-combo"
    out.mkdir(parents=True, exist_ok=False)
    for folder in ("candidates", "selected", "logs", "scoring"):
        (out / folder).mkdir()
    (out / "narration.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")

    baseline_audio = Path("baseline-audio")
    baseline_alignment = Path("baseline-alignment") / "forced_alignment.json"
    if not baseline_audio.joinpath("final-16k.wav").exists() or not baseline_alignment.exists():
        raise FileNotFoundError("Previous V06 audio and forced-alignment artifacts are required")

    import sherpa_onnx
    speaker_model = out / "3dspeaker_eres2net_base_sv_zh-cn_16k.onnx"
    download_verified(SPEAKER_MODEL_URL, speaker_model, SPEAKER_MODEL_SHA)
    extractor = make_embedder(speaker_model)
    asr_path = snapshot_download(
        repo_id=ASR_REPO, revision=ASR_REV,
        allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"]
    )
    asr_model = WhisperModel(asr_path, device="cpu", compute_type="int8", cpu_threads=4, num_workers=1, local_files_only=True)
    reference_embeddings, reference_pitch, baseline_receipt = load_baseline(
        lines, baseline_audio, baseline_alignment, extractor
    )

    probe.OUT.mkdir(exist_ok=True)
    probe.MODELS.mkdir(exist_ok=True)
    t0 = time.monotonic()
    probe.fetch("q4-small")
    model_setup_seconds = time.monotonic() - t0

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    bindir = out / "bin"
    bindir.mkdir()
    (bindir / "ffmpeg").symlink_to(ffmpeg)
    os.environ["PATH"] = str(bindir) + os.pathsep + os.environ["PATH"]

    all_groups, group_receipts = [], []
    for gi, ((first, last), text) in enumerate(zip(GROUPS, group_texts(lines)), 1):
        group_rows = []
        for seed in SEEDS:
            name = f"g{gi:02d}-seed{seed}"
            audio_path = out / "candidates" / f"{name}.wav"
            log_path = out / "logs" / f"{name}.log"
            args = [
                "docker", "run", "--rm", "-i", "--network", "none",
                "--memory", "10g", "--cpus", "4", "--pids-limit", "256",
                "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{probe.MODELS}:/models:ro", "-v", f"{out}:/out",
                "--workdir", "/app", "--entrypoint", "/app/qwen-tts", probe.IMAGE,
                "--model", "/models/talker.gguf", "--codec", "/models/codec.gguf",
                "--device", "CPU", "--lang", "Chinese", "--speaker", "dylan",
                "--seed", str(seed), "--temp", str(TEMP), "--max-new", str(MAX_NEW),
                "-o", f"/out/candidates/{audio_path.name}",
            ]
            started = time.monotonic()
            with log_path.open("wb") as log:
                subprocess.run(args, input=(text + "\n").encode("utf-8"),
                               stdout=log, stderr=subprocess.STDOUT, check=True, timeout=480)
            native = read_wav(audio_path, SR)
            if len(native) / SR >= MAX_NEW / 12 - 0.25:
                raise ValueError(f"Possible generation cap reached: {name}")

            score_audio = decode_tempo_16k(audio_path, ffmpeg)
            score_file = out / "scoring" / f"{name}-tempo16k.wav"
            write_wav(score_file, score_audio, SCORE_SR)
            segments, _ = asr_model.transcribe(
                score_audio.astype(np.float32) / 32768.0, language="zh", beam_size=5,
                condition_on_previous_text=False, vad_filter=False
            )
            transcript = "".join(x.text for x in segments).strip()
            candidate_cer = cer(text, transcript)
            candidate_embedding = embedding(extractor, score_audio)
            speaker_score = cosine(reference_embeddings[gi - 1], candidate_embedding)
            pitch = pitch_features(score_audio)
            ref_pitch = reference_pitch[gi - 1]
            pitch_diff = semitone_delta(pitch["median_hz"], ref_pitch["median_hz"])
            pitch_spread_diff = (
                abs(pitch["spread_hz"] - ref_pitch["spread_hz"])
                if pitch["spread_hz"] is not None and ref_pitch["spread_hz"] is not None else None
            )
            tail = tail_metrics(native)
            row = {
                "id": name, "group": gi, "source_line_range": [first + 1, last],
                "seed": seed, "temperature": TEMP, "duration_native_sec": round(len(native) / SR, 3),
                "generation_seconds": round(time.monotonic() - started, 3),
                "audio_sha256": sha(audio_path), "cer": round(candidate_cer, 5),
                "transcript": transcript, "speaker_cosine": round(speaker_score, 5),
                "pitch_median_hz": pitch["median_hz"], "pitch_spread_hz": pitch["spread_hz"],
                "pitch_reference_median_hz": ref_pitch["median_hz"],
                "pitch_diff_semitones": round(pitch_diff, 4) if pitch_diff is not None else None,
                "pitch_spread_diff_hz": round(pitch_spread_diff, 3) if pitch_spread_diff is not None else None,
                **tail,
            }
            row["score"] = candidate_score(row)
            group_rows.append(row)
            print(json.dumps({"candidate": name, "cer": row["cer"], "speaker": row["speaker_cosine"], "pitch_diff": row["pitch_diff_semitones"], "score": row["score"]}, ensure_ascii=False), flush=True)
        all_groups.append(group_rows)
        group_receipts.append({"group": gi, "source_line_range": [first + 1, last], "text": text,
                               "candidate_ids": [x["id"] for x in group_rows]})
        (out / "candidate_manifest.json").write_text(
            json.dumps({"groups": group_receipts, "candidates": all_groups}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8"
        )

    selected = choose_sequence(all_groups, reference_pitch)
    selected_ids = [x["id"] for x in selected]
    processed, levels, selected_receipts = [], [], []
    for i, row in enumerate(selected, 1):
        native_path = out / "candidates" / f"{row['id']}.wav"
        tempo_samples = decode_tempo_24k(native_path, ffmpeg)
        trimmed, trim_info = trim_edges(tempo_samples)
        levels.append(active_level_dbfs(trimmed))
        write_wav(out / "selected" / f"group-{i:02d}-tempo135.wav", trimmed, SR)
        selected_receipts.append({**row, **trim_info})
        processed.append(trimmed)

    target_level = float(np.median(levels))
    matched, gain_receipts = [], []
    for i, samples in enumerate(processed, 1):
        before = active_level_dbfs(samples)
        gain_db = float(np.clip((target_level - before) * 0.65, -3.0, 3.0))
        peak = float(np.max(np.abs(samples.astype(np.float32)))) / 32768.0
        if peak > 0:
            gain_db = min(gain_db, 20 * math.log10(0.95 / peak))
        adjusted = np.clip(samples.astype(np.float32) * (10 ** (gain_db / 20)), -32768, 32767).astype(np.int16)
        after = active_level_dbfs(adjusted)
        matched.append(adjusted)
        write_wav(out / "selected" / f"group-{i:02d}-matched.wav", adjusted, SR)
        gain_receipts.append({
            "group": i, "before_active_rms_dbfs": round(before, 3),
            "gain_db": round(gain_db, 3), "after_active_rms_dbfs": round(after, 3),
            "trim": selected_receipts[i - 1],
        })

    assembled = []
    for i, chunk in enumerate(matched):
        assembled.append(chunk)
        if i < len(BOUNDARY_PAUSES):
            assembled.append(np.zeros(int(BOUNDARY_PAUSES[i] * SR), dtype=np.int16))
    raw = np.concatenate(assembled)
    raw_path = out / "assembled-pre-master.wav"
    write_wav(raw_path, raw, SR)
    master_path = out / "voice.wav"
    mastering = director.master(raw_path, master_path)
    mp3 = out / "voice.mp3"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(master_path),
                    "-c:a", "libmp3lame", "-b:a", "128k", str(mp3)], check=True, timeout=120)
    final16 = out / "final-16k.wav"
    subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-i", str(mp3),
                    "-ac", "1", "-ar", str(SCORE_SR), "-c:a", "pcm_s16le", str(final16)],
                   check=True, timeout=120)
    final_audio = read_wav(final16, SCORE_SR)
    final_segments, _ = asr_model.transcribe(
        final_audio.astype(np.float32) / 32768.0, language="zh", beam_size=5,
        condition_on_previous_text=False, vad_filter=False
    )
    final_transcript = "".join(x.text for x in final_segments).strip()
    final_cer = cer("".join(lines), final_transcript)

    generation = {
        "source_sha256": sha(source), "audio_sha256": sha(mp3),
        "decoded_alignment_wav_sha256": sha(final16),
        "voice": "dylan", "model": "Qwen3-TTS 0.6B CustomVoice Q4_K_M",
        "seed_policy": list(SEEDS), "temperature": TEMP, "tempo": TEMPO,
        "sample_rate": SR, "duration": round(len(read_wav(master_path, SR)) / SR, 4),
        "candidate_count": sum(len(x) for x in all_groups), "semantic_chunks": len(GROUPS),
        "boundary_pauses_sec": list(BOUNDARY_PAUSES), "status": "COMBINATION_AUDIO_CANDIDATE",
    }
    (out / "generation.json").write_text(json.dumps(generation, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    group_cers = [x["cer"] for x in selected]
    tail_flags = [x["tail_cut_suspect"] for x in selected]
    status = "MACHINE_QA_PASS_LISTENING_PENDING" if final_cer <= 0.05 and all(x <= 0.05 for x in group_cers) and not any(tail_flags) else "REVIEW_REQUIRED"
    report = {
        "schema": "thvf.v06.combo-test.v1", "status": status,
        "source_sha256": sha(source), "source_line_count": len(lines),
        "voice": "Dylan", "engine": "Qwen3-TTS 0.6B CustomVoice Q4_K_M",
        "temperature": TEMP, "candidate_seeds": list(SEEDS), "tempo": TEMPO,
        "chunking": [{"line_range": [a + 1, b], "text": t} for (a, b), t in zip(GROUPS, group_texts(lines))],
        "candidate_count": sum(len(x) for x in all_groups), "selected_candidate_ids": selected_ids,
        "selected_group_cer": group_cers, "final_full_audio_cer": round(final_cer, 5),
        "final_asr_transcript": final_transcript,
        "speaker_model": {"name": "3D-Speaker ERes2Net-base zh-cn 16k", "license": "Apache-2.0",
                          "sha256": SPEAKER_MODEL_SHA, "package_version": "2.0.3"},
        "asr_model": {"repo": ASR_REPO, "revision": ASR_REV},
        "baseline_reference": baseline_receipt, "selected_groups": selected_receipts,
        "per_group_level_matching": gain_receipts, "tail_cut_suspect_selected": tail_flags,
        "mastering": mastering, "audio_sha256": sha(mp3), "duration_sec": generation["duration"],
        "generation_seconds": round(time.monotonic() - t0, 3),
        "model_setup_seconds": round(model_setup_seconds, 3),
        "manual_listening": "PENDING", "commercial_rights": "NOT_ASSESSED_BY_THIS_TEST",
        "promotion": "NOT_AUTHORIZED",
    }
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "qa.json").write_text(json.dumps({
        "state": status, "final_cer": round(final_cer, 5), "selected_group_cer": group_cers,
        "tail_cut_suspect": tail_flags, "mastering": mastering,
        "human_listening": "PENDING", "commercial_rights": "NOT_ASSESSED",
        "promotion": "NOT_AUTHORIZED",
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": status, "audio_sha256": sha(mp3), "duration_sec": generation["duration"],
                      "selected": selected_ids, "group_cer": group_cers, "final_cer": round(final_cer, 5),
                      "tail_cut_suspect": tail_flags}, ensure_ascii=False), flush=True)

if __name__ == "__main__":
    main()
