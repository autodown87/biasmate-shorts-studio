"""Render a character motion-transfer short via local ComfyUI Wan2.2 Animate + optional TTS/overlay."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import uuid
import wave
from pathlib import Path
from typing import Any

import numpy as np
import requests
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lipsync_adapter import chroma_key_to_rgba  # noqa: E402
from render_short import (  # noqa: E402
    DEFAULT_VOICES_BY_LANG,
    _normalize_rate,
    generate_line_audio,
    resolve_ffmpeg,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COMFY_DIR = Path(os.environ.get("COMFYUI_DIR", r"E:\ComfyUI"))
COMFY_PYTHON = COMFY_DIR / ".venv" / "Scripts" / "python.exe"
COMFY_INPUT_DIR = COMFY_DIR / "input"
COMFY_OUTPUT_DIR = COMFY_DIR / "output"

DEFAULT_PROMPT = (
    "Vibrant K-POP concert stage backdrop with purple and pink neon spotlights, soft glowing bokeh, "
    "consistent 3D stylized animated character moving naturally and expressively with smooth hair and clothing motion, "
    "high detail, cinematic lighting, no text, no watermark"
)
DEFAULT_NEGATIVE = (
    "blurry, low quality, distorted face, extra limbs, fused fingers, static frozen pose, "
    "grid artifacts, green screen, flat solid green background, text, watermark, logo, subtitles"
)


def _snap_wan_length(raw_len: int) -> int:
    clamped = max(25, min(121, int(raw_len)))
    return ((clamped - 1) // 4) * 4 + 1


def _resolve_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def _pick_bindable_port(host: str, preferred_port: int) -> int:
    for cand in (preferred_port, 18188, 18189, 8288, 8289, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((host, cand))
            chosen = s.getsockname()[1]
            return int(chosen)
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError(f"Could not find any bindable TCP port on {host}")


def _ensure_comfy_server(comfy_url: str, auto_start: bool) -> tuple[subprocess.Popen[str] | None, str]:
    probe_urls = [comfy_url]
    if "127.0.0.1:8188" not in comfy_url:
        probe_urls.append("http://127.0.0.1:8188")
    for candidate in probe_urls:
        try:
            r = requests.get(f"{candidate}/system_stats", timeout=2)
            if r.status_code == 200:
                print(f"[COMFY] Connected to running ComfyUI at {candidate}", flush=True)
                return None, candidate
        except Exception:
            pass

    if not auto_start:
        raise RuntimeError(f"ComfyUI is not reachable at {comfy_url} (pass --auto-start to launch automatically).")
    if not COMFY_PYTHON.exists():
        raise RuntimeError(f"ComfyUI venv Python not found: {COMFY_PYTHON}")

    from urllib.parse import urlparse

    parsed = urlparse(comfy_url)
    host = parsed.hostname or "127.0.0.1"
    req_port = int(parsed.port or 18188)
    chosen_port = _pick_bindable_port(host, req_port)
    active_url = f"http://{host}:{chosen_port}"

    print(f"[COMFY] Starting ComfyUI server on {host}:{chosen_port} (--use-sage-attention --disable-dynamic-vram)...", flush=True)
    proc = subprocess.Popen(
        [
            str(COMFY_PYTHON),
            str(COMFY_DIR / "main.py"),
            "--listen",
            host,
            "--port",
            str(chosen_port),
            "--use-sage-attention",
            "--disable-dynamic-vram",
        ],
        cwd=str(COMFY_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for sec in range(300):
        if proc.poll() is not None:
            raise RuntimeError(f"ComfyUI exited early with code {proc.returncode}")
        try:
            r = requests.get(f"{active_url}/system_stats", timeout=2)
            if r.status_code == 200:
                print(f"[COMFY] Server ready at {active_url}.", flush=True)
                return proc, active_url
        except Exception:
            pass
        if sec > 0 and sec % 30 == 0:
            print(f"[COMFY] Waiting for ComfyUI startup... ({sec}s)", flush=True)
        time.sleep(1)

    proc.terminate()
    raise RuntimeError("Timed out waiting for ComfyUI server startup.")


def _build_neon_stage_bg(width: int, height: int) -> Image.Image:
    """Create a dark purple/indigo/pink spotlight K-POP backdrop at target dimensions."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    ny = yy / max(1, height - 1)
    nx = xx / max(1, width - 1)

    # Vertical deep purple -> midnight indigo gradient
    r = 34.0 * (1.0 - ny) + 12.0 * ny
    g = 14.0 * (1.0 - ny) + 10.0 * ny
    b = 72.0 * (1.0 - ny) + 30.0 * ny

    # Soft magenta/violet radial spotlights behind upper-center and bottom rim
    d_center = ((nx - 0.5) * 1.15) ** 2 + ((ny - 0.36) * 0.95) ** 2
    glow_main = np.exp(-d_center * 6.5)
    d_rim = ((nx - 0.22) * 1.4) ** 2 + ((ny - 0.16) * 1.2) ** 2
    glow_pink = np.exp(-d_rim * 8.0)

    r = np.clip(r + glow_main * 78.0 + glow_pink * 95.0, 0, 255)
    g = np.clip(g + glow_main * 26.0 + glow_pink * 22.0, 0, 255)
    b = np.clip(b + glow_main * 125.0 + glow_pink * 88.0, 0, 255)

    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    img = Image.fromarray(rgb, mode="RGB").convert("RGBA")

    draw = ImageDraw.Draw(img, "RGBA")
    for cx, cy, rad, col in (
        (int(width * 0.18), int(height * 0.14), int(width * 0.16), (255, 92, 198, 28)),
        (int(width * 0.82), int(height * 0.22), int(width * 0.14), (138, 92, 255, 28)),
        (int(width * 0.50), int(height * 0.88), int(width * 0.28), (56, 189, 248, 22)),
    ):
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=col)
    return img


