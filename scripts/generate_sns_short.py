"""Generate a native conversational 9:16 1080p 15s BIASMATE short via Gemini Omni 1.2 Flash."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

MODEL_NAME = "gemini-omni-1.2-flash"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHARACTERS_DIR = PROJECT_ROOT / "characters"
DEFAULT_OUTPUT = PROJECT_ROOT / "output" / "sns_01_raw_1080p.mp4"


def upload_and_wait(client: genai.Client, path: Path) -> tuple[str, str]:
    if not path.exists():
        raise FileNotFoundError(f"Missing reference character image: {path}")
    print(f"[UPLOAD] {path.name} ...", flush=True)
    uploaded = client.files.upload(
        file=str(path),
        config=types.UploadFileConfig(display_name=path.name, mime_type="image/png"),
    )
    deadline = time.time() + 300
    while time.time() < deadline:
        info = client.files.get(name=uploaded.name)
        state = info.state.name if hasattr(info.state, "name") else str(info.state)
        if state == "ACTIVE":
            return info.uri, info.mime_type or "image/png"
        if state == "FAILED":
            raise RuntimeError(f"File upload failed for {path.name}")
        time.sleep(2)
    raise TimeoutError(f"Timed out waiting for {path.name} to become ACTIVE")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate raw 9:16 conversational K-POP short")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Output MP4 path")
    parser.add_argument("--prompt-file", default=None, help="Optional UTF-8 text file overriding the built-in prompt")
    parser.add_argument("--duration", choices=("10s", "15s"), default="15s", help="Video duration (10s or 15s)")
    parser.add_argument("--resolution", choices=("720p", "1080p"), default="1080p", help="Output resolution")
    parser.add_argument("--force", action="store_true", help="Overwrite existing output MP4")
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY is missing in .env or environment.", file=sys.stderr)
        return 1

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = PROJECT_ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if out_path.exists() and not args.force:
        print(f"[SKIP] {out_path} already exists (use --force to regenerate).")
        return 0

    client = genai.Client(http_options=types.HttpOptions(api_version="v1beta", timeout=600_000))

    female_uri, female_mime = upload_and_wait(client, CHARACTERS_DIR / "fan_female_smile.png")
    male_uri, male_mime = upload_and_wait(client, CHARACTERS_DIR / "fan_male_smile.png")
    idol_uri, idol_mime = upload_and_wait(client, CHARACTERS_DIR / "idol_female_smile.png")

    prompt = (
        "CRITICAL VISUAL RULE: Absolutely NO on-screen text, NO subtitles, NO logos, NO letters, "
        "NO UI overlays, and NO watermarks anywhere in the video. Use the three uploaded images as "
        "character identity references rather than literal starting frames, replacing the green background "
        "with rich cinematic 3D environments in consistent semi-3D animation style.\n\n"
        "[0-3.5s] Cozy neon-accented K-POP fan room: the female fan from the first reference image "
        "(pink knit cardigan, lavender headphones, pink lightstick) leans playfully toward the male fan "
        "from the second reference image (navy-and-cream varsity jacket) who is looking frustrated scrolling "
        "his smartphone, teasing him in lively casual Korean: "
        "'야, 아직도 최애 직캠 하나하나 따로 찾아봐?'\n"
        "[3.5-7.5s] The male fan looks up wide-eyed and genuinely curious, asking in natural Korean: "
        "'어? 그럼 요즘 다 어디서 보는데?' Quick dynamic cut to the female fan smiling knowingly and gesturing "
        "with her glowing pink lightstick, answering cheerfully in natural Korean: "
        "'바이어스메이트라는 곳이 있더라! 최애 소식이랑 레전드 무대가 다 모여 있어!'\n"
        "[7.5-11.5s] Dazzling 2-second K-POP concert stage cut showing the female idol from the third "
        "reference image (lavender sequined stage outfit, in-ear monitor) shining under purple-and-gold "
        "spotlights waving and winking warmly at fans; snap back to the male fan lighting up with pure "
        "excitement holding his glowing purple lightstick, exclaiming in natural Korean: "
        "'헐 대박, 진작 알려주지! 나 오늘부터 덕질 갈아탄다!'\n"
        "[11.5-15s] Bright celebratory two-shot of both the male and female fans smiling and cheering toward "
        "the camera together positioned in the lower-middle portion of the frame (leaving clean dark bokeh "
        "headroom in the upper third of the frame) with gentle golden confetti as the female fan smiles "
        "warmly and says in friendly Korean: '너의 최애는 누구야? 댓글로 알려줘!'\n\n"
        "Audio: Catchy upbeat K-POP synth-pop background groove, crisp natural friendly Korean conversational "
        "voices (two distinct young female and male voices with natural rhythm, NOT an announcer or commercial voice), "
        "light sparkling whoosh on the stage cut."
    )

    if args.prompt_file:
        prompt_path = Path(args.prompt_file) if Path(args.prompt_file).is_absolute() else (PROJECT_ROOT / args.prompt_file)
        prompt = prompt_path.read_text(encoding="utf-8").strip()

    print(f"[GEN] Requesting 9:16 {args.resolution} {args.duration} conversational video from {MODEL_NAME} ...", flush=True)
    interaction = client.interactions.create(
        model=MODEL_NAME,
        input=[
            {"type": "image", "uri": female_uri, "mime_type": female_mime},
            {"type": "image", "uri": male_uri, "mime_type": male_mime},
            {"type": "image", "uri": idol_uri, "mime_type": idol_mime},
            {"type": "text", "text": prompt},
        ],
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "9:16",
            "duration": args.duration,
            "resolution": args.resolution,
        },
    )

    out_video = getattr(interaction, "output_video", None)
    if not out_video or not getattr(out_video, "uri", None):
        raise RuntimeError(
            f"Omni short generation returned no output video (status={getattr(interaction, 'status', '?')})"
        )

    print(f"[DL] Downloading generated video to {out_path} ...", flush=True)
    video_bytes = client.files.download(file=out_video.uri)
    out_path.write_bytes(video_bytes)
    print(f"[OK] Saved {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
