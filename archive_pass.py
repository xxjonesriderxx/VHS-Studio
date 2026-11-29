"""Portable provenance without personal absolute paths or source metadata tags."""
from pathlib import Path

from app_version import VERSION


def document(source_name, source_hash, output_name, output_hash, info, config, stage):
    # A pass can be shared beside its video. Do not copy paths, arbitrary tags,
    # family notes or OCR dates into this deliberately small technical record.
    return {
        "format": "VHS Studio archive pass", "schema": 1, "app_version": VERSION,
        "source": {"filename": Path(source_name).name, "sha256": source_hash},
        "output": {"filename": Path(output_name).name, "sha256": output_hash, "stage": stage},
        "processing": {"deinterlacing": config.get("method") if config.get("deinterlace") or config.get("replace") else None,
                       "upscale": bool(config.get("upscale")),
                       "output_profile": config.get("output_profile", "restoration")},
        "source_video": {"seconds": info["seconds"], "width": info["video"]["width"],
                         "height": info["video"]["height"],
                         "sample_aspect_ratio": info["video"].get("sample_aspect_ratio"),
                         "frame_rate": info["video"].get("avg_frame_rate")},
        "notes": ["Checksums identify bytes; they do not establish a recording's historical date.",
                  "OCR observations and human reviews are stored separately in the destination administration folder."]}
