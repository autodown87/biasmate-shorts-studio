"""Generate reusable #00FF00 chroma-key character motion loops via Gemini Omni 1.2 Flash."""

from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

MODEL_NAME = "gemini-omni-1.2-flash"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHARACTERS_DIR = PROJECT_ROOT / "characters"
MOTIONS_DIR = CHARACTERS_DIR / "motions"


@dataclass(frozen=True)
class MotionJob:
    character_key: str
    motion_name: str
    source_png: str
    prompt: str

    @property
    def output_filename(self) -> str:
        return f"{self.character_key}_{self.motion_name}.mp4"


MOTION_JOBS: list[MotionJob] = [
    MotionJob(
        character_key="fan_male",
        motion_name="talk",
        source_png="fan_male_smile.png",
        prompt=(
            "Use the first image as both the starting frame and the final frame for a seamless loop. "
            "Animate ONLY the character naturally speaking enthusiastically with rhythmic mouth movement, "
            "expressive eye blinks, gentle head nods, and softly swaying his glowing purple lightstick. "
            "CRITICAL: Keep the camera 100% locked and static with zero zoom or pan, keep the character centered, "
            "and keep the background 100% solid flat pure chroma-key green (#00FF00) with zero shadows or gradients. "
            "Silent video, no audio, no speech."
        ),
    ),
    MotionJob(
        character_key="fan_male",
        motion_name="idle",
        source_png="fan_male_smile.png",
        prompt=(
            "Use the first image as both the starting frame and the final frame for a seamless loop. "
            "Animate ONLY subtle relaxed idle motion: natural breathing, soft eye blinks, slight warm smile, "
            "and minimal gentle sway while attentively listening with his purple lightstick held steady. "
            "CRITICAL: Keep the camera 100% locked and static with zero zoom or pan, keep the character centered, "
            "and keep the background 100% solid flat pure chroma-key green (#00FF00) with zero shadows or gradients. "
            "Silent video, no audio, no speech."
        ),
    ),
    MotionJob(
        character_key="fan_female",
        motion_name="talk",
        source_png="fan_female_smile.png",
        prompt=(
            "Use the first image as both the starting frame and the final frame for a seamless loop. "
            "Animate ONLY the character naturally speaking cheerfully with rhythmic mouth movement, "
            "expressive eye blinks, gentle head tilts, and softly swaying her glowing pink lightstick. "
            "CRITICAL: Keep the camera 100% locked and static with zero zoom or pan, keep the character centered, "
            "and keep the background 100% solid flat pure chroma-key green (#00FF00) with zero shadows or gradients. "
            "Silent video, no audio, no speech."
        ),
    ),
    MotionJob(
        character_key="fan_female",
        motion_name="idle",
        source_png="fan_female_smile.png",
        prompt=(
            "Use the first image as both the starting frame and the final frame for a seamless loop. "
            "Animate ONLY subtle relaxed idle motion: natural breathing, soft eye blinks, warm smile, "
            "and minimal gentle sway while attentively listening with her pink lightstick held steady. "
            "CRITICAL: Keep the camera 100% locked and static with zero zoom or pan, keep the character centered, "
            "and keep the background 100% solid flat pure chroma-key green (#00FF00) with zero shadows or gradients. "
            "Silent video, no audio, no speech."
        ),
    ),
]


def upload_and_wait(client: genai.Client, path: Path) -> tuple[str, str]:
    if not path.exists():
        raise FileNotFoundError(f"Missing character PNG: {path}")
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
            raise RuntimeError(f"Upload failed for {path.name}")
        time.sleep(2)
    raise TimeoutError(f"Timed out waiting for {path.name}")


def run_motion_job(job: MotionJob, uploaded_refs: dict[str, tuple[str, str]]) -> Path:
    out_path = MOTIONS_DIR / job.output_filename
    uri, mime = uploaded_refs[job.source_png]
    client = genai.Client(http_options=types.HttpOptions(api_version="v1beta", timeout=600_000))
    print(f"[GEN] {job.output_filename} (5s 720p loop) ...", flush=True)
    interaction = client.interactions.create(
        model=MODEL_NAME,
        input=[
            {"type": "image", "uri": uri, "mime_type": mime},
            {"type": "image", "uri": uri, "mime_type": mime},
            {"type": "text", "text": job.prompt},
        ],
        response_format={
            "type": "video",
            "delivery": "uri",
            "aspect_ratio": "16:9",
            "duration": "5s",
            "resolution": "720p",
        },
    )
    out_video = getattr(interaction, "output_video", None)
    if not out_video or not getattr(out_video, "uri", None):
        raise RuntimeError(
            f"No output video returned for {job.output_filename} (status={getattr(interaction, 'status', '?')})"
        )
    video_bytes = client.files.download(file=out_video.uri)
    out_path.write_bytes(video_bytes)
    print(f"[OK]  {job.output_filename} ({out_path.stat().st_size / 1024:.1f} KB)", flush=True)
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate chroma-key character motion loops via Gemini Omni 1.2 Flash")
    parser.add_argument("--force", action="store_true", help="Regenerate existing motion MP4s")
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY is missing in .env or environment.", file=sys.stderr)
        return 1

    MOTIONS_DIR.mkdir(parents=True, exist_ok=True)
    pending_jobs: list[MotionJob] = []
    for job in MOTION_JOBS:
        out_path = MOTIONS_DIR / job.output_filename
        if out_path.exists() and not args.force:
            print(f"[SKIP] {job.output_filename} already exists")
        else:
            pending_jobs.append(job)

    if not pending_jobs:
        print("[DONE] All motion clips already present.")
        return 0

    client = genai.Client(http_options=types.HttpOptions(api_version="v1beta", timeout=600_000))
    unique_sources = sorted({j.source_png for j in pending_jobs})
    uploaded_refs = {
        src: upload_and_wait(client, CHARACTERS_DIR / src) for src in unique_sources
    }

    failures = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(run_motion_job, job, uploaded_refs): job for job in pending_jobs}
        for fut in as_completed(futures):
            job = futures[fut]
            try:
                fut.result()
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"[ERR] {job.output_filename}: {exc}", file=sys.stderr)

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
