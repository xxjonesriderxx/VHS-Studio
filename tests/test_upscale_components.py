import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vhs_studio.media.models import MODELS
from vhs_studio.runtime import runtime_components as runtime


class UpscaleComponents(unittest.TestCase):
    def test_only_selected_model_is_prepared(self):
        for config, expected in [
            ({}, ['media']),
            (dict(upscale=True, scan_only=True), ['media']),
            (dict(upscale=True), ['media', 'realesrgan']),
            (dict(upscale=True, upscale_model='Auto'), ['media', 'openproteus']),
            (dict(upscale=True, upscale_model='OpenProteus'), ['media', 'openproteus']),
        ]:
            with self.subTest(config=config), patch.object(runtime, 'ensure') as ensure:
                runtime.prepare(config)
                self.assertEqual([call.args[0] for call in ensure.call_args_list], expected)
        with patch.object(runtime, 'ensure'), self.assertRaises(ValueError):
            runtime.prepare(dict(upscale=True, upscale_model='unknown'))

    def test_model_files_match_manifest(self):
        data = runtime.manifest()
        for pack, base in MODELS.values():
            spec = data['packs'][pack]
            self.assertEqual(set(spec['files']), {base+'.param', base+'.bin'})
            for item in spec['archives']:
                runtime.allowed_url(item['url'], data['allowed_hosts'])
                if item.get('format') == 'file':
                    self.assertEqual(spec['files'][item['destination']],
                                     {key: item[key] for key in ('sha256', 'size')})

    def test_single_file_download_is_verified_before_installation(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder)/'download'
            source.write_bytes(b'example')
            spec = dict(format='file', destination='model/example.bin', sha256=runtime.digest(source))
            source.write_bytes(b'changed')
            with self.assertRaises(ValueError):
                runtime.unpack_verified(source, folder, spec)
            target = Path(folder)/spec['destination']
            self.assertFalse(target.exists())
            source.write_bytes(b'example')
            runtime.unpack_verified(source, folder, spec)
            self.assertEqual(target.read_bytes(), source.read_bytes())
