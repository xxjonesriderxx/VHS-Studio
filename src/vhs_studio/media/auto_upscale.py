"""Conservative per-recording selection using matched 2× trial frames."""
import math
import subprocess
import time

import cv2
import numpy as np

from vhs_studio.media.models import FALLBACK_MODEL, MODELS

REAL_MODEL = 'Real-ESRGAN'
ANALYSIS_SECONDS = 45
KERNEL = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
RANGE_RGB = np.array([[.2126, .7152, .0722]], dtype=np.float32)


def sample_groups(seconds):
    # Each group represents the same amount of playback time.
    frames = min(64, max(12, math.ceil(seconds / 30)))
    groups = min(12, max(6, math.ceil(seconds / 30)))
    count, remainder = divmod(frames, groups)
    step = seconds / groups
    samples = []
    for i in range(groups):
        size = count + (i < remainder)
        samples.append(step * (i + (np.arange(size) + .5) / size))
    return samples


def blocks(values):
    h, w = values.shape
    return values.reshape(h // 16, 16, w // 16, 16).transpose(0, 2, 1, 3)


def luma(rgb):
    # Area averaging on float luma measures VHS-scale texture without quantisation at the upscale raster.
    luminance = cv2.transform(rgb.astype(np.float32), RANGE_RGB)
    return cv2.resize(luminance, (320, 240), interpolation=cv2.INTER_AREA)[18:210, 16:304].copy()


def structure(luminance):
    blurred = cv2.GaussianBlur(luminance, (0, 0), 2)
    return cv2.magnitude(cv2.Sobel(blurred, cv2.CV_32F, 1, 0), cv2.Sobel(blurred, cv2.CV_32F, 0, 1))


def trial_scores(reference, open_frame, real_frame):
    reference, opened, real = (luma(frame) for frame in (reference, open_frame, real_frame))
    gradient = structure(reference)
    brightness = blocks(reference).mean(axis=(2, 3)).ravel()
    eligible = np.flatnonzero((brightness > 6) & (brightness < 244))
    if len(eligible) < 40:
        return None
    activity = blocks(gradient).mean(axis=(2, 3)).ravel()
    selected = eligible[np.argsort(activity[eligible], kind='stable')[:round(len(eligible) * .2)]]

    def sigma(image):
        response = np.abs(cv2.filter2D(image, -1, KERNEL))
        means = blocks(response)[:, :, 1:-1, 1:-1].mean(axis=(2, 3)).ravel()
        return float(means[selected].mean() * math.sqrt(math.pi / 2) / 6)

    # Use the same source-derived edges for both candidates; a drop can indicate loss of detail.
    edges = (gradient > max(25, np.percentile(gradient, 95))) & (reference > 6) & (reference < 244)
    edges_ok = not edges.any() or structure(real)[edges].mean() >= .90 * structure(opened)[edges].mean()
    return sigma(opened), sigma(real), bool(edges_ok)


def clear_gain(trial):
    if trial is None:
        return False
    open_noise, real_noise, edges_ok = trial
    reduction = open_noise - real_noise
    return edges_ok and reduction >= .025 and reduction >= .35 * open_noise


def decision(trials):
    valid = [trial for trial in trials if trial is not None]
    wins = sum(map(clear_gain, valid))
    if len(valid) < max(3, math.ceil(.75 * len(trials))):
        return FALLBACK_MODEL, 'insufficient', wins, len(trials)
    if wins >= max(3, math.ceil(.20 * len(trials))) and all(edges_ok for _, _, edges_ok in valid):
        return REAL_MODEL, 'advantage', wins, len(trials)
    return FALLBACK_MODEL, 'fallback', wins, len(trials)


def choose(source, info):
    from vhs_studio.media import engine

    started = time.monotonic()
    deadline = started + ANALYSIS_SECONDS

    def time_left():
        engine.check_cancel()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Auto analysis budget exhausted')
        return remaining

    def frame_at(second, width, height, pixel_format):
        result = engine.command([
            engine.FFMPEG, '-nostdin', '-v', 'error', '-noautorotate', '-threads', '2', '-ss', f'{second:.6f}',
            '-i', source, '-map', '0:v:0', '-vf', f'scale={width}:{height},setsar=1',
            '-frames:v', '1', '-pix_fmt', pixel_format, '-threads:v', '1', '-f', 'rawvideo', '-'],
            check=engine.check_cancel, timeout=min(3, time_left()))
        count = width * height * (3 if pixel_format == 'rgb24' else 1)
        return result.stdout if len(result.stdout) == count else None

    try:
        representatives = []
        for group in sample_groups(info['seconds']):
            candidates = []
            for second in group:
                raw = frame_at(second, 192, 144, 'gray')
                if raw:
                    roi = np.frombuffer(raw, np.uint8).reshape(144, 192)[7:127, 10:182]
                    # Preserve dark shots: rank exposures within each time bin, without a noise/brightness floor.
                    if np.ptp(roi) >= 8:
                        candidates.append((float(second), float(np.median(roi))))
            level = np.median([value for _, value in candidates]) if candidates else 0
            midpoint = (group[0] + group[-1]) / 2
            representatives.append(min(candidates, key=lambda pair: (abs(pair[1] - level),
                                                                       abs(pair[0] - midpoint)))[0] if candidates else None)
        if sum(second is not None for second in representatives) < math.ceil(.75 * len(representatives)):
            return FALLBACK_MODEL, 'insufficient', 0, len(representatives)

        width, height = engine.upscale_size(info)
        # Use the runtime's existing verified component loader. A first-use download has its own lifecycle.
        download_started = time.monotonic()
        engine.check_cancel()
        engine.runtime.ensure(MODELS[REAL_MODEL][0], lambda *_: engine.check_cancel())
        engine.check_cancel()
        wrapped, open_net = engine.load_upscale_model(FALLBACK_MODEL)
        engine.check_cancel()
        _, real_net = engine.load_upscale_model(REAL_MODEL)
        deadline += time.monotonic() - download_started
        empty = bytes(width * height * 12)
        trials = []
        required = max(3, math.ceil(.20 * len(representatives)))
        for index, second in enumerate(representatives):
            raw = frame_at(second, width, height, 'rgb24') if second is not None else None
            if raw is None:
                trials.append(None)
                continue
            incoming = wrapped.UPSCALEImage(raw, width, height, 3)
            results = []
            for net in (open_net, real_net):
                time_left()
                output = wrapped.UPSCALEImage(empty, width * 2, height * 2, 3)
                if net.process(incoming, output):
                    raise RuntimeError('Auto trial inference failed')
                results.append(np.frombuffer(output.get_data(), np.uint8).reshape(height * 2, width * 2, 3))
            trial = trial_scores(np.frombuffer(raw, np.uint8).reshape(height, width, 3), *results)
            trials.append(trial)
            if trial is not None:
                open_noise, real_noise, edges_ok = trial
                engine.emit('upscale_trial', second=round(second, 3), open_sigma=round(open_noise, 4),
                            real_sigma=round(real_noise, 4), edges_ok=edges_ok)
                wins = sum(map(clear_gain, trials))
                if not edges_ok or wins + len(representatives) - index - 1 < required:
                    return FALLBACK_MODEL, 'fallback', wins, len(representatives)
        time_left()
        return decision(trials)
    except InterruptedError:
        raise
    except (OSError, RuntimeError, ValueError, ImportError, subprocess.SubprocessError, cv2.error):
        engine.check_cancel()
        return FALLBACK_MODEL, 'unavailable', 0, 0
