"""Independent Whisper audit of both full long-form voices, at 1.0x and 1.35x."""
import hashlib,json,subprocess,sys,time,unicodedata
from pathlib import Path
import imageio_ffmpeg,numpy as np
from opencc import OpenCC
from faster_whisper import WhisperModel
from difflib import SequenceMatcher
CC=OpenCC("t2s")
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)).lower() if c.isalnum())
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  e=[i]
  for j,y in enumerate(b,1):e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
  d=e
 return d[-1]
def main(root,out):
 root=Path(root);out=Path(out);out.mkdir(parents=True,exist_ok=True)
 script=json.loads(Path("thvf-voice/longform/script.json").read_text(encoding="utf-8"))
 expected="".join(script["segments"]);a=norm(expected)
 repo="Systran/faster-whisper-small"
 from huggingface_hub import HfApi,snapshot_download
 rev=HfApi().model_info(repo).sha
 loc=snapshot_download(repo_id=repo,revision=rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
 model=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
 rows=[]
 for voice in ["V02","V06"]:
  d=root/voice
  for speed in ["original","1.35x"]:
   p=d/f"{voice}-{speed}-listen.wav"
   t=time.monotonic()
   pcm=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-i",str(p),"-ac","1","-ar","16000","-f","f32le","-"],capture_output=True,check=True,timeout=120).stdout
   audio=np.frombuffer(pcm,dtype="<f4").copy()
   seg,info=model.transcribe(audio,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False,word_timestamps=True)
   seg=list(seg);observed="".join(x.text for x in seg);b=norm(observed)
   changes=[{"op":tag,"source":a[i:j],"asr":b[k:l]} for tag,i,j,k,l in SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if tag!="equal"]
   duration=sum(x.end-x.start for x in seg)
   rows.append({"voice":voice,"version":speed,"file":p.name,"audio_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"audio_seconds":info.duration,"asr_seconds":round(time.monotonic()-t,2),"source_chars":len(a),"recognized_chars":len(b),"cer":round(edit(a,b)/max(1,len(a)),4),"transcript":observed,"edits":changes,"word_timestamps_count":sum(len(x.words or []) for x in seg),"word_timestamps_preview":[{"start":w.start,"end":w.end,"word":w.word} for x in seg for w in (x.words or [])[:3]][:20],"human_listening":"PENDING","note":"Whisper diagnostic only; ASR mismatch is not proof of mispronunciation. Word times are not production forced alignment."})
  (out/"audit.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
  print(json.dumps({"voice":rows[-1]["voice"],"version":rows[-1]["version"],"cer":rows[-1]["cer"],"asr_seconds":rows[-1]["asr_seconds"],"audio_seconds":rows[-1]["audio_seconds"]},ensure_ascii=False),flush=True)
if __name__=="__main__":main(sys.argv[1],sys.argv[2])
