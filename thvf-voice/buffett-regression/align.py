"""Independent transcript audit + official forced alignment of exact final MP3 decode."""
import hashlib,json,time,unicodedata,os
from pathlib import Path
import numpy as np, soundfile as sf, torch
from qwen_asr import Qwen3ForcedAligner
from faster_whisper import WhisperModel
from opencc import OpenCC
from huggingface_hub import HfApi,snapshot_download
CC=OpenCC("t2s")
ROOT=Path("input");OUT=Path("aligned");OUT.mkdir()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)) if c.isalnum())
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def edit(a,b):
 d=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  e=[i]
  for j,y in enumerate(b,1):e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
  d=e
 return d[-1]
gen=json.loads((ROOT/"generation.json").read_text());assert sha(ROOT/"voice.mp3")==gen["audio_sha256"];assert sha(ROOT/"final-16k.wav")==gen["decoded_alignment_wav_sha256"]
source=(ROOT/"narration.txt").read_text();assert sha(ROOT/"narration.txt")==gen["source_sha256"]
audio,sr=sf.read(ROOT/"final-16k.wav",dtype="float32");assert sr==16000
t=time.monotonic();repo="Systran/faster-whisper-small";rev=HfApi().model_info(repo).sha;loc=snapshot_download(repo_id=repo,revision=rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
asr=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
s,info=asr.transcribe(audio,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False,word_timestamps=True);s=list(s)
observed="".join(x.text for x in s);a,b=norm(source),norm(observed);cer=edit(a,b)/len(a)
dump(OUT/"asr.json",{"model":repo,"revision":rev,"cer":cer,"source":source,"transcript":observed,"seconds":time.monotonic()-t,"audio_sha256":gen["audio_sha256"],"words":[{"text":w.word,"start":w.start,"end":w.end,"probability":w.probability} for x in s for w in x.words or []]})
print("ASR",cer,flush=True)
del asr
torch.set_num_threads(4);t=time.monotonic()
repo="Qwen/Qwen3-ForcedAligner-0.6B";rev=HfApi().model_info(repo).sha
loc=snapshot_download(repo_id=repo,revision=rev,ignore_patterns=["*.md","*.png","*.jpg","*.mp3","*.wav"])
model=Qwen3ForcedAligner.from_pretrained(loc,dtype=torch.float32,device_map="cpu")
r=model.align(audio=(audio,sr),text=source,language="Chinese")[0]
words=[{"text":x.text,"start":float(x.start_time),"end":float(x.end_time)} for x in r]
dump(OUT/"forced_alignment.json",{"model":repo,"revision":rev,"audio_sha256":gen["audio_sha256"],"alignment_wav_sha256":gen["decoded_alignment_wav_sha256"],"source_sha256":gen["source_sha256"],"seconds":time.monotonic()-t,"duration":len(audio)/sr,"words":words,"text_coverage":norm("".join(x["text"] for x in words))==a,"asr_cer":cer})
print("ALIGN",len(words),"coverage",norm("".join(x["text"] for x in words))==a,flush=True)
assert norm("".join(x["text"] for x in words))==a
assert all(0<=w["start"]<=w["end"]<=len(audio)/sr+.05 for w in words)
