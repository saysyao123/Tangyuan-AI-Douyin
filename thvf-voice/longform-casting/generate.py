#!/usr/bin/env python3
"""Ten-voice long-form audition using THVF C/D candidate selection + Kazi timing principles."""
import hashlib,json,math,os,subprocess,sys,time,urllib.request,wave,unicodedata,shutil
from pathlib import Path
import imageio_ffmpeg,librosa,numpy as np
from faster_whisper import WhisperModel
from huggingface_hub import snapshot_download
from opencc import OpenCC
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"qwen-capability"));import probe
sys.path.insert(0,str(ROOT/"director"));import director
SR,SCORE_SR,TEMPO,TEMP=24000,16000,1.35,0.60
SEEDS=(42,43,44);MAX_NEW=1800
GROUPS=((0,2),(2,4),(4,6),(6,8),(8,11))
GROUP_PAUSES=(0.56,0.64,0.56,0.70)
EMOTION=(
 "情绪方向：温和、好奇、共情。像和一位朋友聊天，开头的问题自然带一点好奇，描述忙碌时带轻微疲惫感，但不抱怨、不夸张。",
 "情绪方向：从共情转为认真观察。语气略沉静，逐渐揭示注意力被打断的问题，重点清楚、有思考感，不要训诫观众。",
 "情绪方向：生动、克制地讲一个比喻。想象开车和路牌，语气有画面感，节奏稍有起伏，但保持自然讲故事，不表演。",
 "情绪方向：进入解决方案。语气清晰、笃定、亲切，像给朋友一个能马上实践的建议；重点落在选择、安排和保护注意力上。",
 "情绪方向：温暖、沉静、有思考空间。先让观众感受到方法的价值，结尾逐渐坚定、鼓励，但不喊口号、不刻意煽情。"
)
COMMON="请用自然标准普通话完成知识故事口播。面对一位朋友分享自己刚想明白的道理，像真人连续讲述，不要新闻播音腔，不要机械朗读。保持本音色身份、音量距离和发声质感稳定；吐字清楚，语气自然，允许符合语义的轻微重音和停顿。不要自行添加文字、语气词或省略内容。"
ASR_REPO="Systran/faster-whisper-small";ASR_REV="536b0662742c02347bc0e980a01041f333bce120"
SPEAKER_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
SPEAKER_SHA="f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498"
CC=OpenCC("t2s")
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def norm(s):return "".join(c for c in unicodedata.normalize("NFKC",CC.convert(s)).lower() if c.isalnum())
def edit(a,b):
 if len(a)<len(b):a,b=b,a
 row=list(range(len(b)+1))
 for i,x in enumerate(a,1):
  nxt=[i]
  for j,y in enumerate(b,1):nxt.append(min(row[j]+1,nxt[-1]+1,row[j-1]+(x!=y)))
  row=nxt
 return row[-1]
def cer(a,b):
 x,y=norm(a),norm(b);return edit(x,y)/max(1,len(x))
def read_wav(p,sr=SR):
 with wave.open(str(p),"rb") as w:
  if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,sr):raise ValueError(f"bad WAV: {p}")
  return np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").copy()
def write_wav(p,x,sr=SR):
 x=np.asarray(x,dtype="<i2")
 with wave.open(str(p),"wb") as w:w.setparams((1,2,sr,0,"NONE","not compressed"));w.writeframes(x.tobytes())
def rms_frames(x,sr,ms=10):
 hop=max(1,int(sr*ms/1000));n=len(x)//hop
 if not n:return np.array([]),hop
 f=np.asarray(x,dtype=np.float32)[:n*hop].reshape(n,hop)
 return np.sqrt(np.mean(f*f,axis=1)),hop
def tail_metrics(x):
 rms,hop=rms_frames(x,SR);active=np.flatnonzero(rms>32768*10**(-48/20))
 if not len(active):raise ValueError("silent candidate")
 last=int(active[-1]);tail=max(0,(len(x)-(last+1)*hop)/SR)
 lastdb=20*math.log10(max(float(rms[last])/32768,1e-9))
 clipped=int(np.count_nonzero(np.abs(np.asarray(x,dtype=np.int32))>=32760))
 return {"tail_silence_sec":round(tail,4),"last_active_frame_dbfs":round(lastdb,2),"tail_cut_suspect":bool(tail<.04 and lastdb>-35),"clipped_samples":clipped}
