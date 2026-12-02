#!/usr/bin/env python3
"""Experimental sentence director; RC7 remains unchanged."""
import argparse, asyncio, hashlib, json, math, re, shutil, subprocess, sys, tempfile, wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import tts

SR = 24000
VOICE = "zh-CN-YunxiNeural"

def validate(plan):
    if set(plan) != {"voice", "segments"} or plan["voice"] != VOICE:
        raise ValueError("P0 supports the locked Yunxi voice only")
    rows = plan["segments"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 40:
        raise ValueError("Expected 1..40 segments")
    seen = set()
    for r in rows:
        if set(r) != {"id", "intent", "text", "rate", "pause_ms"}:
            raise ValueError("Unexpected segment keys")
        if not isinstance(r["id"], str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", r["id"]) or r["id"] in seen:
            raise ValueError("Invalid or duplicate segment id")
        seen.add(r["id"])
        if not isinstance(r["intent"], str) or not r["intent"].strip():
            raise ValueError("Missing intent")
        if not isinstance(r["text"], str) or not tts.normalized(r["text"]) or len(r["text"]) > 300 or "\n" in r["text"] or "\r" in r["text"] or r["text"] != r["text"].strip():
            raise ValueError("Invalid segment text")
        if type(r["rate"]) is not int or not 30 <= r["rate"] <= 65 or type(r["pause_ms"]) is not int or not 0 <= r["pause_ms"] <= 1000:
            raise ValueError("Rate/pause outside P0 test bounds")
    return rows

def cache_key(text, config):
    return hashlib.sha256(json.dumps([text, config, tts.RELEASE], ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def command(args):
    return subprocess.run(args, check=True, capture_output=True, timeout=120)

def decode(path):
    pcm = command(["ffmpeg","-nostdin","-v","error","-i",str(path),"-f","s16le","-ac","1","-ar",str(SR),"-"]).stdout
    if not pcm or len(pcm) % 2:
        raise ValueError("Invalid PCM")
    return pcm

def assemble(parts):
    pcm, words, lines, receipts = bytearray(), [], [], []
    for r, chunk, local, info in parts:
        n = len(chunk)//2
        if n <= 0 or len(chunk)%2:
            raise ValueError("Invalid decoded segment")
        offset = len(pcm)//2
        first = len(words)
        # Validate source boundary equality and local timing using the measured PCM.
        tts.map_lines([r["text"]], local, n/SR)
        for w in local:
            a,b = w["start"],min(w["end"],n/SR)
            if not 0 <= a < b <= n/SR:
                raise ValueError("Word outside decoded audio")
            words.append({"text":w["text"],"start":offset/SR+a,"end":offset/SR+b})
        pcm.extend(chunk)
        pause = r["pause_ms"]*SR//1000
        pcm.extend(b"\0\0"*pause)
        lines.append({"id":r["id"],"intent":r["intent"],"rate":r["rate"],"pause_ms":r["pause_ms"],"pcm_start_frame":offset,"pcm_end_frame":offset+n,"first_word":first,"end_word_exclusive":len(words)})
        receipts.append({**lines[-1],**info})
    duration = len(pcm)//2/SR
    cues = tts.map_lines([r["text"] for r,_,_,_ in parts], words, duration)
    return bytes(pcm), words, cues, receipts

def write_wav(path, pcm):
    with wave.open(str(path),"wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm)

def frames(path):
    with wave.open(str(path),"rb") as w:
        if (w.getframerate(),w.getnchannels(),w.getsampwidth()) != (SR,1,2):
            raise ValueError("Unexpected WAV format")
        return w.getnframes()

def loudness(path):
    out = command(["ffmpeg","-nostdin","-hide_banner","-i",str(path),"-af","loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json","-f","null","-"]).stderr.decode()
    m = re.findall(r'\{\s*"input_i".*?\}',out,re.S)
    if not m:
        raise ValueError("No measured loudness")
    vals=json.loads(m[-1])
    for k in ("input_i","input_tp","input_lra","input_thresh","target_offset"):
        if not math.isfinite(float(vals[k])):
            raise ValueError("Non-finite loudness")
    return vals

def master(src,dst):
    pre=loudness(src)
    filt="loudnorm=I=-16:TP=-1.5:LRA=11:linear=true:print_format=json"
    for target, key in [("measured_I","input_i"),("measured_TP","input_tp"),("measured_LRA","input_lra"),("measured_thresh","input_thresh"),("offset","target_offset")]:
        filt += ":"+target+"="+pre[key]
    command(["ffmpeg","-nostdin","-v","error","-i",str(src),"-af",filt,"-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(dst)])
    if frames(src)!=frames(dst):
        raise ValueError("Mastering changed sample count; timing invalid")
    post=loudness(dst)
    corrections=[]
    def accepted(m):
        return -17 <= float(m["input_i"]) <= -15 and float(m["input_tp"]) <= -1
    # Resampling/quantization after loudnorm can shift measured loudness.
    # Correct against measured output rather than trusting filter target.
    for attempt in range(3):
        if accepted(post): break
        current=post
        gain=-16-float(current["input_i"])
        peak_cap=-1.5-float(current["input_tp"])
        gain_filter=f"volume={min(gain,peak_cap):.5f}dB"
        # When peak headroom prevents sufficient gain, use bounded compression
        # before gain calibration. No tempo change; enforce frame equality.
        if gain > peak_cap+0.8 and float(current["input_i"]) < -17:
            gain_filter="acompressor=threshold=0.125:ratio=3:attack=5:release=80:makeup=1"
        tmp=dst.with_name(f"correction-{attempt}.wav")
        command(["ffmpeg","-nostdin","-v","error","-i",str(dst),"-af",gain_filter,"-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(tmp)])
        if frames(src)!=frames(tmp):
            raise ValueError("Correction changed sample count")
        post=loudness(tmp)
        corrections.append({"filter":gain_filter,"measured":post})
        tmp.replace(dst)
    print(json.dumps({"loudness_before":pre,"loudness_after":post,"corrections":corrections},ensure_ascii=False),flush=True)
    if not accepted(post):
        raise ValueError("Mastered loudness outside gate: "+json.dumps(post))
    return {"before":pre,"after":post,"corrections":corrections,"frames":frames(dst)}

async def run(plan_path, dest, cache):
    plan=tts.load_json(plan_path)
    rows=validate(plan)
    dest.parent.mkdir(parents=True,exist_ok=True)
    cache.mkdir(parents=True,exist_ok=True)
    if dest.exists():
        raise FileExistsError(dest)
    stage=Path(tempfile.mkdtemp(prefix=".director-",dir=dest.parent))
    try:
        parts=[]
        for r in rows:
            cfg={"voice":VOICE,"rate":f"{r['rate']:+d}%","boundary":"WordBoundary"}
            key=cache_key(r["text"],cfg)
            entry=cache/key
            source=stage/"segment.txt"; source.write_text(r["text"]+"\n",encoding="utf-8")
            config=stage/"config.json"; tts.dump_json(config,cfg)
            hit=entry.exists()
            if not hit:
                await tts.synthesize(source,config,entry,None)
            check=tts.verify(source,entry)
            meta=tts.load_json(entry/"voice.json")
            if any(meta.get(k)!=v for k,v in cfg.items()):
                raise ValueError("Cache config mismatch")
            parts.append((r,decode(entry/"voice.mp3"),tts.load_json(entry/"words.json"),{"cache_key":key,"cache_hit":hit,"segment_audio_sha256":check["audio_sha256"]}))
        source.unlink(); config.unlink()
        pcm,words,cues,receipts=assemble(parts)
        raw=stage/"raw.wav"; write_wav(raw,pcm)
        audio=stage/"voice.wav"; quality=master(raw,audio); raw.unlink()
        duration=frames(audio)/SR
        (stage/"narration.txt").write_text("\n".join(r["text"] for r in rows)+"\n",encoding="utf-8")
        shutil.copyfile(plan_path,stage/"plan.json")
        tts.dump_json(stage/"words.json",words)
        tts.dump_json(stage/"line_cues.json",cues)
        tts.dump_json(stage/"cues.json",tts.basic_cues(cues))
        (stage/"captions.srt").write_text(tts.subtitle(cues),encoding="utf-8")
        tts.dump_json(stage/"qa.json",{"state":"MACHINE_TIMING_AND_LOUDNESS_PASS_ONLY","segments":receipts,"mastering":quality,"asr":"NOT_RUN","human_listening":"PENDING","commercial_rights":"PENDING"})
        hashes={p.name:tts.digest(p) for p in stage.iterdir() if p.is_file()}
        tts.dump_json(stage/"voice.json",{"schema":"thvf.voice.director.candidate.v1","voice":VOICE,"engine":"edge-tts","version":tts.RELEASE,"duration":duration,"sample_rate":SR,"frames":frames(audio),"word_count":len(words),"cue_count":len(cues),"audio_sha256":hashes["voice.wav"],"source_sha256":hashes["narration.txt"],"hashes":hashes,"commercial_rights":"pending","timing":"segment stream WordBoundary + decoded PCM frame offsets"})
        stage.rename(dest)
    finally:
        if stage.exists(): shutil.rmtree(stage)
    print(json.dumps({"output":str(dest),"duration":duration,"cache_hits":sum(r["cache_hit"] for r in receipts),"segments":len(receipts),"qa":"machine_only"},ensure_ascii=False))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("plan",type=Path); p.add_argument("output",type=Path); p.add_argument("--cache",type=Path,required=True)
    a=p.parse_args()
    asyncio.run(run(a.plan,a.output,a.cache))

if __name__=="__main__": main()
