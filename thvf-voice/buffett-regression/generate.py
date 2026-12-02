"""V06 regression with previously public exact locked narration, not a news publication."""
import hashlib,json,os,subprocess,sys,time,wave
from pathlib import Path
import imageio_ffmpeg
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"qwen-capability"));import probe
sys.path.insert(0,str(ROOT/"director"));import director
OUT=Path(os.environ["RUNNER_TEMP"])/"buffett-v06"; SR=24000
def dump(p,o):p.write_text(json.dumps(o,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 OUT.mkdir(exist_ok=False);probe.OUT.mkdir(exist_ok=True);probe.MODELS.mkdir(exist_ok=True)
 source=Path("historical/thvf-voice/tts/narration.txt")
 assert sha(source)=="603d02b59021f5c10b4376161fe64c89b9aca99acfbf240855b1deb15e34e452"
 (OUT/"narration.txt").write_bytes(source.read_bytes())
 lines=source.read_text().splitlines();assert len(lines)==14
 t=time.monotonic();probe.fetch("q4-small");prep=time.monotonic()-t
 args=["docker","run","--rm","-i","--network","none","--memory","10g","--cpus","4","--pids-limit","256","--user",f"{os.getuid()}:{os.getgid()}","-v",f"{probe.MODELS}:/models:ro","--workdir","/app","--entrypoint","/app/qwen-tts",probe.IMAGE,"--model","/models/talker.gguf","--codec","/models/codec.gguf","--device","CPU","--lang","Chinese","--speaker","dylan","--seed","42","--max-new","420","--stream-by-line","-o","-"]
 t=time.monotonic()
 with (OUT/"generation.log").open("wb") as log:p=subprocess.run(args,input=("\n".join(lines)+"\n").encode(),stdout=subprocess.PIPE,stderr=log,check=True,timeout=650)
 elapsed=time.monotonic()-t
 sys.path.insert(0,str(ROOT/"qwen-efficiency"));from benchmark import splitwav
 chunks=splitwav(p.stdout);assert len(chunks)==14
 assert all(SR<len(c)<SR*2*34.75 and any(c) for c in chunks)
 raw=OUT/"raw.wav"
 with wave.open(str(raw),"wb") as w:
  w.setparams((1,2,SR,0,"NONE","not compressed"));w.writeframes((b"\0\0"*6720).join(chunks))
 ff=imageio_ffmpeg.get_ffmpeg_exe();b=OUT/"bin";b.mkdir();(b/"ffmpeg").symlink_to(ff);os.environ["PATH"]=str(b)+os.pathsep+os.environ["PATH"]
 t=time.monotonic();fast=OUT/"tempo.wav"
 subprocess.run([ff,"-v","error","-i",str(raw),"-af","atempo=1.35","-ar",str(SR),"-ac","1","-c:a","pcm_s16le",str(fast)],check=True)
 master=OUT/"master.wav";quality=director.master(fast,master)
 audio=OUT/"voice.mp3"
 subprocess.run([ff,"-v","error","-i",str(master),"-c:a","libmp3lame","-b:a","128k",str(audio)],check=True)
 from mutagen.mp3 import MP3
 duration=MP3(audio).info.length
 # exact decoded deliverable used for both ASR and forced alignment; MP3 gapless decoded length recorded
 pcm=OUT/"final-16k.wav";subprocess.run([ff,"-v","error","-i",str(audio),"-ac","1","-ar","16000","-c:a","pcm_s16le",str(pcm)],check=True)
 with wave.open(str(pcm),"rb") as w:decoded=w.getnframes()/w.getframerate()
 report={"source_sha256":sha(source),"audio_sha256":sha(audio),"decoded_alignment_wav_sha256":sha(pcm),"voice":"dylan","model":"0.6B CustomVoice Q4_K_M","seed":42,"tempo":1.35,"duration":duration,"decoded_duration":decoded,"tts_seconds":elapsed,"setup_seconds":prep,"post_seconds":time.monotonic()-t,"segment_durations":[len(c)/2/SR for c in chunks],"mastering":quality,"status":"CANDIDATE_AUDIO_ONLY"}
 dump(OUT/"generation.json",report);print(json.dumps(report,ensure_ascii=False),flush=True)
if __name__=="__main__":main()