def pitch_features(x):
 y=np.asarray(x,dtype=np.float32)/32768
 if len(y)<2048:return {"median_hz":None,"spread_hz":None}
 f=librosa.yin(y,fmin=65,fmax=500,sr=SCORE_SR,frame_length=1024,hop_length=160)
 r=librosa.feature.rms(y=y,frame_length=1024,hop_length=160,center=True)[0];n=min(len(f),len(r))
 v=f[:n][(r[:n]>.01)&np.isfinite(f[:n])&(f[:n]>=65)&(f[:n]<=500)]
 if len(v)<5:return {"median_hz":None,"spread_hz":None}
 p10,med,p90=np.percentile(v,[10,50,90])
 return {"median_hz":float(med),"spread_hz":float(p90-p10)}
def semitones(a,b):
 return abs(12*math.log2(a/b)) if a and b and a>0 and b>0 else None
def download_verified(url,dest,expected):
 dest.parent.mkdir(parents=True,exist_ok=True)
 if dest.exists() and sha(dest)==expected:return
 req=urllib.request.Request(url,headers={"User-Agent":"THVF-longform-kazi/1"})
 with urllib.request.urlopen(req,timeout=60) as r,dest.open("wb") as f:shutil.copyfileobj(r,f)
 if sha(dest)!=expected:raise ValueError("3D-Speaker model checksum mismatch")
def make_embedder(path):
 import sherpa_onnx
 cfg=sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(path),num_threads=2,debug=False,provider="cpu")
 if not cfg.validate():raise ValueError("invalid 3D-Speaker model")
 return sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
def embedding(extractor,x):
 a=np.ascontiguousarray(np.asarray(x,dtype=np.float32)/32768)
 s=extractor.create_stream();s.accept_waveform(sample_rate=SCORE_SR,waveform=a);s.input_finished()
 if not extractor.is_ready(s):raise ValueError("too short for speaker embedding")
 v=np.asarray(extractor.compute(s),dtype=np.float32).reshape(-1);n=np.linalg.norm(v)
 if not np.isfinite(n) or n==0:raise ValueError("invalid speaker vector")
 return v/n
def cosine(a,b):return float(np.dot(a,b)/(np.linalg.norm(a)*np.linalg.norm(b)+1e-12))
def decode_tempo(path,ff,sr):
 p=subprocess.run([ff,"-nostdin","-v","error","-i",str(path),"-af",f"atempo={TEMPO}","-ar",str(sr),"-ac","1","-f","s16le","-"],capture_output=True,check=True,timeout=120)
 if not p.stdout or len(p.stdout)%2:raise ValueError("bad tempo decode")
 return np.frombuffer(p.stdout,dtype="<i2").copy()
def trim_edges(x):
 rms,hop=rms_frames(x,SR);idx=np.flatnonzero(rms>32768*10**(-48/20))
 if not len(idx):raise ValueError("silent selected segment")
 a=max(0,int(idx[0])*hop-int(.10*SR));b=min(len(x),(int(idx[-1])+1)*hop+int(.18*SR))
 return x[a:b].copy(),{"trim_head_sec":round(a/SR,4),"trim_tail_sec":round((len(x)-b)/SR,4)}
def active_db(x):
 rms,_=rms_frames(x,SR);a=rms[rms>32768*10**(-48/20)]
 if not len(a):raise ValueError("no active speech")
 return 20*math.log10(float(np.sqrt(np.mean(a*a)))/32768+1e-12)
def candidate_score(r):
 return round(float(r["cer"])*100+(1-float(r["speaker_cosine"]))*6+
  min(float(r["pitch_diff_semitones"] or 0),12)*.12+
  min(float(r["pitch_spread_diff_hz"] or 0),80)*.015+
  (2 if r["tail_cut_suspect"] else 0)+(2 if r["clipped_samples"] else 0),5)
def transition_cost(a,b,ra,rb):
 x,y=a.get("pitch_median_hz"),b.get("pitch_median_hz")
 if not x or not y or not ra or not rb:return 0
 return max(0,abs(12*math.log2(y/x)-12*math.log2(rb/ra))-2)*.08
