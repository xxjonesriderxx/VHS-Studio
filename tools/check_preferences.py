"""Opt-in preferences/language checks and a private, never-installed login link."""
from unittest.mock import patch
from tools.check_support import workspace, excerpt, dispose, run


def check():
    with workspace('preferences-check') as (base, approved):
        from vhs_studio.data import preferences
        video = excerpt(approved, base/'source'/'fixture - Original.mkv')
        profile = dict(version=1, region=dict(x=0, y=.7, w=1, h=.3), format='mdy', year_rule='century1900')
        config = dict(source=str(video.parent), output=str(base/'output'), deinterlace=True,
            method='BWDIF', replace=False, upscale=False, ocr=False, ocr_rate=1, recursive=True,
            cpu_mode='background', limit=1, archive=False, notifications=False,
            output_profile='compatible', ocr_profile=profile)
        link = base/'private-test-only.lnk'
        preferences.configure_startup(config, enabled=True, link_path=link)
        try:
            assert link.is_file()
            import win32com.client
            shortcut = win32com.client.Dispatch('WScript.Shell').CreateShortcut(str(link))
            assert '--autostart' in shortcut.Arguments
            preferences.run_startup()
            state = preferences.read_json(base/'state/autostart-status.json')
            assert state['state'] == 'finished' and state['completion']['failed'] == 0, state
            preferences.run_startup()
            state = preferences.read_json(base/'state/autostart-status.json')
            assert state['state'] == 'nothing_pending', state
            assert preferences.read_json(base/'state/autostart-completed.json')
            preferences.configure_startup(enabled=False, link_path=link)
            assert not link.exists()
            preferences.run_startup()
            assert preferences.read_json(base/'state/autostart-status.json') == state
        finally:
            preferences.configure_startup(enabled=False, link_path=link)
        print('PASS: private login link, short headless render, successful-output ledger, completed-file skip and disable')
        from vhs_studio.app import Studio
        with patch.object(Studio, 'focus_force'):
            ui = Studio()
            try:
                ui.update()
                assert ui.rate.cget('state') == 'disabled' and ui.start_button.cget('fg_color') != '#69d8bd'
                ui.source.insert(0, config['source'])
                ui.output.insert(0, config['output'])
                ui.cpu.set(ui.t('Hintergrund / Spielen'))
                ui.output_profile.set(ui.t('H.264 · kompatibel'))
                ui.ocr_profile = profile
                ui.limit.delete(0, 'end')
                ui.limit.insert(0, '7')
                ui.tree.insert('', 'end', iid='test', values=(video.name, '0:03', 'Deinterlacing', 'Bereit'))
                ui.tree.selection_set('test')
                planned = dict(path=str(video), input=str(video), relative=video.name, name=video.name, seconds=3, replace=False, action='Deinterlacing')
                ui.plan = [planned]
                old_widgets = tuple(id(widget) for widget in (ui.tree, ui.tabs, ui.source, ui.start_button))
                old_geometry = ui.geometry()
                ui.switch_language()
                ui.update()
                assert ui.start_button.cget('text') == 'Start restoration' and ui.cpu.get() == 'Background / Gaming'
                assert ui.tree.heading('name', 'text') == 'Recording' and ui.tree.selection() == ('test',) and ui.plan == [planned]
                assert ui.settings_snapshot()['output_profile'] == 'compatible' and ui.ocr_profile == profile
                ui.switch_language()
                ui.update()
                assert ui.start_button.cget('text') == 'Restaurierung starten' and ui.tree.heading('name', 'text') == 'Aufnahme'
                assert old_widgets == tuple(id(widget) for widget in (ui.tree, ui.tabs, ui.source, ui.start_button))
                assert old_geometry == ui.geometry() and ui.cpu.get() == 'Hintergrund / Spielen'
                ui.save_settings()
            finally:
                dispose(ui)
            other = Studio()
            try:
                other.update()
                assert other.source.get() == config['source'] and other.limit.get() == '7'
                assert other.cpu.get() == 'Hintergrund / Spielen'
                assert other.settings_snapshot()['output_profile'] == 'compatible' and other.ocr_profile == profile
            finally:
                dispose(other)
        print('PASS: in-place DE/EN preserves widgets/geometry/queue/selection; output/OCR profiles and preferences reload')


if __name__ == '__main__':
    run(check)
