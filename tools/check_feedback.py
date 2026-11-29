"""Opt-in local API/GUI checks; stdio handshake is an explicitly separate check."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch
from tools.check_support import ROOT, workspace, excerpt, wait_job, dispose, run


TOOLS = {'get_options', 'scan_folder', 'start_processing', 'get_job_status', 'read_job_logs',
         'cancel_job', 'set_work_policy', 'pause_job', 'resume_job', 'list_jobs', 'read_ocr', 'submit_ocr_review',
         'get_processing_plan', 'start_preview', 'cleanup_preview', 'inspect_video', 'read_video_frame',
         'test_ocr_profile', 'get_recording_notes', 'save_recording_notes', 'add_recording_marker',
         'remove_recording_marker', 'export_recording_markers', 'get_settings', 'update_settings', 'configure_autostart'}


async def handshake():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    params = StdioServerParameters(command=sys.executable, args=[str(ROOT/'app.py'), '--mcp'], env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            listed = await session.list_tools()
            assert {tool.name for tool in listed.tools} == TOOLS
            result = await session.call_tool('get_options', {})
            assert not result.isError


def check_mcp_handshake():
    pending = handshake()
    try:
        asyncio.run(pending)
    except BaseException as error:
        if 'Network disabled for VHS Studio integration checks' not in str(error):
            raise
        print('SKIP: optional MCP handshake blocked by strict network guard (async runtime socketpair).')
    else:
        print(f'PASS: standard MCP stdio handshake, {len(TOOLS)} tools and get_options')
    finally:
        pending.close()


def check():
    with workspace('feedback-check') as (base, approved):
        from vhs_studio.mcp_server import serve
        from mcp.server.fastmcp import FastMCP
        servers = []
        def capture(*args, **kwargs):
            server = FastMCP(*args, **kwargs)
            servers.append(server)
            return server
        with patch('mcp.server.fastmcp.FastMCP', side_effect=capture):
            opts = serve(request=dict(tool='get_options'))
        assert {tool.name for tool in servers[0]._tool_manager.list_tools()} == TOOLS
        schema = opts['options_schema']['properties']
        assert 'background' in schema['cpu_mode']['enum'] and schema['cpu_cores']['default'] is None
        assert set(schema['output_profile']['enum']) == {'restoration', 'compatible'} and 'ocr_profile' in schema
        request, response = base/'request.json', base/'response.json'
        request.write_text(json.dumps(dict(tool='get_options')), encoding='utf8')
        subprocess.run([sys.executable, str(ROOT/'app.py'), '--api', str(request), str(response)], check=True, timeout=30)
        assert json.loads(response.read_text('utf8'))['ok']
        description = subprocess.check_output([sys.executable, str(ROOT/'app.py'), '--describe'], timeout=30)
        assert json.loads(description)['capabilities']['options_schema']
        video = excerpt(approved, base/'source'/'fixture - Original.mkv')
        job = serve(request=dict(tool='scan_folder', arguments=dict(source=str(video.parent), output=str(base/'output'),
            options=dict(deinterlace=True, method='BWDIF', cpu_mode='background', limit=1, notifications=False, output_profile='compatible'))))
        state = wait_job(serve, job['id'])
        assert state['completion']['event'] == 'plan' and len(state['completion']['jobs']) == 1, state
        render = serve(request=dict(tool='start_processing', arguments=dict(scan_id=job['id'])))
        state = wait_job(serve, render['id'])
        assert state['completion']['event'] == 'done' and state['completion']['failed'] == 0, state
        assert state['results'][0]['status'] == 'Fertig'
        listed = serve(request=dict(tool='list_jobs', arguments=dict(limit=20)))
        assert {job['id'], render['id']} <= {entry['id'] for entry in listed}
        logs = serve(request=dict(tool='read_job_logs', arguments=dict(job_id=render['id'], cursor=0, limit=500)))
        assert any(event['event'] == 'done' for event in logs['events'])
        assert Path(state['results'][0]['detail']+'.vhs.json').is_file()
        print('PASS: describe/schema, subprocess JSON API, shared jobs/logs, short BWDIF render and archive pass')
        from vhs_studio.app import Studio
        with patch.object(Studio, 'focus_force'):
            ui = Studio()
            try:
                ui.geometry('980x620')
                ui.update()
                ui.cpu.set(ui.t('Hintergrund / Spielen'))
                ui.switch_language()
                ui.update()
                assert ui.cpu.get() == 'Background / Gaming'
                ui.switch_language()
                ui.update()
                assert ui.cpu.get() == 'Hintergrund / Spielen'
                ui.show_review()
                ui.tabs.set(ui.t('Datumsfunde'))
                ui.body._parent_canvas.yview_moveto(1)
                ui.update()
                assert ui.copy_prompt_button.winfo_ismapped()
                assert ui.settings_button.winfo_height() == ui.helpbutton.winfo_height()
            finally:
                dispose(ui)
        print('PASS: DE/EN/DE resource settings, accessible review actions and header controls')
        if '--mcp-handshake' in sys.argv:
            check_mcp_handshake()
        else:
            print('SKIP: optional MCP stdio handshake; use --mcp-handshake separately. API/shared jobs tested without async socketpair.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--mcp-handshake', action='store_true', help='Also attempt stdio; strict guard may reject the async socketpair.')
    parser.parse_args()
    run(check)
