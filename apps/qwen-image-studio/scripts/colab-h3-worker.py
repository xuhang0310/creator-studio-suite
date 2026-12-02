#!/usr/bin/env python3
"""
Colab MiniMax-H3 High-Clarity Batch Worker for qwen-image-gallery.

Commands:
  python -u /content/colab_h3_worker.py bootstrap [--include-ref2va] [--quality hd|fast|cinema_bf16]
  python -u /content/colab_h3_worker.py run /content/batch_<id>.zip

Clarity Recipe (aligned with Watermelon Stall Golden Pipeline & Official ComfyUI Blueprint):
- FULL FP16 Video VAE (`minimax_h3_video_vae_fp16.safetensors`, never blurry INT8 VAE).
- FULL Dense Attention (zero BlockSparseAttention token dropping, zero INT8 attention loss).
- Official `res_multistep` sampler + `MiniMaxH3SigmaShift(shift_video=12.0, shift_audio=3.0)`.
- Three quality recipes:
    * `hd` (default, >=40GB GPUs): quantized DiT + NO blurry 4-step LoRA + 14 steps `res_multistep`.
    * `cinema_bf16` (>=80GB / G4 102GB): 100% unpruned BF16 TE & DiT + 20 steps `res_multistep`.
    * `fast` (>=40GB GPUs): 8-step FL2VA Turbo / 8-step Ref2VA `res_multistep` + FP16 VAE.
- Single-pass raw-frame pipe to ffmpeg (`lanczos` + subtle `unsharp=3:3:0.25` + `crf=14`), zero double compression.
- Streams structured `@@H3_EVENT {...}` JSON lines to stdout for live UI progress.
"""
from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import zipfile

os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"
os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"

HF_REPO = "Comfy-Org/MiniMax-H3"
COMFY_DIR = "/content/ComfyUI"

# Official Full-Precision VAEs (always used for crisp pixel decoding & clean audio)
VVAE_FILE = "minimax_h3_video_vae_fp16.safetensors"
AVAE_FILE = "minimax_h3_audio_vae_fp32.safetensors"

# Quantized Stack (fits 40GB A100 / 80GB / 102GB G4)
TE_QUANT = "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"
FL2VA_DIT_QUANT = "minimax_h3_fl2va_pruned_int8_convrot.safetensors"
REF2VA_DIT_QUANT = "minimax_h3_ref2va_pruned_int8_convrot.safetensors"
FL2VA_LORA = "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"

# Full Unpruned BF16 Cinema Stack (Watermelon Stall exact weights; requires >= 75GB VRAM)
TE_BF16 = "qwen3vl_32b_minimax_h3_bf16.safetensors"
FL2VA_DIT_BF16 = "minimax_h3_fl2va_bf16.safetensors"
REF2VA_DIT_BF16 = "minimax_h3_ref2va_bf16.safetensors"

MODEL_EXPECTED_GB = {
    TE_QUANT: 15.7,
    TE_BF16: 51.5,
    VVAE_FILE: 5.21,
    AVAE_FILE: 0.58,
    FL2VA_DIT_QUANT: 21.0,
    REF2VA_DIT_QUANT: 21.0,
    FL2VA_DIT_BF16: 66.3,
    REF2VA_DIT_BF16: 66.3,
    FL2VA_LORA: 1.96,
}


def emit(event_type: str, **payload):
    msg = {"type": event_type, **payload}
    print("@@H3_EVENT " + json.dumps(msg, ensure_ascii=False), flush=True)


def _dir_bytes(path: str) -> int:
    total = 0
    if not os.path.exists(path):
        return 0
    for root, _dirs, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


def _clean_hf_cache():
    for sub in ("hub", "xet"):
        p = os.path.expanduser(f"~/.cache/huggingface/{sub}")
        if os.path.exists(p):
            shutil.rmtree(p, ignore_errors=True)


def _free_disk_gb() -> float:
    target = "/content" if os.path.exists("/content") else "/"
    return shutil.disk_usage(target).free / 1e9


