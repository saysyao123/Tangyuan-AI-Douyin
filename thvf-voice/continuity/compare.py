"""A/B continuity regression on the exact historical public narration. No new facts or publication."""
import hashlib,json,os,subprocess,sys,time,wave
from pathlib import Path
import imageio_ffmpeg,numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"qwen-capability"));import probe
sys.path.insert(0,str(ROOT/"director"));import director
from opencc import OpenCC
from faster_whisper import WhisperModel
from huggingface_hub import HfApi,snapshot_download
import unicodedata
SR=24000
mode=sys.argv[1]
OUT=Path(os.environ["RUNNER_TEMP"])/("continuity-"+mode)
OUT.mkdir();probe.OUT.mkdir(exist_ok=True);probe.MODELS.mkdir(exist_ok=True)
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def wav(p):
 with wave.open(str(p),"rb") as w:
  assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,SR)
  return np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").copy()
def write(p,x):
 with wave.open(str(p),"wb") as w:w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes(x.astype("<i2").tobytes())
source=Path("historical/thvf-voice/tts/narration.txt")
assert sha(source)=="603d02b59021f5c10b4376161fe64c89b9aca99acfbf240855b1deb15e34e452"
lines=source.read_text().splitlines();assert len(lines)==14
groups=[lines] if mode=="full" else [lines[:6],lines[6:10],lines[10:]]
texts=["".join(g) for g in groups]
assert "".join(texts)=="".join(lines)
t=time.monotonic();probe.fetch("q4-small");prep=time.monotonic()-t
ff=imageio_ffmpeg.get_ffmpeg_exe();bindir=OUT/"bin";bindir.mkdir();(bindir/"ffmpeg").symlink_to(ff);os.environ["PATH"]=str(bindir)+os.pathsep+os.environ["PATH"]
chunks=[];rows=[];t=time.monotonic()
for i,text in enumerate(texts):
 limit=1800 if mode=="full" else 900
 p=OUT/f"part-{i}.wav"
 args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","-v",f"{OUT}:/out","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--speaker","dylan","--seed","42","--max-new",str(limit),"-o",f"/out/{p.name}"]
 st=time.monotonic()
 with (OUT/f"part-{i}.log").open("wb") as log:subprocess.run(args,input=(text+"\n").encode(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=480)
 x=wav(p);assert len(x)>SR and np.max(np.abs(x.astype("int32")))>100
 capped=len(x)/SR>=limit/12-.25
 rows.append({"part":i,"text":text,"seconds":time.monotonic()-st,"duration":len(x)/SR,"possible_truncation":capped})
 chunks.append(x)
elapsed=time.monotonic()-t
# Whole-utterance variant has no splice. Semantic variant removes ONLY verified low-energy
# outer silence, keeps 80ms on each edge and uses a short fade entirely within quiet margins.
def quiet_trim(x):
 n=240; y=x[:len(x)//n*n].astype("float64").reshape(-1,n)
 rms=np.sqrt(np.mean(y*y,axis=1)); active=np.flatnonzero(rms>32768*10**(-48/20))
 if len(active)==0:return x,0,0
 a=max(0,(int(active[0])-8)*n);b=min(len(x),(int(active[-1])+9)*n)
 z=x[a:b].copy()
 # fade only a measured quiet edge, never overlap speech
 k=min(120,len(z)//2)
 if np.max(np.abs(z[:k].astype("int32")))<300:z[:k]=(z[:k]*np.linspace(0,1,k)).astype("int16")
 if np.max(np.abs(z[-k:].astype("int32")))<300:z[-k:]=(z[-k:]*np.linspace(1,0,k)).astype("int16")
 return z,a,len(x)-b
if mode=="full":joined=chunks[0]
else:
 parts=[]
 for i,x in enumerate(chunks):
  z,a,b=quiet_trim(x);rows[i].update({"trim_head_samples":a,"trim_tail_samples":b});parts.append(z)
 joined=np.concatenate([p for i,x in enumerate(parts) for p in ([x,np.zeros(2400,dtype="int16")] if i<len(parts)-1 else [x])])
raw=OUT/"raw.wav";write(raw,joined)
tempo=OUT/"tempo.wav";subprocess.run([ff,"-v","error","-i",str(raw),"-af","atempo=1.35","-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(tempo)],check=True)
master=OUT/"listen.wav";quality=director.master(tempo,master)
audio=OUT/"voice.mp3";subprocess.run([ff,"-v","error","-i",str(master),"-c:a","libmp3lame","-b:a","128k",str(audio)],check=True)
report={"mode":mode,"source_sha256":sha(source),"audio_sha256":sha(audio),"native_duration":len(joined)/SR,"duration":len(wav(master))/SR,"tts_seconds":elapsed,"setup_seconds":prep,"segments":rows,"joins":len(rows)-1,"quality":quality,"status":"AUDIO_CANDIDATE_LISTENING_PENDING"}
dump(OUT/"report.json",report)
print(json.dumps({k:v for k,v in report.items() if k!="quality"},ensure_ascii=False),flush=True)
# Independent ASR of the actual compressed audition file.
CC=OpenCC("t2s")
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)) if c.isalnum())
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  e=[i]
  for j,y in enumerate(b,1):e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
  d=e
 return d[-1]
t=time.monotonic();repo="Systran/faster-whisper-small";rev=HfApi().model_info(repo).sha;loc=snapshot_download(repo_id=repo,revision=rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
m=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
pcm=subprocess.run([ff,"-v","error","-i",str(audio),"-ac","1","-ar","16000","-f","f32le","-"],check=True,capture_output=True).stdout
seg,info=m.transcribe(np.frombuffer(pcm,dtype="<f4").copy(),language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False)
obs="".join(s.text for s in seg);a,b=norm(source.read_text()),norm(obs);cer=edit(a,b)/len(a)
report.update({"asr":{"revision":rev,"cer":cer,"transcript":obs,"seconds":time.monotonic()-t},"status":"MACHINE_CANDIDATE" if cer<=.05 and not any(r["possible_truncation"] for r in rows) else "REVIEW_REQUIRED"})
dump(OUT/"report.json",report);print("ASR",cer,report["status"],flush=True)
