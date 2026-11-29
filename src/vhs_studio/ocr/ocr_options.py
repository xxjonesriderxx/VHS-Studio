"""Deterministic camera-date parsing and normalized OCR region profiles.

No format guessing, clock correction or scene-date inference. Two-digit years
require an explicitly selected century. New profiles read four corners; explicit
version-1 profiles retain their original sampling geometry and cache identity.
"""
from datetime import date
import hashlib
import json
import math
import re


FORMATS = ('dmy', 'mdy', 'month_name')
YEAR_RULES = (None, 'century1900', 'century2000')


def normalize(profile=None):
    if profile is None:
        profile = {'version': 2}
    if not isinstance(profile, dict):
        raise ValueError('OCR profile must be an object.')
    version = profile.get('version', 2 if 'mode' in profile or 'corners' in profile else 1)
    if type(version) is not int or version not in (1, 2):
        raise ValueError('Unsupported OCR profile version.')
    fmt = profile.get('format', 'dmy')
    year_rule = profile.get('year_rule')
    if fmt not in FORMATS:
        raise ValueError('Camera date format must be dmy, mdy or month_name.')
    if year_rule not in YEAR_RULES:
        raise ValueError('Two-digit years need century1900, century2000 or null.')
    region = profile.get('region')
    mode = profile.get('mode', 'custom' if region is not None else 'corners') if version == 2 else None
    if version == 1 and ('mode' in profile or 'corners' in profile):
        raise ValueError('Corner modes require OCR profile version 2.')
    if version == 2:
        if mode not in ('corners', 'bands', 'custom'):
            raise ValueError('OCR area must be corners, bands or custom.')
        if mode == 'custom' and region is None:
            raise ValueError('A custom OCR area requires a rectangle.')
        if mode != 'custom' and region is not None:
            raise ValueError('Only a custom OCR area accepts a rectangle.')
    if region is not None:
        if not isinstance(region, dict) or set(region) != {'x', 'y', 'w', 'h'}:
            raise ValueError('OCR region requires x, y, w and h fractions.')
        values = {}
        for key, value in region.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError('OCR region fractions must be finite numbers.')
            if value < 0 or value > 1:
                raise ValueError('OCR region fractions must stay between 0 and 1.')
            values[key] = round(float(value), 6)
        if region['x'] + region['w'] > 1.0000000001 or region['y'] + region['h'] > 1.0000000001:
            raise ValueError('OCR region must stay inside the frame.')
        x, y, width, height = (values[key] for key in ('x', 'y', 'w', 'h'))
        if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > 1.0000001 or y + height > 1.0000001:
            raise ValueError('OCR region must be a positive rectangle inside the frame (0–1).')
        region = {key: values[key] for key in ('x', 'y', 'w', 'h')}
    if version == 1:
        return dict(version=1, region=region, format=fmt, year_rule=year_rule)
    result = dict(version=2, mode=mode, region=region, format=fmt, year_rule=year_rule)
    if mode == 'corners':
        corners = profile.get('corners', dict(w=.4, h=.28))
        if not isinstance(corners, dict) or set(corners) != {'w', 'h'}:
            raise ValueError('Corner size requires width and height fractions (w, h).')
        for value in corners.values():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not .01 <= value <= .5:
                raise ValueError('Each corner must cover 1–50% of image width and height.')
        result['corners'] = {key: round(float(corners[key]), 6) for key in ('w', 'h')}
    elif 'corners' in profile:
        raise ValueError('Corner sizes only apply to the four-corner area.')
    return result


def legacy_profile():
    """Exact pre-corner default, including its published version-1 cache ID."""
    return normalize({'version': 1})


