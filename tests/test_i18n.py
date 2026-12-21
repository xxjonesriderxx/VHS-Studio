"""Translation fallbacks preserve exact labels and reuse a compiled matcher."""
from pathlib import Path
from string import Formatter
import tempfile
import unittest
from unittest.mock import patch

from vhs_studio import i18n
from vhs_studio.i18n import translate


class Translations(unittest.TestCase):
    def test_labels_and_dynamic_statuses(self):
        self.assertEqual(translate('de','Arbeitsplan'),'Arbeitsplan')
        self.assertEqual(translate('en','Arbeitsplan'),'Processing plan')
        self.assertEqual(translate('en','Datei 2/3 · example.mkv'),'File 2/3 · example.mkv')
        self.assertEqual(translate('en','Fertig mit Hinweisen · bitte das Protokoll prüfen.'),
                         'Completed with notices · please check the log.')
        self.assertEqual(translate('en','Sample_2001.mkv'),'Sample_2001.mkv')

    def test_queue_action_uses_its_own_translation(self):
        for language, action in (('es', 'Desentrelazado'), ('zh', '去隔行')):
            self.assertEqual(translate(language, 'ui.correct_interlacing'), 'Deinterlacing')
            self.assertEqual(translate(language, 'Deinterlacing → Real-ESRGAN 2×'), f'{action} → Real-ESRGAN 2×')

    def test_catalogs_use_the_same_keys_and_placeholders(self):
        def fields(text):
            return sorted((name, spec, conversion or '') for _, name, spec, conversion in
                          Formatter().parse(text) if name)

        english = i18n._catalog('en')
        self.assertTrue({'de', 'en', 'es', 'zh'} <= set(i18n.available_languages()))
        for language in i18n.available_languages():
            catalog = i18n._catalog(language)
            self.assertEqual(english.keys(), catalog.keys(), language)
            for key, value in english.items():
                self.assertTrue(catalog[key].strip(), (language, key))
                self.assertEqual(fields(value), fields(catalog[key]), (language, key))
        self.assertEqual(translate('en', 'run.file_position', index=2, total=3, name='clip.mkv'),
                         'File 2/3 · clip.mkv')
        self.assertEqual(i18n.resolve_language('es_MX'), 'es')
        self.assertEqual(i18n.resolve_language('zh-Hans'), 'zh')
        self.assertEqual(i18n.resolve_language('zh_CN'), 'zh')

    def test_an_extra_file_registers_language_and_falls_back_to_english(self):
        def clear_caches():
            for fn in (i18n.available_languages, i18n._catalog, i18n._display_keys):
                fn.cache_clear()

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.joinpath('en.properties').write_text(
                'language.name=English\nbutton.open=Open\nvalue.prefix=Value:\\u0020\n', 'utf8')
            path.joinpath('fr.properties').write_text('language.name=Français\nexample=Une\n', 'utf8')
            with patch.object(i18n, '_LOCALES', path):
                clear_caches()
                try:
                    self.assertIn('fr', i18n.available_languages())
                    self.assertEqual(i18n.resolve_language('fr_CA'), 'fr')
                    self.assertEqual(translate('fr', 'language.name'), 'Français')
                    self.assertEqual(translate('fr', 'button.open'), 'Open')
                    self.assertEqual(translate('fr', 'value.prefix'), 'Value: ')
                finally:
                    clear_caches()


if __name__=='__main__':unittest.main()
