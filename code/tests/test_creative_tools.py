"""Unit tests for Stage 4 multimodal creative analysis and media utilities."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

TESTS_DIR = Path(__file__).resolve().parent
CODE_DIR = TESTS_DIR.parent
DATASET_DIR = CODE_DIR.parent / "dataset"

if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from data import EvidenceRetriever, load_marketing_requests  # noqa: E402
from tools.creative_tools import (  # noqa: E402
    VisionAnalyzer,
    analyze_case_creatives,
    build_creative_metadata,
    compare_creatives,
)
from tools.media_utils import (  # noqa: E402
    CreativeAnalysisCache,
    encode_image_resized_base64,
    inspect_media_path,
)


class TestMediaUtilsAndErrors(unittest.TestCase):
    def test_missing_invalid_and_unsupported_paths(self) -> None:
        missing = inspect_media_path(DATASET_DIR, "media/does_not_exist.jpg")
        self.assertEqual(missing.media_type, "missing")
        self.assertFalse(missing.exists)

        traversal = inspect_media_path(DATASET_DIR, "../../outside.jpg")
        self.assertEqual(traversal.media_type, "invalid")

        with tempfile.TemporaryDirectory() as tmp:
            bad_file = Path(tmp) / "notes.txt"
            bad_file.write_text("hello", encoding="utf-8")
            unsup = inspect_media_path(tmp, "notes.txt")
            self.assertEqual(unsup.media_type, "unsupported")

    def test_image_resizing_caching_and_api_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            img_path = Path(tmp) / "large.png"
            Image.new("RGB", (1600, 1200), color=(255, 0, 0)).save(img_path)

            b64, dims, mime = encode_image_resized_base64(img_path, max_dim=512)
            self.assertTrue(len(b64) > 0)
            self.assertEqual(mime, "image/jpeg")
            self.assertIsNotNone(dims)
            self.assertLessEqual(max(dims), 512)

            calls = {"count": 0}

            def fake_vision(_b64: str, _mime: str, _prompt: str) -> dict:
                calls["count"] += 1
                return {
                    "main_subject": "red square",
                    "product_visibility": "high",
                    "visual_composition": "centered",
                    "promotional_messaging": "none",
                    "visible_text": "",
                    "brand_consistency": "consistent",
                }

            cache = CreativeAnalysisCache(Path(tmp) / "cache.json")
            analyzer = VisionAnalyzer(cache=cache, invoke_fn=fake_vision)
            status = inspect_media_path(tmp, "large.png")

            r1 = analyzer.inspect_image("ad_test", status)
            self.assertEqual(r1.status, "analyzed")
            self.assertEqual(r1.main_subject, "red square")
            self.assertEqual(calls["count"], 1)

            r2 = analyzer.inspect_image("ad_test", status)
            self.assertEqual(r2.status, "cached")
            self.assertEqual(calls["count"], 1)

            # API failure handling
            def failing_vision(_b64: str, _mime: str, _prompt: str) -> dict:
                raise RuntimeError("Rate limit exceeded")

            bad_analyzer = VisionAnalyzer(invoke_fn=failing_vision)
            r_err = bad_analyzer.inspect_image("ad_test", status)
            self.assertEqual(r_err.status, "api_error")
            self.assertTrue(any("Rate limit" in lim for lim in r_err.limitations))


class TestCreativeComparisonAndRepository(unittest.TestCase):
    def test_creative_comparison_separates_observations_from_causality(self) -> None:
        m1 = build_creative_metadata(
            {
                "ad_id": "ad_a",
                "campaign_id": "c1",
                "ad_source": "campaign",
                "brand": "B",
                "ad_copy": "Save 20% today. Order now.",
                "cta": "Order Now",
                "media_path": "",
            },
            DATASET_DIR,
        )
        m2 = build_creative_metadata(
            {
                "ad_id": "ad_b",
                "campaign_id": "c1",
                "ad_source": "campaign",
                "brand": "B",
                "ad_copy": "Fresh coffee delivered. Try it.",
                "cta": "Learn More",
                "media_path": "",
            },
            DATASET_DIR,
        )
        cmp_res = compare_creatives(m1, m2)
        self.assertEqual(cmp_res.causal_support, "none")
        self.assertGreaterEqual(len(cmp_res.observed_differences), 2)
        self.assertTrue(any("observational" in l.lower() for l in cmp_res.limitations))

    def test_repository_case_01_video_segments_and_selective_inspection(self) -> None:
        sample = {r.case_id: r for r in load_marketing_requests(DATASET_DIR / "sample_marketing_requests.csv")}
        with EvidenceRetriever(DATASET_DIR) as retriever:
            ev1 = retriever.retrieve(sample["case_01"])
            report = analyze_case_creatives(ev1, DATASET_DIR)
            self.assertIn("ad_13", report.video_analyses)
            va = report.video_analyses["ad_13"]
            self.assertIsNotNone(va.best_cta_segment)
            self.assertGreater(len(report.recommendations), 0)
            self.assertEqual(report.recommendations[0].element, "video opening")


if __name__ == "__main__":
    unittest.main()
