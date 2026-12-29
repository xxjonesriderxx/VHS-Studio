"""Closed, video-only segments in the output volume. The open segment is disposable."""
from fractions import Fraction
from contextlib import contextmanager, suppress
import hashlib
from itertools import pairwise
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Event, Thread
import time
import uuid

from vhs_studio.data.preferences import durable_move, has_receipt, record_success, write_json

SEGMENT_SECONDS = 20
MAX_SEGMENT_VIDEO_SECONDS = 60


class ShutdownRequested(InterruptedError):
    pass


@contextmanager
def session_shutdown():
    """Best effort only. Durable segments also work when no notification arrives."""
    ending = Event()
    try:
        import win32api
        import win32con
        import win32gui
    except ImportError:
        yield ending
        return
    window_ready = Event()
    closing = Event()
    hwnd = None

    def end_session(_hwnd, _msg, confirmed, _flags):
        if confirmed:
            ending.set()
        return 0

    def listen():
        nonlocal hwnd
        window = win32gui.WNDCLASS()
        window.hInstance = win32api.GetModuleHandle(None)
        window.lpszClassName = 'VHSStudioCheckpointShutdown'
        window.lpfnWndProc = {win32con.WM_QUERYENDSESSION: lambda *_: 1, win32con.WM_ENDSESSION: end_session,
                              win32con.WM_CLOSE: lambda *_: win32gui.PostQuitMessage(0) or 0}
        with suppress(OSError, win32gui.error):
            atom = win32gui.RegisterClass(window)
            try:
                hwnd = win32gui.CreateWindow(atom,'VHS Studio',0,0,0,0,0,0,0,window.hInstance,None)
                window_ready.set()
                if not closing.is_set():
                    win32gui.PumpMessages()
            finally:
                if hwnd:
                    win32gui.DestroyWindow(hwnd)
                win32gui.UnregisterClass(window.lpszClassName,window.hInstance)

    thread = Thread(target=listen, name='VHS Studio checkpoint shutdown', daemon=True)
    thread.start()
    try:
        yield ending
    finally:
        closing.set()
        if window_ready.is_set() and hwnd:
            with suppress(win32gui.error):
                win32gui.PostMessage(hwnd,win32con.WM_CLOSE,0,0)
        thread.join(.25)


def workspace(output, key):
    if not re.fullmatch(r'v2:[a-f0-9]{64}', key):
        raise ValueError('Invalid restoration checkpoint key.')
    path = output/'.vhs-resume'/key[3:]
    if path.resolve() != path:
        raise ValueError('Restoration checkpoint directory points outside its assigned path.')
    return path


def discard(output, key):
    path = workspace(output, key)
    if path.is_dir():
        shutil.rmtree(path)


def check_publication_paths(output, *paths):
    for path in paths:
        if path and (path.resolve() != path or not path.is_relative_to(output)):
            raise ValueError('Restoration publication paths must stay inside the output folder.')


def record_publication(journal, transfers, hashes, relocations):
    checksums = dict(hashes)
    output = journal.parents[2]
    for source,target,backup in transfers:
        check_publication_paths(output,source,target,backup)
    entries = [dict(source=str(source), target=str(target), sha256=checksums[target],
                    backup=str(backup) if backup else None, old_sha256=file_hash(target) if backup else None)
               for source,target,backup in transfers]
    if journal.exists():
        raise FileExistsError(f'Unresolved publication journal: {journal}')
    write_json(journal, dict(id=uuid.uuid4().hex, phase='pending', entries=entries,
                             relocations=[(identity,str(target)) for identity,target in relocations]), durable=True)


def commit_publication(journal, transaction, cfg, job, sources):
    settings = {key:value for key,value in cfg.items() if not key.startswith('_') and key != 'jobs'}
    transaction = dict(transaction, phase='committed', settings=settings, job=job, sources=sources)
    write_json(journal,transaction,durable=True)