def _is_green_screen(img: Image.Image) -> bool:
    rgb = img.convert("RGB")
    w, h = rgb.size
    samples = [rgb.getpixel((x, y)) for x in (4, w - 5) for y in (4, h - 5)]
    green_hits = sum(1 for r, g, b in samples if g > r + 40 and g > b + 40)
    return green_hits >= 2


def prepare_reference_image(
    src_path: Path,
    out_path: Path,
    width: int,
    height: int,
    keep_bg: bool,
    work_dir: Path,
) -> Path:
    """Prepare a clean width x height PNG reference, replacing green screen with stage backdrop."""
    with Image.open(src_path) as im:
        green = _is_green_screen(im)

    if green and not keep_bg:
        cutout_png = work_dir / f"{src_path.stem}_cutout.png"
        if cutout_png.exists():
            cutout_png.unlink()
        chroma_key_to_rgba(src_path, cutout_png, target_height=int(height * 0.84))
        bg = _build_neon_stage_bg(width, height)
        with Image.open(cutout_png) as fg:
            fg_rgba = fg.convert("RGBA")
            scale = min((width * 0.90) / fg_rgba.width, (height * 0.84) / fg_rgba.height)
            nw = max(1, int(fg_rgba.width * scale))
            nh = max(1, int(fg_rgba.height * scale))
            fg_resized = fg_rgba.resize((nw, nh), Image.Resampling.LANCZOS)
            px = (width - nw) // 2
            py = height - nh
            bg.alpha_composite(fg_resized, dest=(px, py))
        bg.convert("RGB").save(out_path, format="PNG")
    else:
        with Image.open(src_path) as im:
            rgb = im.convert("RGB")
            scale = max(width / rgb.width, height / rgb.height)
            nw = max(width, int(rgb.width * scale))
            nh = max(height, int(rgb.height * scale))
            resized = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
            left = (nw - width) // 2
            top = (nh - height) // 2
            cropped = resized.crop((left, top, left + width, top + height))
            cropped.save(out_path, format="PNG")
    return out_path


def _pick_first_enum(node_info: dict[str, Any], field: str, preferred: list[str]) -> Any:
    req = (node_info.get("input") or {}).get("required") or {}
    opt = (node_info.get("input") or {}).get("optional") or {}
    spec = req.get(field) or opt.get(field)
    if not isinstance(spec, list) or not spec:
        return preferred[0] if preferred else None
    choices = spec[0]
    if isinstance(choices, list):
        for p in preferred:
            if p in choices:
                return p
        return choices[0] if choices else (preferred[0] if preferred else None)
    return preferred[0] if preferred else None


