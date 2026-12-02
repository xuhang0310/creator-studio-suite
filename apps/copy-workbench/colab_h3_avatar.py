"""
Quantized MiniMax-H3 (INT8 ConvRot + 8-Step Turbo + BlockSparseAttention) Digital Human CLI on Colab High-VRAM GPUs.

Generates cinema-grade 1080x1920 (or 1920x1080) talking-head + hand-gesture videos from a single portrait image
synchronized to your MiniMax TTS voice (configured via MINIMAX_VOICE_ID in .env).

Usage:
  python apps/copy-workbench/colab_h3_avatar.py --image host_study_16x9.png --text "大家好，欢迎来到今天的实战分享..." --out out_h3.mp4
  python apps/copy-workbench/colab_h3_avatar.py --image host_study_16x9.png --audio existing_10s.wav --text "对应台词文本" --out out_h3.mp4
"""
from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

WORKBENCH_DIR = Path(__file__).resolve().parent
DEFAULT_STUDY_IMG = Path(os.getenv("STUDY_IMAGE_PATH") or (WORKBENCH_DIR / "assets" / "host_study_16x9.png"))
COLAB_EXE = Path(
    os.getenv("COLAB_EXE")
    or shutil.which("colab")
    or str(Path.home() / ".local" / "bin" / ("colab.exe" if os.name == "nt" else "colab"))
)

sys.path.insert(0, str(WORKBENCH_DIR))
from minimax_tts import synth_to_wav  # noqa: E402


