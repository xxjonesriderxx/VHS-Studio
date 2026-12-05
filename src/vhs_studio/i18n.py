"""UTF-8 message catalogs for the desktop interface and Windows launcher."""
from functools import lru_cache
from pathlib import Path
import re


_LOCALES = Path(__file__).with_name('locales')
_FALLBACK = 'en'
_ESCAPES = {'n': '\n', 'r': '\r', 't': '\t', '\\': '\\'}
_PROPERTY_ESCAPE = re.compile(r'\\(?:u([0-9a-fA-F]{4})|([nrt\\]))')


@lru_cache(maxsize=1)
def available_languages():
    return tuple(sorted(path.stem for path in _LOCALES.glob('*.properties')))


def resolve_language(language):
    code = (language or '').lower().replace('_', '-')
    languages = available_languages()
    if code in languages:
        return code
    primary = code.split('-', 1)[0]
    return primary if primary in languages else _FALLBACK


@lru_cache(maxsize=None)
def _catalog(language):
    entries = {}
    for line in (_LOCALES / f'{language}.properties').read_text('utf-8-sig').splitlines():
        if not line or line.lstrip().startswith('#'):
            continue
        key, separator, value = line.partition('=')
        if not separator or not key or key in entries:
            raise ValueError(f'Invalid message key {key!r} in {language}.properties')
        entries[key] = _PROPERTY_ESCAPE.sub(
            lambda match: chr(int(match[1], 16)) if match[1] else _ESCAPES[match[2]], value)
    return entries


@lru_cache(maxsize=None)
def _display_keys(language):
    return {text: key for key, text in reversed(tuple(_catalog(language).items()))}


def display_key(language, text):
    language = resolve_language(language)
    return _display_keys(language).get(text, _display_keys(_FALLBACK).get(text, text))


@lru_cache(maxsize=1)
def _legacy_patterns():
    # Older workers stored German labels in jobs and logs. They remain readable.
    labels = _display_keys('de')
    return re.compile('|'.join(re.escape(text) for text in
                              sorted(labels, key=len, reverse=True) if 3 < len(text) < 70))


def translate_legacy(language, text):
    if language == 'de':
        return text
    labels = _display_keys('de')
    target = _catalog(language)
    source_key = labels.get(text)
    if source_key is not None:
        return target.get(source_key, _catalog(_FALLBACK).get(source_key, text))
    return _legacy_patterns().sub(
        lambda match: target.get(labels[match[0]], _catalog(_FALLBACK).get(labels[match[0]], match[0])),
        text)


def translate(language, key, **values):
    language = resolve_language(language)
    key = str(key)
    text = _catalog(language).get(key, _catalog(_FALLBACK).get(key))
    if text is None:
        return translate_legacy(language, key)
    return text.format(**values) if values else text
