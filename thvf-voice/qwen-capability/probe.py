"""Bounded experimental Qwen comparison; no production changes."""
import hashlib,json,os,struct,subprocess,sys,time,urllib.request,wave
from pathlib import Path

ROOT=Path(os.environ["RUNNER_TEMP"])
OUT=ROOT/"qwen-cap"
MODELS=ROOT/"qwen-models"
HF="Serveurperso/Qwen3-TTS-GGUF"
IMAGE="ghcr.io/serveurpersocom/qwentts.cpp@sha256:1494df70be8e88011baf5957f37c25814aa6897273ce519cdc604c6afc2a9333"
CODEC="qwen-tokenizer-12hz-Q8_0.gguf"
VARIANTS={
 "q4-small":"qwen-talker-0.6b-customvoice-Q4_K_M.gguf",
 "q8-small":"qwen-talker-0.6b-customvoice-Q8_0.gguf",
 "q4-expressive":"qwen-talker-1.7b-customvoice-Q4_K_M.gguf",
 "q4-design":"qwen-talker-1.7b-voicedesign-Q4_K_M.gguf",
}
def dump(p,x): p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def sha(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda:f.read(1024*1024),b""):h.update(b)
    return h.hexdigest()
def fetch(variant):
    req=urllib.request.Request("https://huggingface.co/api/models/"+HF+"?blobs=true",headers={"User-Agent":"THVF-research/1"})
    with urllib.request.urlopen(req,timeout=30) as f: meta=json.load(f)
    revision=meta["sha"]
    entries={x["rfilename"]:x for x in meta["siblings"]}
    manifest={"repository":HF,"revision":revision,"image":IMAGE,"models":[]}
    prior={CODEC:"1883beeed99348fc35e23dd225e9082f93f6f8c109330a33d935baa8acdbfd94",VARIANTS["q4-small"]:"b3a7e6613d80f8a703c06267fc1e94d48ce91932ab82ab6e31c50f4ca4868e1e"}
    for name,local in [(VARIANTS[variant],"talker.gguf"),(CODEC,"codec.gguf")]:
        item=entries[name]; expected=item["lfs"]["sha256"]
        assert len(expected)==64 and item["size"]<3_000_000_000
        if name in prior: assert expected==prior[name],"previously verified weight changed"
        subprocess.run(["curl","--fail","--location","--retry","1","--connect-timeout","15","--max-time","240",f"https://huggingface.co/{HF}/resolve/{revision}/{name}","-o",str(MODELS/local)],check=True,timeout=260)
        actual=sha(MODELS/local)
        assert actual==expected and (MODELS/local).stat().st_size==item["size"],"model verification failed"
        manifest["models"].append({"file":name,"sha256":actual,"bytes":item["size"]})
        dump(OUT/"model-manifest.json",manifest)
    subprocess.run(["docker","pull",IMAGE],check=True,timeout=180)
def measure(p):
    with wave.open(str(p),"rb") as w:
        assert (w.getframerate(),w.getnchannels(),w.getsampwidth())==(24000,1,2)
        n=w.getnframes(); data=w.readframes(n)
    assert len(data)==n*2 and n>12000
    peak=max(abs(x[0]) for x in struct.iter_unpack("<h",data))
    assert peak>100,"silent"
    return {"duration":n/24000,"frames":n,"peak_pcm":peak,"sha256":sha(p)}
def audition(src,dst):
    # Two-pass mastering with the existing P0 gate. Never transfer source timing
    # to these independent audition files.
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"director"))
    import director
    return director.master(src,dst)
def run(variant):
    fixture=json.loads(Path("thvf-voice/director/fixture.json").read_text(encoding="utf-8"))
    lines=[r["text"] for r in fixture["segments"]]
    full="".join(lines)
    focus=lines[0]
    ref_style="温暖沉稳的知识讲解，像面对朋友自然讲故事，咬字清楚，语速明快，不要播音腔。"
    tests={
      "q4-small":[("full",full,"uncle_fu","",900),("male",focus,"dylan","",250),("female",focus,"serena","",250)],
      "q8-small":[("full",full,"uncle_fu","",900),("focus",focus,"uncle_fu","",250)],
      "q4-expressive":[("full_neutral",full,"uncle_fu","",900),("full_directed",full,"uncle_fu",ref_style,900),("focus_calm",focus,"uncle_fu","温柔、平静，像和老朋友聊天，语速从容。",250),("focus_urgent",focus,"uncle_fu","语速明快，充满紧迫感，提出疑问时有明显重音。",250)],
      "q4-design":[("warm_host",focus,None,"三十多岁男性普通话，音色温暖浑厚，自然清晰，有亲和力，语速明快，像知识博主。",250),("cinematic",focus,None,"四十岁左右男性普通话，低沉有磁性，克制而富有故事感，句尾自然收束。",250)]
    }[variant]
    dump(OUT/"test-plan.json",{"variant":variant,"source":fixture,"tests":[{"id":i,"text":t,"speaker":s,"instruction":d,"max_frames":m} for i,t,s,d,m in tests]})
    results=[]
    for ident,text,speaker,instruct,limit in tests:
        row={"id":ident,"speaker":speaker,"instruction":instruct,"status":"FAILED","asr":"NOT_RUN","alignment":"NOT_RUN","listening":"PENDING"}
        start=time.monotonic()
        try:
            args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{MODELS}:/models:ro","-v",f"{OUT}:/out","--workdir","/app","--entrypoint","/app/qwen-tts",IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--seed","42","--max-new",str(limit),"-o",f"/out/{ident}.wav"]
            if speaker:args+=["--speaker",speaker]
            if instruct:args+=["--instruct",instruct]
            with (OUT/f"{ident}.log").open("wb") as log:
                subprocess.run(args,input=(text+"\n").encode(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=260)
            elapsed=time.monotonic()-start
            row.update(measure(OUT/f"{ident}.wav"))
            row.update({"status":"WAV_SMOKE_PASS_ONLY","seconds":round(elapsed,2),"rtf":round(elapsed/row["duration"],3)})
            if row["duration"]>=limit/12-0.25:
                row["status"]="POSSIBLE_TRUNCATION"
            try:
                row["audition_quality"]=audition(OUT/f"{ident}.wav",OUT/f"{ident}-listen.wav")
                row["audition_status"]="MACHINE_LOUDNESS_PASS"
            except Exception as e:
                row["audition_status"]="FAILED"
                row["audition_error"]=str(e)
                (OUT/f"{ident}-listen.wav").unlink(missing_ok=True)
        except Exception as e:row["error"]=str(e)
        results.append(row)
        dump(OUT/"results.json",results)
        print(json.dumps(row,ensure_ascii=False),flush=True)
    if any(r["status"]!="WAV_SMOKE_PASS_ONLY" for r in results):
        raise SystemExit("One or more candidate audio probes failed or reached frame cap")
if __name__=="__main__":
    action,variant=sys.argv[1:]
    OUT.mkdir(exist_ok=True); MODELS.mkdir(exist_ok=True)
    {"fetch":fetch,"run":run}[action](variant)
