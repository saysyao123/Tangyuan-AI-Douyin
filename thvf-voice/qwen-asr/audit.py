"""Independent diagnostic ASR, not human listening or final alignment."""
import hashlib,json,sys,time,unicodedata,subprocess
import imageio_ffmpeg
from opencc import OpenCC
CC=OpenCC('t2s')
import numpy as np
from pathlib import Path
from difflib import SequenceMatcher
from faster_whisper import WhisperModel
from huggingface_hub import HfApi,snapshot_download
def normalize(s):
    return "".join(c for c in CC.convert(unicodedata.normalize("NFKC",s)).lower() if c.isalnum())
def edit(a,b):
    d=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        e=[i]
        for j,y in enumerate(b,1):
            e.append(min(d[j]+1,e[-1]+1,d[j-1]+(x!=y)))
        d=e
    return d[-1]
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def main():
    src,dst=map(Path,sys.argv[1:])
    dst.mkdir(parents=True,exist_ok=True)
    start=time.monotonic()
    repo="Systran/faster-whisper-small"
    rev=HfApi().model_info(repo).sha
    loc=snapshot_download(repo_id=repo,revision=rev,allow_patterns=["config.json","model.bin","tokenizer.json","vocabulary.*","preprocessor_config.json"])
    model=WhisperModel(loc,device="cpu",compute_type="int8",cpu_threads=4,num_workers=1,local_files_only=True)
    write(dst/"asr-model.json",{"repo":repo,"revision":rev,"setup_seconds":round(time.monotonic()-start,2),"compute":"cpu/int8","normalization":"OpenCC t2s + NFKC; homophones still require listening"})
    fixture=json.loads(Path("thvf-voice/director/fixture.json").read_text(encoding="utf-8"))
    full="".join(x["text"] for x in fixture["segments"])
    focus=fixture["segments"][0]["text"]
    inputs=[("A",src/"baselines/A/voice.mp3",full,None),("B",src/"baselines/B/voice.wav",full,None)]
    for folder in ["q4-small","q8-small","q4-design","q4-expressive"]:
        base=src/folder
        plan=json.loads((base/"test-plan.json").read_text(encoding="utf-8"))
        results={x["id"]:x for x in json.loads((base/"results.json").read_text(encoding="utf-8"))}
        for case in plan["tests"]:
            ident=case["id"]
            inputs.append((folder+"/"+ident,base/(ident+".wav"),case["text"],results[ident]))
    report=[]
    for ident,p,expected,bench in inputs:
        t=time.monotonic()
        row={"id":ident,"status":"FAILED","human_listening":"PENDING"}
        try:
            if not p.exists(): raise FileNotFoundError(p)
            pcm=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-i",str(p),"-ac","1","-ar","16000","-f","f32le","-"],capture_output=True,check=True,timeout=90).stdout
            audio=np.frombuffer(pcm,dtype="<f4").copy()
            assert audio.size>0
            seg,info=model.transcribe(audio,language="zh",beam_size=5,condition_on_previous_text=False,vad_filter=False,word_timestamps=True)
            seg=list(seg)
            observed="".join(s.text for s in seg)
            a,b=normalize(expected),normalize(observed)
            changes=[{"op":tag,"source":a[i:j],"asr":b[k:l]} for tag,i,j,k,l in SequenceMatcher(None,a,b,autojunk=False).get_opcodes() if tag!="equal"]
            cer=edit(a,b)/max(1,len(a))
            row.update({"status":"ASR_DIAGNOSTIC_ONLY","expected":expected,"transcript":observed,"cer":round(cer,4),"expected_chars":len(a),"recognized_chars":len(b),"edits":changes,"duration":info.duration,"asr_seconds":round(time.monotonic()-t,2),"audio_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"segments":[{"start":s.start,"end":s.end,"text":s.text,"words":[{"start":w.start,"end":w.end,"word":w.word,"probability":w.probability} for w in (s.words or [])]} for s in seg]})
            if bench:row.update({"tts_seconds":bench["seconds"],"rtf":bench["rtf"],"effective_tts_seconds_per_source_char":round(bench["seconds"]/max(1,len(a)),3)})
            row["requires_review"]=cer>0.05
        except Exception as exc:row["error"]=str(exc)
        report.append(row)
        write(dst/"audit.json",report)
        print(json.dumps({k:v for k,v in row.items() if k!="segments"},ensure_ascii=False),flush=True)
    if any(r["status"]=="FAILED" for r in report):raise SystemExit("ASR diagnostic incomplete")
if __name__=="__main__":main()
