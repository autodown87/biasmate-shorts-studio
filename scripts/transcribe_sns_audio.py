"""Extract audio from generated raw video and transcribe exact verbatim Korean lines with timestamps."""

from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FFMPEG_EXE = PROJECT_ROOT / "tools" / "bin" / "ffmpeg.exe"


class DialogueSegment(BaseModel):
    speaker: str  # "female" or "male"
    text: str
    start_sec: float
    end_sec: float


class TranscriptResult(BaseModel):
    audio_quality_ok: bool
    notes: str
    segments: list[DialogueSegment]


def main() -> int:
    parser = argparse.ArgumentParser(description="Transcribe verbatim Korean/English dialogue timestamps via Gemini 4 Hydrogen")
    parser.add_argument("--video", default="output/sns_01_raw_1080p.mp4", help="Input MP4 path")
    parser.add_argument("--wav", default="audio/sns_01/raw_audio.wav", help="Extracted WAV path")
    parser.add_argument("--out", default="audio/sns_01/transcript.json", help="Output transcript JSON")
    parser.add_argument("--lang", choices=("ko", "en"), default="ko", help="Spoken dialogue language")
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY is missing.", file=sys.stderr)
        return 1

    video_path = Path(args.video) if Path(args.video).is_absolute() else (PROJECT_ROOT / args.video)
    wav_path = Path(args.wav) if Path(args.wav).is_absolute() else (PROJECT_ROOT / args.wav)
    out_path = Path(args.out) if Path(args.out).is_absolute() else (PROJECT_ROOT / args.out)
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if not FFMPEG_EXE.exists():
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
    else:
        ffmpeg_bin = str(FFMPEG_EXE)

    subprocess.run(
        [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", str(video_path), "-vn", "-ar", "16000", "-ac", "1", str(wav_path)],
        check=True,
    )

    audio_b64 = base64.b64encode(wav_path.read_bytes()).decode("utf-8")
    client = genai.Client()

    if args.lang == "en":
        prompt = (
            "Listen carefully to this short English audio clip (which has K-POP synth background music and English dialogue). "
            "Transcribe EVERY spoken English line verbatim with accurate start_sec and end_sec timestamps (in seconds, e.g. 0.4, 3.2). "
            "Set speaker to 'female' or 'male' based on the voice. "
            "Set audio_quality_ok to true if the English speech is clear and natural, or false if garbled/unintelligible."
        )
    else:
        prompt = (
            "Listen carefully to this 15-second Korean audio clip (which has K-POP synth background music and Korean dialogue). "
            "Transcribe EVERY spoken Korean line verbatim with accurate start_sec and end_sec timestamps (in seconds, e.g. 0.4, 3.2). "
            "Set speaker to 'female' or 'male' based on the voice. "
            "Set audio_quality_ok to true if the Korean speech is clear and natural, or false if garbled/unintelligible."
        )

    interaction = client.interactions.create(
        model="gemini-4-hydrogen",
        input=[
            {"type": "text", "text": prompt},
            {"type": "audio", "data": audio_b64, "mime_type": "audio/wav"},
        ],
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": TranscriptResult.model_json_schema(),
        },
    )

    parsed = TranscriptResult.model_validate_json(interaction.output_text)
    out_path.write_text(parsed.model_dump_json(indent=2), encoding="utf-8")
    print(parsed.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
