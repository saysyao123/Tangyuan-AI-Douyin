"""Same historical source; compare sampling and quantization with boundary-aware gain/pauses."""
import hashlib,json,os,subprocess,sys,time,wave
from pathlib import Path
import numpy as np,imageio_ffmpeg
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"qwen-capability"));import probe
sys.path.insert(0,str(ROOT/"qwen-efficiency"));from benchmark import splitwav
sys.path.insert(0,str(ROOT/"director"));import director
SR=24000
variant,temp=sys.argv[1:]
OUT=Path(os.environ["RUNNER_TEMP"])/"stability";OUT.mkdir()
probe.OUT.mkdir(exist_ok=True);probe.MODELS.mkdir(exist_ok=True)
source=Path("historical/thvf-voice/tts/narration.txt")
assert hashlib.sha256(source.read_bytes()).hexdigest()=="603d02b59021f5c10b4376161fe64c89b9aca99acfbf240855b1deb15e34e452"
lines=source.read_text().splitlines();assert len(lines)==14
t=time.monotonic();probe.fetch(variant);prep=time.monotonic()-t
base=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE]
helptext=subprocess.run(base+["--help"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=30).stdout.decode(errors="replace")
(OUT/"cli-help.txt").write_text(helptext)
assert "--temp" in helptext,"pinned binary lacks documented temperature flag"
args=base+["--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--speaker","dylan","--seed","42","--max-new","420","--temp",temp,"--stream-by-line","-o","-"]
t=time.monotonic()
with (OUT/"generation.log").open("wb") as log:p=subprocess.run(args,input=("\n".join(lines)+"\n").encode(),stdout=subprocess.PIPE,stderr=log,check=True,timeout=650)
tts=time.monotonic()-t
chunks=splitwav(p.stdout);assert len(chunks)==14
segments=[np.frombuffer(x,dtype="<i2").astype("float64") for x in chunks]
def active(x):
 n=240; y=x[:len(x)//n*n].reshape(-1,n);rms=np.sqrt(np.mean(y*y,axis=1));ids=np.flatnonzero(rms>32768*10**(-48/20));assert len(ids)
 return ids,rms
def level(x):
 ids,rms=active(x);return 20*np.log10(np.sqrt(np.mean(rms[ids]**2))/32768)
levels=[level(x) for x in segments];target=float(np.median(levels))
parts=[];rows=[]
for i,x in enumerate(segments):
 ids,rms=active(x);a=max(0,(int(ids[0])-10)*240);b=min(len(x),(int(ids[-1])+11)*240)
 z=x[a:b].copy()
 # Half-correction preserves expressive dynamics; never pitch-correct.
 gain=float(np.clip((target-levels[i])*.65,-3,3));z*=10**(gain/20)
 k=min(120,len(z)//2)
 if np.max(np.abs(z[:k]))<300:z[:k]*=np.linspace(0,1,k)
 if np.max(np.abs(z[-k:]))<300:z[-k:]*=np.linspace(1,0,k)
 parts.append(z)
 rows.append({"index":i,"duration":len(x)/SR,"trim_head":a/SR,"trim_tail":(len(x)-b)/SR,"active_rms_before":levels[i],"gain_db":gain,"active_rms_after":level(z),"possible_truncation":len(x)/SR>=34.75})
joined=np.concatenate([p for i,x in enumerate(parts) for p in ([x,np.zeros(int(SR*(.18 if i in (5,9) else .08)))] if i<len(parts)-1 else [x])])
assert np.max(np.abs(joined))<32768,"clipping after gain correction"
def write(path,x):
 with wave.open(str(path),"wb") as w:w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes(np.round(x).astype("<i2").tobytes())
raw=OUT/"raw.wav";write(raw,joined)
ff=imageio_ffmpeg.get_ffmpeg_exe();b=OUT/"bin";b.mkdir();(b/"ffmpeg").symlink_to(ff);os.environ["PATH"]=str(b)+os.pathsep+os.environ["PATH"]
tempo=OUT/"tempo.wav";subprocess.run([ff,"-v","error","-i",str(raw),"-af","atempo=1.35","-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(tempo)],check=True)
master=OUT/"master.wav";q=director.master(tempo,master)
mp3=OUT/"voice.mp3";subprocess.run([ff,"-v","error","-i",str(master),"-c:a","libmp3lame","-b:a","128k",str(mp3)],check=True)
report={"variant":variant,"temperature":temp,"tts_seconds":tts,"setup_seconds":prep,"source_sha256":hashlib.sha256(source.read_bytes()).hexdigest(),"audio_sha256":hashlib.sha256(mp3.read_bytes()).hexdigest(),"duration":q["frames"]/SR,"segments":rows,"active_rms_range_before_db":float(np.ptp(levels)),"active_rms_range_after_db":float(np.ptp([x["active_rms_after"] for x in rows])),"mastering":q,"status":"AUDIO_CANDIDATE"}
def save():(OUT/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
save()
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download,HfApi
from opencc import OpenCC
import unicodedata
CC=OpenCC("t2s")
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)) if c.isalnum())
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  e=[i]
  for j,y in enumerate(b,1):e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
  d=e
 return d[-1]
repo="Systran/faster-whisper-small";rev=HfApi().model_info(repo).sha
loc=snapshot_download(repo_id=repo,revision=rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
model=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
pcm=subprocess.run([ff,"-v","error","-i",str(mp3),"-ar","16000","-ac","1","-f","f32le","-"],capture_output=True,check=True).stdout
s,_=model.transcribe(np.frombuffer(pcm,dtype="<f4").copy(),language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False)
obs="".join(x.text for x in s);a=norm(source.read_text());cer=edit(a,norm(obs))/len(a)
report.update({"asr":{"revision":rev,"cer":cer,"transcript":obs},"status":"MACHINE_CANDIDATE" if cer<=.05 and not any(x["possible_truncation"] for x in rows) else "REVIEW_REQUIRED"})
save();print(json.dumps({k:v for k,v in report.items() if k!="segments"},ensure_ascii=False),flush=True)
