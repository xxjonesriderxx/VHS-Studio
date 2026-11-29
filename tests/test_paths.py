"""Source and frozen workers use the same explicit application entry point."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from vhs_studio import paths
from vhs_studio.app_version import VERSION,PACKAGE_VERSION


class EntryPaths(unittest.TestCase):
    def test_source_entry_uses_checkout_wrapper(self):
        with patch.object(sys,'frozen',False,create=True):
            root=Path(__file__).resolve().parents[1]
            self.assertEqual(paths.resource_root(),root)
            self.assertEqual(paths.entry_command(),[sys.executable,str(root/'app.py')])
            self.assertTrue((root/'assets/app.ico').is_file())

    def test_frozen_entry_reuses_executable_and_bundle_resources(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(sys,'frozen',True,create=True), \
             patch.object(sys,'_MEIPASS',directory,create=True):
            self.assertEqual(paths.resource_root(),Path(directory))
            self.assertEqual(paths.entry_command(),[sys.executable])

    def test_python_package_version_is_derived_from_release_date(self):
        self.assertEqual(PACKAGE_VERSION,VERSION.replace('-','.'))
