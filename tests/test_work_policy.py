"""Work policies change scheduling, never CPU availability or media identity."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from vhs_studio.jobs.work_policy import WorkPolicy, apply_priority, normalize_mode


class ProcessError(Exception):
    pass


def process(pid, created=1):
    return Mock(pid=pid, create_time=Mock(return_value=created),
                is_running=Mock(return_value=True), children=Mock(return_value=[]))


class WorkPolicies(unittest.TestCase):
    def setUp(self):
        self.worker, self.child = process(101), process(102)
        self.worker.children.return_value = [self.child]
        self.psutil = SimpleNamespace(Process=Mock(return_value=self.worker), Error=ProcessError,
                                     IDLE_PRIORITY_CLASS=64, NORMAL_PRIORITY_CLASS=32)
        self.modules = patch.dict(sys.modules, psutil=self.psutil)
        self.modules.start()
        self.platform = patch('vhs_studio.jobs.work_policy.sys.platform', 'win32')
        self.platform.start()
        self.clock = patch('vhs_studio.jobs.work_policy.time.monotonic', return_value=100)
        self.clock.start()
        self.addCleanup(self.modules.stop)
        self.addCleanup(self.platform.stop)
        self.addCleanup(self.clock.stop)

    def test_aliases_and_no_cpu_binding(self):
        for name in ('gentle', 'balanced', 'background'):
            self.assertEqual(normalize_mode(name), 'background')
        self.assertEqual(normalize_mode('full'), 'full')
        with self.assertRaises(ValueError):
            normalize_mode('realtime')
        result = apply_priority('balanced')
        self.worker.nice.assert_called_once_with(64)
        self.worker.ionice.assert_called_once_with(1)
        self.worker.cpu_affinity.assert_not_called()
        self.assertTrue(result['cpu_applied'])
        self.assertTrue(result['io_applied'])

    def test_live_change_children_preserves_full_cpu_availability(self):
        with tempfile.TemporaryDirectory() as folder:
            policy = WorkPolicy(dict(cpu_mode='gentle'), folder)
            self.assertEqual(policy.refresh(), 'background')
            self.child.nice.assert_called_once_with(64)
            Path(folder, 'policy.json').write_text(json.dumps(dict(mode='full')))
            with patch('vhs_studio.jobs.work_policy.time.monotonic', return_value=101):
                self.assertEqual(policy.refresh(), 'full')
            self.worker.nice.assert_called_with(32)
            self.child.ionice.assert_called_with(2)
            self.worker.cpu_affinity.assert_not_called()
            self.child.cpu_affinity.assert_not_called()
            self.assertFalse(policy.status['gpu_detection_available'])

    @patch('vhs_studio.jobs.work_policy._set_gpu_priority')
    def test_upscale_gpu_priority_changes_during_the_job(self, set_gpu_priority):
        with tempfile.TemporaryDirectory() as folder:
            policy = WorkPolicy(dict(upscale=True), folder)
            policy.refresh()
            set_gpu_priority.assert_called_once_with('background')
            self.assertTrue(policy.status['gpu_applied'])
            Path(folder, 'policy.json').write_text('{"mode":"full"}')
            with patch('vhs_studio.jobs.work_policy.time.monotonic', return_value=101):
                policy.refresh()
            set_gpu_priority.assert_called_with('full')
            self.assertEqual(set_gpu_priority.call_count, 2)
            self.assertTrue(policy.status['gpu_applied'])

    @patch('vhs_studio.jobs.work_policy._set_gpu_priority', side_effect=OSError('denied'))
    def test_gpu_failure_keeps_cpu_and_io_policy_and_scans_skip_gpu(self, set_gpu_priority):
        with tempfile.TemporaryDirectory() as folder:
            scan = WorkPolicy(dict(upscale=True, scan_only=True), folder)
            scan.refresh()
            set_gpu_priority.assert_not_called()
            policy = WorkPolicy(dict(upscale=True), folder)
            self.assertEqual(policy.refresh(), 'background')
            self.assertFalse(policy.status['gpu_applied'])
            self.assertTrue(policy.status['cpu_applied'])
            self.assertTrue(policy.status['io_applied'])
            self.assertIn('GPU: denied', policy.status['warnings'])

    def test_bad_edit_preserves_last_good_state_and_new_children_are_updated(self):
        with tempfile.TemporaryDirectory() as folder:
            policy = WorkPolicy(dict(cpu_mode='full'), folder)
            policy.refresh()
            Path(folder, 'policy.json').write_text('{"mode":"background","gpu_paused":"yes"}')
            new_child = process(103)
            self.worker.children.return_value = [new_child]
            with patch('vhs_studio.jobs.work_policy.time.monotonic', return_value=101):
                self.assertEqual(policy.refresh(), 'full')
            new_child.nice.assert_called_once_with(32)
            self.assertEqual(len(policy._applied), 2)
            self.assertTrue(policy.status['warnings'])

    def test_access_denied_is_reported_without_claiming_gpu_controls(self):
        self.worker.ionice.side_effect = ProcessError()
        self.child.nice.side_effect = ProcessError()
        with tempfile.TemporaryDirectory() as folder:
            policy = WorkPolicy({}, folder)
            policy.refresh()
            self.assertTrue(policy.status['cpu_applied'])
            self.assertFalse(policy.status['io_applied'])
            self.assertTrue(policy.status['warnings'])


if __name__ == '__main__':
    unittest.main()