REMOTE_H3_TEMPLATE = r'''
import gc, os, shutil, subprocess, sys, threading, time
os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"

_done = threading.Event()
threading.Thread(target=lambda: [print(".", end="", flush=True) for _ in iter(lambda: _done.wait(10.0), True)], daemon=True).start()

def call_node(cls, *args, **kwargs):
    if hasattr(cls, "execute"):
        res = cls.execute(*args, **kwargs)
        return res.args if hasattr(res, "args") else res
    inst = cls()
    return getattr(inst, cls.FUNCTION)(*args, **kwargs)

def to_cpu_rec(o):
    import torch
    if isinstance(o, torch.Tensor): return o.detach().cpu()
    if isinstance(o, dict): return {k: to_cpu_rec(v) for k, v in o.items()}
    if isinstance(o, list): return [to_cpu_rec(v) for v in o]
    if isinstance(o, tuple): return tuple(to_cpu_rec(v) for v in o)
    return o

try:
    t0 = time.time()
    if not os.path.exists("/content/ComfyUI"):
        subprocess.run(["git", "clone", "--depth", "1", "https://github.com/comfyanonymous/ComfyUI.git", "/content/ComfyUI"], check=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "--progress-bar", "off", "-q", "-r", "/content/ComfyUI/requirements.txt"], check=True)

    from huggingface_hub import hf_hub_download
    models = [
        ("Comfy-Org/MiniMax-H3", "text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "/content/ComfyUI/models/text_encoders/qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"),
        ("Comfy-Org/MiniMax-H3", "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors", "/content/ComfyUI/models/diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors"),
        ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_video_vae_int8_convrot.safetensors", "/content/ComfyUI/models/vae/minimax_h3_video_vae_int8_convrot.safetensors"),
        ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_audio_vae_fp32.safetensors", "/content/ComfyUI/models/vae/minimax_h3_audio_vae_fp32.safetensors"),
        ("Comfy-Org/MiniMax-H3", "loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", "/content/ComfyUI/models/loras/minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"),
    ]
    for repo, rpath, dst in models:
        if not os.path.exists(dst):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            print(f"[dl] {os.path.basename(dst)} ...", flush=True)
            c = hf_hub_download(repo, rpath)
            shutil.move(os.path.realpath(c), dst)

    sys.path.insert(0, "/content/ComfyUI")
    os.chdir("/content/ComfyUI")
    import imageio, numpy as np, soundfile as sf, torch
    from PIL import Image
    import comfy.ldm.modules.attention, comfy.model_management, comfy.nested_tensor, comfy.utils, node_helpers, nodes
    from comfy_extras.nodes_custom_sampler import BasicGuider, BasicScheduler, KSamplerSelect, RandomNoise, SamplerCustomAdvanced
    from comfy_extras.nodes_minimax_h3 import EmptyMiniMaxH3LatentAV, MiniMaxH3AddGuide, MiniMaxH3SigmaShift, _resize
    from comfy_extras.nodes_model_advanced import ModelAttentionBackend
    from comfy_extras.nodes_sparse_attention import BlockSparseAttention

    comfy.utils.set_progress_bar_global_hook(lambda val, total, preview=None, **kw: print(f" [step {val}/{total}]", end="", flush=True))

    img_pil = Image.open("/content/input_frame.png").convert("RGB")
    first_frame = torch.from_numpy(np.array(img_pil).astype(np.float32) / 255.0).unsqueeze(0)
    wav_np, sr = sf.read("/content/input_voice.wav", dtype="float32", always_2d=True)
    dur_s = wav_np.shape[0] / float(sr)
    audio_dict = {"waveform": torch.from_numpy(wav_np.T).unsqueeze(0), "sample_rate": int(sr)}

    WIDTH, HEIGHT = __WIDTH__, __HEIGHT__
    raw_frames = max(124, min(362, int(round(dur_s * 24.0))))
    while raw_frames % 17 != 5:
        raw_frames += 1
    LENGTH = raw_frames

    SPOKEN_TEXT = __SPOKEN_TEXT_REPR__
    SCENE_DESC = __SCENE_DESC_REPR__
    PROMPT = (
        "For the target video, at 0.00 seconds into the target video, <Picture 1> (from [Shot 1]) is fully referenced.\n\n"
        f"integrated_multimodal_description: [Shot 1] {SCENE_DESC} "
        f"Speaking clearly with a steady, confident voice (S1), saying: <d>[Chinese] {SPOKEN_TEXT}</d> "
        "Crisp facial skin texture, natural hand gestures, and accurate lip and jaw articulation synchronized with every spoken syllable.\n\n"
        "overall_soundscape: Quiet treated home study room ambience with subtle natural movement sounds.\n\n"
        "non_diegetic_music: N/A"
    )

    img_resized = _resize(first_frame[:1], WIDTH, HEIGHT, "disabled")
    def to_plain_cpu(o):
        if isinstance(o, comfy.nested_tensor.NestedTensor):
            return comfy.nested_tensor.NestedTensor([to_plain_cpu(t) for t in o.tensors])
        if isinstance(o, torch.Tensor): return o.detach().cpu()
        if isinstance(o, dict): return {k: to_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list): return [to_plain_cpu(v) for v in o]
        if isinstance(o, tuple): return tuple(to_plain_cpu(v) for v in o)
        return o

    clip = call_node(nodes.CLIPLoader, "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors", "minimax")[0]
    positive = to_plain_cpu(clip.encode_from_tokens_scheduled(clip.tokenize(PROMPT, images=[img_resized])))
    if hasattr(clip, "cond_stage_model"): clip.cond_stage_model.to("cpu")
    del clip; comfy.model_management.unload_all_models(); gc.collect(); torch.cuda.empty_cache()

    latent = EmptyMiniMaxH3LatentAV.execute(width=WIDTH, height=HEIGHT, length=LENGTH).args[0]
    video_vae = call_node(nodes.VAELoader, "minimax_h3_video_vae_int8_convrot.safetensors")[0]
    kf_lat = video_vae.encode(img_resized).detach().cpu()
    if hasattr(video_vae, "first_stage_model"): video_vae.first_stage_model.to("cpu")
    del video_vae; comfy.model_management.unload_all_models(); gc.collect(); torch.cuda.empty_cache()

    positive = node_helpers.conditioning_set_values(positive, {"minimax_keyframes": [{"resolved_frame_index": 0, "latent": kf_lat}]})
    audio_vae = call_node(nodes.VAELoader, "minimax_h3_audio_vae_fp32.safetensors")[0]
    if dur_s > 9.8:
        cpu_dev = torch.device("cpu")
        audio_vae.load_device = cpu_dev
        audio_vae.offload_device = cpu_dev
        if hasattr(audio_vae, "patcher"):
            audio_vae.patcher.load_device = cpu_dev
            audio_vae.patcher.offload_device = cpu_dev
        if hasattr(audio_vae, "first_stage_model"):
            audio_vae.first_stage_model.to(cpu_dev)
    (positive,) = MiniMaxH3AddGuide.execute(positive=positive, latent=latent, frame_idx=0, audio_vae=audio_vae, audio=audio_dict).args
    positive = to_plain_cpu(positive)
    if hasattr(audio_vae, "first_stage_model"): audio_vae.first_stage_model.to("cpu")
    del audio_vae; comfy.model_management.unload_all_models(); gc.collect(); torch.cuda.empty_cache()

    model = call_node(nodes.UNETLoader, "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "default")[0]
    model = call_node(nodes.LoraLoaderModelOnly, model, "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors", 1.0)[0]
    model = MiniMaxH3SigmaShift.execute(model=model, shift_video=12.0, shift_audio=3.0).args[0]
    if comfy.ldm.modules.attention.COMFY_KITCHEN_INT8_ATTENTION_IS_AVAILABLE:
        model = ModelAttentionBackend.execute(model=model, attention="comfy kitchen attention").args[0]
    model = BlockSparseAttention.execute(
        model=model, selection={"selection": "sol-attn", "tau": 1.3, "topk_ratio": 0.2},
        start_percent=0.0, end_percent=1.0, dense_blocks="", min_tokens=12288, extra_tokens=256,
        sink_conditioning="exact_kv_and_rows", verbose=False,
    ).args[0]

    guider = BasicGuider.execute(model=model, conditioning=positive).args[0]
    sampler = KSamplerSelect.execute(sampler_name="euler").args[0]
    sigmas = BasicScheduler.execute(model=model, scheduler="simple", steps=8, denoise=1.0).args[0]
    noise = RandomNoise.execute(noise_seed=42).args[0]
    _, denoised = SamplerCustomAdvanced.execute(noise=noise, guider=guider, sampler=sampler, sigmas=sigmas, latent_image=latent).args
    vid_lat = denoised["samples"].tensors[0].detach().cpu()
    del model, guider, denoised, positive, latent; comfy.model_management.unload_all_models(); gc.collect(); torch.cuda.empty_cache()

    video_vae = call_node(nodes.VAELoader, "minimax_h3_video_vae_int8_convrot.safetensors")[0]
    with torch.inference_mode():
        frames = call_node(nodes.VAEDecode, video_vae, {"samples": vid_lat})[0]
    frames_u8 = (frames.clamp(0.0, 1.0) * 255.0).to(torch.uint8).cpu().numpy()
    raw_mp4 = "/content/h3_silent.mp4"
    with imageio.get_writer(raw_mp4, fps=24, codec="libx264", macro_block_size=None, ffmpeg_params=["-crf", "15", "-pix_fmt", "yuv420p"], ffmpeg_log_level="error") as w:
        for fr in frames_u8: w.append_data(fr)

    out_scale = "1440:1920" if (WIDTH == 864 and HEIGHT == 1152) else ("1080:1920" if HEIGHT > WIDTH else "1920:1080")
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-i", raw_mp4, "-i", "/content/input_voice.wav",
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", f"scale={out_scale}:flags=lanczos,unsharp=3:3:0.25:3:3:0.0",
        "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", "-movflags", "+faststart",
        "/content/output_h3.mp4"
    ], check=True)
    print(f"\n[DONE] Generated /content/output_h3.mp4 in {time.time()-t0:.1f}s", flush=True)
finally:
    _done.set()
'''


