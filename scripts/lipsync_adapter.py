"""Chroma-key cutout helper and local/API character animation adapters."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageEnhance

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MOTIONS_DIR = PROJECT_ROOT / "characters" / "motions"
TOOLS_BIN_DIR = PROJECT_ROOT / "tools" / "bin"
SADTALKER_DIR = PROJECT_ROOT / "tools" / "SadTalker"
LIPSYNC_VENV_PY = PROJECT_ROOT / ".venv-lipsync" / "Scripts" / "python.exe"


def _rgb_to_hsv_np(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized RGB (float32, 0..1) -> HSV (H in 0..1, S in 0..1, V in 0..1)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    v = maxc
    delta = maxc - minc

    s = np.where(maxc > 1e-6, delta / np.maximum(maxc, 1e-6), 0.0)
    h = np.zeros_like(maxc)

    mask = delta > 1e-6
    r_eq = mask & (maxc == r)
    g_eq = mask & (maxc == g)
    b_eq = mask & (maxc == b)

    h[r_eq] = ((g[r_eq] - b[r_eq]) / delta[r_eq]) % 6.0
    h[g_eq] = ((b[g_eq] - r[g_eq]) / delta[g_eq]) + 2.0
    h[b_eq] = ((r[b_eq] - g[b_eq]) / delta[b_eq]) + 4.0
    h = (h / 6.0) % 1.0
    return h, s, v


def chroma_key_to_rgba(src_png: Path, dst_png: Path, target_height: int = 500) -> Path:
    """Remove #00FF00 green screen with edge feathering and green-spill suppression."""
    dst_png.parent.mkdir(parents=True, exist_ok=True)
    if dst_png.exists() and dst_png.stat().st_mtime >= src_png.stat().st_mtime:
        return dst_png

    with Image.open(src_png) as im:
        rgba = np.array(im.convert("RGBA"), dtype=np.float32)

    rgb = rgba[..., :3] / 255.0
    h, s, v = _rgb_to_hsv_np(rgb)

    r, g, b = rgba[..., 0], rgba[..., 1], rgba[..., 2]
    rb_max = np.maximum(r, b)
    green_excess = g - rb_max

    in_green_hue = (h >= 0.21) & (h <= 0.45) & (s >= 0.22) & (v >= 0.18)

    alpha = np.ones_like(g, dtype=np.float32)
    bg_strong = in_green_hue & (green_excess >= 42.0)
    alpha[bg_strong] = 0.0

    feather = in_green_hue & (green_excess > 14.0) & (green_excess < 42.0)
    alpha[feather] = 1.0 - (green_excess[feather] - 14.0) / (42.0 - 14.0)

    spill_mask = in_green_hue & (green_excess > 4.0) & (alpha > 0.0)
    neutral_g = 0.5 * (r + b)
    g_despill = np.where(spill_mask, np.minimum(g, neutral_g + 6.0), g)

    out = np.stack(
        [
            np.clip(r, 0, 255),
            np.clip(g_despill, 0, 255),
            np.clip(b, 0, 255),
            np.clip(alpha * 255.0, 0, 255),
        ],
        axis=-1,
    ).astype(np.uint8)

    cutout = Image.fromarray(out, mode="RGBA")
    alpha_band = cutout.getchannel("A").point(lambda a: 255 if a > 12 else 0)
    bbox = alpha_band.getbbox()
    if bbox:
        cutout = cutout.crop(bbox)

    cw, ch = cutout.size
    if ch > 0 and ch != target_height:
        new_w = max(1, int(round(cw * (target_height / ch))))
        cutout = cutout.resize((new_w, target_height), Image.Resampling.LANCZOS)

    cutout.save(dst_png, format="PNG")
    return dst_png


def make_dimmed_cutout(cutout_png: Path, dimmed_png: Path, brightness: float = 0.72) -> Path:
    """Create a slightly dimmed copy of an RGBA character cutout for inactive-speaker turns."""
    dimmed_png.parent.mkdir(parents=True, exist_ok=True)
    if dimmed_png.exists() and dimmed_png.stat().st_mtime >= cutout_png.stat().st_mtime:
        return dimmed_png

    with Image.open(cutout_png) as im:
        rgba = im.convert("RGBA")
        r, g, b, a = rgba.split()
        rgb = Image.merge("RGB", (r, g, b))
        dim_rgb = ImageEnhance.Brightness(rgb).enhance(brightness)
        dr, dg, db = dim_rgb.split()
        out = Image.merge("RGBA", (dr, dg, db, a))
        out.save(dimmed_png, format="PNG")
    return dimmed_png