def choose_sequence(groups,refs):
 costs=[[float("inf")]*len(g) for g in groups];back=[[None]*len(g) for g in groups]
 for j,r in enumerate(groups[0]):costs[0][j]=r["score"]
 for i in range(1,len(groups)):
  for j,r in enumerate(groups[i]):
   vals=[(costs[i-1][k]+transition_cost(p,r,refs[i-1]["median_hz"],refs[i]["median_hz"]),k) for k,p in enumerate(groups[i-1])]
   c,k=min(vals);costs[i][j]=c+r["score"];back[i][j]=k
 j=min(range(len(costs[-1])),key=lambda k:costs[-1][k]);out=[None]*len(groups)
 for i in range(len(groups)-1,-1,-1):out[i]=groups[i][j];j=back[i][j] if i else j
 return out
def dump(p,x):Path(p).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def main(voice_id):
 profile=json.loads((ROOT/"longform-casting/profiles.json").read_text())[voice_id]
 fixture=json.loads((ROOT/"longform/script.json").read_text(encoding="utf-8"))
 lines=fixture["segments"];source="".join(lines)
 if len(source)!=783 or len(lines)!=11:raise ValueError("Longform source no longer matches the locked 783-char/11-paragraph fixture")
 out=Path(os.environ["RUNNER_TEMP"])/"longform-casting"/voice_id
 out.mkdir(parents=True,exist_ok=False)
 for f in ("candidates","logs","selected"):(out/f).mkdir()
 (out/"narration.txt").write_text(source,encoding="utf-8")
 dump(out/"profile.json",{"id":voice_id,**profile})
 emotion=[{"group":i+1,"paragraphs":[a+1,b],"instruction":EMOTION[i]} for i,(a,b) in enumerate(GROUPS)]
 dump(out/"emotion_plan.json",{"common":COMMON,"groups":emotion,"tempo":TEMPO,"temperature":TEMP,"seeds":SEEDS})
 probe.OUT.mkdir(exist_ok=True);probe.MODELS.mkdir(exist_ok=True)
 t0=time.monotonic();probe.fetch(profile["variant"]);model_setup=time.monotonic()-t0
 ff=imageio_ffmpeg.get_ffmpeg_exe();bind=out/"bin";bind.mkdir();(bind/"ffmpeg").symlink_to(ff);os.environ["PATH"]=str(bind.resolve())+os.pathsep+os.environ["PATH"]
 spk=out/"3dspeaker.onnx";download_verified(SPEAKER_URL,spk,SPEAKER_SHA);extractor=make_embedder(spk)
 asr_path=snapshot_download(repo_id=ASR_REPO,revision=ASR_REV,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
 asr=WhisperModel(asr_path,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
 texts=["".join(lines[a:b]) for a,b in GROUPS]
 if "".join(texts)!=source:raise ValueError("semantic chunks changed source text")
 rows_by_group=[];vectors={};refs=[];group_receipts=[];generation_seconds=0
 for gi,text in enumerate(texts):
  candidates=[]
  for seed in SEEDS:
   ident=f"g{gi+1:02d}-seed{seed}";wav=out/"candidates"/(ident+".wav");log=out/"logs"/(ident+".log")
   prompt=COMMON+" "+EMOTION[gi]
   if profile["design_prompt"]:prompt=profile["design_prompt"]+" "+prompt
   args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256",
    "--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","-v",f"{out}:/out",
    "--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf",
    "--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--seed",str(seed),
    "--temp",str(TEMP),"--max-new",str(MAX_NEW),"-o",f"/out/candidates/{wav.name}"]
   if profile["speaker"]:args += ["--speaker",profile["speaker"]]
   args += ["--instruct",prompt]
   started=time.monotonic()
   with log.open("wb") as f:subprocess.run(args,input=(text+"\n").encode("utf-8"),stdout=f,stderr=subprocess.STDOUT,check=True,timeout=600)
   seconds=time.monotonic()-started;generation_seconds+=seconds
   native=read_wav(wav)
   if len(native)/SR>=MAX_NEW/12-.25:raise ValueError(f"possible token-cap truncation: {ident}")
   score_audio=decode_tempo(wav,ff,SCORE_SR)
   segs,_=asr.transcribe(score_audio.astype(np.float32)/32768,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False)
   transcript="".join(s.text for s in segs)
   vec=embedding(extractor,score_audio);vectors[ident]=vec
   pitch=pitch_features(score_audio);tail=tail_metrics(native)
   row={"id":ident,"group":gi+1,"seed":seed,"native_duration":round(len(native)/SR,3),
    "generation_seconds":round(seconds,3),"audio_sha256":sha(wav),"cer":round(cer(text,transcript),5),
    "transcript":transcript,"pitch_median_hz":pitch["median_hz"],"pitch_spread_hz":pitch["spread_hz"],**tail}
   candidates.append(row)
   print(json.dumps({"voice":voice_id,"candidate":ident,"cer":row["cer"],"duration":row["native_duration"],"seconds":row["generation_seconds"]},ensure_ascii=False),flush=True)
  rows_by_group.append(candidates)
  group_receipts.append({"group":gi+1,"paragraph_range":[GROUPS[gi][0]+1,GROUPS[gi][1]],"text":text,"candidate_ids":[x["id"] for x in candidates]})
 # Per-voice anchor: average of the first fixed-seed candidate from each semantic chunk.
 anchor=np.mean([vectors[g[0]["id"]] for g in rows_by_group],axis=0);anchor/=np.linalg.norm(anchor)
 for gi,group in enumerate(rows_by_group):
  ref=next(x for x in group if x["seed"]==42);refs.append({"median_hz":ref["pitch_median_hz"],"spread_hz":ref["pitch_spread_hz"]})
  for row in group:
   row["speaker_cosine"]=round(cosine(anchor,vectors[row["id"]]),5)
   row["pitch_diff_semitones"]=round(semitones(row["pitch_median_hz"],ref["pitch_median_hz"]),4) if semitones(row["pitch_median_hz"],ref["pitch_median_hz"]) is not None else None
   row["pitch_spread_diff_hz"]=round(abs(row["pitch_spread_hz"]-ref["pitch_spread_hz"]),3) if row["pitch_spread_hz"] is not None and ref["pitch_spread_hz"] is not None else None
   row["score"]=candidate_score(row)
 selected=choose_sequence(rows_by_group,refs)
 processed=[];levels=[];selected_rows=[]
 for i,row in enumerate(selected,1):
  src=out/"candidates"/(row["id"]+".wav");tempo=decode_tempo(src,ff,SR);trimmed,trim=trim_edges(tempo)
  levels.append(active_db(trimmed));processed.append(trimmed);selected_rows.append({**row,**trim})
 target=float(np.median(levels));matched=[];level_rows=[]
 for i,x in enumerate(processed,1):
  before=active_db(x);gain=float(np.clip((target-before)*.65,-3,3))
  peak=float(np.max(np.abs(x.astype(np.float32))))/32768
  if peak>0:gain=min(gain,20*math.log10(.95/peak))
  y=np.clip(x.astype(np.float32)*10**(gain/20),-32768,32767).astype(np.int16)
  after=active_db(y);matched.append(y);write_wav(out/"selected"/f"group-{i:02d}-tempo135-matched.wav",y)
  level_rows.append({"group":i,"before_active_rms_dbfs":round(before,3),"gain_db":round(gain,3),"after_active_rms_dbfs":round(after,3)})
 assembled=[]
 for i,x in enumerate(matched):
  assembled.append(x)
  if i<len(GROUP_PAUSES):assembled.append(np.zeros(int(GROUP_PAUSES[i]*SR),dtype=np.int16))
 raw=np.concatenate(assembled);write_wav(out/"assembled-pre-master.wav",raw)
 master=out/"voice.wav";mastering=director.master(out/"assembled-pre-master.wav",master)
 mp3=out/"voice.mp3";subprocess.run([ff,"-nostdin","-v","error","-y","-i",str(master),"-c:a","libmp3lame","-b:a","128k",str(mp3)],check=True,timeout=180)
 final16=out/"final-16k.wav";subprocess.run([ff,"-nostdin","-v","error","-y","-i",str(mp3),"-ac","1","-ar",str(SCORE_SR),"-c:a","pcm_s16le",str(final16)],check=True,timeout=180)
 audio=read_wav(final16,SCORE_SR)
 segs,_=asr.transcribe(audio.astype(np.float32)/32768,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False)
 transcript="".join(s.text for s in segs);final_cer=cer(source,transcript)
 status="MACHINE_QA_PASS_LISTENING_PENDING" if final_cer<=.05 and all(x["cer"]<=.05 for x in selected) and not any(x["tail_cut_suspect"] for x in selected) else "REVIEW_REQUIRED"
 report={"schema":"thvf.longform.kazi.casting.v1","status":status,"voice_id":voice_id,"profile":profile,
  "script_title":fixture["title"],"source_chars":len(norm(source)),"source_paragraphs":len(lines),
  "source_sha256":hashlib.sha256(source.encode()).hexdigest(),"script_file_sha256":sha(ROOT/"longform/script.json"),
  "model_image":probe.IMAGE,"model_manifest":json.loads((probe.OUT/"model-manifest.json").read_text()),
  "temperature":TEMP,"seeds":list(SEEDS),"tempo":TEMPO,"semantic_groups":len(GROUPS),"candidate_count":sum(map(len,rows_by_group)),
  "selected_candidate_ids":[x["id"] for x in selected],"selected_groups":selected_rows,
  "selected_group_cer":[x["cer"] for x in selected],"final_cer":round(final_cer,5),"final_asr_transcript":transcript,
  "mean_speaker_cosine":round(float(np.mean([x["speaker_cosine"] for x in selected])),5),
  "mean_pitch_diff_semitones":round(float(np.mean([x["pitch_diff_semitones"] for x in selected if x["pitch_diff_semitones"] is not None])),4),
  "level_matching":level_rows,"boundary_pauses_sec":list(GROUP_PAUSES),"mastering":mastering,
  "raw_duration_seconds":round(len(raw)/SR,3),"final_duration_seconds":round(len(audio)/SCORE_SR,3),
  "model_setup_seconds":round(model_setup,2),"tts_generation_seconds":round(generation_seconds,2),
  "total_elapsed_seconds":round(time.monotonic()-t0,2),"audio_sha256":sha(mp3),
  "human_listening":"PENDING","commercial_rights":"NOT_ASSESSED","promotion":"NOT_AUTHORIZED"}
 dump(out/"candidate_manifest.json",{"groups":group_receipts,"candidates":rows_by_group})
 dump(out/"generation.json",{"source_sha256":report["source_sha256"],"audio_sha256":report["audio_sha256"],
  "decoded_alignment_wav_sha256":sha(final16),"duration":report["final_duration_seconds"],"voice_id":voice_id,
  "model":profile["model"],"seed_policy":list(SEEDS),"temperature":TEMP,"tempo":TEMPO,"candidate_count":report["candidate_count"]})
 dump(out/"report.json",report)
 dump(out/"qa.json",{"state":status,"final_cer":report["final_cer"],"selected_group_cer":report["selected_group_cer"],
  "speaker_cosine_mean":report["mean_speaker_cosine"],"tail_cut_suspect":any(x["tail_cut_suspect"] for x in selected),
  "mastering":mastering,"human_listening":"PENDING","promotion":"NOT_AUTHORIZED"})
 # Keep only selected audio, manifest, logs and final files. Candidate takes are represented by hashes/metrics.
 for p in (out/"candidates").glob("*.wav"):p.unlink()
 shutil.rmtree(out/"bin",ignore_errors=True)
 print(json.dumps({"voice_id":voice_id,"status":status,"duration":report["final_duration_seconds"],
  "candidate_count":report["candidate_count"],"final_cer":report["final_cer"],"speaker_cosine":report["mean_speaker_cosine"],
  "tts_seconds":report["tts_generation_seconds"],"audio_sha256":report["audio_sha256"]},ensure_ascii=False),flush=True)
if __name__=="__main__":
 if len(sys.argv)!=2 or sys.argv[1] not in json.loads((ROOT/"longform-casting/profiles.json").read_text()):raise SystemExit("Pass one selected Sxx voice ID")
 main(sys.argv[1])