def ensure_disk_headroom(needed_gb: float, keep_files: set[str] | None = None):
    _clean_hf_cache()
    if _free_disk_gb() >= needed_gb + 10.0:
        return
    keep = keep_files or set()
    # Evict large cached models not required for the upcoming step if disk is tight
    candidates = []
    for subdir in ("diffusion_models", "text_encoders", "loras", "vae"):
        d = os.path.join(COMFY_DIR, "models", subdir)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".safetensors") or fn in keep:
                continue
            fp = os.path.join(d, fn)
            try:
                candidates.append((os.path.getsize(fp), fp, fn))
            except OSError:
                pass
    candidates.sort(reverse=True)
    for sz, fp, fn in candidates:
        if _free_disk_gb() >= needed_gb + 10.0:
            break
        try:
            os.remove(fp)
            print(f"[disk] Evicted unused weight {fn} ({sz/1e9:.1f} GB) to free space", flush=True)
        except OSError:
            pass


def ensure_model(
    rpath: str,
    subdir: str,
    filename: str,
    index: int = 1,
    total: int = 4,
    keep_files: set[str] | None = None,
):
    dst = os.path.join(COMFY_DIR, "models", subdir, filename)
    expected_gb = MODEL_EXPECTED_GB.get(filename, 5.0)
    if os.path.exists(dst):
        sz_gb = round(os.path.getsize(dst) / 1e9, 2)
        emit(
            "download_progress",
            file=filename,
            index=index,
            total=total,
            doneGb=sz_gb,
            totalGb=sz_gb,
            percent=100,
            cached=True,
        )
        return dst
    from huggingface_hub import hf_hub_download

    os.makedirs(os.path.dirname(dst), exist_ok=True)
    ensure_disk_headroom(expected_gb, keep_files=(keep_files or set()) | {filename})
    emit(
        "download_progress",
        file=filename,
        index=index,
        total=total,
        doneGb=0.0,
        totalGb=expected_gb,
        percent=0,
        cached=False,
    )
    print(f"[dl {index}/{total}] {filename} (~{expected_gb:.1f} GB) ...", flush=True)
    t0 = time.time()
    hf_cache = os.path.expanduser("~/.cache/huggingface")
    base_bytes = _dir_bytes(hf_cache)
    stop_evt = threading.Event()

    def monitor():
        while not stop_evt.wait(2.0):
            cur = max(0, _dir_bytes(hf_cache) - base_bytes)
            done_gb = round(cur / 1e9, 2)
            pct = min(99, int((done_gb / max(0.1, expected_gb)) * 100))
            emit(
                "download_progress",
                file=filename,
                index=index,
                total=total,
                doneGb=done_gb,
                totalGb=expected_gb,
                percent=pct,
                cached=False,
            )

    mon_thread = threading.Thread(target=monitor, daemon=True)
    mon_thread.start()
    try:
        cached = hf_hub_download(HF_REPO, rpath)
    finally:
        stop_evt.set()
        mon_thread.join(timeout=1.0)
    shutil.move(os.path.realpath(cached), dst)
    _clean_hf_cache()
    sz_gb = round(os.path.getsize(dst) / 1e9, 2)
    emit(
        "download_progress",
        file=filename,
        index=index,
        total=total,
        doneGb=sz_gb,
        totalGb=sz_gb,
        percent=100,
        cached=False,
    )
    print(f"[dl {index}/{total}] ready {filename} ({sz_gb:.2f} GB) in {time.time()-t0:.1f}s", flush=True)
    return dst


def resolve_effective_quality(requested: str) -> str:
    q = requested if requested in ("hd", "fast", "cinema_bf16") else "hd"
    if q == "cinema_bf16":
        try:
            import torch
            vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
            if vram_gb < 75.0:
                print(
                    f"[quality] GPU VRAM {vram_gb:.1f} GB < 75 GB, auto-switching cinema_bf16 -> hd",
                    flush=True,
                )
                return "hd"
        except Exception:
            return "hd"
    return q


