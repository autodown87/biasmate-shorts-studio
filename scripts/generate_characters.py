"""Generate BIASMATE character sheets (4 characters x 2 expressions) using Gemini Nano Banana 2.1."""

from __future__ import annotations

import argparse
import base64
import os
import sys
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from PIL import Image

MODEL_NAME = "gemini-nano-banana-2.1"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CHARACTERS_DIR = PROJECT_ROOT / "characters"

STYLE_GUIDE = (
    "High-quality stylized semi-3D animation character illustration, modern Korean animated "
    "feature film aesthetic with Pixar-inspired soft global illumination, crisp clean edges, "
    "expressive anime-influenced 3D eyes, smooth skin shading, and subtle studio rim light. "
    "Upper-body chest-up / waist-up portrait, centered in frame with generous headroom above the hair, "
    "facing slightly three-quarter toward the camera. "
    "CRITICAL BACKGROUND & COLOR RULE: Background MUST be a 100% solid, completely flat, uniform "
    "pure chroma-key green (#00FF00) from edge to edge with ZERO gradients, ZERO shadows cast onto "
    "the background, ZERO floor, ZERO vignette, and ZERO glow spilling onto the background. "
    "The character MUST NOT wear any green clothing, green accessories, green hair, green eyes, "
    "or green lightstick glow so chroma-keying cleanly isolates the character."
)


@dataclass(frozen=True)
class CharacterAssetSpec:
    filename: str
    character_desc: str
    expression_desc: str
    reference_filename: str | None = None


CHARACTER_SPECS: list[CharacterAssetSpec] = [
    CharacterAssetSpec(
        filename="fan_male_smile.png",
        character_desc=(
            "Early-20s Korean male K-POP fan with trendy textured dark brown comma-hair, "
            "wearing stylish street casual fashion: an oversized navy-and-cream varsity jacket over a "
            "white hoodie, silver chain necklace, holding a glowing pastel purple-and-pink K-POP lightstick "
            "in one hand near chest level."
        ),
        expression_desc=(
            "Bright, cheerful, enthusiastic smile looking warmly at the camera, sparkling eyes, "
            "relaxed joyful posture."
        ),
    ),
    CharacterAssetSpec(
        filename="fan_male_surprised.png",
        character_desc=(
            "The exact same early-20s Korean male K-POP fan in the same navy-and-cream varsity jacket, "
            "white hoodie, dark brown comma-hair, and purple-and-pink K-POP lightstick."
        ),
        expression_desc=(
            "Keep the exact same face, hairstyle, outfit, lightstick, framing, semi-3D art style, "
            "and completely flat #00FF00 chroma-key green background, changing ONLY his facial expression "
            "to amazed excited surprise: wide sparkling eyes, raised eyebrows, open mouth in joyful awe."
        ),
        reference_filename="fan_male_smile.png",
    ),
    CharacterAssetSpec(
        filename="fan_female_smile.png",
        character_desc=(
            "Early-20s Korean female K-POP fan with cute layered chestnut hair and soft bangs, "
            "wearing an adorable trendy pastel-pink cropped knit cardigan over a crisp white collared top "
            "with subtle pearl hairpins, sleek white-and-lavender over-ear headphones resting around her neck "
            "(or worn stylishly), and holding a glowing rose-pink and white K-POP lightstick."
        ),
        expression_desc=(
            "Bright, adorable, radiant smile looking happily toward the camera with warm joyful eyes."
        ),
    ),
    CharacterAssetSpec(
        filename="fan_female_surprised.png",
        character_desc=(
            "The exact same early-20s Korean female K-POP fan with the same chestnut hair, bangs, "
            "pastel-pink knit cardigan, white top, white-and-lavender headphones, and rose-pink lightstick."
        ),
        expression_desc=(
            "Keep the exact same face, hairstyle, outfit, headphones, lightstick, framing, semi-3D art style, "
            "and completely flat #00FF00 chroma-key green background, changing ONLY her facial expression "
            "to cute excited surprise: wide sparkling eyes, lifted brows, small 'O'-shaped amazed mouth."
        ),
        reference_filename="fan_female_smile.png",
    ),
    CharacterAssetSpec(
        filename="idol_male_smile.png",
        character_desc=(
            "Glamorous early-20s Korean male K-POP idol with sleek silver-black styled idol hair, "
            "subtle stage makeup, wearing a high-fashion tailored black-and-royal-blue crystal-embroidered "
            "stage blazer with silver metallic chains and crisp white silk inner shirt, and wearing sleek "
            "custom translucent-blue stage in-ear monitors (IEM) with thin ear-hook cable."
        ),
        expression_desc=(
            "Charismatic, confident, charming idol smile looking directly into the camera."
        ),
    ),
    CharacterAssetSpec(
        filename="idol_male_greet.png",
        character_desc=(
            "The exact same glamorous Korean male K-POP idol with the same silver-black styled hair, "
            "black-and-royal-blue crystal stage blazer, silver chains, and stage in-ear monitors."
        ),
        expression_desc=(
            "Keep the exact same face, hairstyle, stage outfit, in-ear monitors, semi-3D art style, "
            "and completely flat #00FF00 chroma-key green background, changing ONLY his pose and expression "
            "to a warm friendly idol greeting: raising one hand in a natural open-palm wave toward the camera "
            "with a bright, charismatic smile."
        ),
        reference_filename="idol_male_smile.png",
    ),
    CharacterAssetSpec(
        filename="idol_female_smile.png",
        character_desc=(
            "Glamorous early-20s Korean female K-POP idol with glossy wavy dark-brown hair with delicate "
            "braid accents, sparkling K-POP glitter eye makeup and glossy coral-pink lips, wearing a dazzling "
            "pastel-lavender, white, and silver sequined stage performance top with pearl choker, and wearing "
            "sleek custom crystal-pink stage in-ear monitors (IEM) with thin ear-hook cable."
        ),
        expression_desc=(
            "Refreshing, radiant, sparkling idol smile looking brightly into the camera."
        ),
    ),
    CharacterAssetSpec(
        filename="idol_female_greet.png",
        character_desc=(
            "The exact same glamorous Korean female K-POP idol with the same wavy hair, glitter makeup, "
            "pastel-lavender and silver sequined stage outfit, pearl choker, and crystal-pink in-ear monitors."
        ),
        expression_desc=(
            "Keep the exact same face, hairstyle, glitter makeup, stage outfit, in-ear monitors, semi-3D art style, "
            "and completely flat #00FF00 chroma-key green background, changing ONLY her pose and expression "
            "to an energetic cute idol greeting: raising one hand in a cheerful wave toward the camera "
            "with a bright, refreshing smile."
        ),
        reference_filename="idol_female_smile.png",
    ),
]