def relocate_metadata(output, relocations, warn):
    if not relocations:
        return []
    from vhs_studio.data import library_store
    library = library_store.database_for(output)
    results = []
    for identity,new_path in relocations:
        check_publication_paths(output,Path(identity['path']),Path(new_path))
        try:
            results.append(library_store.relocate(library,identity,new_path))
        except ValueError as error:
            warn(f'Video saved; family card relocation needs attention: {error}')
            results.append(dict(relocated=False,error=str(error),old_identity=identity,new_path=str(new_path)))
    return results


def recover_publications(output, *, warn=lambda message:None):
    root = output/'.vhs-resume'
    if root.resolve() != root:
        raise ValueError('Restoration checkpoint directory points outside its assigned path.')
    for journal in root.glob('*/publication.json'):
        recover_publication(output,'v2:'+journal.parent.name,warn=warn)


def recover_publication(output, key, *, warn=lambda message:None):
    journal = workspace(output,key)/'publication.json'
    if journal.resolve() != journal:
        raise ValueError('Invalid restoration publication journal.')
    if not journal.exists():
        return
    transaction = json.loads(journal.read_text('utf8'))
    entries = []
    for entry in reversed(transaction['entries']):
        source, target = Path(entry['source']), Path(entry['target'])
        backup = Path(entry['backup']) if entry['backup'] else None
        check_publication_paths(output,source,target,backup)
        entries.append((source,target,backup,entry['sha256'],entry['old_sha256']))
    phase = transaction.get('phase')
    publication_id = transaction.get('id')
    if phase == 'committed':
        if not all(matches(target,digest) and (not backup or matches(backup,old_digest))
                   for _,target,backup,digest,old_digest in entries):
            raise ValueError('A finished publication changed after it was recorded.')
        settings = transaction['settings']
        if Path(settings['output']).resolve() != output:
            raise ValueError('Saved completion belongs to a different output folder.')
        outputs = [target for _,target,_,_,_ in entries]
        # A caller with another local state directory can recover the same shared commit.
        if not has_receipt(key,verify=True,publication_id=publication_id):
            record_success(settings,transaction['job'],outputs,key=key,source_identities=transaction['sources'],
                           publication_id=publication_id)
        relocate_metadata(output,transaction['relocations'],warn)
        discard(output,key)
        return
    if phase is None and all(not source.exists() and matches(target,digest) and (not backup or matches(backup,old_digest))
                             for source,target,backup,digest,old_digest in entries):
        outputs = [path for _,target,backup,_,_ in entries for path in (target,backup) if path]
        if has_receipt(key,verify=True,publication_id=publication_id,required_outputs=outputs):
            discard(output,key)
            return
        # Older journals cannot distinguish an interrupted move from a completed job on another PC.
        raise ValueError(f'Legacy publication could not be verified and was left in place: {journal}')
    if phase not in (None,'pending'):
        raise ValueError(f'Invalid restoration publication phase: {journal}')
    moves = []
    for source,target,backup,digest,old_digest in entries:
        backed_up = bool(backup and backup.exists())
        if backed_up and not matches(backup,old_digest):
            raise ValueError(f'Cannot restore interrupted publication: {backup}')
        if source.exists():
            if not matches(source,digest):
                raise ValueError(f'Publication source changed after interruption: {source}')
            if target.exists() and (not backup or backed_up or not matches(target,old_digest)):
                raise ValueError(f'Conflicting file after interrupted publication: {target}')
        else:
            if not matches(target,digest):
                raise ValueError(f'Cannot verify interrupted publication: {target}')
            moves.append((target,source))
        if backed_up:
            moves.append((backup,target))
        elif backup and not matches(target,old_digest):
            raise ValueError(f'Cannot verify previous archive file: {target}')
    for from_path,to_path in moves:
        durable_move(from_path,to_path)
    journal.unlink()