def build_wan_animate_prompt(
    comfy_url: str,
    ref_filename: str,
    driving_filename: str,
    width: int,
    height: int,
    length: int,
    steps: int,
    cfg: float,
    seed: int,
    prompt: str,
    negative: str,
    output_prefix: str,
) -> dict[str, Any]:
    """Build native ComfyUI WanAnimateToVideo API prompt validated against live node schemas."""
    vhs_load_info = requests.get(f"{comfy_url}/object_info/VHS_LoadVideo", timeout=10).json().get("VHS_LoadVideo", {})
    vhs_comb_info = requests.get(f"{comfy_url}/object_info/VHS_VideoCombine", timeout=10).json().get("VHS_VideoCombine", {})
    dw_info = requests.get(f"{comfy_url}/object_info/DWPreprocessor", timeout=10).json().get("DWPreprocessor", {})

    load_format = _pick_first_enum(vhs_load_info, "format", ["AnimateDiff", "None"])
    comb_format = _pick_first_enum(vhs_comb_info, "format", ["video/h264-mp4", "video/ffmpeg-gif"])
    bbox_det = _pick_first_enum(dw_info, "bbox_detector", ["yolox_l.torchscript.pt", "yolox_l.onnx"])
    pose_est = _pick_first_enum(dw_info, "pose_estimator", ["dw-ll_ucoco_384_bs5.torchscript.pt", "dw-ll_ucoco_384_bs5.onnx"])

    vhs_load_inputs: dict[str, Any] = {
        "video": driving_filename,
        "force_rate": 16,
        "custom_width": width,
        "custom_height": height,
        "frame_load_cap": length,
        "skip_first_frames": 0,
        "select_every_nth": 1,
    }
    if load_format is not None:
        vhs_load_inputs["format"] = load_format

    comb_inputs: dict[str, Any] = {
        "images": ["16", 0],
        "frame_rate": 16,
        "loop_count": 0,
        "filename_prefix": output_prefix,
        "format": comb_format,
        "pingpong": False,
        "save_output": True,
    }
    if comb_format == "video/h264-mp4":
        comb_inputs.update(
            {
                "pix_fmt": "yuv420p",
                "crf": 19,
                "save_metadata": True,
                "trim_to_audio": False,
            }
        )

    return {
        "1": {
            "class_type": "UNETLoader",
            "inputs": {
                "unet_name": "Wan2_2-Animate-14B_fp8_scaled_e4m3fn_KJ_v2.safetensors",
                "weight_dtype": "default",
            },
        },
        "2": {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {
                "model": ["1", 0],
                "lora_name": "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors",
                "strength_model": 1.0,
            },
        },
        "3": {
            "class_type": "ModelSamplingSD3",
            "inputs": {
                "model": ["2", 0],
                "shift": 8.0,
            },
        },
        "4": {
            "class_type": "CLIPLoader",
            "inputs": {
                "clip_name": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
                "type": "wan",
                "device": "default",
            },
        },
        "5": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["4", 0],
                "text": prompt,
            },
        },
        "6": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "clip": ["4", 0],
                "text": negative,
            },
        },
        "7": {
            "class_type": "VAELoader",
            "inputs": {
                "vae_name": "wan_2.1_vae.safetensors",
            },
        },
        "8": {
            "class_type": "CLIPVisionLoader",
            "inputs": {
                "clip_name": "clip_vision_h.safetensors",
            },
        },
        "9": {
            "class_type": "LoadImage",
            "inputs": {
                "image": ref_filename,
            },
        },
        "10": {
            "class_type": "CLIPVisionEncode",
            "inputs": {
                "clip_vision": ["8", 0],
                "image": ["9", 0],
                "crop": "center",
            },
        },
        "11": {
            "class_type": "VHS_LoadVideo",
            "inputs": vhs_load_inputs,
        },
        "12": {
            "class_type": "DWPreprocessor",
            "inputs": {
                "image": ["11", 0],
                "detect_hand": "enable",
                "detect_body": "enable",
                "detect_face": "enable",
                "resolution": 512,
                "bbox_detector": bbox_det,
                "pose_estimator": pose_est,
                "scale_stick_for_xinsr_cn": "disable",
            },
        },
        "13": {
            "class_type": "WanAnimateToVideo",
            "inputs": {
                "positive": ["5", 0],
                "negative": ["6", 0],
                "vae": ["7", 0],
                "width": width,
                "height": height,
                "length": length,
                "batch_size": 1,
                "continue_motion_max_frames": 5,
                "video_frame_offset": 0,
                "clip_vision_output": ["10", 0],
                "reference_image": ["9", 0],
                "pose_video": ["12", 0],
            },
        },
        "14": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["3", 0],
                "seed": seed,
                "steps": steps,
                "cfg": cfg,
                "sampler_name": "euler",
                "scheduler": "simple",
                "positive": ["13", 0],
                "negative": ["13", 1],
                "latent_image": ["13", 2],
                "denoise": 1.0,
            },
        },
        "15": {
            "class_type": "TrimVideoLatent",
            "inputs": {
                "samples": ["14", 0],
                "trim_amount": ["13", 3],
            },
        },
        "16": {
            "class_type": "VAEDecode",
            "inputs": {
                "samples": ["15", 0],
                "vae": ["7", 0],
            },
        },
        "17": {
            "class_type": "VHS_VideoCombine",
            "inputs": comb_inputs,
        },
    }


