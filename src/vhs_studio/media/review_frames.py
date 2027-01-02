"""Bounded read-only frame extraction using already available media tools."""
from io import BytesIO
import json
import math
import subprocess


def tool(name):
    from vhs_studio.runtime import runtime_components
    path = runtime_components.asset('media', 'bin/' + name + '.exe')
    if not path.is_file():
        raise RuntimeError('Video tools are not prepared yet. Check files in the main window first.')
    return path


def run(args):
    result = subprocess.run([str(value) for value in args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=35,
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if result.returncode:
        raise RuntimeError(result.stderr.decode('utf8', errors='replace')[-1200:] or 'Frame extraction failed.')
    return result.stdout


def inspect(video):
    data = json.loads(run([tool('ffprobe'), '-v', 'error', '-show_streams', '-show_format', '-of', 'json', video]))
    stream = next((item for item in data['streams'] if item.get('codec_type') == 'video'), None)
    if not stream:
        raise ValueError('No video stream found.')
    duration = float(data.get('format', {}).get('duration', stream.get('duration', 0)))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError('Unknown video duration.')
    return dict(duration=duration, fps=stream.get('avg_frame_rate', 'unknown'))


def extract(video, second, *, size=(1200, 800)):
    from PIL import Image
    # Apply source sample aspect ratio before fitting the display image.
    width, height = size
    filters = f'scale=trunc(iw*sar/2)*2:ih,setsar=1,scale={width}:{height}:force_original_aspect_ratio=decrease'
    raw = run([tool('ffmpeg'), '-nostdin', '-v', 'error', '-ss', max(0, second), '-i', video,
               '-map', '0:v:0', '-frames:v', '1', '-vf', filters, '-an', '-f', 'image2pipe', '-vcodec', 'png', '-'])
    with Image.open(BytesIO(raw)) as image:
        return image.convert('RGB').copy()
