"""Media validation, image resizing/encoding, selective frame extraction, and caching."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SUPPORTED_IMAGE_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
SUPPORTED_VIDEO_EXTENSIONS: frozenset[str] = frozenset({".mp4", ".mov", ".webm"})


@dataclass(frozen=True)
class MediaInspectionStatus:
    """Validation result for a creative media path."""

    media_path: str
    resolved_path: Path | None
    exists: bool
    media_type: str  # image | video | text_only | missing | unsupported | invalid
    extension: str
    size_bytes: int | None
    error: str | None = None


def inspect_media_path(dataset_dir: str | Path, media_path: str | None) -> MediaInspectionStatus:
    """Validate media_path existence, path safety, and supported format."""
    raw = (media_path or "").strip()
    if not raw:
        return MediaInspectionStatus("", None, False, "text_only", "", None, None)

    base = Path(dataset_dir).resolve()
    try:
        candidate = (base / raw).resolve()
    except (OSError, ValueError) as exc:
        return MediaInspectionStatus(raw, None, False, "invalid", "", None, f"Invalid path: {exc}")

    # Prevent path traversal outside dataset_dir
    if base not in candidate.parents and candidate != base:
        return MediaInspectionStatus(
            raw, None, False, "invalid", "", None, "Path escapes dataset directory."
        )

    ext = candidate.suffix.lower()
    if not candidate.exists() or not candidate.is_file():
        return MediaInspectionStatus(raw, candidate, False, "missing", ext, None, "Media file not found on disk.")

    size_bytes = candidate.stat().st_size
    if ext in SUPPORTED_IMAGE_EXTENSIONS:
        return MediaInspectionStatus(raw, candidate, True, "image", ext, size_bytes, None)
    if ext in SUPPORTED_VIDEO_EXTENSIONS:
        return MediaInspectionStatus(raw, candidate, True, "video", ext, size_bytes, None)

    return MediaInspectionStatus(
        raw, candidate, True, "unsupported", ext, size_bytes, f"Unsupported media format: {ext or 'none'}"
    )


def compute_file_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest for cache keying."""
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def encode_image_resized_base64(
    image_path: Path, max_dim: int = 768, quality: int = 85
) -> tuple[str, tuple[int, int] | None, str]:
    """Resize an image if larger than max_dim and return (base64_str, (w, h), mime_type)."""
    try:
        from PIL import Image

        with Image.open(image_path) as img:
            orig_mode = img.mode
            if orig_mode not in ("RGB", "L"):
                img = img.convert("RGB")
            w, h = img.size
            if max(w, h) > max_dim:
                img.thumbnail((max_dim, max_dim))
            new_size = img.size
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=quality)
            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return b64, new_size, "image/jpeg"
    except ImportError:
        raw_bytes = image_path.read_bytes()
        mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
        return base64.b64encode(raw_bytes).decode("ascii"), None, mime


def extract_video_keyframe(
    video_path: Path, timestamp_ms: int, output_dir: Path | None = None
) -> Path | None:
    """Extract a single representative frame at timestamp_ms if ffmpeg is available."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or not video_path.exists():
        return None
    out_dir = output_dir or video_path.parent
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{video_path.stem}_frame_{timestamp_ms}ms.jpg"
    if out_file.exists():
        return out_file
    sec = max(0.0, timestamp_ms / 1000.0)
    cmd = [
        ffmpeg_bin,
        "-y",
        "-ss",
        f"{sec:.3f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "3",
        str(out_file),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=15, check=False)
        if res.returncode == 0 and out_file.exists():
            return out_file
    except (OSError, subprocess.SubprocessError):
        return None
    return None


class CreativeAnalysisCache:
    """In-memory and optional JSON-file cache keyed by (media_sha256, model_name)."""

    def __init__(self, cache_file: str | Path | None = None):
        self.cache_file = Path(cache_file) if cache_file else None
        self._store: dict[str, dict[str, Any]] = {}
        if self.cache_file and self.cache_file.exists():
            try:
                self._store = json.loads(self.cache_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                self._store = {}

    @staticmethod
    def make_key(media_hash: str, model_name: str) -> str:
        return f"{model_name}::{media_hash}"

    def get(self, media_hash: str, model_name: str) -> dict[str, Any] | None:
        return self._store.get(self.make_key(media_hash, model_name))

    def set(self, media_hash: str, model_name: str, payload: dict[str, Any]) -> None:
        self._store[self.make_key(media_hash, model_name)] = payload
        if self.cache_file:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(self._store, indent=2), encoding="utf-8")
