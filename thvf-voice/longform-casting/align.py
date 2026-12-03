#!/usr/bin/env python3
"""Qwen3 forced alignment on exact final MP3 decode; Kazi-style char/keyword/caption timeline."""
import hashlib,json,math,re,subprocess,time,unicodedata
from pathlib import Path
import numpy as np
from opencc import OpenCC
CC=OpenCC("t2s")
ROOT=Path(__file__).resolve().parents[1]
IDS=["S02","S04","S09","S13","S12","S15","S18","S20","S23","S24"]
GROUPS=((0,2),(2,4),(4,6),(6,8),(8,11))
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)).lower() if c.isalnum())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def dump(p,x):Path(p).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def stamp(t):
 ms=round(t*1000);h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000)
 return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
def split_script(script,keywords):
 import re
 out=[]
 for section,paragraph in enumerate(script["segments"],1):
  phrases=re.findall(r"[^，。？！；：]+[，。？！；：]?",paragraph)
  for phrase in phrases:
   idx=len(out)
   keyword=keywords[idx]
   if keyword not in phrase:raise ValueError(f"Keyword {keyword!r} not found in phrase {phrase!r}")
   body="".join(c for c in phrase if c not in "，。？！；：、,.?!;:")
   if len(norm(body))>22:raise ValueError(f"Kazi phrase exceeds 22 chars: {phrase}")
   out.append({"section":section,"say":phrase,"show":body,"keyword":keyword})
 if len(out)!=len(keywords) or "".join(x["say"] for x in out)!="".join(script["segments"]):raise ValueError("Kazi phrase map does not reconstruct exact source")
 return out
def make_timeline(source,script,keywords,aligned,duration,voice_id,audio_sha,source_sha,aligner_revision):
 units=[norm(x["text"]) for x in aligned]
 if any(len(x)!=1 for x in units):raise ValueError("Qwen3 ForcedAligner did not return one Chinese character per unit; refusing to fabricate per-character timings")
 if "".join(units)!=norm(source):raise ValueError("Forced alignment text coverage mismatch")
 cursor=0;line_rows=[];caps=[];key_rows=[];all_chars=[]
 phrase_rows=split_script(script,keywords)
 for i,row in enumerate(phrase_rows,1):
  n=len(norm(row["say"]));chunk=aligned[cursor:cursor+n]
  if len(chunk)!=n or "".join(norm(x["text"]) for x in chunk)!=norm(row["say"]):raise ValueError(f"Cannot map phrase {i} to exact char alignment")
  first=cursor;cursor+=n
  chars=[{"u":x["text"],"s":float(x["start"]),"e":float(x["end"])} for x in chunk]
  kw=norm(row["keyword"]);show_chars=[c for c in row["show"] if norm(c)]
  joined="".join(norm(c) for c in show_chars);k0=joined.find(kw)
  if k0<0:raise ValueError(f"keyword not found in normalized phrase: {row}")
  k1=k0+len(kw)
  for j,c in enumerate(chars):c["k"]=int(k0<=j<k1)
  key_start=chars[k0]["s"];key_end=chars[k1-1]["e"]
  key_rows.append({"line":i,"word":row["keyword"],"t":key_start,"e":key_end})
  line_start=chars[0]["s"];line_end=chars[-1]["e"]
  line_rows.append({"i":i,"sec":f"段落{row['section']}","start":line_start,"end":line_end,"say":row["say"],"show":row["show"],"keyword":row["keyword"],"first_char":first,"end_char_exclusive":cursor,"words":chars})
  # Kazi caption rule: no more than 16 Chinese chars per subtitle cue; punctuation is not displayed.
  for off in range(0,len(chars),16):
   part=chars[off:off+16]
   txt="".join(c["u"] for c in part if c["u"] not in "，。？！；：、,.?!;:")
   if not txt:continue
   cs=part[0]["s"];ce=part[-1]["e"]
   if ce<=cs:raise ValueError(f"zero-length caption at line {i}")
   capchars=[{"c":c["u"],"s":c["s"],"e":c["e"],"k":c["k"]} for c in part if c["u"] not in "，。？！；：、,.?!;:"]
   caps.append({"line":i,"text":txt,"start":cs,"end":ce,"chars":capchars})
 if cursor!=len(aligned):raise ValueError("Unused aligned units")
 # Original paragraph / semantic group timing.
 paragraph_intervals=[];cur=0
 for p in script["segments"]:
  n=len(norm(p));chunk=aligned[cur:cur+n]
  if len(chunk)!=n:raise ValueError("paragraph timing map incomplete")
  paragraph_intervals.append({"start":float(chunk[0]["start"]),"end":float(chunk[-1]["end"])})
  cur+=n
 sections={f"段落{i+1}":{"start":x["start"],"end":x["end"],"first":next(j for j,r in enumerate(line_rows,1) if r["sec"]==f"段落{i+1}"),"last":max(j for j,r in enumerate(line_rows,1) if r["sec"]==f"段落{i+1}")} for i,x in enumerate(paragraph_intervals)}
 gaps=[]
 for i,(a,b) in enumerate(zip(GROUPS,GROUPS[1:]),1):
  left=paragraph_intervals[a[1]-1]["end"];right=paragraph_intervals[b[0]]["start"]
  gaps.append({"name":f"semantic-{i}-to-{i+1}","start":left,"end":right,"duration":round(max(0,right-left),3)})
 srt="\n\n".join(f"{i}\n{stamp(x['start'])} --> {stamp(x['end'])}\n{x['text']}" for i,x in enumerate(caps,1))+"\n"
 return {"schema":"kazi.thvf.timeline.v1","voice_id":voice_id,"total":duration,"source_sha256":source_sha,"audio_sha256":audio_sha,
  "aligner":{"name":"Qwen3-ForcedAligner-0.6B","revision":aligner_revision,"granularity":"character"},
  "lines":line_rows,"captions":caps,"sections":sections,"gaps":gaps,"keywords":key_rows},srt,aligned