def matches(path, digest):
    return path.is_file() and file_hash(path) == digest


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def timing(source, info, command, ffprobe, *, check, decode_fallback=False):
    """Verify a constant frame clock using packet PTS or, when allowed, decoded PTS."""
    video = info['video']
    try:
        base = Fraction(video['time_base'])
        start = Fraction(video.get('start_time','0'))
        file_start = Fraction(info.get('format',{}).get('start_time','0'))
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        return None
    if not 0 < base or start-file_start < -base:
        return None

    def read_pts(kind):
        result = command([ffprobe, '-v', 'error', '-select_streams', 'v:0',
            f'-show_{kind}s', '-show_entries', f'{kind}=pts', '-of', 'json', source],
            check=check, timeout=3600)
        if kind == 'frame' and result.stderr:
            return []
        times = [entry.get('pts') for entry in json.loads(result.stdout).get(kind+'s', [])]
        return times if all(type(pts) is int for pts in times) else []

    def verify(times):
        if not times or abs(times[0]*base-start) > base or any(a >= b for a,b in pairwise(times)):
            return None
        # MP4 edit-list rounding can make avg_frame_rate slightly different from the packet clock.
        for field in ('r_frame_rate','avg_frame_rate'):
            try:
                rate = Fraction(video[field])
            except (KeyError, ValueError, ZeroDivisionError, TypeError):
                continue
            if not 0 < rate <= 120 or base > 1/rate:
                continue
            ticks = 1 / (rate * base)
            if all(abs(pts-times[0]-index*ticks) < 1 for index,pts in enumerate(times)):
                return rate, len(times)
        return None

    clock = verify(sorted(read_pts('packet')))
    if clock or not decode_fallback:
        return clock
    # MPEG-2 packets can carry repeated timestamps even when decoded frames are regular.
    try:
        return verify(read_pts('frame'))
    except (RuntimeError, subprocess.TimeoutExpired):
        return None


def video_delay(info):
    """Video input starts at zero in the segments, unlike audio from the source mux."""
    try:
        start = Fraction(info['video'].get('start_time','0'))
        origin = Fraction(info.get('format',{}).get('start_time','0'))
    except (ValueError, ZeroDivisionError, TypeError):
        return []
    delay = max(0, start-origin)
    return ['-itsoffset', f'{float(delay):.6f}'] if delay else []


def read_frames(stream, size):
    while data := stream.read(size):
        if len(data) != size:
            raise ValueError('Incomplete decoded video frame.')
        yield data


