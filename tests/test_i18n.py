"""Translation fallbacks preserve exact labels and reuse a compiled matcher."""
import unittest

from vhs_studio.i18n import translate


class Translations(unittest.TestCase):
    def test_labels_and_dynamic_statuses(self):
        self.assertEqual(translate('de','Arbeitsplan'),'Arbeitsplan')
        self.assertEqual(translate('en','Arbeitsplan'),'Processing plan')
        self.assertEqual(translate('en','Datei 2/3 · example.mkv'),'File 2/3 · example.mkv')
        self.assertEqual(translate('en','Fertig mit Hinweisen · bitte das Protokoll prüfen.'),
                         'Completed with notices · please check the log.')
        self.assertEqual(translate('en','Sample_2001.mkv'),'Sample_2001.mkv')


if __name__=='__main__':unittest.main()
