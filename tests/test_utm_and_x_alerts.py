"""Unit tests for UTM link tagging, X real-time alerts, and publish_meta_file dry-run."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
import urllib.parse
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.publish_to_make import publish_meta_file  # noqa: E402
from studio.ai_planner import (  # noqa: E402
    X_ALERT_TYPES,
    _enforce_channel_differentiation,
    generate_x_alert_post,
)
from studio.app import XAlertReq, api_x_alert  # noqa: E402
from studio.utm_helper import attach_utm_to_biasmate_links  # noqa: E402


def _parse_first_query(text: str) -> dict[str, str]:
    import re

    m = re.search(r"https?://[^\s)\]}\"'<>]+", text)
    assert m, f"No URL found in: {text!r}"
    q = urllib.parse.urlsplit(m.group(0)).query
    return dict(urllib.parse.parse_qsl(q))


class TestUtmHelper(unittest.TestCase):
    def test_bare_and_subpath_urls(self) -> None:
        out = attach_utm_to_biasmate_links(
            "👉 https://biasmate.com",
            source="youtube",
            medium="shorts",
            campaign="20261204_aespa",
        )
        q = _parse_first_query(out)
        self.assertEqual(q["utm_source"], "youtube")
        self.assertEqual(q["utm_medium"], "shorts")
        self.assertEqual(q["utm_campaign"], "20261204_aespa")

        sub = attach_utm_to_biasmate_links(
            "Check https://biasmate.com/ko/artist/aespa",
            source="X",
            medium="Reply",
            campaign="Aespa Comeback!",
        )
        self.assertIn("https://biasmate.com/ko/artist/aespa?", sub)
        q2 = _parse_first_query(sub)
        self.assertEqual(q2["utm_source"], "x")
        self.assertEqual(q2["utm_medium"], "reply")
        self.assertEqual(q2["utm_campaign"], "aespa_comeback")

    def test_trailing_punctuation_and_existing_query(self) -> None:
        text = "Schedule: (https://biasmate.com/ko/schedule?tab=live)."
        out = attach_utm_to_biasmate_links(
            text,
            source="x",
            medium="alert",
            campaign="day1",
            content="broadcast_1h",
        )
        self.assertTrue(out.endswith(")."))
        self.assertIn("tab=live", out)
        self.assertIn("utm_content=broadcast_1h", out)

    def test_idempotent_when_utm_source_exists(self) -> None:
        original = "Already tagged: https://biasmate.com/?utm_source=x&utm_medium=reply&utm_campaign=abc"
        out = attach_utm_to_biasmate_links(
            original,
            source="youtube",
            medium="shorts",
            campaign="other",
        )
        self.assertEqual(out, original)


class TestPlannerUtmAndAlerts(unittest.TestCase):
    def test_enforce_channel_differentiation_tags_links_and_keeps_x_clean(self) -> None:
        raw_plan = {
            "title": "aespa Karina Fancam",
            "youtube_title": "aespa Karina Fancam",
            "youtube_description": "Watch more at https://biasmate.com",
            "instagram_caption": "Karina stage clip",
            "x_text": "Karina killed this stage! Check https://biasmate.com now",
            "x_reply_text": "👉 Full archive: https://biasmate.com",
            "pinned_comment": "Who is your bias? https://biasmate.com/ko/artist/aespa",
        }
        plan = _enforce_channel_differentiation(
            raw_plan,
            topic="aespa Karina",
            lang="en",
            campaign="test_camp_01",
        )
        self.assertNotIn("biasmate.com", plan["x_text"].lower())
        self.assertNotIn("http", plan["x_text"].lower())
        self.assertEqual(plan["threads_caption"], plan["x_text"])

        yt_q = _parse_first_query(plan["youtube_description"])
        self.assertEqual((yt_q["utm_source"], yt_q["utm_medium"], yt_q["utm_campaign"]), ("youtube", "shorts", "test_camp_01"))

        xr_q = _parse_first_query(plan["x_reply_text"])
        self.assertEqual((xr_q["utm_source"], xr_q["utm_medium"], xr_q["utm_campaign"]), ("x", "reply", "test_camp_01"))

        pc_q = _parse_first_query(plan["pinned_comment"])
        self.assertEqual((pc_q["utm_source"], pc_q["utm_medium"], pc_q["utm_campaign"]), ("youtube", "pinned_comment", "test_camp_01"))

    def test_generate_x_alert_post_all_types_ko_and_en(self) -> None:
        for lang in ("ko", "en"):
            for alert_type in X_ALERT_TYPES:
                post = generate_x_alert_post(
                    alert_type=alert_type,
                    artist="aespa",
                    event_title="Music Bank Stage",
                    event_time="17:00 KST",
                    lang=lang,
                    campaign="20261204_aespa",
                    use_ai=False,
                )
                self.assertEqual(post["alert_type"], alert_type)
                self.assertLessEqual(len(post["x_text"]), 240)
                self.assertNotIn("http", post["x_text"].lower())
                self.assertNotIn("biasmate.com", post["x_text"].lower())
                self.assertEqual(post["threads_caption"], post["x_text"])
                q = _parse_first_query(post["x_reply_text"])
                self.assertEqual(q["utm_source"], "x")
                self.assertEqual(q["utm_medium"], "alert")
                self.assertEqual(q["utm_content"], alert_type)

    def test_invalid_alert_type_raises(self) -> None:
        with self.assertRaises(ValueError):
            generate_x_alert_post(
                alert_type="invalid_type",
                artist="IVE",
                event_title="Stage",
                use_ai=False,
            )

    def test_fastapi_x_alert_endpoint_handler(self) -> None:
        resp = api_x_alert(
            XAlertReq(
                alert_type="birthday_00",
                artist="JIN",
                event_title="Happy Jin Day",
                event_time="00:00 KST",
                lang="ko",
                use_ai=False,
            )
        )
        post = resp["post"]
        self.assertEqual(post["alert_type"], "birthday_00")
        self.assertIn("utm_content=birthday_00", post["x_reply_text"])


class TestPublishDryRunUtm(unittest.TestCase):
    def test_publish_text_only_dry_run_tags_x_reply(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            meta_path = Path(tmpdir) / "20261204_0900_x.meta.json"
            meta_path.write_text(
                json.dumps(
                    {
                        "post_type": "text_only",
                        "lang": "ko",
                        "title": "[X] aespa stage",
                        "x_text": "에스파 무대 미쳤다",
                        "x_reply_text": "👉 일정 보기: https://biasmate.com",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                res = publish_meta_file(meta_path, dry_run=True)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dry_run"])
            out = buf.getvalue()
            self.assertIn("utm_source=x", out)
            self.assertIn("utm_medium=reply", out)
            self.assertIn("utm_campaign=20261204_0900_x", out)

    def test_publish_video_dry_run_tags_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            video_path = tmp / "sample_short.mp4"
            video_path.write_bytes(b"fake-mp4-bytes")
            meta_path = tmp / "sample_short.meta.json"
            meta_path.write_text(
                json.dumps(
                    {
                        "post_type": "video",
                        "video": str(video_path),
                        "lang": "ko",
                        "title": "에스파 직캠",
                        "youtube_description": "최애 직캠 모아보기 👉 https://biasmate.com",
                        "instagram_caption": "저장해두고 봐 💙",
                        "x_text": "에스파 카리나 직캠 레전드",
                        "x_reply_text": "👉 전체 보기: https://biasmate.com",
                        "pinned_comment": "최애는 누구? https://biasmate.com",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            def _fake_cover(_vp: Path, out_jpg: Path) -> Path:
                out_jpg.write_bytes(b"fake-jpg")
                return out_jpg

            buf = io.StringIO()
            with patch("scripts.publish_to_make.extract_instagram_cover", side_effect=_fake_cover):
                with redirect_stdout(buf):
                    res = publish_meta_file(meta_path, dry_run=True)
            self.assertTrue(res["ok"])
            out = buf.getvalue()
            payload = json.loads(out[out.index("{") :])
            self.assertIn("utm_source=youtube", payload["youtube_description"])
            self.assertIn("utm_medium=shorts", payload["youtube_description"])
            self.assertIn("utm_campaign=sample_short", payload["youtube_description"])
            self.assertIn("utm_source=x", payload["x_reply_text"])
            self.assertIn("utm_medium=reply", payload["x_reply_text"])
            self.assertIn("utm_medium=pinned_comment", payload["pinned_comment"])
            self.assertNotIn("biasmate.com", payload["x_text"])


if __name__ == "__main__":
    unittest.main()