class Segments:
    def __init__(self, target, rate, count, size, pixel_format, video_options, *, ffmpeg, ffprobe, command, check, report, shutdown):
        self.directory = target.with_suffix('.parts')
        self.directory.mkdir(exist_ok=True)
        self.manifest = self.directory/'segments.json'
        self.rate, self.count = rate, count
        self.ffmpeg, self.ffprobe, self.command = ffmpeg, ffprobe, command
        self.check, self.report = check, report
        self.shutdown = shutdown
        self.input_args = ['-f', 'rawvideo', '-pixel_format', pixel_format,
                           '-video_size', f'{size[0]}x{size[1]}', '-framerate', str(rate), '-i', 'pipe:0']
        self.video_options = video_options
        self.recipe = dict(rate=str(rate), count=count, args=[*self.input_args, *video_options])
        self.entries = []
        self.saved = 0
        for stale in self.directory.glob('*.partial.mp4'):
            try:
                stale.unlink()
            except PermissionError:
                pass  # A child still closing a discarded segment cannot commit it.
        if self.manifest.exists():
            saved = json.loads(self.manifest.read_text('utf8'))
            if saved['recipe'] != self.recipe:
                raise ValueError('The saved restoration uses a different video format or encoder profile.')
            for entry in saved['segments']:
                self.check()
                end = entry['end']
                if type(end) is not int or not self.saved < end <= count:
                    raise ValueError('Invalid saved frame range.')
                part = self.part(len(self.entries))
                if not part.is_file() or file_hash(part) != entry['sha256']:
                    break
                self.entries.append(entry)
                self.saved = end
            if len(self.entries) != len(saved['segments']):
                self.commit()
        # Also keep FFmpeg's concat durations exact in microseconds at internal joins.
        self.alignment = rate.numerator // math.gcd(rate.numerator, rate.denominator*1_000_000)

    def part(self, number):
        return self.directory/f'{number:08d}.mp4'

    def commit(self):
        write_json(self.manifest, dict(recipe=self.recipe, segments=self.entries), durable=True)

    def render(self, frames, inspect):
        frames = iter(frames)
        index = self.saved
        self.report(index/self.count, index/self.count)
        while index < self.count:
            self.check()
            if self.shutdown and self.shutdown():
                raise ShutdownRequested
            partial = self.directory/f'{uuid.uuid4().hex}.partial.mp4'
            first = index
            try:
                with tempfile.TemporaryFile() as error, subprocess.Popen(
                        [str(self.ffmpeg), '-n', '-v', 'error', '-xerror', *self.input_args,
                         *self.video_options, '-an', str(partial)], stdin=subprocess.PIPE, stderr=error,
                        creationflags=subprocess.CREATE_NO_WINDOW) as encoder:
                    try:
                        deadline = time.monotonic() + SEGMENT_SECONDS
                        limit = max(self.alignment, int(self.rate)*MAX_SEGMENT_VIDEO_SECONDS // self.alignment * self.alignment)
                        for frame in frames:
                            self.check()
                            encoder.stdin.write(frame)
                            index += 1
                            if index % 10 == 0:
                                self.report(index/self.count, self.saved/self.count)
                            length = index - first
                            stopping = self.shutdown and self.shutdown()
                            if index == self.count or (length % self.alignment == 0 and
                                                       (stopping or time.monotonic() >= deadline or length >= limit)):
                                break
                        encoder.stdin.close()
                        if encoder.wait():
                            error.seek(0)
                            raise RuntimeError(error.read().decode(errors='replace')[-2500:])
                    finally:
                        if encoder.poll() is None:
                            encoder.kill()
                            encoder.wait()
                if index == first or int(inspect(partial)['video'].get('nb_frames', 0)) != index-first:
                    raise ValueError('Encoded segment has the wrong number of frames.')
                if index < self.count and (index-first) % self.alignment:
                    raise ValueError('Source ended before the expected frame boundary.')
                with partial.open('r+b') as stream:
                    os.fsync(stream.fileno())
                checksum = file_hash(partial)
                durable_move(partial,self.part(len(self.entries)),replace=True)
                self.entries.append(dict(end=index, sha256=checksum))
                self.saved = index
                self.commit()
                self.report(index/self.count, index/self.count)
                if self.shutdown and self.shutdown():
                    raise ShutdownRequested
            finally:
                partial.unlink(missing_ok=True)
        if next(frames, None) is not None:
            raise ValueError('Source has more frames than its verified timeline.')

    def assemble(self, target, source, info, video_input, audio_metadata, inspect):
        def check():
            self.check()
            if self.shutdown and self.shutdown():
                raise ShutdownRequested

        lines = ['ffconcat version 1.0']
        start = 0
        for number,entry in enumerate(self.entries):
            path = self.part(number).absolute().as_posix().replace("'", "'\\''")
            lines.append(f"file 'file:{path}'")
            duration = (entry['end']-start) / self.rate
            lines.append(f'duration {float(duration):.6f}')
            start = entry['end']
        partial = self.directory/f'{uuid.uuid4().hex}.partial.mp4'
        try:
            # Keep every frame on an exact track tick and allow an audio lead of less than one frame.
            timescale = self.rate.numerator * max(1, math.ceil(1_000_000/self.rate.numerator))
            # Feed our own playlist to FFmpeg without using its path as a URL base.
            with tempfile.TemporaryFile() as playlist:
                playlist.write(('\n'.join(lines)+'\n').encode('utf8'))
                playlist.seek(0)
                self.command([self.ffmpeg, '-n', '-nostdin', '-v', 'error', '-xerror', *video_delay(info), *video_input,
                              '-f', 'concat', '-safe', '0', '-protocol_whitelist', 'pipe,file', '-i', 'pipe:0',
                              '-i', source, '-map', '0:v:0', '-map', '1:a?', '-c:v', 'copy',
                              '-video_track_timescale', timescale, '-movie_timescale', 1_000_000, *audio_metadata, partial],
                             stdin=playlist, check=check, timeout=3600)
            out = inspect(partial)
            if timing(partial,out,self.command,self.ffprobe,check=check) != (self.rate,self.count):
                raise ValueError('Joined video has an unexpected frame timeline.')
            with partial.open('r+b') as stream:
                os.fsync(stream.fileno())
            durable_move(partial,target,replace=True)
        finally:
            partial.unlink(missing_ok=True)
