"""Read-only main-window views of the existing per-user job registry."""
import json
from datetime import datetime, timedelta
from pathlib import Path

from vhs_studio.i18n import translate
from vhs_studio.jobs import local_jobs


def snapshot(selected=None):
    records=local_jobs.list_recent(20,include_running=True)
    if selected and not any(row['id']==selected for row in records):
        try:records.append(local_jobs.status(selected))
        except (OSError,ValueError,KeyError):pass
    for row in records:
        folder=local_jobs.location(row['id'])
        try:row['config']=json.loads((folder/'config.json').read_text('utf8'))
        except (OSError,ValueError):row['config']={}
        if not isinstance(row['config'],dict):row['config']={}
        row['log_events']=[]
        try:
            with (folder/'events.jsonl').open('rb') as stream:
                stream.seek(0,2);start=max(0,stream.tell()-65536);stream.seek(start)
                lines=stream.read().splitlines()
            for line in lines[1:] if start else lines:
                try:
                    event=json.loads(line)
                    if isinstance(event,dict):row['log_events'].append(event)
                except (ValueError,UnicodeError):pass
        except OSError:pass
        controls=Path(row.get('control_folder',folder))
        row['pause_requested']=(controls/'pause').is_file()
        row['stop_requested']=(controls/'stop').is_file()
        row['suspend_requested']=(controls/'suspend').is_file()
    return records


def active(record):
    return bool(record.get('running') and not record.get('completion'))


def legacy_logs(output):
    from vhs_studio.data import archive_layout
    files=sorted(archive_layout.data_folder(output).glob('Altdaten-Skripte-*/*.log'))[-20:]
    text=[]
    for path in files:
        with path.open('rb') as stream:data=stream.read(262144)
        text.append(path.name+'\n'+data.decode('utf-8-sig',errors='replace'))
    return '\n\n'.join(text)


def view(record, language='de'):
    def t(key): return translate(language, key)
    cfg=record.get('config',{})
    kind=record.get('kind','processing')
    ending=record.get('completion') or {}
    current=record.get('current') or {}
    progress=record.get('progress') or {}
    running=active(record)
    origin={'gui':'GUI','autostart':t('ui.auto_start')}.get(record.get('origin'),'MCP / API')
    task={'scan':t('job_observer.file_check'),'preview':t('job_observer.preview')}.get(kind,t('job_observer.restoration'))
    state=t('job_observer.running') if running else {
        'plan':t('job_observer.checked'),'done':t('job_observer.completed'),
        'paused':t('job_observer.paused'),'cancelled':t('job_observer.cancelled'),
        'fatal':t('job_observer.failed')}.get(ending.get('event'),
            t('job_observer.resumable' if local_jobs.can_resume(record) else 'job_observer.interrupted'))
    dispatched=record.get('recordings') or cfg.get('jobs',[]) or (ending.get('jobs',[]) if kind=='scan' else [])
    jobs=[*dispatched,*record.get('queued',[])]
    if kind=='preview':
        jobs=[dict(name=Path(cfg.get('source','')).name,input=cfg.get('source',''),
                   seconds=cfg.get('duration',0),action=t('job_observer.preview'))]
    results={row['index']:row for row in record.get('results',[]) if 'index' in row}
    rows=[]
    for index,job in enumerate(jobs):
        status=results[index]['status'] if index in results else 'Läuft' if running and current.get('index')==index else 'Bereit'
        if index < len(dispatched) and not running and ending.get('event')=='done' and index not in results:status='Fertig'
        rows.append((job.get('name',Path(job.get('input','')).name),
                     str(timedelta(seconds=int(job.get('seconds',0)))),job.get('action',''),status))
    label=f"{datetime.fromtimestamp(record['created']):%d.%m. %H:%M:%S} · {origin} · {task} · {state}"
    log='\n'.join(' · '.join(str(e[key]) for key in ('event','name','label','message','status','detail') if key in e)
                  for e in record.get('log_events',[]))
    value=1 if ending.get('event')=='done' else max(0,min(1,float(progress.get('progress',0))))
    return dict(label=label,jobs=jobs,rows=rows,config=cfg,output=record.get('output',''),
        status=current.get('name',task)+' · '+state,
        detail=(translate(language,'run.saved_progress',label=t(progress['label']),progress=progress['progress']*100,
                          saved=progress['saved']*100) if 'saved' in progress
                else t('run.resume_timing_unsupported') if running and record.get('checkpoint_unavailable')
                else progress.get('label') or ending.get('message') or state),
        log=log,progress=value,indeterminate=running and not progress,running=running,
        work_mode=(record.get('policy') or {}).get('mode', cfg.get('cpu_mode')),
        can_set_policy=running and kind=='processing',
        publishing=running and progress.get('label')=='Prüfsumme und Ablage',
        can_pause=running and kind=='processing' and not record.get('pause_requested') and not record.get('suspend_requested'),
        can_suspend=running and bool(record.get('segment_suspend')) and not record.get('suspend_requested'),
        can_cancel=running and not record.get('stop_requested') and not record.get('suspend_requested'))
