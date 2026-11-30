"""Render a 1080x1920 vertical BIASMATE short-form video from a dialogue JSON script."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

import edge_tts
import imageio_ffmpeg
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lipsync_adapter import prepare_speaker_asset  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHARACTERS_DIR = PROJECT_ROOT / "characters"
CUTOUTS_DIR = CHARACTERS_DIR / "_cutouts"
FANCAMS_DIR = PROJECT_ROOT / "fancams"
AUDIO_DIR = PROJECT_ROOT / "audio"
OUTPUT_DIR = PROJECT_ROOT / "output"

WIDTH = 1080
TOP_HEIGHT = 1248  # 65% of 1920
BOTTOM_HEIGHT = 672  # 35% of 1920
TOTAL_HEIGHT = 1920
FPS = 30

SPEAKER_LABELS_BY_LANG = {
    "ko": {
        "fan_male": "민준 · K-POP FAN",
        "fan_female": "서연 · K-POP FAN",
        "idol_male": "IDOL BOY",
        "idol_female": "IDOL GIRL",
    },
    "en": {
        "fan_male": "MINJUN · K-POP FAN",
        "fan_female": "SEOYEON · K-POP FAN",
        "idol_male": "IDOL BOY",
        "idol_female": "IDOL GIRL",
    },
}
SPEAKER_LABELS = SPEAKER_LABELS_BY_LANG["ko"]

DEFAULT_VOICES_BY_LANG = {
    "ko": {
        "fan_male": "ko-KR-InJoonNeural",
        "idol_male": "ko-KR-InJoonNeural",
        "fan_female": "ko-KR-SunHiNeural",
        "idol_female": "ko-KR-SunHiNeural",
    },
    "en": {
        "fan_male": "en-US-AndrewNeural",
        "idol_male": "en-US-AndrewNeural",
        "fan_female": "en-US-AvaNeural",
        "idol_female": "en-US-AvaNeural",
    },
}
DEFAULT_VOICES = DEFAULT_VOICES_BY_LANG["ko"]


def resolve_ffmpeg() -> str:
    exe = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
    if not exe or not Path(exe).exists():
        raise RuntimeError("FFmpeg executable could not be found.")
    return exe


def detect_video_encoder(ffmpeg_exe: str) -> list[str]:
    """Use h264_nvenc on RTX 3090 when working, otherwise fall back cleanly to libx264."""
    enc_check = subprocess.run(
        [ffmpeg_exe, "-hide_banner", "-encoders"],
        capture_output=True,
        text=True,
    )
    if "h264_nvenc" in enc_check.stdout:
        probe = subprocess.run(
            [
                ffmpeg_exe,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:d=0.1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            return ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]


def run_ffmpeg(ffmpeg_exe: str, args: list[str]) -> None:
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", *args]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed ({res.returncode}):\n{' '.join(cmd)}\n{res.stderr}")


def _has_hangul(text: str) -> bool:
    return any("\uac00" <= c <= "\ud7a3" or "\u3130" <= c <= "\u318f" for c in text)


def find_font(size: int, lang: str = "ko", text: str = "") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if lang == "en" and not _has_hangul(text):
        candidates = [
            Path(r"C:\Windows\Fonts\segoeuib.ttf"),
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
            Path(r"C:\Windows\Fonts\malgunbd.ttf"),
        ]
    else:
        candidates = [
            Path(r"C:\Windows\Fonts\malgunbd.ttf"),
            Path(r"C:\Windows\Fonts\malgun.ttf"),
            Path(r"C:\Windows\Fonts\NGULIM.TTF"),
        ]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size=size)
    return ImageFont.load_default()


def find_korean_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return find_font(size, lang="ko")


def _normalize_rate(raw: str | None) -> str:
    val = (raw or "+0%").strip()
    if re.fullmatch(r"[+-]\d{1,2}%", val):
        return val
    return "+0%"


async def _synthesize_edge_tts(text: str, voice: str, out_mp3: Path, rate: str = "+0%") -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_mp3))


def generate_line_audio(
    ffmpeg_exe: str,
    idx: int,
    text: str,
    voice: str,
    pause_after: float,
    work_dir: Path,
    rate: str = "+0%",
) -> tuple[Path, int, float]:
    """Generate MP3 via edge-tts, convert to frame-aligned 48kHz stereo WAV, return (wav, frames, dur)."""
    raw_mp3 = work_dir / f"line_{idx:02d}.mp3"
    raw_wav = work_dir / f"line_{idx:02d}_raw.wav"
    aligned_wav = work_dir / f"line_{idx:02d}.wav"

    asyncio.run(_synthesize_edge_tts(text, voice, raw_mp3, rate=rate))

    run_ffmpeg(
        ffmpeg_exe,
        [
            "-i",
            str(raw_mp3),
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(raw_wav),
        ],
    )

    with wave.open(str(raw_wav), "rb") as wf:
        speech_dur = wf.getnframes() / float(wf.getframerate())

    target_frames = max(15, math.ceil((speech_dur + max(0.0, pause_after)) * FPS))
    aligned_dur = target_frames / float(FPS)

    run_ffmpeg(
        ffmpeg_exe,
        [
            "-i",
            str(raw_wav),
            "-af",
            f"apad=whole_dur={aligned_dur:.6f}",
            "-t",
            f"{aligned_dur:.6f}",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(aligned_wav),
        ],
    )
    return aligned_wav, target_frames, aligned_dur


def build_bottom_backdrop(out_png: Path, brand_text: str) -> Path:
    """Create sleek branded 1080x672 gradient stage backdrop with BIASMATE.COM badge."""
    img = Image.new("RGBA", (WIDTH, BOTTOM_HEIGHT), (15, 11, 30, 255))
    draw = ImageDraw.Draw(img)

    for y in range(BOTTOM_HEIGHT):
        ratio = y / max(1, BOTTOM_HEIGHT - 1)
        r = int(28 * (1 - ratio) + 11 * ratio)
        g = int(16 * (1 - ratio) + 12 * ratio)
        b = int(58 * (1 - ratio) + 26 * ratio)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b, 255))

    for x in range(WIDTH):
        t = x / max(1, WIDTH - 1)
        r = int(255 * (1 - t) + 138 * t)
        g = int(68 * (1 - t) + 92 * t)
        b = int(174 * (1 - t) + 255 * t)
        draw.line([(x, 0), (x, 7)], fill=(r, g, b, 255))

    draw.rectangle([0, BOTTOM_HEIGHT - 110, WIDTH, BOTTOM_HEIGHT], fill=(10, 8, 22, 210))

    font = find_korean_font(26)
    bbox = draw.textbbox((0, 0), brand_text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = 28, 10
    dot_r = 5
    dot_gap = 12
    pill_w = tw + pad_x * 2 + dot_r * 2 + dot_gap
    pill_h = th + pad_y * 2
    px0 = (WIDTH - pill_w) // 2
    py0 = 18
    draw.rounded_rectangle(
        [px0, py0, px0 + pill_w, py0 + pill_h],
        radius=pill_h // 2,
        fill=(10, 10, 18, 235),
        outline=(255, 230, 0, 255),
        width=3,
    )
    cx = px0 + pad_x + dot_r
    cy = py0 + pill_h // 2
    draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(255, 230, 0, 255))
    tx = cx + dot_r + dot_gap
    ty = py0 + pad_y - bbox[1]
    if brand_text.upper().endswith(".COM"):
        head = brand_text[:-4]
        tail = brand_text[-4:]
        hw = draw.textbbox((0, 0), head, font=font)[2] - draw.textbbox((0, 0), head, font=font)[0]
        draw.text((tx, ty), head, font=font, fill=(255, 230, 0, 255))
        draw.text((tx + hw, ty), tail, font=font, fill=(255, 255, 255, 255))
    else:
        draw.text((tx, ty), brand_text, font=font, fill=(255, 230, 0, 255))

    img.save(out_png, format="PNG")
    return out_png


def wrap_korean_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int
) -> list[str]:
    words = text.strip().split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip() if current else word
        w = draw.textbbox((0, 0), candidate, font=font)[2]
        if w <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [text]


def build_subtitle_overlay(
    out_png: Path,
    speaker_key: str,
    text: str,
    is_left: bool,
    lang: str = "ko",
) -> Path:
    """Create a 1080x672 transparent PNG with speaker name badge and large bold subtitle."""
    overlay = Image.new("RGBA", (WIDTH, BOTTOM_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    labels_map = SPEAKER_LABELS_BY_LANG.get(lang, SPEAKER_LABELS_BY_LANG["ko"])
    label = labels_map.get(speaker_key, speaker_key.upper())

    sub_font = find_font(42 if lang == "en" else 44, lang=lang, text=text)
    badge_font = find_font(22, lang=lang, text=label)

    lines = wrap_korean_text(draw, text, sub_font, max_width=920)
    line_heights = []
    line_widths = []
    for ln in lines:
        bb = draw.textbbox((0, 0), ln, font=sub_font)
        line_widths.append(bb[2] - bb[0])
        line_heights.append(bb[3] - bb[1])

    line_gap = 12
    text_block_h = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    box_w = min(990, max(line_widths) + 72)
    box_h = text_block_h + 44
    box_x0 = (WIDTH - box_w) // 2
    box_y1 = BOTTOM_HEIGHT - 24
    box_y0 = box_y1 - box_h

    draw.rounded_rectangle(
        [box_x0, box_y0, box_x0 + box_w, box_y1],
        radius=26,
        fill=(12, 10, 26, 220),
        outline=(255, 86, 186, 230),
        width=3,
    )

    lbb = draw.textbbox((0, 0), label, font=badge_font)
    lw = lbb[2] - lbb[0]
    lh = lbb[3] - lbb[1]
    bx0 = box_x0 + 24 if is_left else (box_x0 + box_w - lw - 56)
    by1 = box_y0 + 10
    by0 = by1 - (lh + 16)
    badge_color = (94, 114, 255, 245) if is_left else (255, 72, 168, 245)
    draw.rounded_rectangle(
        [bx0, by0, bx0 + lw + 32, by1],
        radius=16,
        fill=badge_color,
        outline=(255, 255, 255, 220),
        width=2,
    )
    draw.text((bx0 + 16, by0 + 8 - lbb[1]), label, font=badge_font, fill=(255, 255, 255, 255))

    cur_y = box_y0 + 22
    for ln, lw_i, lh_i in zip(lines, line_widths, line_heights):
        bb = draw.textbbox((0, 0), ln, font=sub_font)
        tx = (WIDTH - lw_i) // 2
        ty = cur_y - bb[1]
        draw.text(
            (tx, ty),
            ln,
            font=sub_font,
            fill=(255, 255, 255, 255),
            stroke_width=4,
            stroke_fill=(12, 8, 24, 255),
        )
        cur_y += lh_i + line_gap

    overlay.save(out_png, format="PNG")
    return out_png


def resolve_character_png(character_key: str, expression: str) -> Path:
    exact = CHARACTERS_DIR / f"{character_key}_{expression}.png"
    if exact.exists():
        return exact
    fallback = CHARACTERS_DIR / f"{character_key}_smile.png"
    if fallback.exists():
        return fallback
    matches = sorted(CHARACTERS_DIR.glob(f"{character_key}_*.png"))
    if matches:
        return matches[0]
    raise FileNotFoundError(
        f"No character image found for '{character_key}' (expression='{expression}') in {CHARACTERS_DIR}. "
        "Run scripts/generate_characters.py first."
    )


def _draw_news_card_png(out_png: Path, news_card: dict[str, Any], lang: str = "ko") -> Path:
    """Render a broadcast-grade 1080x1248 K-POP News / Ranking card for the top 65% panel."""
    img = Image.new("RGBA", (WIDTH, TOP_HEIGHT), (14, 10, 30, 255))
    draw = ImageDraw.Draw(img)

    for y in range(TOP_HEIGHT):
        t = y / max(1, TOP_HEIGHT - 1)
        r = int(28 * (1 - t) + 12 * t)
        g = int(14 * (1 - t) + 10 * t)
        b = int(68 * (1 - t) + 32 * t)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b, 255))

    # Decorative studio spotlight glow circles
    draw.ellipse([-140, -120, 560, 580], fill=(120, 44, 190, 48))
    draw.ellipse([540, 620, 1240, 1320], fill=(255, 68, 174, 34))

    # Optional background image inside top card
    img_path_str = (news_card.get("image") or "").strip()
    if img_path_str:
        img_path = Path(img_path_str) if Path(img_path_str).is_absolute() else (PROJECT_ROOT / img_path_str)
        if img_path.exists():
            with Image.open(img_path) as bg_im:
                bg_rgba = bg_im.convert("RGBA")
                scale = max(WIDTH / bg_rgba.width, TOP_HEIGHT / bg_rgba.height)
                resized = bg_rgba.resize(
                    (int(bg_rgba.width * scale), int(bg_rgba.height * scale)),
                    Image.Resampling.LANCZOS,
                )
                left = (resized.width - WIDTH) // 2
                top = (resized.height - TOP_HEIGHT) // 2
                cropped = resized.crop((left, top, left + WIDTH, top + TOP_HEIGHT))
                darkened = Image.new("RGBA", (WIDTH, TOP_HEIGHT), (12, 10, 28, 175))
                img = Image.alpha_composite(cropped, darkened)
                draw = ImageDraw.Draw(img)

    # Outer frame card inside YouTube Shorts / IG Reels top safe zone
    card_x0, card_y0, card_x1, card_y1 = 56, 130, WIDTH - 56, TOP_HEIGHT - 56
    draw.rounded_rectangle(
        [card_x0, card_y0, card_x1, card_y1],
        radius=36,
        fill=(14, 12, 32, 215),
        outline=(255, 230, 0, 220),
        width=3,
    )

    badge_text = (news_card.get("badge") or "K-POP TREND BRIEF").strip()
    badge_font = find_font(28, lang=lang, text=badge_text)
    bbb = draw.textbbox((0, 0), badge_text, font=badge_font)
    bw, bh = bbb[2] - bbb[0], bbb[3] - bbb[1]
    bx0 = (WIDTH - (bw + 52)) // 2
    by0 = card_y0 + 36
    draw.rounded_rectangle(
        [bx0, by0, bx0 + bw + 52, by0 + bh + 24],
        radius=(bh + 24) // 2,
        fill=(255, 230, 0, 255),
    )
    draw.text((bx0 + 26, by0 + 12 - bbb[1]), badge_text, font=badge_font, fill=(10, 10, 18, 255))

    default_headline = "Today's K-POP Hot Issue" if lang == "en" else "오늘의 K-POP 핫이슈"
    headline = (news_card.get("headline") or default_headline).strip()
    head_font = find_font(50 if lang == "en" else 54, lang=lang, text=headline)
    head_lines = wrap_korean_text(draw, headline, head_font, max_width=860)[:3]
    cur_y = by0 + bh + 54
    for hl in head_lines:
        hbb = draw.textbbox((0, 0), hl, font=head_font)
        hw, hh = hbb[2] - hbb[0], hbb[3] - hbb[1]
        draw.text(
            ((WIDTH - hw) // 2, cur_y - hbb[1]),
            hl,
            font=head_font,
            fill=(255, 255, 255, 255),
            stroke_width=4,
            stroke_fill=(8, 6, 18, 255),
        )
        cur_y += hh + 16

    # Accent divider line
    cur_y += 14
    draw.rounded_rectangle([140, cur_y, WIDTH - 140, cur_y + 4], radius=2, fill=(255, 230, 0, 210))
    cur_y += 38

    points = [str(p).strip() for p in (news_card.get("points") or []) if str(p).strip()][:3]
    pt_font = find_font(31 if lang == "en" else 33, lang=lang, text=" ".join(points))
    num_font = find_font(28, lang=lang)

    for idx, pt in enumerate(points, start=1):
        pt_lines = wrap_korean_text(draw, pt, pt_font, max_width=700)[:2]
        line_hs = [draw.textbbox((0, 0), ln, font=pt_font)[3] - draw.textbbox((0, 0), ln, font=pt_font)[1] for ln in pt_lines]
        row_h = max(92, sum(line_hs) + 12 * max(0, len(pt_lines) - 1) + 40)
        if cur_y + row_h > card_y1 - 24:
            break

        rx0, rx1 = card_x0 + 36, card_x1 - 36
        draw.rounded_rectangle(
            [rx0, cur_y, rx1, cur_y + row_h],
            radius=22,
            fill=(26, 22, 54, 235),
            outline=(138, 92, 255, 190),
            width=2,
        )

        # Number badge circle
        cx = rx0 + 48
        cy = cur_y + row_h // 2
        draw.ellipse([cx - 24, cy - 24, cx + 24, cy + 24], fill=(255, 230, 0, 255))
        n_txt = str(idx)
        nbb = draw.textbbox((0, 0), n_txt, font=num_font)
        nw, nh = nbb[2] - nbb[0], nbb[3] - nbb[1]
        draw.text((cx - nw // 2 - nbb[0], cy - nh // 2 - nbb[1]), n_txt, font=num_font, fill=(10, 10, 18, 255))

        tx = rx0 + 96
        total_txt_h = sum(line_hs) + 10 * max(0, len(pt_lines) - 1)
        ty = cur_y + (row_h - total_txt_h) // 2
        for ln, lh in zip(pt_lines, line_hs):
            lbb = draw.textbbox((0, 0), ln, font=pt_font)
            draw.text((tx, ty - lbb[1]), ln, font=pt_font, fill=(244, 244, 255, 255))
            ty += lh + 10

        cur_y += row_h + 22

    img.convert("RGB").save(out_png, format="PNG")
    return out_png


def build_top_fancam_video(
    ffmpeg_exe: str,
    fancam_path: Path | None,
    fancam_fit: str,
    total_frames: int,
    work_dir: Path,
    encoder_args: list[str],
    news_card: dict[str, Any] | None = None,
    lang: str = "ko",
) -> Path:
    """Prepare the muted 1080x1248 top 65% fancam or K-POP news card clip matching exact total frames."""
    top_out = work_dir / "top_fancam.mp4"
    total_dur = total_frames / float(FPS)

    if fancam_path and fancam_path.exists():
        if fancam_fit == "cover":
            vf = (
                f"scale={WIDTH}:{TOP_HEIGHT}:force_original_aspect_ratio=increase,"
                f"crop={WIDTH}:{TOP_HEIGHT},fps={FPS},setsar=1,format=yuv420p"
            )
        else:
            vf = (
                f"scale={WIDTH}:{TOP_HEIGHT}:force_original_aspect_ratio=decrease,"
                f"pad={WIDTH}:{TOP_HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=#0D0B1A,"
                f"fps={FPS},setsar=1,format=yuv420p"
            )
        run_ffmpeg(
            ffmpeg_exe,
            [
                "-stream_loop",
                "-1",
                "-i",
                str(fancam_path),
                "-an",
                "-vf",
                vf,
                "-frames:v",
                str(total_frames),
                "-t",
                f"{total_dur:.6f}",
                *encoder_args,
                str(top_out),
            ],
        )
        return top_out

    placeholder_png = work_dir / "fancam_placeholder.png"
    if news_card and (news_card.get("headline") or news_card.get("points")):
        _draw_news_card_png(placeholder_png, news_card, lang=lang)
    else:
        img = Image.new("RGB", (WIDTH, TOP_HEIGHT), (16, 12, 34))
        draw = ImageDraw.Draw(img)
        for y in range(TOP_HEIGHT):
            t = y / max(1, TOP_HEIGHT - 1)
            draw.line([(0, y), (WIDTH, y)], fill=(int(24 + 14 * t), int(14 + 10 * t), int(54 + 28 * t)))

        draw.rounded_rectangle(
            [72, 160, WIDTH - 72, TOP_HEIGHT - 160],
            radius=36,
            fill=(22, 18, 48),
            outline=(255, 86, 186),
            width=4,
        )
        title_font = find_font(54, lang=lang)
        sub_font = find_font(30 if lang == "en" else 32, lang=lang)
        if lang == "en":
            lines = [
                ("BIASMATE FANCAM SLOT (65%)", title_font, (255, 130, 208)),
                ("Drop a fancam clip into fancams/", sub_font, (240, 240, 255)),
                ("Auto-composited muted with watermark preserved", sub_font, (205, 205, 235)),
            ]
        else:
            lines = [
                ("BIASMATE FANCAM SLOT (65%)", title_font, (255, 130, 208)),
                ("fancams/ 폴더에 직캠 영상을 넣으면", sub_font, (240, 240, 255)),
                ("워터마크 유지 + 무음 상태로 자동 합성됩니다", sub_font, (205, 205, 235)),
            ]
        cy = TOP_HEIGHT // 2 - 110
        for txt, font, color in lines:
            bb = draw.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            draw.text(((WIDTH - tw) // 2, cy), txt, font=font, fill=color)
            cy += 84
        img.save(placeholder_png, format="PNG")

    run_ffmpeg(
        ffmpeg_exe,
        [
            "-loop",
            "1",
            "-i",
            str(placeholder_png),
            "-vf",
            f"fps={FPS},setsar=1,format=yuv420p",
            "-frames:v",
            str(total_frames),
            "-t",
            f"{total_dur:.6f}",
            *encoder_args,
            str(top_out),
        ],
    )
    return top_out


def _build_speaker_filter(idx: int, label: str, asset: dict[str, Any]) -> str:
    """Build FFmpeg filter chain for either static RGBA image or chroma-keyed video speaker."""
    if asset["type"] != "video":
        return f"[{idx}:v]fps={FPS},format=rgba[{label}]"

    steps: list[str] = []
    if asset.get("crop_square"):
        steps.append("crop='min(iw,ih*1.22)':'ih'")
    if asset.get("chromakey"):
        steps.append("chromakey=0x00FF00:0.20:0.08,despill=green")
    target_h = int(asset.get("target_height", 510))
    steps.append(f"scale=-1:{target_h}")
    steps.append("format=rgba")
    if not asset.get("active", True):
        # Preserve alpha while dimming inactive speaker
        steps.append("colorchannelmixer=rr=0.72:gg=0.72:bb=0.72:aa=1")
    steps.append(f"fps={FPS}")
    return f"[{idx}:v]" + ",".join(steps) + f"[{label}]"


def render_bottom_segment(
    ffmpeg_exe: str,
    idx: int,
    num_frames: int,
    backdrop_png: Path,
    left_asset: dict[str, Any],
    right_asset: dict[str, Any],
    subtitle_png: Path,
    left_active: bool,
    work_dir: Path,
    encoder_args: list[str],
) -> Path:
    """Render one dialogue segment for the bottom 1080x672 character + subtitle panel."""
    seg_out = work_dir / f"seg_{idx:02d}.mp4"
    dur = num_frames / float(FPS)

    inputs: list[str] = ["-loop", "1", "-t", f"{dur:.6f}", "-i", str(backdrop_png)]
    for asset in (left_asset, right_asset):
        if asset["type"] == "video":
            if asset.get("loop"):
                inputs.extend(["-stream_loop", "-1"])
            inputs.extend(["-t", f"{dur:.6f}", "-i", str(asset["path"])])
        else:
            inputs.extend(["-loop", "1", "-t", f"{dur:.6f}", "-i", str(asset["path"])])
    inputs.extend(["-loop", "1", "-t", f"{dur:.6f}", "-i", str(subtitle_png)])

    if left_asset["type"] == "video":
        left_y = "H-h"
    else:
        left_y = "H-h-10*abs(sin(8*t))" if left_active else "H-h"

    if right_asset["type"] == "video":
        right_y = "H-h"
    else:
        right_y = "H-h" if left_active else "H-h-10*abs(sin(8*t))"

    left_chain = _build_speaker_filter(1, "left", left_asset)
    right_chain = _build_speaker_filter(2, "right", right_asset)

    filter_complex = (
        f"[0:v]fps={FPS},format=rgba[bg];"
        f"{left_chain};"
        f"{right_chain};"
        f"[3:v]fps={FPS},format=rgba[sub];"
        f"[bg][left]overlay=x=10:y='{left_y}':eval=frame:shortest=1[s1];"
        f"[s1][right]overlay=x=W-w-10:y='{right_y}':eval=frame:shortest=1[s2];"
        f"[s2][sub]overlay=x=0:y=0,format=yuv420p,setsar=1[v]"
    )

    run_ffmpeg(
        ffmpeg_exe,
        [
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[v]",
            "-frames:v",
            str(num_frames),
            "-t",
            f"{dur:.6f}",
            *encoder_args,
            str(seg_out),
        ],
    )
    return seg_out


def resolve_fancam_path(cli_fancam: str | None, script_fancam: str | None) -> Path | None:
    if cli_fancam:
        p = Path(cli_fancam)
        return p if p.is_absolute() else (PROJECT_ROOT / p)
    if script_fancam:
        p = Path(script_fancam)
        return p if p.is_absolute() else (PROJECT_ROOT / p)
    for ext in ("*.mp4", "*.mov", "*.mkv", "*.webm"):
        found = sorted(FANCAMS_DIR.glob(ext))
        if found:
            return found[0]
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Render 1080x1920 BIASMATE vertical short MP4")
    parser.add_argument(
        "--script",
        default="scripts/sample_script.json",
        help="Path to dialogue JSON script",
    )
    parser.add_argument(
        "--output",
        default="output/biasmate_short.mp4",
        help="Path to output MP4",
    )
    parser.add_argument("--fancam", default=None, help="Override fancam video path")
    parser.add_argument(
        "--fancam-fit",
        choices=("contain", "cover"),
        default=None,
        help="Override fancam framing mode (default: contain to preserve watermarks)",
    )
    parser.add_argument(
        "--lipsync",
        choices=("animate", "motion", "sadtalker", "liveportrait", "echomimic"),
        default="animate",
        help="Speaker animation/lip-sync mode",
    )
    parser.add_argument(
        "--lang",
        choices=("ko", "en"),
        default=None,
        help="Language override (ko or en); defaults to script JSON 'lang' or ko",
    )
    parser.add_argument(
        "--speech-rate",
        default=None,
        help="Edge-TTS speaking rate override, e.g. +20%",
    )
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    script_path = Path(args.script)
    if not script_path.is_absolute():
        script_path = PROJECT_ROOT / script_path
    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    with open(script_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    lang = "en" if str(args.lang or data.get("lang") or "ko").lower() == "en" else "ko"
    speech_rate = _normalize_rate(args.speech_rate or data.get("speech_rate") or "+0%")
    voices_map = DEFAULT_VOICES_BY_LANG[lang]

    lines = data.get("lines", [])
    if not lines:
        raise ValueError(f"No dialogue lines found in {script_path}")

    ffmpeg_exe = resolve_ffmpeg()
    encoder_args = detect_video_encoder(ffmpeg_exe)
    print(
        f"[INFO] FFmpeg: {ffmpeg_exe} | Video encoder: {encoder_args[1]} | Mode: {args.lipsync} | Lang: {lang} | Rate: {speech_rate}",
        flush=True,
    )

    work_dir = AUDIO_DIR / f"{script_path.stem}_{args.lipsync}"
    work_dir.mkdir(parents=True, exist_ok=True)
    CUTOUTS_DIR.mkdir(parents=True, exist_ok=True)

    backdrop_png = build_bottom_backdrop(
        work_dir / "backdrop.png",
        brand_text=data.get("brand_text", "BIASMATE.COM"),
    )

    left_char = data.get("left_character", "fan_male")
    right_char = data.get("right_character", "fan_female")
    last_expr = {left_char: "smile", right_char: "smile"}

    wav_files: list[Path] = []
    segment_videos: list[Path] = []
    total_frames = 0

    for idx, line in enumerate(lines, start=1):
        speaker = line["speaker"]
        expr = line.get("expression", "smile")
        voice = line.get("voice") or voices_map.get(speaker, voices_map["fan_female"])
        text = line["text"]
        pause_after = float(line.get("pause_after", 0.2))
        line_rate = _normalize_rate(line.get("rate") or speech_rate)
        last_expr[speaker] = expr

        print(f"[TTS {idx}/{len(lines)}] ({speaker}, {line_rate}) {text}", flush=True)
        wav_path, num_frames, _ = generate_line_audio(
            ffmpeg_exe, idx, text, voice, pause_after, work_dir, rate=line_rate
        )
        wav_files.append(wav_path)
        total_frames += num_frames

        left_active = speaker == left_char
        left_png = resolve_character_png(left_char, last_expr.get(left_char, "smile"))
        right_png = resolve_character_png(right_char, last_expr.get(right_char, "smile"))

        left_asset = prepare_speaker_asset(
            mode=args.lipsync,
            character_png=left_png,
            audio_wav=wav_path,
            work_dir=work_dir,
            cutout_dir=CUTOUTS_DIR,
            active=left_active,
            target_height=465 if left_active else 430,
            character_key=left_char,
        )
        right_asset = prepare_speaker_asset(
            mode=args.lipsync,
            character_png=right_png,
            audio_wav=wav_path,
            work_dir=work_dir,
            cutout_dir=CUTOUTS_DIR,
            active=not left_active,
            target_height=465 if not left_active else 430,
            character_key=right_char,
        )

        sub_png = build_subtitle_overlay(
            work_dir / f"sub_{idx:02d}.png",
            speaker_key=speaker,
            text=text,
            is_left=left_active,
            lang=lang,
        )

        seg_mp4 = render_bottom_segment(
            ffmpeg_exe=ffmpeg_exe,
            idx=idx,
            num_frames=num_frames,
            backdrop_png=backdrop_png,
            left_asset=left_asset,
            right_asset=right_asset,
            subtitle_png=sub_png,
            left_active=left_active,
            work_dir=work_dir,
            encoder_args=encoder_args,
        )
        segment_videos.append(seg_mp4)

    audio_list = work_dir / "audio_concat.txt"
    audio_list.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in wav_files),
        encoding="utf-8",
    )
    full_wav = work_dir / "full_dialogue.wav"
    run_ffmpeg(
        ffmpeg_exe,
        ["-f", "concat", "-safe", "0", "-i", str(audio_list), "-c", "copy", str(full_wav)],
    )

    video_list = work_dir / "video_concat.txt"
    video_list.write_text(
        "\n".join(f"file '{p.resolve().as_posix()}'" for p in segment_videos),
        encoding="utf-8",
    )
    bottom_all = work_dir / "bottom_all.mp4"
    run_ffmpeg(
        ffmpeg_exe,
        ["-f", "concat", "-safe", "0", "-i", str(video_list), "-c", "copy", str(bottom_all)],
    )

    news_card = data.get("news_card")
    fancam_path = None if (news_card and not args.fancam and not data.get("fancam")) else resolve_fancam_path(args.fancam, data.get("fancam"))
    fancam_fit = args.fancam_fit or data.get("fancam_fit", "contain")
    top_label = fancam_path if fancam_path else ("NEWS-CARD" if news_card else "AUTO-PLACEHOLDER")
    print(
        f"[TOP] Fancam: {top_label} (fit={fancam_fit})",
        flush=True,
    )
    top_mp4 = build_top_fancam_video(
        ffmpeg_exe=ffmpeg_exe,
        fancam_path=fancam_path,
        fancam_fit=fancam_fit,
        total_frames=total_frames,
        work_dir=work_dir,
        encoder_args=encoder_args,
        news_card=news_card,
        lang=lang,
    )

    print(f"[FINAL] Compositing {WIDTH}x{TOTAL_HEIGHT} ({total_frames / FPS:.2f}s) -> {out_path}", flush=True)
    run_ffmpeg(
        ffmpeg_exe,
        [
            "-i",
            str(top_mp4),
            "-i",
            str(bottom_all),
            "-i",
            str(full_wav),
            "-filter_complex",
            "[0:v][1:v]vstack=inputs=2,format=yuv420p[v]",
            "-map",
            "[v]",
            "-map",
            "2:a",
            *encoder_args,
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
    )
    print(f"[DONE] Saved short video: {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