def cmd_bootstrap(include_ref2va: bool = False, quality_mode: str = "hd"):
    import torch

    total_vram_gb = torch.cuda.get_device_properties(0).total_memory / 1e9
    gpu_name = torch.cuda.get_device_name(0)
    cc = torch.cuda.get_device_capability(0)
    emit("gpu", gpuName=gpu_name, vramGb=round(total_vram_gb, 2), cc=f"sm_{cc[0]}{cc[1]}")
    print(f"[gpu] {gpu_name} | Total VRAM: {total_vram_gb:.2f} GB | CC: sm_{cc[0]}{cc[1]}", flush=True)
    if total_vram_gb < 35.0:
        raise RuntimeError(f"GPU {gpu_name} only has {total_vram_gb:.1f} GB VRAM (< 40 GB minimum)")

    if not os.path.exists(COMFY_DIR):
        emit("bootstrap_step", message="正在克隆 ComfyUI 并安装依赖…", percent=8)
        subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/comfyanonymous/ComfyUI.git", COMFY_DIR],
            check=True,
        )
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--progress-bar", "off", "-q", "-r", f"{COMFY_DIR}/requirements.txt"],
            check=True,
        )

    eff_quality = resolve_effective_quality(quality_mode)
    if eff_quality == "cinema_bf16":
        models = [
            (f"vae/{VVAE_FILE}", "vae", VVAE_FILE),
            (f"vae/{AVAE_FILE}", "vae", AVAE_FILE),
            (f"text_encoders/{TE_BF16}", "text_encoders", TE_BF16),
            (f"diffusion_models/{FL2VA_DIT_BF16}", "diffusion_models", FL2VA_DIT_BF16),
        ]
        if include_ref2va and _free_disk_gb() > 140.0:
            models.append((f"diffusion_models/{REF2VA_DIT_BF16}", "diffusion_models", REF2VA_DIT_BF16))
        label = "电影满血 BF16"
    else:
        models = [
            (f"text_encoders/{TE_QUANT}", "text_encoders", TE_QUANT),
            (f"vae/{VVAE_FILE}", "vae", VVAE_FILE),
            (f"vae/{AVAE_FILE}", "vae", AVAE_FILE),
            (f"diffusion_models/{FL2VA_DIT_QUANT}", "diffusion_models", FL2VA_DIT_QUANT),
        ]
        if eff_quality == "fast":
            models.append((f"loras/{FL2VA_LORA}", "loras", FL2VA_LORA))
        if include_ref2va:
            models.append((f"diffusion_models/{REF2VA_DIT_QUANT}", "diffusion_models", REF2VA_DIT_QUANT))
        label = "高清标准版 (FP16 VAE + 全注意力)" if eff_quality == "hd" else "极速试镜版 (FP16 VAE)"

    keep = {fname for _, _, fname in models}
    emit(
        "bootstrap_step",
        message=f"正在部署 MiniMax-H3 {label}（共 {len(models)} 个核心文件）…",
        percent=15,
    )
    for i, (rpath, subdir, fname) in enumerate(models, 1):
        ensure_model(rpath, subdir, fname, index=i, total=len(models), keep_files=keep)
    emit("bootstrap_done", includeRef2va=include_ref2va, qualityMode=eff_quality)
    print(f"[bootstrap] Ready for MiniMax-H3 ({eff_quality}) batch video generation!", flush=True)


