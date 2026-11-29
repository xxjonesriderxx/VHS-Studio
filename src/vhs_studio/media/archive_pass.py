"""Portable provenance without personal absolute paths or source metadata tags."""
from pathlib import Path

from vhs_studio.app_version import VERSION


def document(source_name, source_hash, output_name, info, config, stage):
    # Embedded before hashing; the completed file's own checksum belongs in the DB.
    return {
        "format": "VHS Studio provenance", "schema": 2, 'app_version': VERSION,
        "source": {"filename": Path(source_name).name, "sha256": source_hash},
        "output": {"filename": Path(output_name).name, "stage": stage},
        "processing": {"deinterlacing": config.get("method"),
                       "upscale": bool(config.get("upscale")),
                       "output_profile": config.get("output_profile", "restoration")},
        "source_video": {"seconds": info["seconds"], "width": info["video"]["width"],
                         "height": info["video"]["height"],
                         "sample_aspect_ratio": info["video"].get("sample_aspect_ratio"),
                         "frame_rate": info["video"].get("avg_frame_rate")}}