def profile_id(profile=None):
    canonical = json.dumps(normalize(profile), sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return f"ocr-v{normalize(profile)['version']}-" + hashlib.sha256(canonical.encode('ascii')).hexdigest()[:24]


def crop_rects(profile, width, height):
    """Pixel rectangles for engine and UI; legacy proportions match 900×676."""
    if width <= 0 or height <= 0:
        raise ValueError('Frame dimensions must be positive.')
    profile = normalize(profile)
    region = profile['region']
    if profile.get('mode') == 'corners':
        corner_width = max(1, round(width * profile['corners']['w']))
        corner_height = max(1, round(height * profile['corners']['h']))
        return [(0, 0, corner_width, corner_height), (width - corner_width, 0, corner_width, corner_height),
                (0, height - corner_height, corner_width, corner_height),
                (width - corner_width, height - corner_height, corner_width, corner_height)]
    if region is None:
        band = max(1, round(height * 206 / 676))
        return [(0, 0, width, band), (0, height - band, width, band)]
    left, top = round(region['x'] * width), round(region['y'] * height)
    right = min(width, round((region['x'] + region['w']) * width))
    bottom = min(height, round((region['y'] + region['h']) * height))
    # Small valid fractional regions still cover at least one source pixel.
    left, top = min(width - 1, left), min(height - 1, top)
    return [(left, top, max(1, right - left), max(1, bottom - top))]


_NUMERIC = re.compile(r'(?<![\w])(?P<a>\d{1,2})[ .:/,\-]+(?P<b>\d{1,2})[ .:/,\-]+(?P<year>\d{4}|\d{2})(?!\d)')
_MONTHS = {}
for _number, _names in enumerate((
    ('jan', 'january', 'januar'), ('feb', 'february', 'februar'), ('mar', 'march', 'mär', 'märz', 'maerz'),
    ('apr', 'april'), ('may', 'mai'), ('jun', 'june', 'juni'), ('jul', 'july', 'juli'),
    ('aug', 'august'), ('sep', 'sept', 'september'), ('oct', 'october', 'okt', 'oktober'),
    ('nov', 'november'), ('dec', 'december', 'dez', 'dezember')), 1):
    for _name in _names:
        _MONTHS[_name] = _number
_MONTH = '(?:' + '|'.join(sorted(_MONTHS, key=len, reverse=True)) + ')'
_NAMED_DMY = re.compile(r'(?<!\w)(?P<day>\d{1,2})(?:st|nd|rd|th)?[ .,/\-]+(?P<month>' + _MONTH + r')\.?[ .,/\-]+(?P<year>\d{4}|\d{2})(?!\d)', re.IGNORECASE)
_NAMED_MDY = re.compile(r'(?<!\w)(?P<month>' + _MONTH + r')\.?[ .,/\-]*(?P<day>\d{1,2})(?:st|nd|rd|th)?[ .,/\-]+(?P<year>\d{4}|\d{2})(?!\d)', re.IGNORECASE)


def _year(text, rule):
    if len(text) == 4:
        return int(text)
    if rule is None:
        return None
    return (1900 if rule == 'century1900' else 2000) + int(text)


def parsed_dates(text, profile=None):
    """Return unique, calendar-valid ISO dates in text order, without inference.

    Textual month format recognizes English and German names/abbreviations in
    both named-month orders. Calendar-valid future dates remain observations;
    callers may apply their existing recording-date policy separately.
    """
    if not isinstance(text, str):
        raise ValueError('OCR text must be a string.')
    profile = normalize(profile)
    matches = []
    if profile['format'] == 'month_name':
        for pattern in (_NAMED_DMY, _NAMED_MDY):
            for match in pattern.finditer(text):
                matches.append((match.start(), int(match['day']), _MONTHS[match['month'].casefold()], match['year']))
    else:
        for match in _NUMERIC.finditer(text):
            # A clock such as 12:05:36 must not become a 1936 recording date
            # merely because short years were enabled for camera dates.
            if len(match['year']) == 2 and ':' in match.group(0):
                continue
            first, second = int(match['a']), int(match['b'])
            day, month = (first, second) if profile['format'] == 'dmy' else (second, first)
            matches.append((match.start(), day, month, match['year']))
    results = []
    for _, day, month, year_text in sorted(matches):
        year = _year(year_text, profile['year_rule'])
        if year is None:
            continue
        try:
            value = date(year, month, day).isoformat()
        except ValueError:
            continue
        if value not in results:
            results.append(value)
    return results
