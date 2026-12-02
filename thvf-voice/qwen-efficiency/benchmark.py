"""Bounded same-run comparison. No externally exposed server or production change."""
import hashlib,io,json,math,os,struct,subprocess,sys,time,wave
from pathlib import Path
import imageio_ffmpeg
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"qwen-capability"))
import probe
OUT=Path(os.environ["RUNNER_TEMP"])/"qwen-efficiency"
OUT.mkdir(exist_ok=True)
SR=24000
def dump(name,x): (OUT/name).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def writewav(path,data):
    with wave.open(str(path),"wb") as w:w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes(data)
def readwav(raw):
    with wave.open(io.BytesIO(raw),"rb") as w:
        assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,SR)
        data=w.readframes(w.getnframes())
        assert len(data)>SR and len(data)%2==0
        return data
def splitwav(raw):
    # qwentts.cpp src/audio-io.h emits a 44-byte live header with both
    # sizes set to 0x7fffffff. Match the ENTIRE fixed mono PCM16 header,
    # not just RIFF magic, and reject unexpected framing.
    header=struct.pack("<4sI4s4sIHHIIHH4sI",b"RIFF",0x7fffffff,b"WAVE",b"fmt ",16,1,1,SR,SR*2,2,16,b"data",0x7fffffff)
    if raw.startswith(header):
        starts=[0]; pos=len(header)
        while True:
            i=raw.find(header,pos)
            if i<0:break
            assert i%2==0,"unaligned live header"
            starts.append(i);pos=i+len(header)
        chunks=[raw[x+44:y] for x,y in zip(starts,starts[1:]+[len(raw)])]
        for c in chunks:
            assert len(c)>SR and len(c)%2==0,"invalid live PCM"
        return chunks
    i=0;result=[]
    while i<len(raw):
        assert raw[i:i+4]==b"RIFF" and raw[i+8:i+12]==b"WAVE",f"invalid WAV boundary at {i}"
        n=struct.unpack_from("<I",raw,i+4)[0]+8
        assert 44<=n<=len(raw)-i,"invalid RIFF size"
        result.append(readwav(raw[i:i+n]));i+=n
    return result
def stats(data):
    # 20 ms RMS diagnostic, not speech detection. Count low-energy spans.
    n=SR//50; windows=[]
    for i in range(0,len(data),n*2):
        s=[v[0] for v in struct.iter_unpack("<h",data[i:i+n*2])]
        windows.append(math.sqrt(sum(x*x for x in s)/max(1,len(s))))
    silence=sum(x<32768*10**(-40/20) for x in windows)*.02
    return {"duration":len(data)/2/SR,"low_energy_seconds_approx":round(silence,3),"pcm_sha256":hashlib.sha256(data).hexdigest()}
def cli(lines,speaker,ident,resident=False):
    args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--speaker",speaker,"--seed","42","--max-new","200","-o","-"]
    if resident:args+=["--stream-by-line"]
    t=time.monotonic()
    with (OUT/(ident+".log")).open("wb") as log:
        p=subprocess.run(args,input=("\n".join(lines)+"\n").encode(),stdout=subprocess.PIPE,stderr=log,check=True,timeout=260)
    elapsed=time.monotonic()-t
    chunks=splitwav(p.stdout)
    assert len(chunks)==len(lines),f"Expected {len(lines)} clips, received {len(chunks)}"
    assert all(any(chunks[i]) for i in range(len(chunks))),"silent clip"
    rows=[]
    for i,(text,data) in enumerate(zip(lines,chunks),1):
        f=OUT/f"{ident}-{i}.wav";writewav(f,data)
        row={"text":text,"speaker":speaker,"file":f.name,**stats(data)}
        row["possible_truncation"]=row["duration"]>=15.8
        rows.append(row)
    return {"id":ident,"seconds":round(elapsed,3),"segments":rows},chunks
def main():
    fixture=json.loads(Path("thvf-voice/director/fixture.json").read_text(encoding="utf-8"))
    lines=[x["text"] for x in fixture["segments"]]
    results=[];errors=[]
    def save():
        dump("benchmark.json",{"model":"0.6B Q8","image":probe.IMAGE,"source":lines,"results":results,"errors":errors,"listening":"PENDING","asr":"PENDING"})
    # Same first two sentences for controlled resident vs independent process startup.
    # Full five-line resident test is a distinct sample.
    for ident,texts,speaker,resident in [("cold-1",[lines[0]],"uncle_fu",False),("cold-2",[lines[1]],"uncle_fu",False),("resident-2",lines[:2],"uncle_fu",True),("resident-5",lines,"uncle_fu",True),("vivian",[lines[0]],"vivian",False),("eric",[lines[0]],"eric",False)]:
        try:
            row,chunks=cli(texts,speaker,ident,resident);results.append(row);save()
            print(json.dumps(row,ensure_ascii=False),flush=True)
            if ident=="resident-5":
                # Preserve exact segment boundaries; timings are diagnostic only.
                data=b"".join(x+(b"\0\0"*4800 if i<len(chunks)-1 else b"") for i,x in enumerate(chunks))
                f=OUT/"resident-5-joined.wav";writewav(f,data)
                for speed in [1.2,1.35]:
                    dest=OUT/f"resident-5-tempo-{speed}.wav";t=time.monotonic()
                    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-i",str(f),"-af",f"atempo={speed}","-c:a","pcm_s16le",str(dest)],check=True,timeout=60)
                    row.setdefault("tempo_tests",[]).append({"speed":speed,"seconds":round(time.monotonic()-t,3),"file":dest.name,**stats(readwav(dest.read_bytes()))})
                save()
        except Exception as e:
            errors.append({"id":ident,"error":str(e)});save()
            print(json.dumps(errors[-1],ensure_ascii=False),flush=True)
    by={r["id"]:r for r in results}
    if all(k in by for k in ["cold-1","cold-2","resident-2"]):
        cold=by["cold-1"]["seconds"]+by["cold-2"]["seconds"];warm=by["resident-2"]["seconds"]
        dump("startup-comparison.json",{"cold_seconds":cold,"resident_seconds":warm,"wall_reduction":round(1-warm/cold,4),"resident_includes_first_load":True,"cold_audio_seconds":sum(s["duration"] for k in ["cold-1","cold-2"] for s in by[k]["segments"]),"resident_audio_seconds":sum(s["duration"] for s in by["resident-2"]["segments"])})
    if errors or any(s["possible_truncation"] for r in results for s in r["segments"]):raise SystemExit("Incomplete or capped candidate, no promotion")
if __name__=="__main__":main()
