"""Readable, read-only plans derived from the existing publication rules."""
from pathlib import Path
import shutil
from urllib.parse import urlsplit
from vhs_studio.i18n import translate
from vhs_studio.data import archive_layout
from vhs_studio.media.models import DEFAULT_MODEL, FALLBACK_MODEL, MODELS, STAGE, is_processed, is_upscaled, model_name, upscale_stage


def planned_transfers(cfg, job):
    output = Path(cfg['output']).resolve()
    path = Path(job['path'])
    relative = Path(job['relative'])
    stem = STAGE.sub('', path.stem)
    rendered = []
    if job.get('replace') or cfg.get('deinterlace') and not is_processed(path.stem, job):
        rendered.append(('Deinterlaced', stem+' - Deinterlaced.mp4'))
    if cfg.get('upscale') and not is_upscaled(path.stem, job):
        stage = upscale_stage(model_name(cfg))
        rendered.append((stage, f'{stem} - {stage}.mp4'))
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
    if rendered and cfg.get('archive'):
        if job.get('replace') and len(rendered)>1:
            target = archive_layout.folder(output, 'deinterlaced')/'_BWDIF'/relative
            transfers.append(dict(kind='move', source=str(path), target=str(target), backup=None))
        elif not job.get('replace'):
            role = 'deinterlaced' if 'Deinterlaced' in path.stem else 'originals'
            transfers.append(dict(kind='move', source=str(path), target=str(archive_layout.folder(output, role)/relative), backup=None))
    return transfers


def components_text(language='de', cfg=None):
    from vhs_studio.runtime import runtime_components as runtime
    state = runtime.status()
    manifest = runtime.manifest() or {}
    needed = {'media'}
    if cfg and (cfg.get('replace') or cfg.get('deinterlace') and cfg.get('method') == 'QTGMC'):
        needed.add('qtgmc')
    if cfg and cfg.get('upscale'):
        selection = model_name(cfg)
        needed.add(MODELS[FALLBACK_MODEL if selection == DEFAULT_MODEL else selection][0])
    lines = [(translate(language, 'preflight.components_on_this_computer')), '']
    labels = {pack: model for model, (pack, _) in MODELS.items()}
    for pack in state.get('packs', []):
        name = pack['name']
        status = (translate(language, 'preflight.available')) if pack['present'] else (translate(language, 'preflight.not_downloaded'))
        selected = (translate(language, 'preflight.needed_for_this_selection')) if name in needed else (translate(language, 'preflight.optional'))
        size = pack.get('download_bytes', 0)/1024**2
        spec = manifest.get('packs', {}).get(name, {})
        archives = spec.get('archives', [spec])
        hosts = sorted({urlsplit(item.get('url', '')).hostname or '' for item in archives})
        lines += [f'{labels.get(name, name)} · {status} · {selected}', f'  {size:.1f} MiB · '+', '.join(x for x in hosts if x)]
        if name == 'openproteus':
            lines.append('  OpenProteus: CC BY-NC 4.0 · '+(translate(language, 'preflight.noncommercial_only_vulkan_gpu_required')))
    if not state.get('packs'):
        lines.append(translate(language, 'preflight.development_environment_see_third_party_notices'))
    lines += ['', translate(language, 'preflight.downloads_use_pinned_upstream_sources_and')]
    return '\n'.join(lines)


def report(cfg, jobs, language='de'):
    profile = {'av1':'AV1 / 10', 'compatible':'H.264 / 8'}.get(cfg.get('output_profile'), 'HEVC / H.265 / 10')
    duration = sum(float(job['seconds']) for job in jobs)
    lines = [(translate(language, 'preflight.your_processing_plan')), '',
             translate(language, 'preflight.recordings_duration', count=len(jobs), minutes=duration / 60),
             (translate(language, 'preflight.archive_mode_prior_versions_move_after')) if cfg.get('archive') else (translate(language, 'preflight.export_sources_stay_in_place')),
             (translate(language, 'preflight.output_profile_bit_aac', profile=profile)),
             '']
    target = Path(cfg['output']).resolve()
    existing = target
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    try:
        free = shutil.disk_usage(existing).free/1024**3
        lines.append((translate(language, 'preflight.available_at_destination_free_1f_gib', free=free)))
    except OSError:
        lines.append(translate(language, 'preflight.free_space_could_not_be_checked'))
    lines += [(translate(language, 'preflight.output_size_and_runtime_depend_on')), '']
    destinations = set()
    for job in jobs:
        lines += [job['name'], '  '+job['action'], '  '+(translate(language, 'preflight.processed_from'))+job['input']]
        transfers = planned_transfers(cfg, job)
        if not transfers:
            lines.append(translate(language, 'preflight.analysis_only_no_new_video_rendition'))
        for transfer in transfers:
            target = transfer['target']
            if transfer['kind'] == 'render':
                label = translate(language, 'preflight.new_rendition')
            else:
                label = (translate(language, 'preflight.move'))+transfer['source']+' → '
            lines.append('  '+label+target)
            if transfer['backup']:
                lines.append('  '+(translate(language, 'preflight.back_up_prior_rendition'))+transfer['backup'])
            if (Path(target).exists() and not transfer['backup']) or target in destinations:
                lines.append('  ⚠ '+(translate(language, 'preflight.destination_already_exists_or_is_planned')))
            destinations.add(target)
            if transfer['backup'] and Path(transfer['backup']).exists():
                lines.append('  ⚠ '+(translate(language, 'preflight.backup_destination_already_exists')))
        lines.append('')
    if cfg.get('ocr'):
        lines += [(translate(language, 'preflight.date_ocr_raw_findings_and_reviews')), str(archive_layout.data_folder(Path(cfg['output']))), (translate(language, 'preflight.ocr_does_not_verify_event_dates')), '']
    lines.append(components_text(language, cfg))
    return '\n'.join(lines)
