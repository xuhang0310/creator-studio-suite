"""
Google Colab Pro+ Remote Talking-Head Digital Human CLI for Creator Studio Workbench.

Supports two SOTA modes via local `colab` CLI (`google-colab-cli`):
  1) `--mode photo` (default): Single clean portrait image -> Natural talking video (Tencent Sonic + RIFE 25/50fps).
  2) `--mode video`: Clean un-subtitled talking-head MP4 -> 512x512 HD lip-synced video (ByteDance LatentSync 1.6).

Automatically synthesizes speech using MiniMax TTS (configured via MINIMAX_VOICE_ID in .env) when `--text` is provided,
provisions a Colab GPU (`L4` / `A100` / `T4`), runs inference, downloads the MP4 locally, and tears down the GPU VM
automatically (unless `--keep-session` is passed) so zero idle compute units are wasted!

Usage examples:
  # Generate talking digital human from text (auto MiniMax TTS + studio avatar photo):
  python apps/copy-workbench/colab_avatar.py --image avatar.png --text "大家好，今天带大家三分钟搞懂智能体协作！" --out out_avatar.mp4

  # Drive a clean un-subtitled raw camera video with custom WAV or text:
  python apps/copy-workbench/colab_avatar.py --mode video --video raw_clean.mp4 --text "新文案内容..." --out out_lipsync.mp4
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

WORKBENCH_DIR = Path(__file__).resolve().parent
WORKSPACE_DIR = WORKBENCH_DIR.parent
DEFAULT_AVATAR_IMG = Path(os.getenv("AVATAR_IMAGE_PATH") or (WORKBENCH_DIR / "assets" / "avatar_master.png"))
COLAB_EXE = Path(
    os.getenv("COLAB_EXE")
    or shutil.which("colab")
    or str(Path.home() / ".local" / "bin" / ("colab.exe" if os.name == "nt" else "colab"))
)

sys.path.insert(0, str(WORKBENCH_DIR))
from minimax_tts import synth_to_wav  # noqa: E402


REMOTE_SONIC_SCRIPT = r'''
import os, subprocess, sys, threading, time
os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"

_done_evt = threading.Event()
threading.Thread(target=lambda: [print(".", end="", flush=True) for _ in iter(lambda: _done_evt.wait(12.0), True)], daemon=True).start()

import torch
vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
print(f"[gpu] {torch.cuda.get_device_name(0)} ({vram_gb:.1f} GB)", flush=True)

pkgs = ["omegaconf", "hf_transfer", "einops", "librosa", "imageio", "imageio-ffmpeg"]
subprocess.run([sys.executable, "-m", "pip", "install", "--progress-bar", "off", *pkgs], check=True)

sonic_dir = "/content/Sonic"
if not os.path.exists(sonic_dir):
    subprocess.run(["git", "clone", "--depth", "1", "https://github.com/jixiaozhong/Sonic.git", sonic_dir], check=True)

from huggingface_hub import snapshot_download
ckpt_root = os.path.join(sonic_dir, "checkpoints")
os.makedirs(ckpt_root, exist_ok=True)
if not os.path.exists(os.path.join(ckpt_root, "Sonic", "unet.pth")):
    snapshot_download("LeonJoe13/Sonic", local_dir=ckpt_root)
svd_dir = os.path.join(ckpt_root, "stable-video-diffusion-img2vid-xt")
if not os.path.exists(os.path.join(svd_dir, "unet", "diffusion_pytorch_model.fp16.safetensors")):
    snapshot_download("stabilityai/stable-video-diffusion-img2vid-xt", local_dir=svd_dir, allow_patterns=["*.json", "*.fp16.safetensors", "*.txt"])
whisper_dir = os.path.join(ckpt_root, "whisper-tiny")
if not os.path.exists(os.path.join(whisper_dir, "config.json")):
    snapshot_download("openai/whisper-tiny", local_dir=whisper_dir, allow_patterns=["*.json", "model.safetensors", "pytorch_model.bin", "*.txt"])

def _mmap_load(f, *a, **kw):
    kw.setdefault("weights_only", False)
    if isinstance(f, (str, os.PathLike)) and str(f).endswith((".pth", ".pt")):
        kw.setdefault("mmap", True)
    return _orig_load(f, *a, **kw)

_orig_load = torch.load
torch.load = _mmap_load

sonic_py = os.path.join(sonic_dir, "sonic.py")
txt = open(sonic_py, "r", encoding="utf-8").read()
if "low_cpu_mem_usage=True" not in txt:
    txt = txt.replace('variant="fp16")', 'variant="fp16", torch_dtype=torch.float16, low_cpu_mem_usage=True)')
    txt = txt.replace("video = pipe(", "wav_enc.to('cpu'); torch.cuda.empty_cache()\n    video = pipe(")
    txt = txt.replace("if config.use_interframe:\n            rife = self.rife", "if config.use_interframe:\n            pipe.to('cpu')\n            torch.cuda.empty_cache()\n            rife = self.rife")
    open(sonic_py, "w", encoding="utf-8").write(txt)

os.chdir(sonic_dir)
sys.path.insert(0, sonic_dir)
from sonic import Sonic
pipe = Sonic(0)
is_high_vram = vram_gb >= 22.0
pipe.config.decode_chunk_size = 6 if is_high_vram else 2
for mod in pipe.pipe.unet.modules():
    if hasattr(mod, "ff") and isinstance(mod.ff, torch.nn.Module):
        orig_ff = mod.ff.forward
        def _chunked_ff(x, _orig=orig_ff, _max_tok=131072 if is_high_vram else 65536):
            if x.ndim != 3:
                return _orig(x)
            b, s, _ = x.shape
            step = max(1, _max_tok // max(1, s))
            if b <= step:
                return _orig(x)
            return torch.cat([_orig(x[i : i + step]) for i in range(0, b, step)], dim=0)
        mod.ff.forward = _chunked_ff
min_res = 576 if is_high_vram else 448
out_scale = "1080:1440" if is_high_vram else "768:1024"
rc = pipe.process("/content/input_avatar.png", "/content/input_voice.wav", "/content/output_raw.mp4", min_resolution=min_res, inference_steps=25, dynamic_scale=1.05, seed=42)
os.system(f'ffmpeg -hide_banner -loglevel error -y -i "/content/output_raw.mp4" -vf "scale={out_scale}:flags=lanczos,unsharp=3:3:0.35:3:3:0.0" -c:v libx264 -crf 17 -pix_fmt yuv420p -c:a aac -b:a 192k -ar 48000 -movflags +faststart "/content/output_avatar.mp4"')
_done_evt.set()
if rc != 0 or not os.path.exists("/content/output_avatar.mp4"):
    raise RuntimeError(f"Sonic failed with rc={rc}")
print("[done] Saved /content/output_avatar.mp4", flush=True)
'''

REMOTE_LATENTSYNC_SCRIPT = r'''
import glob, os, shutil, subprocess, sys, threading
from argparse import Namespace
from pathlib import Path
os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
os.environ["TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD"] = "1"
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"

_done_evt = threading.Event()
threading.Thread(target=lambda: [print(".", end="", flush=True) for _ in iter(lambda: _done_evt.wait(10.0), True)], daemon=True).start()

try:
    import torch
    vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
    print(f"[gpu] {torch.cuda.get_device_name(0)} ({vram_gb:.1f} GB)", flush=True)

    subprocess.run([sys.executable, "-m", "pip", "install", "--progress-bar", "off", "-q", "kornia", "insightface", "onnxruntime-gpu", "DeepCache", "ffmpeg-python", "hf_transfer", "soundfile"], check=True)

    ls_dir = "/content/LatentSync"
    if not os.path.exists(ls_dir):
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/bytedance/LatentSync.git", ls_dir], check=True)

    from huggingface_hub import snapshot_download
    ckpt_dir = os.path.join(ls_dir, "checkpoints")
    if not os.path.exists(os.path.join(ckpt_dir, "latentsync_unet.pt")):
        snapshot_download("ByteDance/LatentSync-1.6", local_dir=ckpt_dir)

    buffalo_dir = os.path.join(ckpt_dir, "auxiliary", "models", "buffalo_l")
    onnx_found = [f for f in glob.glob(os.path.join(ckpt_dir, "**", "*.onnx"), recursive=True) if buffalo_dir not in f]
    if onnx_found:
        os.makedirs(buffalo_dir, exist_ok=True)
        for onnx_file in onnx_found:
            shutil.copy2(onnx_file, os.path.join(buffalo_dir, os.path.basename(onnx_file)))
    elif os.path.exists(buffalo_dir) and not glob.glob(os.path.join(buffalo_dir, "*.onnx")):
        shutil.rmtree(buffalo_dir)

    util_py = Path(ls_dir) / "latentsync" / "utils" / "util.py"
    u_txt = util_py.read_text(encoding="utf-8")
    if "from decord import" in u_txt:
        u_txt = u_txt.replace("from decord import AudioReader, VideoReader", "import librosa")
        old_ra = (
            "    ar = AudioReader(audio_path, sample_rate=audio_sample_rate, mono=True)\n\n"
            "    # To access the audio samples\n"
            "    audio_samples = torch.from_numpy(ar[:].asnumpy())\n"
            "    audio_samples = audio_samples.squeeze(0)"
        )
        new_ra = "    wav, _ = librosa.load(audio_path, sr=audio_sample_rate, mono=True)\n    audio_samples = torch.from_numpy(wav)"
        u_txt = u_txt.replace(old_ra, new_ra)
        util_py.write_text(u_txt, encoding="utf-8")

    fd_py = Path(ls_dir) / "latentsync" / "utils" / "face_detector.py"
    fd_txt = fd_py.read_text(encoding="utf-8")
    if '"CPUExecutionProvider"' not in fd_txt:
        fd_txt = fd_txt.replace('providers=["CUDAExecutionProvider"]', 'providers=["CUDAExecutionProvider", "CPUExecutionProvider"]')
        fd_py.write_text(fd_txt, encoding="utf-8")

    import diffusers.configuration_utils, diffusers.models, diffusers.models.attention, diffusers.models.modeling_utils, diffusers.models.normalization
    if not hasattr(diffusers.models, "ModelMixin"):
        diffusers.models.ModelMixin = diffusers.models.modeling_utils.ModelMixin
    if not hasattr(diffusers.models.attention, "AdaLayerNorm"):
        diffusers.models.attention.AdaLayerNorm = diffusers.models.normalization.AdaLayerNorm
    if not hasattr(diffusers.configuration_utils, "FrozenDict"):
        diffusers.configuration_utils.FrozenDict = dict

    _real_load = getattr(torch, "_real_load", torch.load)
    torch._real_load = _real_load
    torch.load = lambda f, *a, _orig=_real_load, **kw: _orig(f, *a, **{**kw, "weights_only": False})

    os.chdir(ls_dir)
    sys.path.insert(0, ls_dir)
    from omegaconf import OmegaConf
    from scripts.inference import main as ls_main
    cfg = OmegaConf.load("configs/unet/stage2_512.yaml")
    ns = Namespace(unet_config_path="configs/unet/stage2_512.yaml", inference_ckpt_path="checkpoints/latentsync_unet.pt", video_path="/content/input_video.mp4", audio_path="/content/input_voice.wav", video_out_path="/content/raw_synced.mp4", inference_steps=25, guidance_scale=1.5, temp_dir="temp", seed=1247, enable_deepcache=True)
    ls_main(cfg, ns)
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "/content/raw_synced.mp4", "-i", "/content/input_voice.wav", "-map", "0:v:0", "-map", "1:a:0", "-vf", "unsharp=3:3:0.3:3:3:0.0", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart", "/content/output_avatar.mp4"], check=True)
    print("[done] Saved /content/output_avatar.mp4", flush=True)
finally:
    _done_evt.set()
'''


def run_colab(args_list: list[str], check: bool = True) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["COLAB_CLI_RETRY_BACKOFF"] = "3"
    return subprocess.run([str(COLAB_EXE), *args_list], check=check, env=env)


def ensure_session(session_name: str, gpu_order: list[str]) -> str:
    res = subprocess.run([str(COLAB_EXE), "status", "-s", session_name], capture_output=True, text=True)
    out_txt = (res.stdout or "") + (res.stderr or "")
    if res.returncode == 0 and session_name in out_txt and "not found" not in out_txt.lower():
        print(f"[colab] Reusing active session '{session_name}'")
        return "existing"
    for gpu in gpu_order:
        print(f"[colab] Requesting Colab GPU: {gpu} ...")
        cmd = ["new", "-s", session_name, "--gpu", gpu] + ([] if gpu == "L4" else ["--high-mem"])
        r = run_colab(cmd, check=False)
        if r.returncode == 0:
            return gpu
    raise RuntimeError(f"Could not allocate any GPU from {gpu_order} on Colab right now.")


def main():
    ap = argparse.ArgumentParser(description="Generate talking digital human MP4 via Google Colab Pro+ GPU")
    ap.add_argument("--mode", choices=["photo", "video"], default="photo", help="'photo' (Sonic) or 'video' (LatentSync 1.6)")
    ap.add_argument("--image", type=str, default=str(DEFAULT_AVATAR_IMG), help="Portrait image for --mode photo")
    ap.add_argument("--video", type=str, default=None, help="Clean un-subtitled talking MP4 for --mode video")
    ap.add_argument("--audio", type=str, default=None, help="Existing WAV/MP3 path (optional if --text is given)")
    ap.add_argument("--text", type=str, default=None, help="Script text to synthesize with Carl's MiniMax cloned voice")
    ap.add_argument("--speed", type=float, default=1.08, help="MiniMax speech speed (default: 1.08)")
    ap.add_argument("--out", type=str, required=True, help="Local output MP4 path")
    ap.add_argument("--session", type=str, default="avatar", help="Colab CLI session name")
    ap.add_argument("--gpus", type=str, default="L4,A100,G4,T4", help="Comma-separated GPU fallback order (24GB L4 first)")
    ap.add_argument("--keep-session", action="store_true", help="Keep Colab VM alive after download for rapid batch runs")
    args = ap.parse_args()

    if not args.audio and not args.text:
        ap.error("Provide either --text (auto MiniMax cloned voice) or --audio <wav/mp3>.")
    if args.mode == "video" and not args.video:
        ap.error("--mode video requires --video <clean_talking_head.mp4>.")

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if args.audio:
            wav_path = Path(args.audio).resolve()
        else:
            wav_path = tmp_dir / "tts_voice.wav"
            print("[tts] Synthesizing MiniMax cloned voice...")
            synth_to_wav(args.text, wav_path, speed=args.speed)

        gpu_list = [g.strip() for g in args.gpus.split(",") if g.strip()]
        ensure_session(args.session, gpu_list)
        try:
            run_colab(["upload", "-s", args.session, str(wav_path), "/content/input_voice.wav"])
            if args.mode == "photo":
                run_colab(["upload", "-s", args.session, str(Path(args.image).resolve()), "/content/input_avatar.png"])
                job_py = tmp_dir / "job_sonic.py"
                job_py.write_text(REMOTE_SONIC_SCRIPT, encoding="utf-8")
            else:
                run_colab(["upload", "-s", args.session, str(Path(args.video).resolve()), "/content/input_video.mp4"])
                job_py = tmp_dir / "job_latentsync.py"
                job_py.write_text(REMOTE_LATENTSYNC_SCRIPT, encoding="utf-8")

            run_colab(["exec", "-s", args.session, "-f", str(job_py)])
            run_colab(["download", "-s", args.session, "/content/output_avatar.mp4", str(out_path)])
            print(f"[success] Digital human video saved to: {out_path}")
        finally:
            if not args.keep_session:
                print(f"[colab] Stopping session '{args.session}' to save compute units...")
                run_colab(["stop", "-s", args.session], check=False)


if __name__ == "__main__":
    main()
