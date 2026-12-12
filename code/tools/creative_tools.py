"""Multimodal advertisement creative inspection, video segment analysis, and recommendations."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from services.comparison import ABTestAnalysis
from tools.dataset_tools import format_ms_range
from tools.media_utils import (
    CreativeAnalysisCache,
    MediaInspectionStatus,
    compute_file_sha256,
    encode_image_resized_base64,
    extract_video_keyframe,
    inspect_media_path,
)

VISION_PROMPT = (
    "Inspect this advertisement image and return JSON with keys: "
    "main_subject, product_visibility, visual_composition, promotional_messaging, "
    "visible_text, brand_consistency."
)


@dataclass
class CreativeMetadata:
    """Structured creative metadata extracted from ads.sqlite and media/."""

    ad_id: str
    campaign_id: str
    ad_source: str
    brand: str
    headline: str
    ad_copy: str
    cta: str | None
    media_status: MediaInspectionStatus


@dataclass
class VisualInspectionResult:
    """Result of inspecting an image or representative video frame."""

    ad_id: str
    media_path: str
    status: str  # analyzed | cached | skipped_no_api_key | unavailable | unsupported | api_error
    model_name: str
    main_subject: str | None = None
    product_visibility: str | None = None
    visual_composition: str | None = None
    promotional_messaging: str | None = None
    visible_text: str | None = None
    brand_consistency: str | None = None
    limitations: list[str] = field(default_factory=list)


@dataclass
class VideoSegmentSummary:
    """Engagement summary for a single video segment."""

    segment_report_id: str
    delivery_id: str
    timestamp_range: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    retention_pct: float
    cta_clicks: int
    cta_rate_pct: float


@dataclass
class VideoAnalysisResult:
    """Aggregated video segment engagement and optional keyframe inspection."""

    ad_id: str
    segments: list[VideoSegmentSummary]
    best_cta_segment: VideoSegmentSummary | None
    opening_segment: VideoSegmentSummary | None
    keyframe_path: str | None
    visual_inspection: VisualInspectionResult | None
    limitations: list[str] = field(default_factory=list)


@dataclass
class CreativeComparisonResult:
    """Comparison between two creative variants separating observations from hypotheses."""

    ad_a: str
    ad_b: str
    observed_differences: list[str]
    hypotheses: list[str]
    causal_support: str  # supported_by_ab_test | confounded_or_observational | none
    evidence_source_ids: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)


@dataclass
class CreativeRecommendation:
    """Actionable creative edit or test linked to specific evidence."""

    ad_variant_id: str | None
    element: str
    reference: str
    proposed_change: str
    evidence_source_ids: list[str]
    confidence: str  # high | medium | low
    limitations: list[str] = field(default_factory=list)


@dataclass
class CampaignCreativeReport:
    """Complete multimodal creative analysis bundle for a marketing request."""

    metadata: dict[str, CreativeMetadata]
    visual_inspections: dict[str, VisualInspectionResult]
    video_analyses: dict[str, VideoAnalysisResult]
    comparisons: list[CreativeComparisonResult]
    recommendations: list[CreativeRecommendation]
    limitations: list[str] = field(default_factory=list)


def extract_headline(ad_copy: str | None) -> str:
    """Extract opening sentence/line as headline from ad copy."""
    text = (ad_copy or "").strip()
    if not text:
        return ""
    first_line = text.splitlines()[0].strip()
    m = re.match(r"^(.+?[.!?])(?:\s|$)", first_line)
    return m.group(1).strip() if m else first_line[:120]


def build_creative_metadata(
    ad_row: dict[str, Any], dataset_dir: str | Path
) -> CreativeMetadata:
    """Build CreativeMetadata with validated media path status."""
    copy_txt = str(ad_row.get("ad_copy") or "").strip()
    cta_raw = ad_row.get("cta")
    cta = str(cta_raw).strip() if cta_raw and str(cta_raw).lower() != "nan" else None
    m_status = inspect_media_path(dataset_dir, ad_row.get("media_path"))
    return CreativeMetadata(
        ad_id=str(ad_row["ad_id"]),
        campaign_id=str(ad_row["campaign_id"]),
        ad_source=str(ad_row["ad_source"]),
        brand=str(ad_row["brand"]),
        headline=extract_headline(copy_txt),
        ad_copy=copy_txt,
        cta=cta,
        media_status=m_status,
    )


class VisionAnalyzer:
    """Configurable vision model client with resizing, caching, and API error handling."""

    def __init__(
        self,
        model_name: str = "gpt-4o-mini",
        max_image_dim: int = 768,
        cache: CreativeAnalysisCache | None = None,
        invoke_fn: Callable[[str, str, str], dict[str, Any]] | None = None,
    ):
        self.model_name = model_name
        self.max_image_dim = max_image_dim
        self.cache = cache or CreativeAnalysisCache()
        self.invoke_fn = invoke_fn

    def inspect_image(
        self, ad_id: str, media_status: MediaInspectionStatus
    ) -> VisualInspectionResult:
        """Inspect an image safely using cache, resizing, and error boundaries."""
        if media_status.media_type in ("missing", "invalid", "text_only"):
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="unavailable",
                model_name=self.model_name,
                limitations=[media_status.error or "No image asset available."],
            )
        if media_status.media_type == "unsupported":
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="unsupported",
                model_name=self.model_name,
                limitations=[media_status.error or "Unsupported media format."],
            )
        if media_status.media_type != "image" or media_status.resolved_path is None:
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="unavailable",
                model_name=self.model_name,
                limitations=["Asset is not a supported image."],
            )

        file_hash = compute_file_sha256(media_status.resolved_path)
        cached = self.cache.get(file_hash, self.model_name)
        if cached is not None:
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="cached",
                model_name=self.model_name,
                main_subject=cached.get("main_subject"),
                product_visibility=cached.get("product_visibility"),
                visual_composition=cached.get("visual_composition"),
                promotional_messaging=cached.get("promotional_messaging"),
                visible_text=cached.get("visible_text"),
                brand_consistency=cached.get("brand_consistency"),
            )

        api_key = os.environ.get("OPENAI_API_KEY")
        if self.invoke_fn is None and not api_key:
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="skipped_no_api_key",
                model_name=self.model_name,
                limitations=["Vision LLM call skipped: no API key or custom invoke_fn configured."],
            )

        try:
            b64, _dims, mime = encode_image_resized_base64(
                media_status.resolved_path, max_dim=self.max_image_dim
            )
            if self.invoke_fn is not None:
                parsed = self.invoke_fn(b64, mime, VISION_PROMPT)
            else:
                parsed = self._call_openai_vision(api_key, b64, mime)
            self.cache.set(file_hash, self.model_name, parsed)
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="analyzed",
                model_name=self.model_name,
                main_subject=parsed.get("main_subject"),
                product_visibility=parsed.get("product_visibility"),
                visual_composition=parsed.get("visual_composition"),
                promotional_messaging=parsed.get("promotional_messaging"),
                visible_text=parsed.get("visible_text"),
                brand_consistency=parsed.get("brand_consistency"),
            )
        except Exception as exc:
            return VisualInspectionResult(
                ad_id=ad_id,
                media_path=media_status.media_path,
                status="api_error",
                model_name=self.model_name,
                limitations=[f"Vision API call failed: {exc}"],
            )

    def _call_openai_vision(
        self, api_key: str | None, b64: str, mime: str
    ) -> dict[str, Any]:
        import json
        from openai import OpenAI

        client = OpenAI(api_key=api_key, timeout=30.0)
        resp = client.chat.completions.create(
            model=self.model_name,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": VISION_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                    ],
                }
            ],
            max_tokens=300,
        )
        content = resp.choices[0].message.content or "{}"
        return json.loads(content)


def analyze_video_segments(
    ad_id: str,
    meta: CreativeMetadata,
    segment_rows: list[dict[str, Any]],
    vision_analyzer: VisionAnalyzer | None = None,
    extract_best_frame: bool = False,
) -> VideoAnalysisResult:
    """Analyze video segment retention and CTA engagement; selectively inspect keyframe."""
    summaries: list[VideoSegmentSummary] = []
    limitations: list[str] = []

    for r in segment_rows:
        starts = int(r["playbacks_at_start"])
        ends = int(r["playbacks_at_end"])
        clicks = int(r["cta_clicks"]) if r.get("cta_clicks") is not None else 0
        ret = round(100.0 * ends / starts, 2) if starts > 0 else 0.0
        cta_rate = round(100.0 * clicks / starts, 2) if starts > 0 else 0.0
        summaries.append(
            VideoSegmentSummary(
                segment_report_id=str(r["segment_report_id"]),
                delivery_id=str(r["delivery_id"]),
                timestamp_range=format_ms_range(int(r["segment_start_ms"]), int(r["segment_end_ms"])),
                segment_start_ms=int(r["segment_start_ms"]),
                segment_end_ms=int(r["segment_end_ms"]),
                playbacks_at_start=starts,
                playbacks_at_end=ends,
                retention_pct=ret,
                cta_clicks=clicks,
                cta_rate_pct=cta_rate,
            )
        )

    summaries.sort(key=lambda s: (s.segment_start_ms, s.segment_report_id))
    opening = next((s for s in summaries if s.segment_start_ms == 0), summaries[0] if summaries else None)
    later = [s for s in summaries if s.segment_start_ms > 0]
    best_cta = max(later or summaries, key=lambda s: s.cta_rate_pct) if summaries else None

    keyframe_path: str | None = None
    vis_res: VisualInspectionResult | None = None
    if extract_best_frame and best_cta and meta.media_status.resolved_path:
        frame = extract_video_keyframe(meta.media_status.resolved_path, best_cta.segment_start_ms)
        if frame is not None:
            keyframe_path = str(frame)
            if vision_analyzer is not None:
                frame_status = MediaInspectionStatus(
                    media_path=keyframe_path,
                    resolved_path=frame,
                    exists=True,
                    media_type="image",
                    extension=".jpg",
                    size_bytes=frame.stat().st_size,
                )
                vis_res = vision_analyzer.inspect_image(ad_id, frame_status)
        else:
            limitations.append("Keyframe extraction skipped (ffmpeg unavailable or extraction failed).")
    elif meta.media_status.media_type == "video" and not summaries:
        limitations.append("No video_segment_metrics available by cutoff.")

    return VideoAnalysisResult(
        ad_id=ad_id,
        segments=summaries,
        best_cta_segment=best_cta,
        opening_segment=opening,
        keyframe_path=keyframe_path,
        visual_inspection=vis_res,
        limitations=limitations,
    )


def compare_creatives(
    meta_a: CreativeMetadata,
    meta_b: CreativeMetadata,
    ab_analysis: ABTestAnalysis | None = None,
) -> CreativeComparisonResult:
    """Compare two creative variants, separating observed differences from causal claims."""
    observed: list[str] = []
    hypotheses: list[str] = []
    sources: list[str] = [meta_a.ad_id, meta_b.ad_id]
    limitations: list[str] = []

    if meta_a.headline != meta_b.headline:
        observed.append(f"Headline differs: {meta_a.headline!r} vs {meta_b.headline!r}.")
    if meta_a.ad_copy != meta_b.ad_copy:
        observed.append("Body copy wording differs between variants.")
    if meta_a.cta != meta_b.cta:
        observed.append(f"CTA label differs: {meta_a.cta!r} vs {meta_b.cta!r}.")
    if meta_a.media_status.media_type != meta_b.media_status.media_type:
        observed.append(
            f"Media format differs: {meta_a.media_status.media_type} vs {meta_b.media_status.media_type}."
        )
    elif meta_a.media_status.media_path != meta_b.media_status.media_path:
        observed.append("Visual media asset differs between variants.")

    if len(observed) > 1:
        hypotheses.append(
            "Multiple creative elements differ; observed performance gaps cannot be attributed to a single element without an isolated A/B test."
        )
    elif len(observed) == 1:
        hypotheses.append(
            f"Single observed creative difference ({observed[0]}) is a candidate driver of performance differences."
        )

    if ab_analysis is not None:
        sources.append(ab_analysis.comparison_id)
        if ab_analysis.comparable_conditions and len(observed) <= 1:
            causal = "supported_by_ab_test"
        else:
            causal = "confounded_or_observational"
            limitations.append(
                "A/B comparison exists, but multiple elements or conditions varied; isolate one element in a follow-up test."
            )
    else:
        causal = "none"
        limitations.append("No randomized A/B test links these variants; differences are observational only.")

    return CreativeComparisonResult(
        ad_a=meta_a.ad_id,
        ad_b=meta_b.ad_id,
        observed_differences=observed,
        hypotheses=hypotheses,
        causal_support=causal,
        evidence_source_ids=sources,
        limitations=limitations,
    )


def analyze_case_creatives(
    evidence: Any,
    dataset_dir: str | Path,
    vision_analyzer: VisionAnalyzer | None = None,
    target_ad_ids: set[str] | None = None,
) -> CampaignCreativeReport:
    """Selectively inspect relevant campaign/peer creatives and video segments."""
    analyzer = vision_analyzer or VisionAnalyzer()
    all_ads = list(evidence.campaign_ads) + list(evidence.peer_ads)
    metadata: dict[str, CreativeMetadata] = {
        str(a["ad_id"]): build_creative_metadata(a, dataset_dir) for a in all_ads
    }

    # Selective inspection: only inspect ads that actually ran in deliveries or were targeted
    active_ad_ids = target_ad_ids or {str(d["ad_id"]) for d in evidence.deliveries}
    visual_inspections: dict[str, VisualInspectionResult] = {}
    for aid in sorted(active_ad_ids):
        meta = metadata.get(aid)
        if meta and meta.media_status.media_type in ("image", "missing", "unsupported", "invalid"):
            visual_inspections[aid] = analyzer.inspect_image(aid, meta.media_status)

    # Video segment analysis per delivery's ad
    deliv_to_ad = {str(d["delivery_id"]): str(d["ad_id"]) for d in evidence.deliveries}
    segs_by_ad: dict[str, list[dict[str, Any]]] = {}
    for seg in evidence.video_segments:
        aid = deliv_to_ad.get(str(seg["delivery_id"]))
        if aid:
            segs_by_ad.setdefault(aid, []).append(seg)

    video_analyses: dict[str, VideoAnalysisResult] = {}
    recommendations: list[CreativeRecommendation] = []
    for aid, seg_rows in segs_by_ad.items():
        meta = metadata.get(aid)
        if not meta:
            continue
        va = analyze_video_segments(aid, meta, seg_rows, analyzer, extract_best_frame=False)
        video_analyses[aid] = va
        if va.best_cta_segment and (
            va.opening_segment is None or va.best_cta_segment.cta_rate_pct > va.opening_segment.cta_rate_pct
        ):
            best = va.best_cta_segment
            recommendations.append(
                CreativeRecommendation(
                    ad_variant_id=aid,
                    element="video opening",
                    reference=best.timestamp_range,
                    proposed_change=f"Test opening with the {best.timestamp_range} segment ({best.cta_clicks} CTA clicks / {best.playbacks_at_start} starts).",
                    evidence_source_ids=[best.segment_report_id, aid],
                    confidence="medium",
                    limitations=["Segment engagement suggests an opening test; confirm impact via settled qualifying outcomes."],
                )
            )

    comparisons: list[CreativeComparisonResult] = []
    camp_ids = [aid for aid, m in metadata.items() if m.ad_source == "campaign" and aid in active_ad_ids]
    if len(camp_ids) >= 2:
        comparisons.append(compare_creatives(metadata[camp_ids[0]], metadata[camp_ids[1]]))

    return CampaignCreativeReport(
        metadata=metadata,
        visual_inspections=visual_inspections,
        video_analyses=video_analyses,
        comparisons=comparisons,
        recommendations=recommendations,
    )
