#!/usr/bin/env python3
"""Synthesize or verify THVF voice assets from one Edge WordBoundary stream."""
import argparse
import asyncio
import hashlib
import json
import math
import re
import shutil
import tempfile
import unicodedata
from importlib.metadata import version
from pathlib import Path

RELEASE = "7.4.1"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalized(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if ch.isalnum())


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def source_lines(path):
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if not lines or any(not normalized(line) for line in lines):
        raise ValueError("Narration needs a speakable sentence on each nonblank line.")
    return lines


def map_lines(lines, words, duration):
    if not math.isfinite(duration) or duration <= 0 or not words:
        raise ValueError("Missing or invalid audio duration or WordBoundary stream.")
    previous = 0
    for word in words:
        start, end = word["start"], word["end"]
        if not (math.isfinite(start) and math.isfinite(end) and
                previous <= start < end <= duration + 0.05):
            raise ValueError(f"Invalid word time: {word}")
        previous = start
    if normalized("".join(word["text"] for word in words)) != normalized("".join(lines)):
        raise ValueError("WordBoundary text differs from the original narration.")

    rows = []
    index = 0
    for line in lines:
        first = index
        target = normalized(line)
        found = ""
        while index < len(words) and len(found) < len(target):
            found += normalized(words[index]["text"])
            index += 1
        if found != target or first == index:
            raise ValueError(f"WordBoundary cannot be split at source line {len(rows) + 1}.")
        rows.append({
            "line": len(rows) + 1,
            "start": words[first]["start"],
            "end": min(duration, words[index - 1]["end"]),
            "text": line,
            "first_word": first,
            "end_word_exclusive": index,
        })
    if index != len(words):
        raise ValueError("Unused WordBoundary records after the final line.")
    for before, after in zip(rows, rows[1:]):
        before["end"] = min(before["end"], after["start"])
    if any(round(row["end"] * 1000) <= round(row["start"] * 1000) for row in rows):
        raise ValueError("A cue is empty at SRT millisecond precision.")
    return rows


def basic_cues(rows):
    return [{key: row[key] for key in ("start", "end", "text")} for row in rows]


def stamp(seconds):
    hours, ms = divmod(round(seconds * 1000), 3_600_000)
    minutes, ms = divmod(ms, 60_000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def subtitle(rows):
    blocks = [f"{i}\n{stamp(row['start'])} --> {stamp(row['end'])}\n{row['text']}"
              for i, row in enumerate(rows, 1)]
    return "\n\n".join(blocks) + "\n"


def duration_of(path):
    from mutagen.mp3 import MP3
    return MP3(path).info.length


def verify(source, bundle, write_line_cues=None, expected_audio=None, expected_source=None):
    audio = bundle / "voice.mp3"
    meta = load_json(bundle / "voice.json")
    length = duration_of(audio)
    audio_sha, source_sha = digest(audio), digest(source)
    if (meta["audio_sha256"], meta["source_sha256"]) != (audio_sha, source_sha):
        raise ValueError("Voice metadata does not match the original file hashes.")
    if expected_audio is not None and audio_sha != expected_audio:
        raise ValueError("Locked MP3 SHA-256 differs.")
    if expected_source is not None and source_sha != expected_source:
        raise ValueError("Locked narration SHA-256 differs.")
    if abs(meta["duration"] - length) > 0.001 or meta["version"] != RELEASE:
        raise ValueError("Measured MP3 duration or recorded Edge TTS release differs.")
    words = load_json(bundle / "words.json")
    rows = map_lines(source_lines(source), words, length)
    if (meta["word_count"], meta["cue_count"]) != (len(words), len(rows)):
        raise ValueError("WordBoundary or cue counts differ.")
    if load_json(bundle / "cues.json") != basic_cues(rows):
        raise ValueError("Original cues differ from reconstructed word times.")
    if (bundle / "captions.srt").read_text(encoding="utf-8-sig") != subtitle(rows):
        raise ValueError("SRT differs from reconstructed word times.")
    if (bundle / "line_cues.json").exists() and load_json(bundle / "line_cues.json") != rows:
        raise ValueError("Line-to-word map differs from reconstructed word times.")
    if write_line_cues:
        dump_json(write_line_cues, rows)
    return {"duration": length, "words": len(words), "cues": len(rows), "voice": meta["voice"],
            "rate": meta["rate"], "edge_tts_version": meta["version"],
            "audio_sha256": audio_sha, "source_sha256": source_sha, "status": "verified"}


def config_from(path):
    config = load_json(path)
    if set(config) != {"voice", "rate", "boundary"} or config["boundary"] != "WordBoundary":
        raise ValueError("Config requires voice, rate and WordBoundary.")
    if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}-[A-Za-z0-9]+Neural", config["voice"]):
        raise ValueError("Invalid Edge neural voice name.")
    if not re.fullmatch(r"[+-]\d{1,2}%", config["rate"]):
        raise ValueError("Rate must be a signed percentage.")
    return config


