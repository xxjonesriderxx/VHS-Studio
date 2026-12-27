"""Isolated short restoration previews. Never publishes files or opens an OCR DB."""
from vhs_studio.paths import entry_command
from fractions import Fraction
import json
import math
from pathlib import Path
from vhs_studio.media.archive_pass import document, existing_upscale
from vhs_studio.media.models import DEFAULT_MODEL, is_processed, is_upscaled, model_name, upscale_stage
import shutil
import subprocess
import sys
import tempfile
import time


def preview_options(config, job):
    """Match the engine's stage-skipping rules for the selected planned file."""
    cfg = dict(config)
    stem = Path(job['path']).stem
    cfg['replace'] = bool(job.get('replace'))
    cfg['deinterlace'] = cfg['replace'] or bool(cfg.get('deinterlace') and not is_processed(stem, job))
    cfg['upscale'] = bool(cfg.get('upscale') and not is_upscaled(stem, job))
    if not (cfg['deinterlace'] or cfg['upscale']):
        raise ValueError('No restoration step is planned for this file; choose a source recording or a different operation.')
    return cfg


def sample_window(seconds, start, duration=10):
    values = tuple(float(x) for x in (seconds, start, duration))
    if not all(math.isfinite(x) for x in values):
        raise ValueError('Preview times must be finite.')
    seconds, start, duration = values
    if seconds <= 0 or start < 0 or start >= seconds or not 1 <= duration <= 20:
        raise ValueError('Choose a position inside the video and a duration of 1–20 seconds.')
    return start, min(duration, seconds-start)


def comparison_dimensions(*infos, max_width=1920, max_height=1440):
    """Keep native display detail in short comparisons, with a bounded canvas.

    A PAL 720×576 recording with 16:15 sample aspect ratio gets a 768×576
    lane. Higher-resolution restoration can retain its additional detail.
    """
    dimensions = []
    for info in infos:
        video = info['video']
        width, height = int(video['width']), int(video['height'])
        sar = video.get('sample_aspect_ratio', '1:1').replace(':', '/')
        sar = Fraction(1) if sar in ('0/1', 'N/A') else Fraction(sar)
        if width <= 0 or height <= 0 or sar <= 0:
            raise ValueError('Invalid video dimensions for the comparison.')
        dimensions.append((float(width * sar), height))
    if not dimensions:
        raise ValueError('Comparison needs video dimensions.')
    width, height = max(value[0] for value in dimensions), max(value[1] for value in dimensions)
    factor = min(1, max_width / width, max_height / height)
    return max(2, round(width * factor / 2) * 2), max(2, round(height * factor / 2) * 2)


def fit_frame_size(width, height, viewport_width, viewport_height):
    """Fit a frame within both viewport dimensions, including enlargement."""
    if not all(isinstance(value, (int, float)) and math.isfinite(value) and value > 0
               for value in (width, height, viewport_width, viewport_height)):
        raise ValueError('Frame and viewport dimensions must be finite and positive.')
    factor = min(viewport_width / width, viewport_height / height)
    return max(1, min(int(viewport_width), round(width * factor))), max(1, min(int(viewport_height), round(height * factor)))


def comparison_filter(fps, width=768, height=576):
    """Both lanes use the same frame clock; source fields remain unfiltered."""
    fps = Fraction(str(fps))
    if not 0 < fps <= 120:
        raise ValueError('Unsupported preview frame rate.')
    lane = (f'scale=trunc(iw*sar/2)*2:ih,setsar=1,scale={width}:{height}:force_original_aspect_ratio=decrease,'
            f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,'
            f'fps={fps},setpts=PTS-STARTPTS')
    return f'[0:v]{lane}[l];[1:v]{lane}[r];[l][r]hstack=inputs=2:shortest=1[v]'