def _run_sadtalker(character_png: Path, audio_wav: Path, work_dir: Path) -> Path | None:
    """Run local SadTalker inference on RTX 3090 inside .venv-lipsync and cache MP4."""
    cached_mp4 = work_dir / f"st_{character_png.stem}_{audio_wav.stem}.mp4"
    if cached_mp4.exists() and cached_mp4.stat().st_size > 0:
        return cached_mp4

    infer_script = SADTALKER_DIR / "inference.py"
    if not LIPSYNC_VENV_PY.exists() or not infer_script.exists():
        print(
            "[WARN] SadTalker (.venv-lipsync or tools/SadTalker/inference.py) not found; "
            "falling back to animate mode.",
            flush=True,
        )
        return None

    out_dir = work_dir / f"st_raw_{character_png.stem}_{audio_wav.stem}"
    out_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    if TOOLS_BIN_DIR.is_dir():
        env["PATH"] = f"{TOOLS_BIN_DIR}{os.pathsep}{env.get('PATH', '')}"

    cmd = [
        str(LIPSYNC_VENV_PY),
        str(infer_script),
        "--driven_audio",
        str(audio_wav.resolve()),
        "--source_image",
        str(character_png.resolve()),
        "--result_dir",
        str(out_dir.resolve()),
        "--preprocess",
        "full",
        "--still",
        "--size",
        "256",
        "--expression_scale",
        "1.1",
    ]
    print(f"[SadTalker] Lip-syncing {character_png.name} with {audio_wav.name} ...", flush=True)
    res = subprocess.run(cmd, cwd=str(SADTALKER_DIR), env=env, capture_output=True, text=True)
    mp4s = sorted(out_dir.rglob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)
    if res.returncode == 0 and mp4s:
        shutil.copy2(mp4s[0], cached_mp4)
        return cached_mp4

    tail_err = (res.stderr or res.stdout or "").strip()[-800:]
    print(f"[WARN] SadTalker failed ({res.returncode}): {tail_err}\nFalling back to animate.", flush=True)
    return None


def prepare_speaker_asset(
    mode: str,
    character_png: Path,
    audio_wav: Path,
    work_dir: Path,
    cutout_dir: Path,
    active: bool,
    target_height: int = 510,
    character_key: str | None = None,
) -> dict[str, Any]:
    """Return either a chroma-keyed RGBA image asset or a video asset for FFmpeg compositing."""
    char_key = character_key or character_png.stem.rsplit("_", 1)[0]

    if mode == "motion":
        primary = MOTIONS_DIR / f"{char_key}_{'talk' if active else 'idle'}.mp4"
        fallback = MOTIONS_DIR / f"{char_key}_talk.mp4"
        motion_mp4 = primary if primary.exists() else (fallback if fallback.exists() else None)
        if motion_mp4 is not None:
            return {
                "type": "video",
                "path": motion_mp4,
                "loop": True,
                "chromakey": True,
                "crop_square": True,
                "active": active,
                "target_height": target_height,
            }
        print(
            f"[INFO] Motion loop not found for '{char_key}' in {MOTIONS_DIR}; falling back to animate PNG.",
            flush=True,
        )

    if mode == "sadtalker" and active:
        st_mp4 = _run_sadtalker(character_png, audio_wav, work_dir)
        if st_mp4 is not None:
            return {
                "type": "video",
                "path": st_mp4,
                "loop": False,
                "chromakey": True,
                "crop_square": False,
                "active": True,
                "target_height": target_height,
            }

    if active and mode == "liveportrait":
        lp_dir = Path(os.environ.get("LIVEPORTRAIT_DIR", ""))
        lp_script = lp_dir / "inference.py"
        if lp_dir.is_dir() and lp_script.exists():
            out_dir = work_dir / f"lp_{character_png.stem}_{audio_wav.stem}"
            out_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                sys.executable,
                str(lp_script),
                "-s",
                str(character_png),
                "-d",
                str(audio_wav),
                "-o",
                str(out_dir),
            ]
            res = subprocess.run(cmd, cwd=str(lp_dir), capture_output=True, text=True)
            mp4s = sorted(out_dir.glob("*.mp4"))
            if res.returncode == 0 and mp4s:
                return {
                    "type": "video",
                    "path": mp4s[0],
                    "loop": False,
                    "chromakey": True,
                    "crop_square": False,
                    "active": True,
                    "target_height": target_height,
                }
            print(
                f"[WARN] LivePortrait invocation did not produce MP4 ({res.returncode}); falling back to animate mode.",
                flush=True,
            )
        else:
            print(
                "[INFO] LIVEPORTRAIT_DIR not configured or missing inference.py; using animate mode.",
                flush=True,
            )

    if active and mode == "echomimic":
        em_dir = Path(os.environ.get("ECHOMIMIC_DIR", ""))
        em_script = em_dir / "infer.py"
        if em_dir.is_dir() and em_script.exists():
            out_mp4 = work_dir / f"em_{character_png.stem}_{audio_wav.stem}.mp4"
            cmd = [
                sys.executable,
                str(em_script),
                "--ref_image",
                str(character_png),
                "--audio",
                str(audio_wav),
                "--output",
                str(out_mp4),
            ]
            res = subprocess.run(cmd, cwd=str(em_dir), capture_output=True, text=True)
            if res.returncode == 0 and out_mp4.exists():
                return {
                    "type": "video",
                    "path": out_mp4,
                    "loop": False,
                    "chromakey": True,
                    "crop_square": False,
                    "active": True,
                    "target_height": target_height,
                }
            print(
                f"[WARN] EchoMimicV2 invocation failed ({res.returncode}); falling back to animate mode.",
                flush=True,
            )
        else:
            print(
                "[INFO] ECHOMIMIC_DIR not configured or missing infer.py; using animate mode.",
                flush=True,
            )

    cutout_path = chroma_key_to_rgba(
        character_png,
        cutout_dir / f"{character_png.stem}_cutout_{target_height}.png",
        target_height=target_height,
    )

    if not active:
        dim_path = make_dimmed_cutout(
            cutout_path,
            cutout_dir / f"{character_png.stem}_dim_{target_height}.png",
        )
        return {
            "type": "image",
            "path": dim_path,
            "active": False,
            "target_height": target_height,
        }

    return {
        "type": "image",
        "path": cutout_path,
        "active": True,
        "target_height": target_height,
    }
