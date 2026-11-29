"""Cooperative per-user scheduling; never pins cores or promises GPU priority."""
import json
from pathlib import Path
import sys
import time


def normalize_mode(mode):
    if mode in ('gentle', 'balanced', 'background'):
        return 'background'
    if mode == 'full':
        return 'full'
    raise ValueError('Unknown work policy.')


def _set_priority(process, mode):
    import psutil
    result = dict(cpu_applied=False, io_applied=False, warnings=[])
    if sys.platform != 'win32':
        result['warnings'].append('Windows priority controls are unavailable.')
        return result
    for key, setter, value in (
        ('cpu_applied', 'nice', psutil.IDLE_PRIORITY_CLASS if mode == 'background' else psutil.NORMAL_PRIORITY_CLASS),
        ('io_applied', 'ionice', 1 if mode == 'background' else 2),
    ):
        try:
            getattr(process, setter)(value)
            result[key] = True
        except (psutil.Error, OSError, AttributeError) as error:
            result['warnings'].append(f'{setter}: {type(error).__name__}')
    return result


def apply_priority(mode):
    """Apply Idle/Normal CPU and Low/Normal I/O priority to this process only."""
    import psutil
    return _set_priority(psutil.Process(), normalize_mode(mode))


class WorkPolicy:
    """Read the CPU/disk mode from policy.json, preserving the last valid edit."""
    def __init__(self, cfg, control_folder):
        import psutil
        self.mode = normalize_mode(cfg.get('cpu_mode', 'background'))
        self.path = Path(control_folder) / 'policy.json'
        self.process = psutil.Process()
        self._next_refresh = 0.0
        self._applied = {}
        self.status = {}

    def refresh(self):
        import psutil
        now = time.monotonic()
        if now < self._next_refresh:
            return self.mode
        self._next_refresh = now + .5
        warnings = []
        try:
            with self.path.open('rb') as stream:
                data = stream.read(4097)
            if len(data) > 4096:
                raise ValueError('Policy file is too large.')
            saved = json.loads(data)
            if not isinstance(saved, dict):
                raise ValueError('Policy must be an object.')
            if set(saved)-{'mode'}:
                raise ValueError('Unknown work policy field.')
            self.mode = normalize_mode(saved.get('mode', self.mode))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            warnings.append(f'Policy edit ignored: {type(error).__name__}')
        try:
            processes = [self.process, *self.process.children(recursive=True)]
        except psutil.Error as error:
            processes = [self.process]
            warnings.append(f'Child priorities unavailable: {type(error).__name__}')
        live = set()
        for process in processes:
            try:
                if not process.is_running():
                    continue
                identity = (process.pid, process.create_time())
                live.add(identity)
                if self._applied.get(identity, {}).get('mode') != self.mode:
                    self._applied[identity] = dict(mode=self.mode, **_set_priority(process, self.mode))
                warnings.extend(self._applied[identity]['warnings'])
            except psutil.Error as error:
                warnings.append(f'Process priority unavailable: {type(error).__name__}')
        self._applied = {key: value for key, value in self._applied.items() if key in live}
        own = self._applied.get((self.process.pid, self.process.create_time()), {})
        self.status = dict(mode=self.mode,
            gpu_detection_available=False,
            cpu_applied=own.get('cpu_applied', False), io_applied=own.get('io_applied', False),
            warnings=sorted(set(warnings)))
        return self.mode