def run_stage_1(work_dir: str, jobs: list[dict], quality_mode: str):
    sys.path.insert(0, COMFY_DIR)
    os.chdir(COMFY_DIR)
    import numpy as np
    import torch
    from PIL import Image
    import comfy.model_management
    import comfy.nested_tensor
    import node_helpers
    import nodes
    from comfy_extras.nodes_minimax_h3 import _resize

    def call_node(cls, *args, **kwargs):
        if hasattr(cls, "execute"):
            res = cls.execute(*args, **kwargs)
            return res.args if hasattr(res, "args") else res
        inst = cls()
        return getattr(inst, cls.FUNCTION)(*args, **kwargs)

    def to_plain_cpu(o):
        if isinstance(o, comfy.nested_tensor.NestedTensor):
            return {"__nested_tensor__": [to_plain_cpu(t) for t in o.tensors]}
        if isinstance(o, torch.Tensor):
            return o.detach().cpu()
        if isinstance(o, dict):
            return {k: to_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list):
            return [to_plain_cpu(v) for v in o]
        if isinstance(o, tuple):
            return {"__tuple__": [to_plain_cpu(v) for v in o]}
        return o

    def from_plain_cpu(o):
        if isinstance(o, dict):
            if "__nested_tensor__" in o:
                return comfy.nested_tensor.NestedTensor([from_plain_cpu(x) for x in o["__nested_tensor__"]])
            if "__tuple__" in o:
                return tuple(from_plain_cpu(x) for x in o["__tuple__"])
            return {k: from_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list):
            return [from_plain_cpu(v) for v in o]
        return o

    def load_img_tensor(img_path: str):
        pil = Image.open(img_path).convert("RGB")
        return torch.from_numpy(np.array(pil).astype(np.float32) / 255.0).unsqueeze(0)

    te_file = TE_BF16 if quality_mode == "cinema_bf16" else TE_QUANT
    encoded_text = {}
    resized_refs = {}

    with torch.inference_mode():
        clip_model = call_node(nodes.CLIPLoader, te_file, "minimax")[0]
        for job in jobs:
            jid = job["id"]
            emit("stage", jobId=jid, stage="preparing")
            w, h = int(job["renderWidth"]), int(job["renderHeight"])
            mode = job.get("mode", "fl2va")
            img_files = [os.path.join(work_dir, p) for p in (job.get("images") or [])]

            if mode == "ref2va" and img_files:
                ref_items = []
                ref_tensors = []
                for p in img_files:
                    t_img = load_img_tensor(p)
                    ih, iw = t_img.shape[1], t_img.shape[2]
                    # Official ComfyUI MiniMaxH3ReferenceToVideo area-preserving scaling (3.3x sharper than box-inside!)
                    scale = min(1.0, ((w * h) / max(1, iw * ih)) ** 0.5)
                    tw = max(32, round(iw * scale / 32) * 32)
                    th = max(32, round(ih * scale / 32) * 32)
                    r_img = _resize(t_img[:1], tw, th, "disabled")
                    ref_items.append({"type": "image", "data": r_img})
                    ref_tensors.append((r_img, th, tw))
                    print(f"  [ref2va] {os.path.basename(p)} {iw}x{ih} -> {tw}x{th}", flush=True)
                tokens = clip_model.tokenize(job["prompt"], minimax_ref_items=ref_items)
                raw_pos = clip_model.encode_from_tokens_scheduled(tokens)
                encoded_text[jid] = to_plain_cpu(raw_pos)
                resized_refs[jid] = ("ref2va", ref_tensors)
            elif img_files:
                t_img = load_img_tensor(img_files[0])
                # Aspect-preserving center cover crop prevents squishing portrait images in 16:9 canvas
                first_img = _resize(t_img[:1], w, h, "center")
                tokens = clip_model.tokenize(job["prompt"], images=[first_img])
                raw_pos = clip_model.encode_from_tokens_scheduled(tokens)
                encoded_text[jid] = to_plain_cpu(raw_pos)
                resized_refs[jid] = ("fl2va", first_img)
            else:
                tokens = clip_model.tokenize(job["prompt"], images=[])
                raw_pos = clip_model.encode_from_tokens_scheduled(tokens)
                encoded_text[jid] = to_plain_cpu(raw_pos)
                resized_refs[jid] = ("t2va", None)
        del clip_model
        comfy.model_management.unload_all_models()
        comfy.model_management.soft_empty_cache()
        gc.collect()
        torch.cuda.empty_cache()

        has_any_img = any(v[1] is not None for v in resized_refs.values())
        video_vae = call_node(nodes.VAELoader, VVAE_FILE)[0] if has_any_img else None
        for job in jobs:
            jid = job["id"]
            kind, payload = resized_refs[jid]
            pos = from_plain_cpu(encoded_text[jid])
            if kind == "ref2va" and payload and video_vae is not None:
                ref_blocks = []
                for r_img, th, tw in payload:
                    z = video_vae.encode(r_img).detach().cpu()
                    ref_blocks.append({"kind": "image", "latent_h": th // 16, "latent_w": tw // 16, "latent": z})
                pos = node_helpers.conditioning_set_values(pos, {"minimax_refs": ref_blocks})
            elif kind == "fl2va" and payload is not None and video_vae is not None:
                kf_lat = video_vae.encode(payload).detach().cpu()
                pos = node_helpers.conditioning_set_values(
                    pos,
                    {"minimax_keyframes": [{"resolved_frame_index": 0, "latent": kf_lat}]},
                )
            torch.save(to_plain_cpu(pos), os.path.join(work_dir, f"cond_{jid}.pt"))
        if video_vae is not None:
            del video_vae
            comfy.model_management.unload_all_models()
            comfy.model_management.soft_empty_cache()
            gc.collect()
            torch.cuda.empty_cache()


def run_stage_2(work_dir: str, jobs: list[dict], quality_mode: str):
    sys.path.insert(0, COMFY_DIR)
    os.chdir(COMFY_DIR)
    import torch
    import comfy.model_management
    import comfy.nested_tensor
    import comfy.utils
    import nodes
    from comfy_extras.nodes_custom_sampler import (
        BasicGuider,
        BasicScheduler,
        KSamplerSelect,
        RandomNoise,
        SamplerCustomAdvanced,
    )
    from comfy_extras.nodes_minimax_h3 import EmptyMiniMaxH3LatentAV, MiniMaxH3SigmaShift

    current_job = [None]

    def on_progress(val, total, preview=None, **kw):
        if current_job[0]:
            emit("step", jobId=current_job[0], step=int(val), total=int(total))

    comfy.utils.set_progress_bar_global_hook(on_progress)

    def call_node(cls, *args, **kwargs):
        if hasattr(cls, "execute"):
            res = cls.execute(*args, **kwargs)
            return res.args if hasattr(res, "args") else res
        inst = cls()
        return getattr(inst, cls.FUNCTION)(*args, **kwargs)

    def to_plain_cpu(o):
        if isinstance(o, comfy.nested_tensor.NestedTensor):
            return {"__nested_tensor__": [to_plain_cpu(t) for t in o.tensors]}
        if isinstance(o, torch.Tensor):
            return o.detach().cpu()
        if isinstance(o, dict):
            return {k: to_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list):
            return [to_plain_cpu(v) for v in o]
        if isinstance(o, tuple):
            return {"__tuple__": [to_plain_cpu(v) for v in o]}
        return o

    def from_plain_cpu(o):
        if isinstance(o, dict):
            if "__nested_tensor__" in o:
                return comfy.nested_tensor.NestedTensor([from_plain_cpu(x) for x in o["__nested_tensor__"]])
            if "__tuple__" in o:
                return tuple(from_plain_cpu(x) for x in o["__tuple__"])
            return {k: from_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list):
            return [from_plain_cpu(v) for v in o]
        return o

    fl2va_jobs = [j for j in jobs if j.get("mode", "fl2va") != "ref2va"]
    ref2va_jobs = [j for j in jobs if j.get("mode", "fl2va") == "ref2va"]

    def run_group(group_jobs: list[dict], dit_file: str, lora_file: str | None, default_steps: int):
        if not group_jobs:
            return
        with torch.inference_mode():
            print(
                f"[stage2] Loading {dit_file} | LoRA={lora_file or 'NONE'} | Full Dense Attention | res_multistep ({default_steps} steps)",
                flush=True,
            )
            model = call_node(nodes.UNETLoader, dit_file, "default")[0]
            if lora_file:
                model = call_node(nodes.LoraLoaderModelOnly, model, lora_file, 1.0)[0]
            model = MiniMaxH3SigmaShift.execute(model=model, shift_video=12.0, shift_audio=3.0).args[0]
            # Official ComfyUI blueprint & Watermelon Stall recipe: Full Dense Attention + res_multistep
            sampler = KSamplerSelect.execute(sampler_name="res_multistep").args[0]

            for job in group_jobs:
                jid = job["id"]
                steps = int(job.get("steps") or default_steps)
                current_job[0] = jid
                emit("stage", jobId=jid, stage="sampling")
                pos = from_plain_cpu(
                    torch.load(os.path.join(work_dir, f"cond_{jid}.pt"), map_location="cpu", weights_only=False)
                )
                sigmas = BasicScheduler.execute(model=model, scheduler="simple", steps=steps, denoise=1.0).args[0]
                guider = BasicGuider.execute(model=model, conditioning=pos).args[0]
                lat = EmptyMiniMaxH3LatentAV.execute(
                    width=int(job["renderWidth"]),
                    height=int(job["renderHeight"]),
                    length=int(job["frames"]),
                ).args[0]
                noise = RandomNoise.execute(noise_seed=int(job["seed"])).args[0]
                _, denoised = SamplerCustomAdvanced.execute(
                    noise=noise, guider=guider, sampler=sampler, sigmas=sigmas, latent_image=lat
                ).args
                vid_lat = {"samples": denoised["samples"].tensors[0]}
                aud_lat = {"samples": denoised["samples"].tensors[1]}
                torch.save(
                    {"vid": to_plain_cpu(vid_lat), "aud": to_plain_cpu(aud_lat)},
                    os.path.join(work_dir, f"lat_{jid}.pt"),
                )
                del pos, guider, lat, denoised, vid_lat, aud_lat
                comfy.model_management.soft_empty_cache()
                gc.collect()
                torch.cuda.empty_cache()

            current_job[0] = None
            del model
            comfy.model_management.unload_all_models()
            comfy.model_management.soft_empty_cache()
            gc.collect()
            torch.cuda.empty_cache()

    if quality_mode == "cinema_bf16":
        run_group(fl2va_jobs, FL2VA_DIT_BF16, None, 20)
        run_group(ref2va_jobs, REF2VA_DIT_BF16, None, 20)
    elif quality_mode == "fast":
        run_group(fl2va_jobs, FL2VA_DIT_QUANT, FL2VA_LORA, 8)
        run_group(ref2va_jobs, REF2VA_DIT_QUANT, None, 8)
    else:
        # "hd" default: quantized DiT without blurry 4-step LoRA, 14 steps res_multistep, Full Dense Attention
        run_group(fl2va_jobs, FL2VA_DIT_QUANT, None, 14)
        run_group(ref2va_jobs, REF2VA_DIT_QUANT, None, 14)


def run_stage_3(work_dir: str, jobs: list[dict]):
    sys.path.insert(0, COMFY_DIR)
    os.chdir(COMFY_DIR)
    import numpy as np
    import soundfile as sf
    import torch
    import comfy.model_management
    import comfy.nested_tensor
    import nodes
    from comfy_extras.nodes_audio import VAEDecodeAudio

    def call_node(cls, *args, **kwargs):
        if hasattr(cls, "execute"):
            res = cls.execute(*args, **kwargs)
            return res.args if hasattr(res, "args") else res
        inst = cls()
        return getattr(inst, cls.FUNCTION)(*args, **kwargs)

    def from_plain_cpu(o):
        if isinstance(o, dict):
            if "__nested_tensor__" in o:
                return comfy.nested_tensor.NestedTensor([from_plain_cpu(x) for x in o["__nested_tensor__"]])
            if "__tuple__" in o:
                return tuple(from_plain_cpu(x) for x in o["__tuple__"])
            return {k: from_plain_cpu(v) for k, v in o.items()}
        if isinstance(o, list):
            return [from_plain_cpu(v) for v in o]
        return o

    with torch.inference_mode():
        # Decode Audio VAE first (tiny 578MB) so Video VAE can pipe straight into ONE single lossless-input ffmpeg pass!
        audio_vae = call_node(nodes.VAELoader, AVAE_FILE)[0]
        wav_paths = {}
        for job in jobs:
            jid = job["id"]
            d = torch.load(os.path.join(work_dir, f"lat_{jid}.pt"), map_location="cpu", weights_only=False)
            aud_lat = from_plain_cpu(d["aud"])
            aud_out = call_node(VAEDecodeAudio, samples=aud_lat, vae=audio_vae)[0]
            wf = aud_out["waveform"]
            sr = int(aud_out["sample_rate"])
            wf_np = wf[0].detach().cpu().float().numpy()
            if wf_np.ndim == 2:
                wf_np = wf_np.T
            peak = float(np.max(np.abs(wf_np))) + 1e-6
            if peak > 0.96:
                wf_np = wf_np * (0.94 / peak)
            wav_p = os.path.join(work_dir, f"aud_{jid}.wav")
            sf.write(wav_p, wf_np, sr, subtype="PCM_16")
            wav_paths[jid] = wav_p
            del aud_lat, aud_out, wf, wf_np, d
        del audio_vae
        comfy.model_management.unload_all_models()
        comfy.model_management.soft_empty_cache()
        gc.collect()
        torch.cuda.empty_cache()

        # Decode with FULL FP16 Video VAE and pipe raw RGB24 frames directly to single-pass ffmpeg (zero double compression!)
        video_vae = call_node(nodes.VAELoader, VVAE_FILE)[0]
        for job in jobs:
            jid = job["id"]
            emit("stage", jobId=jid, stage="decoding")
            d = torch.load(os.path.join(work_dir, f"lat_{jid}.pt"), map_location="cpu", weights_only=False)
            vid_lat = from_plain_cpu(d["vid"])
            try:
                frames = call_node(nodes.VAEDecode, video_vae, vid_lat)[0]
            except torch.cuda.OutOfMemoryError:
                gc.collect()
                torch.cuda.empty_cache()
                frames = nodes.VAEDecodeTiled().decode(
                    video_vae, vid_lat, 512, overlap=64, temporal_size=64, temporal_overlap=8
                )[0]

            emit("stage", jobId=jid, stage="encoding")
            src_h, src_w = int(frames.shape[1]), int(frames.shape[2])
            fw = int(job["finalWidth"])
            fh = int(job["finalHeight"])
            out_mp4 = f"/content/out_{jid}.mp4"
            ff = subprocess.Popen(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{src_w}x{src_h}", "-r", "24", "-i", "pipe:0",
                    "-i", wav_paths[jid],
                    "-map", "0:v:0", "-map", "1:a:0",
                    "-vf", f"scale={fw}:{fh}:force_original_aspect_ratio=increase:flags=lanczos,crop={fw}:{fh},unsharp=3:3:0.25:3:3:0.0",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
                    "-shortest", "-movflags", "+faststart",
                    out_mp4,
                ],
                stdin=subprocess.PIPE,
            )
            assert ff.stdin is not None
            try:
                for fi in range(frames.shape[0]):
                    rgb = (frames[fi].clamp(0.0, 1.0) * 255.0).to(torch.uint8).cpu().numpy()
                    ff.stdin.write(rgb.tobytes())
            finally:
                ff.stdin.close()
            rc = ff.wait()
            if rc != 0:
                raise RuntimeError(f"ffmpeg single-pass encode failed with code {rc}")
            emit("decoded", jobId=jid, remotePath=out_mp4, bytes=os.path.getsize(out_mp4))
            del frames, vid_lat, d
            comfy.model_management.soft_empty_cache()
            gc.collect()
            torch.cuda.empty_cache()
        del video_vae
        comfy.model_management.unload_all_models()
        comfy.model_management.soft_empty_cache()
        gc.collect()
        torch.cuda.empty_cache()


def cmd_run(zip_path: str):
    work_dir = f"/content/batch_work_{int(time.time())}"
    os.makedirs(work_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(work_dir)
    if os.path.exists(zip_path):
        os.remove(zip_path)

    spec_path = os.path.join(work_dir, "batch_spec.json")
    with open(spec_path, "r", encoding="utf-8") as f:
        spec = json.load(f)
    jobs = spec.get("jobs") or []
    if not jobs:
        emit("batch_done", count=0)
        return

    quality_mode = resolve_effective_quality(spec.get("qualityMode") or "hd")
    need_fl2va = any(j.get("mode", "fl2va") != "ref2va" for j in jobs)
    need_ref2va = any(j.get("mode", "fl2va") == "ref2va" for j in jobs)

    # Ensure required models for Stage 1 (TE + FP16 Video VAE)
    te_file = TE_BF16 if quality_mode == "cinema_bf16" else TE_QUANT
    s1_keep = {te_file, VVAE_FILE, AVAE_FILE}
    ensure_model(f"text_encoders/{te_file}", "text_encoders", te_file, index=1, total=2, keep_files=s1_keep)
    ensure_model(f"vae/{VVAE_FILE}", "vae", VVAE_FILE, index=2, total=2, keep_files=s1_keep)

    def run_sub(stg: str):
        p = subprocess.Popen(
            [sys.executable, "-u", __file__, stg, work_dir, quality_mode],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        for line in p.stdout:
            print(line, end="", flush=True)
        rc = p.wait()
        if rc != 0:
            raise RuntimeError(f"Colab worker {stg} exited with code {rc}")

    run_sub("stage1")

    # Ensure required Stage 2 DiT(s) (with automatic disk eviction if cinema_bf16 needs headroom)
    s2_models = []
    if quality_mode == "cinema_bf16":
        if need_fl2va:
            s2_models.append((f"diffusion_models/{FL2VA_DIT_BF16}", "diffusion_models", FL2VA_DIT_BF16))
        if need_ref2va:
            s2_models.append((f"diffusion_models/{REF2VA_DIT_BF16}", "diffusion_models", REF2VA_DIT_BF16))
    else:
        if need_fl2va:
            s2_models.append((f"diffusion_models/{FL2VA_DIT_QUANT}", "diffusion_models", FL2VA_DIT_QUANT))
            if quality_mode == "fast":
                s2_models.append((f"loras/{FL2VA_LORA}", "loras", FL2VA_LORA))
        if need_ref2va:
            s2_models.append((f"diffusion_models/{REF2VA_DIT_QUANT}", "diffusion_models", REF2VA_DIT_QUANT))
    s2_keep = {VVAE_FILE, AVAE_FILE} | {f for _, _, f in s2_models}
    for i, (rpath, subdir, fname) in enumerate(s2_models, 1):
        ensure_model(rpath, subdir, fname, index=i, total=len(s2_models), keep_files=s2_keep)

    run_sub("stage2")

    # Ensure Stage 3 VAEs
    ensure_model(f"vae/{VVAE_FILE}", "vae", VVAE_FILE, index=1, total=2, keep_files={VVAE_FILE, AVAE_FILE})
    ensure_model(f"vae/{AVAE_FILE}", "vae", AVAE_FILE, index=2, total=2, keep_files={VVAE_FILE, AVAE_FILE})
    run_sub("stage3")

    shutil.rmtree(work_dir, ignore_errors=True)
    emit("batch_done", count=len(jobs))


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: colab_h3_worker.py <bootstrap|run|stage1|stage2|stage3> [args...]")
    cmd = sys.argv[1]
    if cmd == "bootstrap":
        include_ref2va = "--include-ref2va" in sys.argv[2:]
        quality_mode = "hd"
        for i, a in enumerate(sys.argv[2:]):
            if a == "--quality" and i + 3 < len(sys.argv):
                quality_mode = sys.argv[i + 3]
        done = threading.Event()
        threading.Thread(
            target=lambda: [print(".", end="", flush=True) for _ in iter(lambda: done.wait(12.0), True)],
            daemon=True,
        ).start()
        try:
            cmd_bootstrap(include_ref2va=include_ref2va, quality_mode=quality_mode)
        finally:
            done.set()
    elif cmd == "run":
        cmd_run(sys.argv[2])
    elif cmd in ("stage1", "stage2", "stage3"):
        work_dir = sys.argv[2]
        quality_mode = sys.argv[3] if len(sys.argv) > 3 else "hd"
        with open(os.path.join(work_dir, "batch_spec.json"), "r", encoding="utf-8") as f:
            jobs = json.load(f).get("jobs") or []
        if cmd == "stage1":
            run_stage_1(work_dir, jobs, quality_mode)
        elif cmd == "stage2":
            run_stage_2(work_dir, jobs, quality_mode)
        else:
            run_stage_3(work_dir, jobs)
    else:
        raise SystemExit(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
