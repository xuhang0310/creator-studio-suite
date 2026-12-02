"""
Reusable MiniMax Speech-2.8-HD Voice-Fidelity-First Expressive TTS helper for the creator workbench.
Auto-loads credentials & default cloned voice ID from `_workbench/.env`.

Verified golden defaults ("05" listening-approved recipe):
  - Model: `speech-2.8-hd` (flagship emotion + native interjection tags)
  - Audio: `44100 Hz` lossless `flac` -> `48000 Hz` stereo PCM WAV (`broadcast_polish=False`, zero EQ coloration)
  - Voice fidelity redline: `pitch=0` ALWAYS, NO `voice_modify` (`timbre`/`intensity`) EVER by default.
  - Expressive dynamics: per-segment `preset` with `emotion` enabled by default (`use_emotion=True`)
    + subtle `speed` (`0.97..1.15`) & `vol` (`0.95..1.10`) contrast
    + timed pauses `<#0.35#>` + native Speech-2.8 interjection tags `(chuckle)`, `(sighs)`, `(inhale)`, `(breath)`.

Usage as module:
    import sys
    sys.path.insert(0, "apps/copy-workbench")
    from minimax_tts import synth_to_wav, synth_segments_to_wav, EMOTION_PRESETS
    synth_to_wav("(chuckle) 你敢信吗？<#0.35#> 今天彻底反转了！", "out.wav", preset="hook")

Usage as CLI:
    python apps/copy-workbench/minimax_tts.py --text "(chuckle) 大家好" --out test.wav --preset hook
    python apps/copy-workbench/minimax_tts.py --segments-json segs.json --out full.wav
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Optional
import requests

WORKBENCH_DIR = Path(__file__).resolve().parent
ENV_FILE = WORKBENCH_DIR / ".env"

DEFAULT_API_URL = "https://api.minimax.cn/v1/t2a_v2"
DEFAULT_MODEL = "speech-2.8-hd"
DEFAULT_VOICE_ID = ""
DEFAULT_SAMPLE_RATE = 44100
DEFAULT_AUDIO_FORMAT = "flac"

VALID_EMOTIONS = {
    "happy",
    "sad",
    "angry",
    "fearful",
    "disgusted",
    "surprised",
    "calm",
    "fluent",
    "neutral",
    "whisper",
}

# Verified golden expressive presets ("05" recipe) for cloned voices configured via MINIMAX_VOICE_ID.
# REDLINE: NEVER set `voice_modify` (`timbre`/`intensity`) or `pitch != 0` by default,
# because modifying formants or shifting semitones makes a cloned voice sound like a different person.
# Verified by live A/B listening: keeping `pitch=0`, zero `voice_modify`, zero EQ, while enabling
# MiniMax `emotion` + subtle `speed`/`vol` contrast + `<#pause#>` + native tags preserves 100% voice
# identity with strong emotional dynamics.
EMOTION_PRESETS: dict[str, dict[str, Any]] = {
    "hook": {
        "emotion": "surprised",
        "speed": 1.13,
        "pitch": 0,
        "vol": 1.08,
    },
    "tease": {
        "emotion": "happy",
        "speed": 1.10,
        "pitch": 0,
        "vol": 1.03,
    },
    "rant": {
        "emotion": "angry",
        "speed": 1.15,
        "pitch": 0,
        "vol": 1.10,
    },
    "twist": {
        "emotion": "calm",
        "speed": 0.98,
        "pitch": 0,
        "vol": 0.96,
    },
    "sad_punch": {
        "emotion": "sad",
        "speed": 0.97,
        "pitch": 0,
        "vol": 0.95,
    },
    "hype": {
        "emotion": "happy",
        "speed": 1.13,
        "pitch": 0,
        "vol": 1.08,
    },
    "explain": {
        "emotion": "fluent",
        "speed": 1.08,
        "pitch": 0,
        "vol": 1.00,
    },
    "warm": {
        "emotion": "calm",
        "speed": 1.00,
        "pitch": 0,
        "vol": 0.98,
    },
}


def load_workbench_env() -> dict[str, str]:
    cfg: dict[str, str] = {}
    if ENV_FILE.exists():
        for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("MINIMAX_API_KEY", "MINIMAX_VOICE_ID", "MINIMAX_TTS_MODEL", "MINIMAX_API_URL"):
        if os.getenv(k):
            cfg[k] = os.environ[k]
    return cfg


def _resolve_params(
    preset: Optional[str],
    emotion: Optional[str],
    speed: Optional[float],
    vol: Optional[float],
    pitch: Optional[int],
    voice_modify: Optional[dict[str, Any]],
    use_emotion: bool = True,
) -> tuple[Optional[str], float, float, int, Optional[dict[str, Any]]]:
    base = dict(EMOTION_PRESETS.get(preset, {})) if preset else {}
    if emotion is not None:
        res_emotion = emotion
    elif use_emotion:
        res_emotion = base.get("emotion")
    else:
        res_emotion = None
    res_speed = float(speed if speed is not None else base.get("speed", 1.08))
    res_vol = float(vol if vol is not None else base.get("vol", 1.0))
    res_pitch = int(pitch if pitch is not None else base.get("pitch", 0))
    res_vm = voice_modify if voice_modify is not None else None
    return res_emotion, res_speed, res_vol, res_pitch, res_vm


def synth_audio_bytes(
    text: str,
    voice_id: Optional[str] = None,
    model: Optional[str] = None,
    speed: Optional[float] = None,
    vol: Optional[float] = None,
    pitch: Optional[int] = None,
    emotion: Optional[str] = None,
    preset: Optional[str] = None,
    voice_modify: Optional[dict[str, Any]] = None,
    use_emotion: bool = True,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    audio_format: str = DEFAULT_AUDIO_FORMAT,
    bitrate: int = 256000,
    timeout: int = 90,
    retries: int = 3,
) -> tuple[bytes, str, dict]:
    """Call MiniMax t2a_v2 flagship speech-2.8-hd and return (raw_bytes, actual_format, extra_info)."""
    cfg = load_workbench_env()
    api_key = cfg.get("MINIMAX_API_KEY")
    if not api_key:
        raise RuntimeError(f"MINIMAX_API_KEY missing in env and {ENV_FILE}")

    url = cfg.get("MINIMAX_API_URL", DEFAULT_API_URL)
    vid = voice_id or cfg.get("MINIMAX_VOICE_ID", DEFAULT_VOICE_ID)
    if not vid:
        raise RuntimeError(f"MINIMAX_VOICE_ID missing in env and {ENV_FILE}. Set your MiniMax voice ID first.")
    mdl = model or cfg.get("MINIMAX_TTS_MODEL", DEFAULT_MODEL)

    res_emotion, res_speed, res_vol, res_pitch, res_vm = _resolve_params(
        preset=preset,
        emotion=emotion,
        speed=speed,
        vol=vol,
        pitch=pitch,
        voice_modify=voice_modify,
        use_emotion=use_emotion,
    )

    voice_setting: dict[str, Any] = {
        "voice_id": vid,
        "speed": res_speed,
        "vol": res_vol,
        "pitch": res_pitch,
    }
    if res_emotion and res_emotion in VALID_EMOTIONS:
        voice_setting["emotion"] = res_emotion

    audio_setting: dict[str, Any] = {
        "sample_rate": int(sample_rate),
        "format": audio_format,
        "channel": 1,
    }
    if audio_format == "mp3":
        audio_setting["bitrate"] = int(bitrate)

    payload: dict[str, Any] = {
        "model": mdl,
        "text": text,
        "stream": False,
        "output_format": "hex",
        "language_boost": "Chinese",
        "voice_setting": voice_setting,
        "audio_setting": audio_setting,
    }
    if res_vm:
        vm_clean = {k: v for k, v in res_vm.items() if v is not None}
        if vm_clean:
            payload["voice_modify"] = vm_clean

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_err: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            body = resp.json()
            base_resp = body.get("base_resp") or {}
            status_code = base_resp.get("status_code", 0)
            if status_code != 0:
                msg = str(base_resp.get("status_msg", ""))
                # Graceful fallback if voice_modify or flac is ever unsupported for a specific voice/plan
                if attempt == 1 and "voice_modify" in payload and ("voice_modify" in msg.lower() or status_code == 2013):
                    payload.pop("voice_modify", None)
                    continue
                if attempt <= 2 and payload["audio_setting"].get("format") == "flac" and status_code == 2013:
                    payload["audio_setting"]["format"] = "mp3"
                    payload["audio_setting"]["bitrate"] = 256000
                    audio_format = "mp3"
                    continue
                raise RuntimeError(f"MiniMax API error status_code={status_code}: {msg}")
            audio_hex = (body.get("data") or {}).get("audio")
            if not audio_hex:
                raise RuntimeError(f"MiniMax API returned empty audio field: {body}")
            return bytes.fromhex(audio_hex), audio_format, body.get("extra_info") or {}
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                time.sleep(1.2 * attempt)
            else:
                raise RuntimeError(f"MiniMax TTS failed after {retries} attempts: {last_err}") from exc
    raise RuntimeError(str(last_err))


# Backward-compatible alias
def synth_to_mp3_bytes(
    text: str,
    voice_id: Optional[str] = None,
    model: Optional[str] = None,
    speed: float = 1.10,
    vol: float = 1.0,
    pitch: int = 0,
    emotion: Optional[str] = None,
    preset: Optional[str] = None,
    voice_modify: Optional[dict[str, Any]] = None,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    bitrate: int = 256000,
    timeout: int = 90,
    retries: int = 3,
) -> tuple[bytes, dict]:
    raw, _, extra = synth_audio_bytes(
        text=text,
        voice_id=voice_id,
        model=model,
        speed=speed,
        vol=vol,
        pitch=pitch,
        emotion=emotion,
        preset=preset,
        voice_modify=voice_modify,
        sample_rate=sample_rate,
        audio_format="mp3",
        bitrate=bitrate,
        timeout=timeout,
        retries=retries,
    )
    return raw, extra


def synth_to_wav(
    text: str,
    out_wav: str | Path,
    voice_id: Optional[str] = None,
    model: Optional[str] = None,
    speed: Optional[float] = None,
    vol: Optional[float] = None,
    pitch: Optional[int] = None,
    emotion: Optional[str] = None,
    preset: Optional[str] = None,
    voice_modify: Optional[dict[str, Any]] = None,
    use_emotion: bool = True,
    sr: int = 48000,
    trim_silence: bool = True,
    broadcast_polish: bool = False,
) -> dict:
    raw_bytes, fmt, extra = synth_audio_bytes(
        text=text,
        voice_id=voice_id,
        model=model,
        speed=speed,
        vol=vol,
        pitch=pitch,
        emotion=emotion,
        preset=preset,
        voice_modify=voice_modify,
        use_emotion=use_emotion,
        sample_rate=DEFAULT_SAMPLE_RATE,
        audio_format=DEFAULT_AUDIO_FORMAT,
    )
    out_path = Path(out_wav)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        src_path = Path(td) / f"clip.{fmt}"
        src_path.write_bytes(raw_bytes)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src_path)]
        filters: list[str] = []
        if trim_silence:
            filters.append(
                "silenceremove=start_periods=1:start_silence=0.03:start_threshold=-46dB,"
                "areverse,silenceremove=start_periods=1:start_silence=0.05:start_threshold=-46dB,areverse"
            )
        if broadcast_polish:
            # Subtle studio mic presence (warm low chest + crisp 3.2kHz presence + gentle dynamic punch)
            filters.append(
                "highpass=f=75,equalizer=f=140:width_type=q:width=1.2:g=1.6,"
                "equalizer=f=3200:width_type=q:width=1.4:g=2.2,"
                "acompressor=threshold=-18dB:ratio=2.4:attack=8:release=90:makeup=2.0"
            )
        if filters:
            cmd += ["-af", ",".join(filters)]
        cmd += ["-ar", str(sr), "-ac", "2", "-c:a", "pcm_s16le", str(out_path)]
        subprocess.run(cmd, check=True)
    return extra


def _wav_duration_sec(path: Path) -> float:
    import wave

    with wave.open(str(path), "rb") as wf:
        return wf.getnframes() / float(wf.getframerate())


def synth_segments_to_wav(
    segments: list[dict[str, Any]],
    out_wav: str | Path,
    voice_id: Optional[str] = None,
    model: Optional[str] = None,
    sr: int = 48000,
    use_emotion: bool = True,
    broadcast_polish: bool = False,
) -> list[dict[str, Any]]:
    """
    Synthesize multi-emotion commentary segments into one master 48kHz stereo pure-voice WAV,
    using the verified "05" golden recipe: `pitch=0`, zero `voice_modify`, zero EQ coloration,
    while enabling per-segment `emotion` + subtle `speed`/`vol` rhythm contrast.
    """
    import wave
    import numpy as np

    out_path = Path(out_wav)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    chunks: list[np.ndarray] = []
    timeline: list[dict[str, Any]] = []
    cursor_s = 0.0

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        for idx, seg in enumerate(segments):
            clip_p = td_p / f"seg_{idx:03d}.wav"
            extra = synth_to_wav(
                text=seg["text"],
                out_wav=clip_p,
                voice_id=seg.get("voice_id", voice_id),
                model=seg.get("model", model),
                speed=seg.get("speed"),
                vol=seg.get("vol"),
                pitch=seg.get("pitch"),
                emotion=seg.get("emotion"),
                preset=seg.get("preset"),
                voice_modify=seg.get("voice_modify"),
                use_emotion=seg.get("use_emotion", use_emotion),
                sr=sr,
                trim_silence=seg.get("trim_silence", True),
                broadcast_polish=False,
            )
            with wave.open(str(clip_p), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
                arr = np.frombuffer(raw, dtype=np.int16).reshape(-1, 2)
            dur_s = len(arr) / float(sr)
            timeline.append(
                {
                    "index": idx,
                    "text": seg["text"],
                    "preset": seg.get("preset"),
                    "emotion": seg.get("emotion"),
                    "start_s": round(cursor_s, 4),
                    "end_s": round(cursor_s + dur_s, 4),
                    "duration_s": round(dur_s, 4),
                    "extra_info": extra,
                }
            )
            chunks.append(arr)
            cursor_s += dur_s

            gap = float(seg.get("gap_after", 0.16))
            if gap > 0 and idx < len(segments) - 1:
                pad_n = int(round(gap * sr))
                chunks.append(np.zeros((pad_n, 2), dtype=np.int16))
                cursor_s += gap

        full_pcm = np.concatenate(chunks, axis=0) if chunks else np.zeros((sr, 2), dtype=np.int16)
        raw_out = td_p / "merged_raw.wav"
        with wave.open(str(raw_out), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(full_pcm.tobytes())

        if broadcast_polish:
            cmd = [
                "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(raw_out),
                "-af",
                "highpass=f=75,equalizer=f=140:width_type=q:width=1.2:g=1.6,"
                "equalizer=f=3200:width_type=q:width=1.4:g=2.2,"
                "acompressor=threshold=-18dB:ratio=2.4:attack=8:release=90:makeup=2.0,"
                "alimiter=limit=0.92:attack=5:release=50",
                "-ar", str(sr), "-ac", "2", "-c:a", "pcm_s16le", str(out_path),
            ]
            subprocess.run(cmd, check=True)
        else:
            out_path.write_bytes(raw_out.read_bytes())

    return timeline


def main():
    parser = argparse.ArgumentParser(description="Expressive TTS via MiniMax flagship speech-2.8-hd (44.1kHz lossless)")
    parser.add_argument("--text", default="", help="Single text to synthesize")
    parser.add_argument("--segments-json", default="", help="Path to JSON list of expressive segments")
    parser.add_argument("--out", required=True, help="Output .wav / .flac / .mp3 path")
    parser.add_argument("--voice-id", default=None, help=f"Voice ID (default: {DEFAULT_VOICE_ID})")
    parser.add_argument("--model", default=None, help=f"Model (default: {DEFAULT_MODEL})")
    parser.add_argument("--preset", default=None, choices=sorted(EMOTION_PRESETS.keys()), help="Voice-safe expressive preset (05 golden recipe)")
    parser.add_argument("--emotion", default=None, choices=sorted(VALID_EMOTIONS), help="Explicit MiniMax emotion override")
    parser.add_argument("--no-emotion", action="store_true", help="Disable preset emotion (enabled by default per 05 golden recipe)")
    parser.add_argument("--speed", type=float, default=None, help="Speech speed (0.5..2.0)")
    parser.add_argument("--pitch", type=int, default=None, help="Pitch semitones (-12..12, keep 0 for cloned voices)")
    parser.add_argument("--vol", type=float, default=None, help="Volume scale (0..10)")
    parser.add_argument("--polish", action="store_true", help="Apply subtle studio mic EQ & compression (off by default)")
    parser.add_argument("--no-trim", action="store_true", help="Disable silence trimming")
    args = parser.parse_args()
    use_emo = not args.no_emotion

    out_p = Path(args.out)
    if args.segments_json:
        segs = json.loads(Path(args.segments_json).read_text(encoding="utf-8"))
        tl = synth_segments_to_wav(
            segments=segs,
            out_wav=out_p,
            voice_id=args.voice_id,
            model=args.model,
            use_emotion=use_emo,
            broadcast_polish=args.polish,
        )
        print(f"[OK] Saved master {out_p} ({len(tl)} segs, {tl[-1]['end_s'] if tl else 0:.2f}s)")
        return

    if not args.text:
        raise SystemExit("Provide either --text or --segments-json")

    ext = out_p.suffix.lower()
    if ext in (".mp3", ".flac"):
        raw, fmt, extra = synth_audio_bytes(
            text=args.text,
            voice_id=args.voice_id,
            model=args.model,
            speed=args.speed,
            vol=args.vol,
            pitch=args.pitch,
            emotion=args.emotion,
            preset=args.preset,
            use_emotion=use_emo,
            audio_format="mp3" if ext == ".mp3" else "flac",
        )
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(raw)
    else:
        extra = synth_to_wav(
            text=args.text,
            out_wav=out_p,
            voice_id=args.voice_id,
            model=args.model,
            speed=args.speed,
            vol=args.vol,
            pitch=args.pitch,
            emotion=args.emotion,
            preset=args.preset,
            use_emotion=use_emo,
            trim_silence=not args.no_trim,
            broadcast_polish=args.polish,
        )
    print(f"[OK] Saved {out_p} ({out_p.stat().st_size} bytes) | extra_info={extra}")


if __name__ == "__main__":
    main()