def render(request, directory):
    """Use precisely the production filters on a lossless temporary excerpt."""
    from vhs_studio.media import engine
    from vhs_studio.runtime import runtime_components as runtime
    directory = Path(directory).resolve()
    source = Path(request['source']).resolve()
    if source.is_relative_to(directory):
        raise ValueError('The preview source must be outside its temporary workspace.')
    cfg = dict(request['config'])
    cfg.update(ocr=False, archive=False, scan_only=False)
    if not (cfg.get('deinterlace') or cfg.get('upscale') or cfg.get('replace')):
        raise ValueError('Enable deinterlacing or upscaling for a restoration comparison.')
    engine.STOP_FILE = directory/'stop'
    engine.check_cancel()
    before = engine.identity(source)
    runtime.prepare(cfg, lambda name, current, total: engine.emit(
        'progress', progress=current/max(total, 1), label='Components · '+name))
    engine.FFMPEG = runtime.asset('media', 'bin/ffmpeg.exe')
    engine.FFPROBE = runtime.asset('media', 'bin/ffprobe.exe')
    from vhs_studio.jobs.work_policy import WorkPolicy
    engine.POLICY = WorkPolicy(cfg,directory)
    engine.refresh_policy()
    original_info = engine.probe(source)
    if existing_upscale(original_info) or is_upscaled(source.stem):
        raise ValueError('Video already upscaled. Choose the original recording.')
    start, duration = sample_window(original_info['seconds'], request['start'], request['duration'])
    sample = directory/'source.mkv'
    order = original_info['video'].get('field_order', 'unknown')
    field = ['-field_order', order] if order in ('tt', 'bb', 'tb', 'bt', 'progressive') else []
    engine.run_encoder(['-ss', start, '-i', source, '-t', duration, '-map', '0:v:0', '-map', '0:a?',
                        '-c:v', 'ffv1', '-level', '3', *field, '-c:a', 'pcm_s16le', sample],
                       duration, 'Preview · lossless excerpt')
    info = engine.probe(sample)
    # Preserve the source field-order hint even when an intermediate container drops it.
    info['interlaced'] = original_info['interlaced']
    info['video']['field_order'] = order
    current = sample
    applied = engine.deinterlacing_method(original_info)
    profile = cfg.get('output_profile', 'restoration')
    if cfg.get('deinterlace') or cfg.get('replace'):
        target = directory/'deinterlaced.mp4'
        method = 'QTGMC' if cfg.get('replace') else cfg.get('method', 'QTGMC')
        if info['interlaced']:
            applied = method
        if info['interlaced'] and method == 'QTGMC':
            engine.qtgmc(sample, target, info, profile=profile)
        else:
            parity = 'bff' if order in ('bb', 'bt') else 'tff' if order in ('tt', 'tb') else 'auto'
            filters = ['-vf', f'bwdif=mode=send_field:parity={parity}:deint=all'] if info['interlaced'] else []
            engine.run_encoder(['-i', sample, '-map', '0:v', '-map', '0:a?', *filters,
                                *engine.encode_options(profile=profile), target], info['seconds'], 'Preview · '+method)
        engine.validate(info, target)
        current = target
    model = None
    if cfg.get('upscale'):
        if current == sample and info['interlaced']:
            raise ValueError('Enable deinterlacing before upscaling an interlaced recording.')
        target = directory/'upscaled.mp4'
        current_info = engine.probe(current)
        selection = model_name(cfg)
        model = engine.resolve_upscale(current, current_info, selection, cfg.get('language','en'))
        metadata = document(current, engine.sha(current), target, current_info, dict(cfg, method=applied),
                            upscale_stage(selection), resolved_model=model)
        engine.upscale(current, target, current_info, profile=profile, metadata=metadata, upscale_model=model)
        engine.validate(current_info, target, 2, expected_model=model)
        current = target
    result_info = engine.probe(current)
    fps = Fraction(result_info['video']['avg_frame_rate'])
    if not 0 < fps <= 120:
        raise ValueError('Unsupported preview frame rate.')
    target = directory/'comparison.mp4'
    lane_width, lane_height = comparison_dimensions(original_info, result_info)
    engine.run_encoder(['-i', sample, '-i', current, '-filter_complex', comparison_filter(fps, lane_width, lane_height),
                        '-map', '[v]', '-an', '-c:v', 'libx264', '-preset', 'fast', '-crf', '16',
                        '-pix_fmt', 'yuv420p', '-movflags', '+faststart', target],
                       info['seconds'], 'Preview · synchronized comparison')
    final = engine.probe(target)
    if abs(final['seconds']-info['seconds']) > max(.12, 2/float(fps)):
        raise ValueError('Preview timelines do not match.')
    if (final['video']['width'], final['video']['height']) != (lane_width * 2, lane_height):
        raise ValueError('Unexpected comparison image dimensions.')
    if engine.identity(source) != before:
        raise ValueError('Source changed while creating the preview.')
    engine.check_cancel()
    return dict(path=str(target), source=str(source), start=start, seconds=final['seconds'],
                fps=str(fps), width=lane_width * 2, height=lane_height, silent=True,
                **({'upscale_model': model} if model and model_name(cfg) == DEFAULT_MODEL else {}))


def worker_main(request_path):
    from vhs_studio.media import engine
    request_path = Path(request_path).resolve()
    directory = request_path.parent
    with (directory/'events.jsonl').open('a', encoding='utf8', buffering=1) as events:
        engine.EVENTS = events
        try:
            request = json.loads(request_path.read_text('utf8'))
            result = render(request, directory)
            (directory/'result.json').write_text(json.dumps(result), encoding='utf8')
            engine.emit('done', **result)
        except InterruptedError:
            engine.emit('cancelled')
        except BaseException as exc:
            engine.emit('fatal', message=str(exc))
            raise


def stop_process_tree(process):
    """Only used for preview workers/players, whose outputs are disposable."""
    import psutil
    try:
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        for child in reversed(children):
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        try:
            parent.kill()
        except psutil.NoSuchProcess:
            pass
        psutil.wait_procs(children+[parent], timeout=3)
    except psutil.NoSuchProcess:
        pass
    process.wait(timeout=5)


class PreviewSession:
    def __init__(self, source, config, start=0, duration=10):
        self._temporary = tempfile.TemporaryDirectory(prefix='VHS-Studio-Preview-')
        self.directory = Path(self._temporary.name)
        request = dict(source=str(source), config=config, start=start, duration=duration)
        path = self.directory/'request.json'
        path.write_text(json.dumps(request), encoding='utf8')
        args = entry_command()
        args += ['--preview-worker', str(path)]
        self.error = (self.directory/'error.log').open('w', encoding='utf8')
        try:
            self.process = subprocess.Popen(args, stdout=self.error, stderr=self.error,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except BaseException:
            self.error.close()
            self._temporary.cleanup()
            raise
        self.cancelled_at = None

    def cancel(self):
        if self.cancelled_at is None:
            self.cancelled_at = time.monotonic()
            (self.directory/'stop').touch()

    def poll(self):
        if self.cancelled_at and self.process.poll() is None and time.monotonic()-self.cancelled_at > 4:
            stop_process_tree(self.process)
        return self.process.poll()

    def cleanup(self):
        if self.process.poll() is None:
            stop_process_tree(self.process)
        self.error.close()
        self._temporary.cleanup()
