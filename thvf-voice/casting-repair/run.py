"""THVF voice casting: nine official presets at two model sizes and six designed voices.
Public original fixture, no private manuscripts, no production changes."""
import json,os,sys,time,subprocess,hashlib,wave,unicodedata
from pathlib import Path
import numpy as np,imageio_ffmpeg
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from opencc import OpenCC
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"qwen-capability"));import probe
sys.path.insert(0,str(ROOT/"director"));import director
SR=24000
variant,shard=sys.argv[1],int(sys.argv[2])
out=Path(os.environ["RUNNER_TEMP"])/"casting"
out.mkdir(exist_ok=False)
probe.OUT.mkdir(exist_ok=True);probe.MODELS.mkdir(exist_ok=True)
fixture=json.loads((ROOT/"casting/fixture.json").read_text(encoding="utf-8"))
text=fixture["text"]
cases=fixture["design"] if variant=="q4-design" else [[s,l,""] for s,l in fixture["preset"]]
cases=[x for x in cases if x[0]=="cinematic"]
assert variant=="q4-design" and len(cases)==1
def dump(p,o):p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def duration(p):
 with wave.open(str(p),"rb") as w:
  assert (w.getframerate(),w.getnchannels(),w.getsampwidth())==(SR,1,2)
  x=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2")
  assert len(x)>SR and np.max(np.abs(x.astype("int32")))>100
  return len(x)/SR
def norm(s):
 return "".join(c for c in unicodedata.normalize("NFKC",cc.convert(s)).lower() if c.isalnum())
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  e=[i]
  for j,y in enumerate(b,1):e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
  d=e
 return d[-1]
cc=OpenCC("t2s")
t=time.monotonic();probe.fetch(variant);setup=time.monotonic()-t
(out/"model-manifest.json").write_bytes((probe.OUT/"model-manifest.json").read_bytes())
ff=imageio_ffmpeg.get_ffmpeg_exe()
b=out/"bin";b.mkdir();(b/"ffmpeg").symlink_to(ff);os.environ["PATH"]=str(b.resolve())+os.pathsep+os.environ["PATH"]
asr_repo="Systran/faster-whisper-small";asr_rev="536b0662742c02347bc0e980a01041f333bce120"
loc=snapshot_download(repo_id=asr_repo,revision=asr_rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
asr=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
results=[]
for name,label,instruct in cases:
 ident=variant+"-"+name
 row={"id":ident,"label":label,"model_variant":variant,"speaker":name if variant!="q4-design" else None,"instruction":instruct,"seed":42,"temperature":0.60,"tempo":1.35,"status":"FAILED","human_listening":"PENDING"}
 native=out/(ident+"-native.wav");tempo=out/(ident+"-tempo.wav");master=out/(ident+"-master.wav");mp3=out/(ident+".mp3")
 try:
  args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","-v",f"{out}:/out","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--seed","42","--temp","0.60","--max-new","600","-o","/out/"+native.name]
  args+=["--instruct",instruct] if variant=="q4-design" else ["--speaker",name]
  t=time.monotonic()
  with (out/(ident+".log")).open("wb") as log:subprocess.run(args,input=(text+"\n").encode(),stdout=log,stderr=subprocess.STDOUT,check=True,timeout=240)
  row["tts_seconds"]=round(time.monotonic()-t,3)
  row["native_seconds"]=duration(native)
  assert row["native_seconds"]<49.75,"possible token-cap truncation"
  subprocess.run([ff,"-nostdin","-v","error","-i",str(native),"-af","atempo=1.35","-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(tempo)],check=True,timeout=60)
  try:
   row["mastering"]=director.master(tempo,master)
  except ValueError as exc:
   # One bounded alternate mastering path; always start from the same tempo WAV.
   before=director.loudness(tempo);gain=-16-float(before["input_i"]);attempts=[]
   for attempt in range(5):
    filt=f"volume={gain:.5f}dB,alimiter=limit=0.82:attack=5:release=50:level=false:latency=true"
    subprocess.run([ff,"-nostdin","-v","error","-y","-i",str(tempo),"-af",filt,"-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(master)],check=True,timeout=60)
    after=director.loudness(master);attempts.append({"filter":filt,"measured":after})
    assert abs(duration(tempo)-duration(master))<1/SR
    if -17<=float(after["input_i"])<=-15 and float(after["input_tp"])<=-1.5:break
    gain+=max(-3,min(3,-16-float(after["input_i"])))
   else:raise ValueError("Retry loudness gate failed")
   row["mastering"]={"before":before,"after":after,"method":"bounded gain and latency-compensated limiter","attempts":attempts,"original_error":str(exc)}

  subprocess.run([ff,"-nostdin","-v","error","-i",str(master),"-c:a","libmp3lame","-b:a","128k",str(mp3)],check=True,timeout=60)
  pcm=subprocess.run([ff,"-v","error","-i",str(mp3),"-ar","16000","-ac","1","-f","f32le","-"],capture_output=True,check=True).stdout
  audio=np.frombuffer(pcm,dtype="<f4").copy()
  s,_=asr.transcribe(audio,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False)
  obs="".join(x.text for x in s)
  row.update({"file":mp3.name,"audio_sha256":sha(mp3),"duration_seconds":len(audio)/16000,"cer":edit(norm(text),norm(obs))/len(norm(text)),"transcript":obs,"status":"AUDIO_CANDIDATE"})
 except Exception as e:row["error"]=str(e)
 finally:
  for p in (native,tempo,master):p.unlink(missing_ok=True)
 results.append(row)
 dump(out/"results.json",{"variant":variant,"shard":shard,"text":text,"setup_seconds":setup,"asr_model":asr_repo,"asr_revision":asr_rev,"results":results})
 print(json.dumps({k:v for k,v in row.items() if k!="mastering"},ensure_ascii=False),flush=True)
if any(x["status"]!="AUDIO_CANDIDATE" for x in results):raise SystemExit("Some voice probes failed; inspect preserved individual results")
