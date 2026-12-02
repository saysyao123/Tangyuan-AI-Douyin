"""Blind review bundle of existing authorized public fixture recordings."""
import json,random,sys,subprocess,os,hashlib,shutil
from pathlib import Path
import imageio_ffmpeg
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"director"))
import director
def main():
    src,dst=map(Path,sys.argv[1:]); listen=dst/"listen";listen.mkdir(parents=True)
    bin_dir=dst/"bin";bin_dir.mkdir()
    (bin_dir/"ffmpeg").symlink_to(imageio_ffmpeg.get_ffmpeg_exe())
    os.environ["PATH"]=str(bin_dir.resolve())+os.pathsep+os.environ["PATH"]
    groups={
      "full":[("Edge original",src/"baselines/A/voice.mp3"),("Edge director",src/"baselines/B/voice.wav"),("Qwen 0.6B Q4",src/"q4-small/full.wav"),("Qwen 0.6B Q8",src/"q8-small/full.wav"),("Qwen 1.7B neutral",src/"q4-expressive/full_neutral.wav"),("Qwen 1.7B directed",src/"q4-expressive/full_directed.wav")],
      "voice":[("Dylan",src/"q4-small/male.wav"),("Serena",src/"q4-small/female.wav"),("Uncle_Fu Q8",src/"q8-small/focus.wav"),("Warm designed",src/"q4-design/warm_host.wav"),("Cinematic designed",src/"q4-design/cinematic.wav"),("Uncle_Fu calm",src/"q4-expressive/focus_calm.wav"),("Uncle_Fu urgent",src/"q4-expressive/focus_urgent.wav")]
    }
    rng=random.Random(20261203); key={};html=['<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>THVF 配音盲听</title><style>body{font:16px system-ui,sans-serif;max-width:760px;margin:24px auto;padding:0 16px}section{border:1px solid #aaa;border-radius:10px;padding:14px;margin:10px 0}audio{width:100%}small{color:#666}input{width:70px}</style><h1>THVF 配音盲听</h1><p>先听，不看模型。每项记录自然度、音色偏好、语速、情感与清晰度（1—5分）。完整口播与单句音色分组比较。所有文件仅用于试听，不用于时间轴。</p>']
    for group,items in groups.items():
        rng.shuffle(items)
        html.append("<h2>"+("完整同稿口播" if group=="full" else "单句音色与表达")+"</h2>")
        for i,(label,p) in enumerate(items,1):
            ident=("F" if group=="full" else "V")+str(i).zfill(2)
            raw=dst/"raw.wav";out=listen/(ident+".wav")
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),"-nostdin","-v","error","-y","-i",str(p),"-ar","24000","-ac","1","-c:a","pcm_s16le",str(raw)],check=True,timeout=60)
            evidence=director.master(raw,out);raw.unlink()
            key[ident]={"model":label,"original":str(p),"quality":evidence["after"],"duration":evidence["frames"]/24000,"audio_sha256":hashlib.sha256(out.read_bytes()).hexdigest()}
            print(json.dumps({"id":ident,"duration":key[ident]["duration"],"lufs":evidence["after"]["input_i"],"tp":evidence["after"]["input_tp"]},ensure_ascii=False),flush=True)
            html.append(f'<section><h3>{ident}</h3><audio controls preload="none" src="{ident}.wav"></audio><p>自然度 / 音色 / 节奏 / 情感 / 清晰度：____ / ____ / ____ / ____ / ____</p></section>')
    (listen/"index.html").write_text("\n".join(html),encoding="utf-8")
    (listen/"README.txt").write_text("解压后打开 index.html。音频编号与模型对应表在独立 THVF-Voice-Blind-Key 产物。先听后看。所有音频均按同一响度门禁重制，仅用于试听，不能替代真实时间轴。",encoding="utf-8")
    (dst/"key.json").write_text(json.dumps(key,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__":main()