def _extract_output_video(history_entry: dict[str, Any]) -> Path:
    outputs = (history_entry.get("outputs") or {}).get("17") or {}
    for key in ("gifs", "videos"):
        items = outputs.get(key) or []
        if items:
            item = items[0]
            if item.get("fullpath") and Path(item["fullpath"]).exists():
                return Path(item["fullpath"])
            sub = item.get("subfolder") or ""
            fname = item.get("filename") or ""
            cand = (COMFY_OUTPUT_DIR / sub / fname) if sub else (COMFY_OUTPUT_DIR / fname)
            if cand.exists():
                return cand
    raise RuntimeError(f"ComfyUI finished without output video in node 17: {outputs}")


def _build_dialogue_audio(
    ffmpeg_exe: str,
    dialogue_lines: list[dict[str, Any]],
    lang: str,
    speech_rate: str,
    wav_out: Path,
    transcript_out: Path,
    work_dir: Path,
) -> float:
    voices_map = DEFAULT_VOICES_BY_LANG[lang]
    rate_str = _normalize_rate(speech_rate)
    default_pause = 0.08 if rate_str != "+0%" else 0.20

    wav_parts: list[Path] = []
    segments: list[dict[str, Any]] = []
    cur_t = 0.0

    for idx, ln in enumerate(dialogue_lines, start=1):
        text = str(ln.get("text") or "").strip()
        if not text:
            continue
        sp_raw = str(ln.get("speaker") or "fan_female")
        speaker_role = "male" if "male" in sp_raw and "female" not in sp_raw else "female"
        voice = str(ln.get("voice") or voices_map.get(sp_raw, voices_map["fan_female"]))
        pause_after = float(ln["pause_after"]) if ln.get("pause_after") is not None else default_pause

        print(f"[TTS {idx}] ({sp_raw}, {rate_str}) {text}", flush=True)
        line_wav, _, dur = generate_line_audio(
            ffmpeg_exe=ffmpeg_exe,
            idx=idx,
            text=text,
            voice=voice,
            pause_after=pause_after,
            work_dir=work_dir,
            rate=rate_str,
        )
        wav_parts.append(line_wav)
        segments.append(
            {
                "speaker": speaker_role,
                "text": text,
                "start_sec": round(cur_t, 2),
                "end_sec": round(cur_t + dur, 2),
            }
        )
        cur_t += dur

    if not wav_parts:
        raise RuntimeError("No non-empty dialogue lines provided.")

    concat_list = work_dir / "audio_concat.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in wav_parts), encoding="utf-8")
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c:a",
            "pcm_s16le",
            str(wav_out),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Audio concat failed: {res.stderr}")

    with wave.open(str(wav_out), "rb") as wf:
        total_dur = wf.getnframes() / float(wf.getframerate())

    transcript_out.parent.mkdir(parents=True, exist_ok=True)
    transcript_out.write_text(
        json.dumps(
            {
                "audio_quality_ok": True,
                "notes": "Generated via ComfyUI Wan2.2 Animate + edge-tts",
                "segments": segments,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return total_dur


def main() -> int:
    parser = argparse.ArgumentParser(description="Run local ComfyUI Wan2.2 Animate character short render.")
    parser.add_argument("--character", default="characters/idol_female_smile.png")
    parser.add_argument("--driving-video", default="characters/motions/fan_female_talk.mp4")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--negative", default=DEFAULT_NEGATIVE)
    parser.add_argument("--length", type=int, default=77)
    parser.add_argument("--steps", type=int, default=6)
    parser.add_argument("--cfg", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--width", type=int, default=480)
    parser.add_argument("--height", type=int, default=832)
    parser.add_argument("--lang", choices=("ko", "en"), default="ko")
    parser.add_argument("--speech-rate", default="+20%")
    parser.add_argument("--dialogue-json", default="")
    parser.add_argument("--hook-top", default="")
    parser.add_argument("--hook-sub", default="")
    parser.add_argument("--cta-sub", default="")
    parser.add_argument("--raw-output", default="")
    parser.add_argument("--wav-output", default="")
    parser.add_argument("--transcript-output", default="")
    parser.add_argument("--output", default="output/test_4_comfy_wan_animate.mp4")
    parser.add_argument("--raw-only", action="store_true")
    parser.add_argument("--keep-bg", action="store_true")
    parser.add_argument("--comfy-url", default="http://127.0.0.1:18188")
    parser.add_argument("--auto-start", action="store_true")
    parser.add_argument("--auto-stop", action="store_true")
    args = parser.parse_args()

    char_path = _resolve_path(args.character)
    drv_path = _resolve_path(args.driving_video)
    out_path = _resolve_path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if not char_path.exists():
        raise FileNotFoundError(f"Character image not found: {char_path}")
    if not drv_path.exists():
        raise FileNotFoundError(f"Driving video not found: {drv_path}")

    width = max(256, (args.width // 16) * 16)
    height = max(256, (args.height // 16) * 16)
    length = _snap_wan_length(args.length)

    raw_path = _resolve_path(args.raw_output) if args.raw_output else out_path.with_name(f"{out_path.stem}_raw.mp4")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    run_id = uuid.uuid4().hex[:6]
    work_dir = PROJECT_ROOT / "audio" / f"_comfy_{out_path.stem}_{run_id}"
    work_dir.mkdir(parents=True, exist_ok=True)

    COMFY_INPUT_DIR.mkdir(parents=True, exist_ok=True)
    ref_filename = f"biasmate_ref_{run_id}.png"
    drv_filename = f"biasmate_drv_{run_id}{drv_path.suffix.lower() or '.mp4'}"

    print(f"[PREP] Character: {char_path.name} -> {width}x{height}, length={length}, steps={args.steps}", flush=True)
    prepare_reference_image(char_path, COMFY_INPUT_DIR / ref_filename, width, height, args.keep_bg, work_dir)
    shutil.copy2(drv_path, COMFY_INPUT_DIR / drv_filename)

    comfy_url = args.comfy_url.rstrip("/")
    proc, comfy_url = _ensure_comfy_server(comfy_url, auto_start=args.auto_start)
    try:
        prompt_graph = build_wan_animate_prompt(
            comfy_url=comfy_url,
            ref_filename=ref_filename,
            driving_filename=drv_filename,
            width=width,
            height=height,
            length=length,
            steps=args.steps,
            cfg=args.cfg,
            seed=args.seed,
            prompt=args.prompt,
            negative=args.negative,
            output_prefix=f"biasmate_wan_{run_id}",
        )

        resp = requests.post(f"{comfy_url}/prompt", json={"prompt": prompt_graph}, timeout=30)
        if resp.status_code != 200:
            raise RuntimeError(f"ComfyUI /prompt rejected ({resp.status_code}): {resp.text[:1000]}")
        pdata = resp.json()
        if pdata.get("node_errors"):
            raise RuntimeError(f"ComfyUI node_errors: {json.dumps(pdata['node_errors'], ensure_ascii=False)}")
        prompt_id = pdata["prompt_id"]
        print(f"[COMFY] Queued prompt_id={prompt_id} (Wan2.2 Animate 14B)", flush=True)

        t0 = time.time()
        last_log = -15.0
        history_entry: dict[str, Any] | None = None
        while time.time() - t0 < 1800:
            hr = requests.get(f"{comfy_url}/history/{prompt_id}", timeout=10)
            if hr.status_code == 200:
                hjson = hr.json()
                if prompt_id in hjson:
                    entry = hjson[prompt_id]
                    st = entry.get("status") or {}
                    if st.get("status_str") == "error":
                        raise RuntimeError(f"ComfyUI execution error: {json.dumps(st, ensure_ascii=False)[:1200]}")
                    if entry.get("outputs"):
                        history_entry = entry
                        break
            elapsed = time.time() - t0
            if elapsed - last_log >= 15.0:
                last_log = elapsed
                print(f"[COMFY] Generating Wan2.2 Animate video... ({elapsed:.0f}s elapsed)", flush=True)
            time.sleep(3)

        if history_entry is None:
            raise RuntimeError("Timed out waiting for ComfyUI Wan2.2 Animate output after 1800s.")

        comfy_mp4 = _extract_output_video(history_entry)
        print(f"[COMFY] Render finished in {time.time() - t0:.1f}s -> {comfy_mp4.name}", flush=True)
    finally:
        if proc is not None and args.auto_stop:
            print("[COMFY] Stopping ComfyUI to release RTX 3090 VRAM...", flush=True)
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    if args.raw_only or not args.dialogue_json:
        shutil.copy2(comfy_mp4, out_path)
        if out_path != raw_path:
            shutil.copy2(comfy_mp4, raw_path)
        print(f"[DONE] Saved Wan2.2 raw animation: {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
        return 0

    dlg_path = _resolve_path(args.dialogue_json)
    dlg_raw = json.loads(dlg_path.read_text(encoding="utf-8"))
    dialogue_lines = dlg_raw if isinstance(dlg_raw, list) else dlg_raw.get("lines", [])

    ffmpeg_exe = resolve_ffmpeg()
    wav_path = _resolve_path(args.wav_output) if args.wav_output else (PROJECT_ROOT / "audio" / out_path.stem / "raw.wav")
    tr_path = _resolve_path(args.transcript_output) if args.transcript_output else (PROJECT_ROOT / "audio" / out_path.stem / "transcript.json")
    dur = _build_dialogue_audio(ffmpeg_exe, dialogue_lines, args.lang, args.speech_rate, wav_path, tr_path, work_dir)

    mux_cmd = [
        ffmpeg_exe,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-stream_loop",
        "-1",
        "-i",
        str(comfy_mp4),
        "-i",
        str(wav_path),
        "-t",
        f"{dur + 0.15:.2f}",
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(raw_path),
    ]
    res = subprocess.run(mux_cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg mux failed: {res.stderr}")

    ov_cmd = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "overlay_sns_short.py"),
        "--raw",
        str(raw_path),
        "--transcript",
        str(tr_path),
        "--wav",
        str(wav_path),
        "--lang",
        args.lang,
        "--work-dir",
        str(work_dir / "overlays"),
        "--output",
        str(out_path),
    ]
    if args.hook_top:
        ov_cmd.extend(["--hook-top", args.hook_top])
    if args.hook_sub:
        ov_cmd.extend(["--hook-sub", args.hook_sub])
    if args.cta_sub:
        ov_cmd.extend(["--cta-sub", args.cta_sub])

    ov_res = subprocess.run(ov_cmd, capture_output=True, text=True)
    if ov_res.returncode != 0:
        raise RuntimeError(f"Overlay failed: {ov_res.stdout}\n{ov_res.stderr}")
    if ov_res.stdout.strip():
        print(ov_res.stdout.strip(), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
