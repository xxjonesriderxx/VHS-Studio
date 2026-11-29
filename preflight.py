"""Readable, read-only plans derived from the existing publication rules."""
from pathlib import Path
import re
import shutil
from urllib.parse import urlsplit
import archive_layout


STAGE = re.compile(r' - (Original|Deinterlaced(?: QTGMC| BWDIF)?|OpenProteus)$', re.I)


def planned_transfers(cfg, job):
    output = Path(cfg['output']).resolve()
    path = Path(job['path'])
    relative = Path(job['relative'])
    stem = STAGE.sub('', path.stem)
    rendered = []
    if job.get('replace') or cfg.get('deinterlace') and not re.search(r' - (Deinterlaced|OpenProteus)', path.stem):
        rendered.append(('Deinterlaced', stem+' - Deinterlaced.mp4'))
    if cfg.get('upscale') and 'OpenProteus' not in path.stem:
        rendered.append(('OpenProteus', stem+' - OpenProteus.mp4'))
    transfers = []
    for index, (stage, name) in enumerate(rendered):
        top = index == len(rendered)-1
        target = output/relative.parent/name
        backup = None
        if cfg.get('archive'):
            if not top:
                target = archive_layout.folder(output, 'deinterlaced')/relative.parent/name
            if job.get('replace') and stage == 'Deinterlaced' and top:
                target = path
                backup = archive_layout.folder(output, 'deinterlaced')/'_BWDIF'/relative
        transfers.append(dict(kind='render', source=None, target=str(target), backup=str(backup) if backup else None))
        sidecar = target.with_name(target.name+'.vhs.json')
        sidecar_backup = backup.with_name(backup.name+'.vhs.json') if backup and sidecar.exists() else None
        transfers.append(dict(kind='sidecar', source=None, target=str(sidecar), backup=str(sidecar_backup) if sidecar_backup else None))
    if rendered and cfg.get('archive'):
        if job.get('replace') and len(rendered)>1:
            target = archive_layout.folder(output, 'deinterlaced')/'_BWDIF'/relative
            transfers.append(dict(kind='move', source=str(path), target=str(target), backup=None))
        elif not job.get('replace'):
            role = 'deinterlaced' if 'Deinterlaced' in path.stem else 'originals'
            transfers.append(dict(kind='move', source=str(path), target=str(archive_layout.folder(output, role)/relative), backup=None))
        old_sidecar = path.with_name(path.name+'.vhs.json')
        if old_sidecar.is_file():
            moved = next((row for row in transfers if row['kind']=='move' and row['source']==str(path)), None)
            if moved:
                target = Path(moved['target'])
                transfers.append(dict(kind='move', source=str(old_sidecar), target=str(target.with_name(target.name+'.vhs.json')), backup=None))
    return transfers


def components_text(language='de', cfg=None):
    import runtime_components as runtime
    de = language == 'de'
    state = runtime.status()
    manifest = runtime.manifest() or {}
    needed = {'media'}
    if cfg and (cfg.get('replace') or cfg.get('deinterlace') and cfg.get('method') == 'QTGMC'):
        needed.add('qtgmc')
    if cfg and cfg.get('upscale'):
        needed.add('openproteus')
    lines = [('Komponenten auf diesem Rechner' if de else 'Components on this computer'), '']
    for pack in state.get('packs', []):
        name = pack['name']
        status = ('vorhanden' if de else 'available') if pack['present'] else ('noch nicht geladen' if de else 'not downloaded')
        selected = ('für diese Auswahl benötigt' if de else 'needed for this selection') if name in needed else ('optional' if de else 'optional')
        size = pack.get('download_bytes', 0)/1024**2
        spec = manifest.get('packs', {}).get(name, {})
        archives = spec.get('archives', [spec])
        hosts = sorted({urlsplit(item.get('url', '')).hostname or '' for item in archives})
        lines += [f'{name} · {status} · {selected}', f'  {size:.1f} MiB · '+', '.join(x for x in hosts if x)]
        if name == 'openproteus':
            lines.append('  OpenProteus: CC BY-NC 4.0 · '+('nur nichtkommerziell; Vulkan-GPU erforderlich.' if de else 'noncommercial only; Vulkan GPU required.'))
    if not state.get('packs'):
        lines.append('Entwicklungsumgebung; siehe THIRD-PARTY-NOTICES.md.' if de else 'Development environment; see THIRD-PARTY-NOTICES.md.')
    lines += ['', 'Downloads stammen aus den gepinnten Originalquellen und werden per SHA-256 geprüft. Fremdkomponenten behalten ihre eigenen Lizenzen; siehe THIRD-PARTY-NOTICES.md. Vorhandene Komponenten können offline wiederverwendet werden.' if de else 'Downloads use pinned upstream sources and SHA-256 verification. Third-party components retain their own licenses; see THIRD-PARTY-NOTICES.md. Available components can be reused offline.']
    return '\n'.join(lines)


