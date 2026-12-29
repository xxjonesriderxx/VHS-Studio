"""Supported 2× models, with stable names shared by settings and file suffixes."""
import re

DEFAULT_MODEL = 'Auto'
AUTO_STAGE = 'Upscaled Auto'
FALLBACK_MODEL = 'OpenProteus'
MODELS = {
    'OpenProteus': ('openproteus', 'model/2x_OpenProteus_Compact_i2_70K'),
    'Real-ESRGAN': ('realesrgan', 'model/realesrgan-plus-x2'),
}
MODEL_CHOICES = (DEFAULT_MODEL, *MODELS)

_NAMES = '|'.join(map(re.escape, (*MODELS, AUTO_STAGE)))
STAGE = re.compile(rf' - (Original|Deinterlaced(?: QTGMC| BWDIF)?|{_NAMES})$', re.I)


def model_name(cfg):
    # Older stored jobs without a selection keep their implicit model.
    name = cfg.get('upscale_model', 'Real-ESRGAN')
    if not isinstance(name, str) or name not in MODEL_CHOICES:
        raise ValueError(f'Unknown upscale model: {name}')
    return name


def upscale_stage(selection):
    return AUTO_STAGE if selection == DEFAULT_MODEL else selection


def is_upscaled(stem, job=None):
    if job and job.get('existing_upscale'):
        return True
    # Older files may only have a stage suffix followed by a copy number or label.
    return bool(re.search(rf' - (?:{_NAMES})(?=$|[\W_])', stem, re.I))


def is_processed(stem, job=None):
    return is_upscaled(stem, job) or bool(re.search(r' - Deinterlaced', stem, re.I))
