"""Supported 2× models, with stable names shared by settings and file suffixes."""
import re

DEFAULT_MODEL = 'Real-ESRGAN'
MODELS = {
    'Real-ESRGAN': ('realesrgan', 'model/realesrgan-plus-x2'),
    'OpenProteus': ('openproteus', 'model/2x_OpenProteus_Compact_i2_70K'),
}

_NAMES = '|'.join(map(re.escape, MODELS))
STAGE = re.compile(rf' - (Original|Deinterlaced(?: QTGMC| BWDIF)?|{_NAMES})$', re.I)


def model_name(cfg):
    name = cfg.get('upscale_model', DEFAULT_MODEL)
    if not isinstance(name, str) or name not in MODELS:
        raise ValueError(f'Unknown upscale model: {name}')
    return name


def is_upscaled(stem, job=None):
    if job and job.get('existing_upscale'):
        return True
    # Older files may only have a stage suffix followed by a copy number or label.
    return bool(re.search(rf' - (?:{_NAMES})(?=$|[\W_])', stem, re.I))


def is_processed(stem, job=None):
    return is_upscaled(stem, job) or bool(re.search(r' - Deinterlaced', stem, re.I))
