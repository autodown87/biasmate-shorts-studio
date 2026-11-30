"""Generate a standalone 9:16 1080p BIASMATE K-POP news & artist spotlight ad via Gemini Omni 1.2 Flash."""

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
DEFAULT_OUTPUT = PROJECT_ROOT / "output" / "test_3_omni_full_ad.mp4"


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
    parser = argparse.ArgumentParser(description="Generate standalone 9:16 BIASMATE ad via Gemini Omni 1.2 Flash")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="Output MP4 path")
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

    idol_uri, idol_mime = upload_and_wait(client, CHARACTERS_DIR / "idol_female_smile.png")
    male_uri, male_mime = upload_and_wait(client, CHARACTERS_DIR / "fan_male_smile.png")
    female_uri, female_mime = upload_and_wait(client, CHARACTERS_DIR / "fan_female_smile.png")

    prompt = (
        "High-energy vertical 9:16 K-POP news & artist spotlight promotional advertisement in sleek semi-3D "
        "animated style matching the three uploaded character reference images (use them as character references "
        "rather than literal starting frames, replacing the green background with rich cinematic 3D studio and concert sets). "
        "[0-4s] Inside a dazzling neon purple-and-pink K-POP music broadcast stage, the female idol from the first "
        "reference image performs a charming camera wave and charismatic wink under concert spotlights with glowing "
        "on-screen headline text 'K-POP ARTIST SPOTLIGHT'. "
        "[4-7s] Quick energetic cut to a vibrant neon K-POP news studio where the male fan from the second reference "
        "image and the female fan from the third reference image hold their glowing lightsticks, look amazed, and say "
        "enthusiastically in bright natural Korean: '최애 아티스트 소식과 레전드 직캠, 한곳에서 만나보세요!' "
        "[7-10s] Dynamic finale bringing the idol and fans together with sparkling confetti and bold glowing neon "
        "3D title text 'BIASMATE.COM' centered on screen. "
        "Audio: Upbeat trendy K-POP synth-pop background music throughout, crisp excited Korean voiceover in the middle scene."
    )

    print(f"[GEN] Requesting 9:16 1080p 10s ad from {MODEL_NAME} ...", flush=True)
    interaction = client.interactions.create(
        model=MODEL_NAME,
        input=[
            {"type": "image", "uri": idol_uri, "mime_type": idol_mime},
            {"type": "image", "uri": male_uri, "mime_type": male_mime},
            {"type": "image", "uri": female_uri, "mime_type": female_mime},
            {"type": "text", "text": prompt},
        ],
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "9:16",
            "duration": "10s",
            "resolution": "1080p",
        },
    )

    out_video = getattr(interaction, "output_video", None)
    if not out_video or not getattr(out_video, "uri", None):
        raise RuntimeError(f"Omni ad generation returned no output video (status={getattr(interaction, 'status', '?')})")

    print(f"[DL] Downloading generated ad to {out_path} ...", flush=True)
    video_bytes = client.files.download(file=out_video.uri)
    out_path.write_bytes(video_bytes)
    print(f"[OK] Saved {out_path} ({out_path.stat().st_size / (1024 * 1024):.2f} MB)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