def run_colab(args_list: list[str], check: bool = True, timeout: int | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["COLAB_CLI_RETRY_BACKOFF"] = "1"
    return subprocess.run([str(COLAB_EXE), *args_list], check=check, env=env, timeout=timeout)


def main():
    ap = argparse.ArgumentParser(description="Generate cinema-grade talking video via Quantized MiniMax-H3 on Colab 24GB L4")
    ap.add_argument("--image", type=str, default=str(DEFAULT_STUDY_IMG), help="Starting portrait image (default: assets/host_study_16x9.png)")
    ap.add_argument("--audio", type=str, default=None, help="Optional pre-generated WAV/MP3 (4-15s)")
    ap.add_argument("--text", type=str, required=True, help="Spoken Chinese transcript (auto-synthesizes MiniMax voice if --audio omitted)")
    ap.add_argument("--scene", type=str, default="Realistic cinematic medium close-up in a cozy modern home computer study room, anchored from <Picture 1>. A young Chinese male tech creator in a dark brown polo shirt sits at a wooden desk with printed script pages and a desktop microphone, gesturing naturally with one hand while looking warmly into the camera lens.", help="English scene & action description")
    ap.add_argument("--aspect", choices=["9:16", "3:4", "16:9"], default="16:9")
    ap.add_argument("--speed", type=float, default=1.12)
    ap.add_argument("--out", type=str, required=True)
    ap.add_argument("--session", type=str, default="h3highvram")
    ap.add_argument("--gpus", type=str, default="H100,A100")
    ap.add_argument("--keep-session", action="store_true")
    args = ap.parse_args()

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = {"9:16": (768, 1344), "3:4": (864, 1152), "16:9": (1344, 768)}[args.aspect]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        if args.audio:
            wav_path = Path(args.audio).resolve()
        else:
            wav_path = tmp_dir / "voice.wav"
            synth_to_wav(args.text, wav_path, speed=args.speed)

        res = subprocess.run([str(COLAB_EXE), "status", "-s", args.session], capture_output=True, text=True)
        out_txt = (res.stdout or "") + (res.stderr or "")
        if res.returncode != 0 or "not found" in out_txt.lower() or args.session not in out_txt:
            allocated = False
            for gpu in [g.strip() for g in args.gpus.split(",") if g.strip()]:
                print(f"[colab] Requesting GPU: {gpu} ...", flush=True)
                extra = [] if gpu == "L4" else ["--high-mem"]
                try:
                    r = run_colab(["new", "-s", args.session, "--gpu", gpu, *extra], check=False, timeout=40)
                    if r.returncode == 0:
                        allocated = True
                        break
                except subprocess.TimeoutExpired:
                    print(f"[colab] {gpu} busy (>40s), trying next accelerator...", flush=True)
            if not allocated:
                raise RuntimeError(f"Could not allocate any GPU from {args.gpus}")

        try:
            run_colab(["upload", "-s", args.session, str(Path(args.image).resolve()), "/content/input_frame.png"])
            run_colab(["upload", "-s", args.session, str(wav_path), "/content/input_voice.wav"])
            script = (
                REMOTE_H3_TEMPLATE
                .replace("__WIDTH__", str(w))
                .replace("__HEIGHT__", str(h))
                .replace("__SPOKEN_TEXT_REPR__", repr(args.text))
                .replace("__SCENE_DESC_REPR__", repr(args.scene))
            )
            job_py = tmp_dir / "job_h3.py"
            job_py.write_bytes(script.encode("utf-8"))
            run_colab(["exec", "-s", args.session, "-f", str(job_py)])
            run_colab(["download", "-s", args.session, "/content/output_h3.mp4", str(out_path)])
            print(f"[success] Saved MiniMax-H3 video to: {out_path}")
        finally:
            if not args.keep_session:
                run_colab(["stop", "-s", args.session], check=False)


if __name__ == "__main__":
    main()
