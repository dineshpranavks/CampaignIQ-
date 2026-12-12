# Multimodal Advertisement Creative Analysis (Stage 4)

## 1. Architecture & Modules

- `code/tools/media_utils.py`: Validates media paths (`inspect_media_path`), prevents path traversal, detects unsupported formats, resizes images with Pillow (`encode_image_resized_base64`), extracts selective keyframes with `ffmpeg` (`extract_video_keyframe`), and provides SHA-256 + model-keyed caching (`CreativeAnalysisCache`).
- `code/tools/creative_tools.py`:
  - `build_creative_metadata`: Extracts `ad_id`, `campaign_id`, `ad_source`, `brand`, `headline`, `ad_copy`, `cta`, and validated `MediaInspectionStatus`.
  - `VisionAnalyzer`: Configurable vision LLM client (`model_name`, `max_image_dim`, `cache`, `invoke_fn`) with graceful handling for missing API keys (`skipped_no_api_key`), unsupported/missing media, and API exceptions (`api_error`).
  - `analyze_video_segments`: Computes per-segment retention (`playbacks_at_end / playbacks_at_start`), CTA click rate (`cta_clicks / playbacks_at_start`), and `MM:SS–MM:SS` timestamp ranges, identifying the highest-engagement segment for selective keyframe inspection or opening-shot tests.
  - `compare_creatives`: Compares headline, copy, CTA, and media between variants, explicitly separating `observed_differences` from `hypotheses` and never claiming causality without a valid `ABTestAnalysis` isolating a single element.
  - `analyze_case_creatives`: Selectively inspects only creatives active in the request's deliveries/segments and returns a `CampaignCreativeReport`.

---

## 2. Cost Optimization & Safety Controls

1. **Selective Media Inspection**: Only ads present in `deliveries` (or `target_ad_ids`) are inspected; peer/unused creatives are not sent to the vision model unless explicitly requested.
2. **Image Resizing**: Images exceeding `max_image_dim` (default `768px`) are downscaled and JPEG-encoded before base64 transmission.
3. **Content-Addressed Caching**: `CreativeAnalysisCache` keys results by `(model_name, sha256(file))` so identical assets across cases are analyzed at most once.
4. **Video Cost Control**: Videos are analyzed primarily via `video_segment_metrics`; at most one representative keyframe at the top-CTA segment is extracted only when `extract_best_frame=True`.