def build_prompt(spec: CharacterAssetSpec) -> str:
    if spec.reference_filename:
        return (
            f"Edit the provided character portrait while strictly preserving character identity.\n"
            f"Character: {spec.character_desc}\n"
            f"Requested change: {spec.expression_desc}\n"
            f"Style & Chroma-Key Constraints: {STYLE_GUIDE}"
        )
    return (
        f"Create a character portrait.\n"
        f"Character: {spec.character_desc}\n"
        f"Expression & Pose: {spec.expression_desc}\n"
        f"Style & Chroma-Key Constraints: {STYLE_GUIDE}"
    )


def generate_single_image(
    client: genai.Client,
    spec: CharacterAssetSpec,
    output_path: Path,
    max_retries: int = 3,
) -> Path:
    prompt = build_prompt(spec)
    if spec.reference_filename:
        ref_path = CHARACTERS_DIR / spec.reference_filename
        if not ref_path.exists():
            raise FileNotFoundError(
                f"Reference image missing for {spec.filename}: {ref_path}"
            )
        ref_b64 = base64.b64encode(ref_path.read_bytes()).decode("utf-8")
        interaction_input: str | list[dict[str, str]] = [
            {"type": "text", "text": prompt},
            {"type": "image", "data": ref_b64, "mime_type": "image/png"},
        ]
    else:
        interaction_input = prompt

    last_err: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            interaction = client.interactions.create(
                model=MODEL_NAME,
                input=interaction_input,
                response_format={
                    "type": "image",
                    "mime_type": "image/jpeg",
                    "aspect_ratio": "1:1",
                    "image_size": "1K",
                },
            )
            out_img = getattr(interaction, "output_image", None)
            if out_img is None or not getattr(out_img, "data", None):
                text_hint = getattr(interaction, "output_text", None) or ""
                raise RuntimeError(
                    f"No image returned for {spec.filename} (status={getattr(interaction, 'status', '?')} {text_hint})"
                )
            img_bytes = base64.b64decode(out_img.data)
            # Validate decoded PNG via Pillow before saving
            with Image.open(BytesIO(img_bytes)) as img:
                img.verify()
            with Image.open(BytesIO(img_bytes)) as img:
                rgba = img.convert("RGBA")
                rgba.save(output_path, format="PNG")
            return output_path
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < max_retries:
                wait_sec = 2 * attempt
                print(
                    f"[RETRY {attempt}/{max_retries}] {spec.filename}: {exc} -> waiting {wait_sec}s",
                    flush=True,
                )
                time.sleep(wait_sec)
            else:
                break
    raise RuntimeError(f"Failed to generate {spec.filename}: {last_err}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate BIASMATE character sheets via Gemini Nano Banana 2.1")
    parser.add_argument("--force", action="store_true", help="Overwrite existing character PNGs")
    parser.add_argument(
        "--only",
        nargs="*",
        default=None,
        help="Generate only matching filenames (without or with .png)",
    )
    args = parser.parse_args()

    load_dotenv(PROJECT_ROOT / ".env")
    if not os.environ.get("GEMINI_API_KEY"):
        print("ERROR: GEMINI_API_KEY is missing in .env or environment.", file=sys.stderr)
        return 1

    CHARACTERS_DIR.mkdir(parents=True, exist_ok=True)
    client = genai.Client()

    only_set = (
        {name if name.endswith(".png") else f"{name}.png" for name in args.only}
        if args.only
        else None
    )

    for spec in CHARACTER_SPECS:
        if only_set and spec.filename not in only_set:
            continue
        out_path = CHARACTERS_DIR / spec.filename
        if out_path.exists() and not args.force:
            with Image.open(out_path) as img:
                w, h = img.size
            print(f"[SKIP] {spec.filename} already exists ({w}x{h})")
            continue

        mode = f"img2img(ref={spec.reference_filename})" if spec.reference_filename else "txt2img"
        print(f"[GEN] {spec.filename} ({mode}) ...", flush=True)
        generate_single_image(client, spec, out_path)
        with Image.open(out_path) as img:
            w, h = img.size
        size_kb = out_path.stat().st_size / 1024
        print(f"[OK]  {spec.filename} -> {w}x{h} ({size_kb:.1f} KB)", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
