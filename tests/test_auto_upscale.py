import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from vhs_studio.media import auto_upscale, engine
from vhs_studio.media.archive_pass import document, existing_upscale
from vhs_studio.media.preflight import planned_transfers


class AutoUpscaleTests(unittest.TestCase):
    def test_repeated_gain_only_and_detail_veto(self):
        ordinary = (.30, .40, True)
        strong = (.21, .12, True)
        self.assertEqual(auto_upscale.decision([ordinary] * 9 + [strong] * 3), ('Real-ESRGAN', 'advantage', 3, 12))
        self.assertEqual(auto_upscale.decision([ordinary] * 11 + [strong])[0], 'OpenProteus')
        self.assertEqual(auto_upscale.decision([strong] * 3 + [None] * 9)[0], 'OpenProteus')
        self.assertEqual(auto_upscale.decision([strong] * 11 + [(.1, .1, False)])[0], 'OpenProteus')

    def test_samples_cover_full_duration_with_bounded_work(self):
        short = auto_upscale.sample_groups(10)
        long = auto_upscale.sample_groups(3600)
        self.assertEqual(sum(map(len, short)), 12)
        self.assertEqual(sum(map(len, long)), 64)
        self.assertLess(long[0][0], 30)
        self.assertGreaterEqual(long[-1][-1], 3570)

    def test_manual_bypasses_probes_and_auto_logs_result(self):
        with patch.object(auto_upscale, 'choose', return_value=('Real-ESRGAN', 'advantage', 3, 12)) as choose, \
             patch.object(engine, 'emit') as emit:
            self.assertEqual(engine.resolve_upscale('source', {}, 'OpenProteus'), 'OpenProteus')
            choose.assert_not_called()
            self.assertEqual(engine.resolve_upscale('source', {}, 'Auto'), 'Real-ESRGAN')
        self.assertEqual(emit.call_args.args, ('upscale_selection',))
        self.assertEqual(emit.call_args.kwargs['model'], 'Real-ESRGAN')

    def test_probe_timeout_falls_back_but_cancel_propagates(self):
        with patch.object(engine, 'command', side_effect=subprocess.TimeoutExpired('ffmpeg', 3)):
            self.assertEqual(auto_upscale.choose('source', {'seconds': 10})[:2], ('OpenProteus', 'unavailable'))
        with patch.object(engine, 'command', side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                auto_upscale.choose('source', {'seconds': 10})

    def test_interrupted_auto_uses_bound_model_until_input_changes(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(engine, 'resolve_upscale', side_effect=['Real-ESRGAN', 'OpenProteus']) as resolve:
            saved = Path(temp) / 'choice.model.json'
            for identity, expected in [('first', 'Real-ESRGAN'), ('first', 'Real-ESRGAN'), ('next', 'OpenProteus')]:
                self.assertEqual(engine.checkpoint_upscale_model('source', {}, 'Auto', 'en', saved, identity), expected)
            self.assertEqual(resolve.call_count, 2)

    def test_stable_auto_destination_records_actual_model(self):
        info = {'seconds': 10, 'video': {'width': 720, 'height': 576}}
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / 'Tape - Deinterlaced.mp4'
            config = dict(upscale=True, upscale_model='Auto', output=temp)
            job = dict(path=str(src), relative=src.name)
            target, = planned_transfers(config, job)
            self.assertEqual(Path(target['target']).name, 'Tape - Upscaled Auto.mp4')
            data = document(src, None, target['target'], info, config, 'Upscaled Auto', resolved_model='Real-ESRGAN')
            self.assertEqual(data['processing']['upscale_selection'], 'Auto')
            self.assertEqual(data['processing']['upscale_model_id'], 'realesrgan-plus-x2')
            self.assertEqual(existing_upscale({'format': {'tags': {'vhs_studio': json.dumps(data)}}}), 'Real-ESRGAN')
            self.assertEqual(config['upscale_model'], 'Auto')