def main():
 import torch,soundfile as sf,imageio_ffmpeg
 from huggingface_hub import HfApi,snapshot_download
 from qwen_asr import Qwen3ForcedAligner
 torch.set_num_threads(4)
 input_root=Path("input");out_root=Path("aligned-output");out_root.mkdir(exist_ok=True)
 script=json.loads((ROOT/"longform/script.json").read_text(encoding="utf-8"))
 keywords=json.loads((ROOT/"longform-casting/kazi_keywords.json").read_text(encoding="utf-8"))
 source="".join(script["segments"]);source_sha=hashlib.sha256(source.encode()).hexdigest()
 profiles=json.loads((ROOT/"longform-casting/profiles.json").read_text(encoding="utf-8"))
 repo="Qwen/Qwen3-ForcedAligner-0.6B";revision=HfApi().model_info(repo).sha
 loc=snapshot_download(repo_id=repo,revision=revision,ignore_patterns=["*.md","*.png","*.jpg","*.mp3","*.wav"])
 aligner=Qwen3ForcedAligner.from_pretrained(loc,dtype=torch.float32,device_map="cpu")
 ff=imageio_ffmpeg.get_ffmpeg_exe();summary=[]
 for voice_id in IDS:
  src=input_root/voice_id;dst=out_root/voice_id;dst.mkdir(exist_ok=True)
  mp3=src/"voice.mp3";final16=src/"final-16k.wav";genp=src/"generation.json"
  if not mp3.exists() or not final16.exists() or not genp.exists():
   summary.append({"voice_id":voice_id,"status":"MISSING_GENERATION_ARTIFACT"});continue
  gen=json.loads(genp.read_text(encoding="utf-8"))
  if sha(mp3)!=gen["audio_sha256"] or sha(final16)!=gen["decoded_alignment_wav_sha256"] or gen["source_sha256"]!=source_sha:
   raise ValueError(f"hash/source mismatch for {voice_id}")
  audio,sr=sf.read(final16,dtype="float32")
  if sr!=16000 or audio.ndim!=1:raise ValueError(f"bad final decode for {voice_id}")
  started=time.monotonic()
  result=aligner.align(audio=(audio,sr),text=source,language="Chinese")[0]
  aligned=[{"text":x.text,"start":float(x.start_time),"end":float(x.end_time)} for x in result]
  timeline,srt,words=make_timeline(source,script,keywords,aligned,len(audio)/sr,voice_id,sha(mp3),source_sha,revision)
  assert norm("".join(x["text"] for x in aligned))==norm(source)
  assert all(0<=x["start"]<=x["end"]<=len(audio)/sr+.05 for x in aligned)
  assert all(x["start"]<=y["start"] for x,y in zip(aligned,aligned[1:]))
  dump(dst/"forced_alignment.json",{"model":repo,"revision":revision,"audio_sha256":sha(mp3),"alignment_wav_sha256":sha(final16),
   "source_sha256":source_sha,"duration":len(audio)/sr,"words":aligned,"text_coverage":True})
  dump(dst/"timeline.json",timeline);dump(dst/"words.json",aligned)
  (dst/"captions.srt").write_text(srt,encoding="utf-8")
  (dst/"narration.txt").write_text(source,encoding="utf-8")
  qa={"state":"ALIGNMENT_AND_KAZI_TIMELINE_PASS_LISTENING_PENDING","voice_id":voice_id,"source_chars":len(norm(source)),
   "aligned_chars":len(aligned),"text_coverage":True,"all_keywords_mapped":len(timeline["keywords"])==len(keywords),
   "keyword_count":len(timeline["keywords"]),"caption_count":len(timeline["captions"]),
   "max_caption_chars":max(len(x["text"]) for x in timeline["captions"]),
   "monotonic":True,"audio_duration":len(audio)/sr,"alignment_seconds":round(time.monotonic()-started,2),
   "video_card_rate":"NOT_MEASURED_AUDIO_ONLY","human_listening":"PENDING"}
  dump(dst/"qa.json",qa);summary.append(qa)
  print(json.dumps({"voice_id":voice_id,"state":qa["state"],"chars":len(aligned),"keywords":qa["keyword_count"],"captions":qa["caption_count"],"seconds":qa["alignment_seconds"]},ensure_ascii=False),flush=True)
 dump(out_root/"summary.json",{"schema":"thvf.longform.kazi.alignment-summary.v1","aligner":repo,"revision":revision,"source_sha256":source_sha,"results":summary})
if __name__=="__main__":main()
