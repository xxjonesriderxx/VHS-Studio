"""Publication-plan checks for export, archive replacement and collisions."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from vhs_studio.media import preflight


class PlanTests(unittest.TestCase):
    def test_av1_plan_names_the_actual_bit_depth(self):
        with patch.object(preflight,'components_text',return_value='Components'):
            text=preflight.report(dict(self.cfg,output_profile='av1'),[self.job],'en')
        self.assertIn('Output: AV1 / 10 bit / AAC',text)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root/'source'
        self.output = self.root/'output'
        self.source.mkdir()
        self.cfg = dict(source=str(self.source), output=str(self.output), archive=False,
                        deinterlace=True, upscale=True, ocr=False)
        self.job = dict(path=str(self.source/'Tape - Original.mkv'), input=str(self.source/'Tape - Original.mkv'),
                        relative='Tape - Original.mkv', name='Tape - Original.mkv', seconds=60, action='Deinterlacing → Real-ESRGAN 2×', replace=False)

    def test_export_does_not_plan_source_moves_or_create_directories(self):
        plan = preflight.planned_transfers(self.cfg, self.job)
        self.assertEqual([x['kind'] for x in plan], ['render', 'render'])
        self.assertEqual([Path(x['target']).name for x in plan if x['kind']=='render'], ['Tape - Deinterlaced.mp4', 'Tape - Real-ESRGAN.mp4'])
        self.assertFalse(self.output.exists())

    def test_model_selection_skips_either_existing_upscale(self):
        cfg = dict(self.cfg, upscale_model='OpenProteus')
        plan = preflight.planned_transfers(cfg, self.job)
        self.assertEqual(Path(plan[-1]['target']).name, 'Tape - OpenProteus.mp4')
        for model in ('OpenProteus', 'Real-ESRGAN', 'Upscaled Auto'):
            job = dict(self.job, path=f'Tape - {model}.mp4')
            self.assertEqual(preflight.planned_transfers(cfg, job), [])

    def test_auto_plans_stable_destination_and_fallback_component(self):
        cfg = dict(self.cfg, upscale_model='Auto')
        plan = preflight.planned_transfers(cfg, self.job)
        self.assertEqual(Path(plan[-1]['target']).name, 'Tape - Upscaled Auto.mp4')
        state = dict(packs=[dict(name=name, present=False) for name in ('realesrgan', 'openproteus')])
        with patch('vhs_studio.runtime.runtime_components.status', return_value=state), \
             patch('vhs_studio.runtime.runtime_components.manifest', return_value={}):
            lines = preflight.components_text('en', cfg).splitlines()
        self.assertTrue(any(line.startswith('OpenProteus') and 'needed for this selection' in line for line in lines))

    def test_components_identify_the_selected_model(self):
        from vhs_studio.runtime import runtime_components as runtime
        state = dict(packs=[dict(name=name, present=False) for name in ('realesrgan', 'openproteus')])
        with patch.object(runtime, 'status', return_value=state), patch.object(runtime, 'manifest', return_value={}):
            for model in ('Real-ESRGAN', 'OpenProteus'):
                text = preflight.components_text('en', dict(self.cfg, upscale_model=model))
                needed = [line for line in text.splitlines() if 'needed for this selection' in line]
                self.assertEqual(len(needed), 1)
                self.assertTrue(needed[0].startswith(model))

    def test_archive_keeps_intermediate_and_moves_original(self):
        cfg = dict(self.cfg, archive=True, output=str(self.source))
        plan = preflight.planned_transfers(cfg, self.job)
        self.assertEqual(len(plan), 3)
        self.assertIn('_Deinterlaced', plan[0]['target'])
        self.assertEqual(plan[-1]['kind'], 'move')
        self.assertIn('_OriginalCuts', plan[-1]['target'])
        self.assertFalse((self.source/'_OriginalCuts').exists())

    def test_replacement_explains_backup_and_ocr_only_has_no_video_transfer(self):
        cfg = dict(self.cfg, archive=True, upscale=False, output=str(self.source))
        job = dict(self.job, replace=True, path=str(self.source/'Tape - Deinterlaced.mp4'), relative='Tape - Deinterlaced.mp4')
        plan = preflight.planned_transfers(cfg, job)
        self.assertEqual(plan[0]['target'], job['path'])
        self.assertIn('_BWDIF', plan[0]['backup'])
        self.assertEqual(preflight.planned_transfers(dict(self.cfg, deinterlace=False, upscale=False), self.job), [])

    def test_report_warns_about_existing_destination_without_writing(self):
        self.output.mkdir()
        (self.output/'Tape - Deinterlaced.mp4').write_bytes(b'existing')
        with patch.object(preflight, 'components_text', return_value='Components'):
            text = preflight.report(self.cfg, [self.job], 'en')
        self.assertIn('sources stay in place', text)
        self.assertIn('Destination already exists', text)
        self.assertEqual((self.output/'Tape - Deinterlaced.mp4').read_bytes(), b'existing')
        self.assertEqual(len(list(self.output.iterdir())), 1)

    def test_old_sidecars_are_not_generated_moved_or_required(self):
        self.output.mkdir()
        sidecar = self.output/'Tape - Deinterlaced.mp4.vhs.json'
        sidecar.write_text('{}')
        with patch.object(preflight, 'components_text', return_value='Components'):
            text = preflight.report(self.cfg, [self.job], 'en')
        self.assertNotIn('Archive pass:',text)
        self.assertNotIn('Destination already exists',text)
        source_pass = Path(self.job['path']+'.vhs.json')
        source_pass.write_text('{}')
        plan = preflight.planned_transfers(dict(self.cfg, archive=True, output=str(self.source)), self.job)
        self.assertFalse(any(str(row['target']).endswith('.vhs.json') for row in plan))
        self.assertEqual(sidecar.read_text(),'{}')
        self.assertEqual(source_pass.read_text(),'{}')


if __name__ == '__main__':
    unittest.main()