async def request_stream(text, config, path, proxy):
    import edge_tts
    words = []
    async with asyncio.timeout(90):
        stream = edge_tts.Communicate(text, **config, proxy=proxy, connect_timeout=10, receive_timeout=30)
        with path.open("wb") as audio:
            async for chunk in stream.stream():
                if chunk["type"] == "audio":
                    audio.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    words.append({
                        "text": chunk["text"],
                        "start": chunk["offset"] / 1e7,
                        "end": (chunk["offset"] + chunk["duration"]) / 1e7,
                    })
    return words


async def synthesize(source, config_path, destination, proxy):
    import aiohttp
    from edge_tts.exceptions import NoAudioReceived

    if version("edge-tts") != RELEASE:
        raise ValueError(f"Install the pinned Edge TTS version {RELEASE}.")
    lines, config = source_lines(source), config_from(config_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(f"Output already exists: {destination}. Select a new candidate directory.")
    stage = Path(tempfile.mkdtemp(prefix=".thvf-voice-", dir=destination.parent))
    audio = stage / "voice.mp3"
    try:
        for attempt in range(2):
            try:
                words = await request_stream("".join(lines), config, audio, proxy)
            except (OSError, TimeoutError, aiohttp.ClientError, NoAudioReceived) as error:
                audio.unlink(missing_ok=True)
                if attempt:
                    raise
                print(f"Transient voice failure {type(error).__name__}. Retrying once.", flush=True)
                await asyncio.sleep(3)
            else:
                break
        length = duration_of(audio)
        rows = map_lines(lines, words, length)
        (stage / "captions.srt").write_text(subtitle(rows), encoding="utf-8")
        dump_json(stage / "words.json", words)
        dump_json(stage / "cues.json", basic_cues(rows))
        dump_json(stage / "line_cues.json", rows)
        dump_json(stage / "voice.json", {
            **config, "version": RELEASE, "duration": length, "word_count": len(words),
            "cue_count": len(rows), "audio_sha256": digest(audio), "source_sha256": digest(source),
            "timing": "same synthesis stream WordBoundary metadata", "commercial_rights": "pending",
        })
        result = verify(source, stage)
        stage.rename(destination)
        return result
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("synthesize")
    run.add_argument("source", type=Path)
    run.add_argument("config", type=Path)
    run.add_argument("bundle", type=Path)
    run.add_argument("--use-env-proxy", action="store_true")
    check = commands.add_parser("verify")
    check.add_argument("source", type=Path)
    check.add_argument("bundle", type=Path)
    check.add_argument("--write-line-cues", type=Path)
    check.add_argument("--expected-audio")
    check.add_argument("--expected-source")
    args = parser.parse_args()
    if args.action == "verify":
        result = verify(args.source, args.bundle, args.write_line_cues, args.expected_audio, args.expected_source)
    else:
        import os
        proxy = os.environ.get("HTTPS_PROXY") if args.use_env_proxy else None
        result = asyncio.run(synthesize(args.source, args.config, args.bundle, proxy))
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
