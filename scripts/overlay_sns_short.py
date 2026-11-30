"""Composite high-contrast Korean hook, synced subtitles, and BIASMATE.COM CTA onto raw 1080p Omni short."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import wave
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WIDTH = 1080
HEIGHT = 1920
FPS = 30


DEFAULTS_BY_LANG = {
    "ko": {
        "hook_top": "아직도 몰랐어?!",
        "hook_sub": "K-POP 팬들 요즘 다 여기서 본대",
        "cta_sub": "최애 소식 · 레전드 직캠 한곳에",
        "female": "서연",
        "male": "민준",
        "cta": "댓글 참여",
    },
    "en": {
        "hook_top": "WAIT, YOU DIDN'T KNOW?!",
        "hook_sub": "Where K-POP fans find every fancam",
        "cta_sub": "Bias news & iconic fancams in one place",
        "female": "SEOYEON",
        "male": "MINJUN",
        "cta": "COMMENT",
    },
}


def resolve_ffmpeg() -> str:
    local_bin = PROJECT_ROOT / "tools" / "bin" / "ffmpeg.exe"
    if local_bin.exists():
        return str(local_bin)
    return shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()


def _has_hangul(text: str) -> bool:
    return any("\uac00" <= c <= "\ud7a3" or "\u3130" <= c <= "\u318f" for c in text)


def find_font(size: int, lang: str = "ko", text: str = "") -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if lang == "en" and not _has_hangul(text):
        candidates = (
            Path(r"C:\Windows\Fonts\segoeuib.ttf"),
            Path(r"C:\Windows\Fonts\arialbd.ttf"),
            Path(r"C:\Windows\Fonts\malgunbd.ttf"),
        )
    else:
        candidates = (
            Path(r"C:\Windows\Fonts\malgunbd.ttf"),
            Path(r"C:\Windows\Fonts\malgun.ttf"),
            Path(r"C:\Windows\Fonts\NGULIM.TTF"),
        )
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def find_korean_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return find_font(size, lang="ko")


def _fit_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    start_size: int,
    min_size: int,
    max_w: int,
    lang: str,
) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for size in range(start_size, min_size - 1, -2):
        font = find_font(size, lang=lang, text=text)
        bb = draw.textbbox((0, 0), text, font=font)
        if (bb[2] - bb[0]) <= max_w:
            return font
    return find_font(min_size, lang=lang, text=text)


def wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_w: int) -> list[str]:
    words = text.strip().split()
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}".strip() if cur else w
        if draw.textbbox((0, 0), cand, font=font)[2] <= max_w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [text]


def draw_hook_banner(
    out_png: Path,
    hook_top: str = "",
    hook_sub: str = "",
    lang: str = "ko",
) -> Path:
    """0.0s–3.8s high-contrast top viral hook inside Shorts/Reels safe zone."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    defaults = DEFAULTS_BY_LANG.get(lang, DEFAULTS_BY_LANG["ko"])
    t1 = hook_top.strip() or defaults["hook_top"]
    t2 = hook_sub.strip() or defaults["hook_sub"]

    f_big = _fit_font(draw, t1, start_size=54 if lang == "en" else 58, min_size=34, max_w=870, lang=lang)
    f_sub = _fit_font(draw, t2, start_size=30 if lang == "en" else 32, min_size=22, max_w=870, lang=lang)

    b1 = draw.textbbox((0, 0), t1, font=f_big)
    b2 = draw.textbbox((0, 0), t2, font=f_sub)
    w1, h1 = b1[2] - b1[0], b1[3] - b1[1]
    w2, h2 = b2[2] - b2[0], b2[3] - b2[1]

    box_w = min(960, max(w1, w2) + 84)
    box_h = h1 + h2 + 64
    x0 = (WIDTH - box_w) // 2
    y0 = 185

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=28,
        fill=(10, 10, 18, 232),
        outline=(255, 230, 0, 255),
        width=4,
    )
    draw.text(
        ((WIDTH - w1) // 2, y0 + 22 - b1[1]),
        t1,
        font=f_big,
        fill=(255, 230, 0, 255),
        stroke_width=4,
        stroke_fill=(0, 0, 0, 255),
    )
    draw.text(
        ((WIDTH - w2) // 2, y0 + 22 + h1 + 16 - b2[1]),
        t2,
        font=f_sub,
        fill=(255, 255, 255, 255),
        stroke_width=2,
        stroke_fill=(0, 0, 0, 255),
    )
    img.save(out_png, format="PNG")
    return out_png


def draw_mid_brand_pill(out_png: Path) -> Path:
    """3.8s–11.2s compact high-contrast top brand pill."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font = find_korean_font(28)
    p1 = "BIASMATE"
    p2 = ".COM"
    b1 = draw.textbbox((0, 0), p1, font=font)
    b2 = draw.textbbox((0, 0), p2, font=font)
    w1, h1 = b1[2] - b1[0], b1[3] - b1[1]
    w2 = b2[2] - b2[0]

    dot_r = 6
    gap = 12
    inner_w = dot_r * 2 + gap + w1 + w2
    box_w = inner_w + 48
    box_h = h1 + 26
    x0 = (WIDTH - box_w) // 2
    y0 = 175

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=box_h // 2,
        fill=(10, 10, 18, 222),
        outline=(255, 230, 0, 235),
        width=2,
    )
    cx = x0 + 24 + dot_r
    cy = y0 + box_h // 2
    draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(255, 230, 0, 255))

    tx = cx + dot_r + gap
    ty = y0 + (box_h - h1) // 2 - b1[1]
    draw.text((tx, ty), p1, font=font, fill=(255, 230, 0, 255))
    draw.text((tx + w1, ty), p2, font=font, fill=(255, 255, 255, 255))

    img.save(out_png, format="PNG")
    return out_png


def draw_finale_cta(out_png: Path, cta_sub: str = "", lang: str = "ko") -> Path:
    """11.2s–end bold high-contrast BIASMATE.COM finale card in clean upper headroom."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    defaults = DEFAULTS_BY_LANG.get(lang, DEFAULTS_BY_LANG["ko"])
    p1 = "BIASMATE"
    p2 = ".COM"
    sub = cta_sub.strip() or defaults["cta_sub"]

    f_logo = find_font(68, lang=lang, text="BIASMATE.COM")
    f_sub = _fit_font(draw, sub, start_size=28 if lang == "en" else 30, min_size=20, max_w=870, lang=lang)

    b1 = draw.textbbox((0, 0), p1, font=f_logo)
    b2 = draw.textbbox((0, 0), p2, font=f_logo)
    bs = draw.textbbox((0, 0), sub, font=f_sub)

    w1, h1 = b1[2] - b1[0], b1[3] - b1[1]
    w2 = b2[2] - b2[0]
    ws, hs = bs[2] - bs[0], bs[3] - bs[1]
    total_logo_w = w1 + w2

    box_w = min(980, max(total_logo_w, ws) + 96)
    box_h = h1 + hs + 66
    x0 = (WIDTH - box_w) // 2
    y0 = 190

    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y0 + box_h],
        radius=30,
        fill=(8, 8, 16, 242),
        outline=(255, 230, 0, 255),
        width=4,
    )

    lx = (WIDTH - total_logo_w) // 2
    ly = y0 + 22 - b1[1]
    draw.text((lx, ly), p1, font=f_logo, fill=(255, 230, 0, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
    draw.text((lx + w1, ly), p2, font=f_logo, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))

    sx = (WIDTH - ws) // 2
    sy = y0 + 22 + h1 + 18 - bs[1]
    draw.text((sx, sy), sub, font=f_sub, fill=(242, 242, 255, 255))

    img.save(out_png, format="PNG")
    return out_png


def draw_subtitle_png(
    out_png: Path,
    speaker: str,
    text: str,
    highlight_cta: bool,
    lang: str = "ko",
) -> Path:
    """Render safe-zone subtitle PNG (y <= 1460, max_w=760 to clear Shorts/Reels UI)."""
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    defaults = DEFAULTS_BY_LANG.get(lang, DEFAULTS_BY_LANG["ko"])
    label = defaults["female"] if speaker == "female" else defaults["male"]
    if highlight_cta:
        label = defaults["cta"]

    f_sub = find_font(40 if lang == "en" else 44, lang=lang, text=text)
    f_badge = find_font(22, lang=lang, text=label)

    # Shift visual center slightly left (505) so right-side Reels/Shorts icons never cover text
    center_x = 505
    lines = wrap_text(draw, text, f_sub, max_w=750)
    widths = [draw.textbbox((0, 0), ln, font=f_sub)[2] - draw.textbbox((0, 0), ln, font=f_sub)[0] for ln in lines]
    heights = [draw.textbbox((0, 0), ln, font=f_sub)[3] - draw.textbbox((0, 0), ln, font=f_sub)[1] for ln in lines]

    gap = 12
    block_h = sum(heights) + gap * max(0, len(lines) - 1)
    box_w = min(840, max(widths) + 64)
    box_h = block_h + 40
    x0 = center_x - box_w // 2
    y1 = 1455
    y0 = y1 - box_h

    border_color = (255, 230, 0, 255) if highlight_cta else (255, 110, 196, 235)
    draw.rounded_rectangle(
        [x0, y0, x0 + box_w, y1],
        radius=24,
        fill=(10, 10, 18, 224),
        outline=border_color,
        width=3,
    )

    lbb = draw.textbbox((0, 0), label, font=f_badge)
    lw, lh = lbb[2] - lbb[0], lbb[3] - lbb[1]
    bx0 = x0 + 22
    by1 = y0 + 10
    by0 = by1 - (lh + 14)
    badge_bg = (255, 230, 0, 255) if highlight_cta else ((255, 77, 166, 245) if speaker == "female" else (77, 166, 255, 245))
    badge_fg = (10, 10, 18, 255) if highlight_cta else (255, 255, 255, 255)
    draw.rounded_rectangle(
        [bx0, by0, bx0 + lw + 28, by1],
        radius=14,
        fill=badge_bg,
        outline=(255, 255, 255, 220),
        width=2,
    )
    draw.text((bx0 + 14, by0 + 7 - lbb[1]), label, font=f_badge, fill=badge_fg)

    cur_y = y0 + 20
    text_color = (255, 244, 150, 255) if highlight_cta else (255, 255, 255, 255)
    for ln, lw_i, lh_i in zip(lines, widths, heights):
        bb = draw.textbbox((0, 0), ln, font=f_sub)
        tx = center_x - lw_i // 2
        ty = cur_y - bb[1]
        draw.text(
            (tx, ty),
            ln,
            font=f_sub,
            fill=text_color,
            stroke_width=6,
            stroke_fill=(0, 0, 0, 255),
        )
        cur_y += lh_i + gap

    img.save(out_png, format="PNG")
    return out_png


def get_audio_duration(wav_path: Path) -> float:
    if wav_path.exists():
        with wave.open(str(wav_path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
    return 15.0


def main() -> int:
    parser = argparse.ArgumentParser(description="Overlay high-contrast hook, captions, and CTA onto raw short")
    parser.add_argument("--raw", default="output/sns_01_raw_1080p.mp4", help="Input raw MP4")
    parser.add_argument("--transcript", default="audio/sns_01/transcript.json", help="Transcript JSON")
    parser.add_argument("--wav", default="audio/sns_01/raw_audio.wav", help="Extracted WAV for duration check")
    parser.add_argument("--lang", choices=("ko", "en"), default="ko", help="Overlay language (ko or en)")
    parser.add_argument("--hook-top", default="", help="Top yellow hook headline")
    parser.add_argument("--hook-sub", default="", help="Top white hook subline")
    parser.add_argument("--cta-sub", default="", help="Ending CTA subline under BIASMATE.COM")
    parser.add_argument("--work-dir", default="audio/sns_01/overlays", help="Directory for temporary overlay PNGs")
    parser.add_argument("--output", default="output/sns_01_biasmate_first.mp4", help="Final output MP4")
    args = parser.parse_args()

    raw_path = Path(args.raw) if Path(args.raw).is_absolute() else (PROJECT_ROOT / args.raw)
    tr_path = Path(args.transcript) if Path(args.transcript).is_absolute() else (PROJECT_ROOT / args.transcript)
    wav_path = Path(args.wav) if Path(args.wav).is_absolute() else (PROJECT_ROOT / args.wav)
    out_path = Path(args.output) if Path(args.output).is_absolute() else (PROJECT_ROOT / args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    overlay_dir = Path(args.work_dir) if Path(args.work_dir).is_absolute() else (PROJECT_ROOT / args.work_dir)
    overlay_dir.mkdir(parents=True, exist_ok=True)

    transcript = json.loads(tr_path.read_text(encoding="utf-8"))
    raw_segments = [s for s in transcript.get("segments", []) if s.get("text", "").strip()]
    dur = get_audio_duration(wav_path)

    # Normalize non-overlapping subtitle intervals
    segments: list[dict] = []
    prev_end = 0.0
    for seg in raw_segments:
        s = max(prev_end, float(seg["start_sec"]))
        e = min(dur, float(seg["end_sec"]) + 0.25)
        if e <= s:
            e = min(dur, s + 1.5)
        prev_end = e
        segments.append({"speaker": seg["speaker"], "text": seg["text"].strip(), "start": s, "end": e})

    hook_png = draw_hook_banner(
        overlay_dir / "hook_top.png",
        hook_top=args.hook_top,
        hook_sub=args.hook_sub,
        lang=args.lang,
    )
    mid_png = draw_mid_brand_pill(overlay_dir / "mid_brand.png")
    cta_png = draw_finale_cta(
        overlay_dir / "finale_cta.png",
        cta_sub=args.cta_sub,
        lang=args.lang,
    )

    hook_end = min(3.8, segments[0]["end"] if segments else 3.8)
    cta_start = max(hook_end + 1.0, (segments[-1]["start"] - 0.3) if segments else 11.2)

    overlay_specs: list[tuple[Path, float, float]] = [
        (hook_png, 0.0, hook_end),
        (mid_png, hook_end, cta_start),
        (cta_png, cta_start, dur + 0.5),
    ]

    for idx, seg in enumerate(segments):
        low_text = seg["text"].lower()
        is_cta_line = (
            idx == len(segments) - 1
            or "댓글" in seg["text"]
            or "comment" in low_text
            or "your bias" in low_text
        )
        sub_png = draw_subtitle_png(
            overlay_dir / f"sub_{idx+1:02d}.png",
            speaker=seg["speaker"],
            text=seg["text"],
            highlight_cta=is_cta_line,
            lang=args.lang,
        )
        overlay_specs.append((sub_png, seg["start"], seg["end"]))

    ffmpeg_exe = resolve_ffmpeg()
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw_path)]
    for png_path, _, _ in overlay_specs:
        cmd.extend(["-loop", "1", "-i", str(png_path)])

    filter_parts = [f"[0:v]scale={WIDTH}:{HEIGHT}:flags=lanczos,fps={FPS},format=rgba[v0]"]
    cur_label = "v0"
    for i, (_, s, e) in enumerate(overlay_specs, start=1):
        next_label = f"v{i}"
        filter_parts.append(
            f"[{cur_label}][{i}:v]overlay=x=0:y=0:enable='between(t,{s:.2f},{e:.2f})':shortest=1[{next_label}]"
        )
        cur_label = next_label
    filter_parts.append(f"[{cur_label}]format=yuv420p[vout]")

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "17",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
    )

    print(f"[OVERLAY] Compositing {len(overlay_specs)} layers onto {raw_path.name} -> {out_path}", flush=True)
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg overlay failed ({res.returncode}):\n{res.stderr}")

    print(f"[DONE] Saved {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
