"""Portable provenance without personal absolute paths or source metadata tags."""
import json
from pathlib import Path

from vhs_studio.app_version import REPOSITORY, VERSION
from vhs_studio.media.models import DEFAULT_MODEL, MODELS, model_name


def read_document(info):
    tags = info.get('format', {}).get('tags', {})
    raw = next((v for k, v in tags.items() if k.casefold() == 'vhs_studio'), None)
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError, RecursionError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get('processing', {}), dict) else {}


def existing_upscale(info):
    data = read_document(info)
    processing = data.get('processing', {})
    model = processing.get('upscale_model')
    if isinstance(model, str) and model.strip():
        return model
    output = data.get('output')
    stage = output.get('stage') if isinstance(output, dict) else None
    if isinstance(stage, str) and stage in MODELS:
        return stage
    # Before model selection, the only upscale was OpenProteus.
    return 'OpenProteus' if processing.get('upscale') is True else None


def document(source_name, source_hash, output_name, info, config, stage, *, resolved_model=None):
    # Embedded before hashing; the completed file's own checksum belongs in the DB.
    selection = model_name(config) if config.get("upscale") else None
    model = resolved_model if selection == DEFAULT_MODEL else selection
    if selection and model not in MODELS:
        raise ValueError('Upscale provenance needs the actual model')
    return {
        "format": "VHS Studio provenance", "schema": 2, 'app_version': VERSION,
        "app_repository": f"https://github.com/{REPOSITORY}",
        "source": {"filename": Path(source_name).name, "sha256": source_hash},
        "output": {"filename": Path(output_name).name, "stage": stage},
        "processing": {"deinterlacing": config.get("method"),
                       "upscale": bool(config.get("upscale")),
                       "upscale_model": model,
                       **({"upscale_selection": selection} if selection == DEFAULT_MODEL else {}),
                       "upscale_model_id": Path(MODELS[model][1]).name if model else None,
                       "upscale_factor": 2 if model else None,
                       "output_profile": config.get("output_profile", "restoration")},
        "source_video": {"seconds": info["seconds"], "width": info["video"]["width"],
                         "height": info["video"]["height"],
                         "sample_aspect_ratio": info["video"].get("sample_aspect_ratio"),
                         "frame_rate": info["video"].get("avg_frame_rate")}}
