"""Same 783-character long-form script, two selected voices, resident CPU generation."""
import hashlib,io,json,math,os,struct,subprocess,sys,time,wave
from pathlib import Path
import imageio_ffmpeg
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"qwen-capability"))
import probe
OUT=Path(os.environ["RUNNER_TEMP"])/"longform"
SR=24000
DESIGN="三十多岁男性普通话，音色温暖浑厚，自然清晰，有亲和力，像知识博主。吐字清楚，表达亲切克制，不要新闻播音腔。"
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def writewav(p,b):
    with wave.open(str(p),"wb") as w:w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes(b)
def wavdata(p):
    with wave.open(str(p),"rb") as w:
        assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,SR)
        return w.readframes(w.getnframes())
def parse_live(raw):
    header=struct.pack("<4sI4s4sIHHIIHH4sI",b"RIFF",0x7fffffff,b"WAVE",b"fmt ",16,1,1,SR,SR*2,2,16,b"data",0x7fffffff)
    assert raw.startswith(header),"unexpected Qwen live WAV header"
    starts=[0];pos=len(header)
    while True:
        i=raw.find(header,pos)
        if i<0:break
        starts.append(i);pos=i+len(header)
    chunks=[raw[x+44:y] for x,y in zip(starts,starts[1:]+[len(raw)])]
    assert all(len(x)>SR and len(x)%2==0 for x in chunks),"empty or malformed line audio"
    return chunks
def energy(data):
    n=SR//50; vals=[]
    for i in range(0,len(data),n*2):
        x=[v[0] for v in struct.iter_unpack("<h",data[i:i+n*2])]
        vals.append(math.sqrt(sum(a*a for a in x)/max(1,len(x))))
    return round(sum(v<32768*0.01 for v in vals)*.02,2)
def main(voice,variant):
    OUT.mkdir(parents=True,exist_ok=True);probe.OUT.mkdir(parents=True,exist_ok=True);probe.MODELS.mkdir(parents=True,exist_ok=True);(OUT/voice).mkdir(exist_ok=True)
    d=OUT/voice
    fixture=json.loads((ROOT/"longform/script.json").read_text(encoding="utf-8"))
    lines=fixture["segments"];assert len(lines)==11 and sum(map(len,lines))==783
    t=time.monotonic();probe.fetch(variant);download=time.monotonic()-t
    args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--seed","42","--max-new","420","--stream-by-line","-o","-"]
    if voice=="V02":args+=["--instruct",DESIGN]
    elif voice=="V06":args+=["--speaker","dylan"]
    else:raise ValueError(voice)
    start=time.monotonic()
    with (d/"generation.log").open("wb") as log:
        p=subprocess.run(args,input=("\n".join(lines)+"\n").encode(),stdout=subprocess.PIPE,stderr=log,check=True,timeout=1500)
    tts=time.monotonic()-start
    chunks=parse_live(p.stdout)
    assert len(chunks)==len(lines),f"Expected {len(lines)} clips, got {len(chunks)}"
    segs=[]
    for i,(text,data) in enumerate(zip(lines,chunks),1):
        f=d/f"segment-{i:02d}.wav";writewav(f,data)
        duration=len(data)/2/SR
        segs.append({"index":i,"text":text,"chars":len(text),"duration":round(duration,3),"low_energy_seconds_approx":energy(data),"sha256":hashlib.sha256(data).hexdigest(),"possible_truncation":duration>=34.75})
    silence=b"\0\0"*int(SR*.28)
    joined=b"".join(chunk+(silence if i<len(chunks)-1 else b"") for i,chunk in enumerate(chunks))
    original=d/f"{voice}-original.wav";writewav(original,joined)
    fast=d/f"{voice}-1.35x.wav"
    ff=imageio_ffmpeg.get_ffmpeg_exe();post=time.monotonic()
    subprocess.run([ff,"-nostdin","-v","error","-y","-i",str(original),"-af","atempo=1.35","-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(fast)],check=True,timeout=120)
    post_seconds=time.monotonic()-post
    # Same existing loudness gate as the previous audition set.
    bindir=d/"bin";bindir.mkdir(exist_ok=True);link=bindir/"ffmpeg"
    if not link.exists():link.symlink_to(ff)
    os.environ["PATH"]=str(bindir.resolve())+os.pathsep+os.environ["PATH"]
    sys.path.insert(0,str(ROOT/"director"));import director
    norm=time.monotonic()
    q1=director.master(original,d/f"{voice}-original-listen.wav")
    q2=director.master(fast,d/f"{voice}-1.35x-listen.wav")
    normalize_seconds=time.monotonic()-norm
    def duration(path):return len(wavdata(path))/2/SR
    report={"voice_id":voice,"model_variant":variant,"model_image":probe.IMAGE,"voice_instruction":DESIGN if voice=="V02" else "CustomVoice speaker=dylan","seed":42,"script":fixture,"source_chars":783,"segments":segs,"model_download_and_image_pull_seconds":round(download,2),"tts_generation_seconds":round(tts,2),"raw_duration_seconds":round(duration(original),2),"tempo_1_35_duration_seconds":round(duration(fast),2),"tts_rtf":round(tts/duration(original),3),"post_tempo_seconds":round(post_seconds,3),"loudness_mastering_seconds":round(normalize_seconds,2),"total_compute_seconds":round(download+tts+post_seconds+normalize_seconds,2),"raw_audio_sha256":hashlib.sha256(original.read_bytes()).hexdigest(),"tempo_audio_sha256":hashlib.sha256(fast.read_bytes()).hexdigest(),"mastering":{"original":q1["after"],"tempo_1_35":q2["after"]},"truncation_detected":any(x["possible_truncation"] for x in segs),"human_listening":"PENDING","asr":"PENDING"}
    dump(d/"results.json",report)
    print(json.dumps({k:v for k,v in report.items() if k not in ["script","segments","mastering"]},ensure_ascii=False),flush=True)
    if report["truncation_detected"]:raise SystemExit("Possible segment truncation")
if __name__=="__main__":
    main(sys.argv[1],sys.argv[2])