def report(cfg, jobs, language='de'):
    de = language == 'de'
    duration = sum(float(job['seconds']) for job in jobs)
    lines = [('Geplante Verarbeitung' if de else 'Your processing plan'), '',
             (f'{len(jobs)} Dateien · {duration/60:.1f} Minuten Aufnahme' if de else f'{len(jobs)} files · {duration/60:.1f} minutes of footage'),
             ('Archivmodus: Frühere Fassungen werden nach Prüfung verschoben.' if de else 'Archive mode: prior versions move after verification.') if cfg.get('archive') else ('Export: Quellen bleiben an ihrem Ort.' if de else 'Export: sources stay in place.'),
             ('Ausgabe: H.264 / 8 Bit / AAC (kompatibel)' if de else 'Output: H.264 / 8 bit / AAC (compatible)') if cfg.get('output_profile') == 'compatible' else ('Ausgabe: HEVC / 10 Bit / AAC' if de else 'Output: HEVC / 10 bit / AAC'),
             '']
    target = Path(cfg['output']).resolve()
    existing = target
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    try:
        free = shutil.disk_usage(existing).free/1024**3
        lines.append((f'Am Ziel verfügbar: {free:.1f} GiB.' if de else f'Available at destination: {free:.1f} GiB.'))
    except OSError:
        lines.append('Freier Speicher konnte nicht ermittelt werden.' if de else 'Free space could not be checked.')
    lines += [('Ausgabegröße und Laufzeit hängen vom Material ab. Während der Verarbeitung liegen Zwischenfassungen zusätzlich im Zielordner; dies ist keine Speicherplatzgarantie.' if de else 'Output size and runtime depend on the footage. Temporary intermediate files also occupy the destination during processing; this is not a free-space guarantee.'), '']
    destinations = set()
    for job in jobs:
        lines += [job['name'], '  '+job['action'], '  '+('Verarbeitet aus: ' if de else 'Processed from: ')+job['input']]
        transfers = planned_transfers(cfg, job)
        if not transfers:
            lines.append('  Nur Analyse; keine neue Videofassung.' if de else '  Analysis only; no new video rendition.')
        for transfer in transfers:
            target = transfer['target']
            if transfer['kind'] == 'render':
                label = 'Neue Fassung: ' if de else 'New rendition: '
            elif transfer['kind'] == 'sidecar':
                label = 'Archivpass: ' if de else 'Archive pass: '
            else:
                label = ('Verschieben: ' if de else 'Move: ')+transfer['source']+' → '
            lines.append('  '+label+target)
            if transfer['backup']:
                lines.append('  '+('Vorherige Fassung sichern: ' if de else 'Back up prior rendition: ')+transfer['backup'])
            if (Path(target).exists() and not transfer['backup']) or target in destinations:
                lines.append('  ⚠ '+('Ziel existiert bereits oder ist doppelt geplant; diese Datei kann nicht veröffentlicht werden.' if de else 'Destination already exists or is planned twice; this file cannot be published.'))
            destinations.add(target)
            if transfer['backup'] and Path(transfer['backup']).exists():
                lines.append('  ⚠ '+('Sicherungsziel existiert bereits.' if de else 'Backup destination already exists.'))
        lines.append('')
    if cfg.get('ocr'):
        lines += [('Datums-OCR: Rohfunde und Prüfdaten werden unter folgendem Ordner gespeichert:' if de else 'Date OCR: raw findings and reviews are stored in:'), str(archive_layout.data_folder(Path(cfg['output']))), ('OCR-Daten bestätigen kein Ereignisdatum. Es werden keine Videos automatisch geschnitten.' if de else 'OCR does not verify event dates. Videos are never split automatically.'), '']
    lines.append(components_text(language, cfg))
    return '\n'.join(lines)
