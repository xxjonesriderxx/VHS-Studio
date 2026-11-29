"""Read-only OCR finding views. Groups never replace or modify raw observations."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from vhs_studio.data.archive_layout import sqlite_read_uri


def finding_key(record):
    return json.dumps([record['video_id'], record['second'], record['date']])


def source_current(record):
    try:
        stat = Path(record['path']).stat()
        return (stat.st_size, stat.st_mtime_ns) == (record['size'], record['mtime_ns'])
    except OSError:
        return False


def read_workspace(output):
    """Resolve and read the selected destination on a background reader thread."""
    from vhs_studio.data import archive_layout
    result=dict(output=output,database=None,rows=[],state='no_output')
    if not output:return result
    database=archive_layout.data_folder(Path(output).resolve())/'VHS-Studio.sqlite3'
    result['database']=str(database)
    if not database.is_file():return dict(result,state='missing')
    with closing(sqlite3.connect(sqlite_read_uri(database)+'?mode=ro',uri=True,timeout=.2)) as db:
        names={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'ocr_stamps' not in names:
        return dict(result,state='legacy' if 'stamps' in names else 'unsupported')
    return dict(result,rows=read_findings(database),state='ready')


def read_findings(database):
    """Read all findings in a snapshot, including databases predating reviews."""
    database = Path(database).resolve()
    if not database.is_file():
        return []
    with closing(sqlite3.connect(sqlite_read_uri(database) + '?mode=ro', uri=True, timeout=.2)) as db:
        db.row_factory = sqlite3.Row
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_stamps'").fetchone()
        if not exists:
            return []
        reviewed = db.execute("SELECT 1 FROM sqlite_master WHERE type='view' AND name='ocr_latest_reviews'").fetchone()
        names = ('decision', 'confirmed_date', 'boundary_second', 'uncertainty_second',
                 'provider', 'model', 'evidence', 'created')
        fields = ','.join(('r.' + name if reviewed else 'NULL AS ' + name) for name in names)
        review_id = 'r.id AS review_id' if reviewed else 'NULL AS review_id'
        join = ('LEFT JOIN ocr_latest_reviews r ON r.video=s.video AND r.second=s.second '
                'AND r.camera_date=s.date') if reviewed else ''
        query = f'''SELECT v.id AS video_id,v.path,v.size,v.mtime_ns,s.second,s.date,s.raw,
            {review_id},{fields} FROM ocr_stamps s JOIN ocr_videos v ON v.id=s.video
            {join} ORDER BY v.path,v.id,s.second,s.date'''
        rows = [dict(row, database=str(database)) for row in db.execute(query)]
    identities = {}
    for row in rows:
        identity = (row['path'], row['size'], row['mtime_ns'])
        if identity not in identities:
            identities[identity] = source_current(row)
        row['source_current'] = identities[identity]
    return rows


def temporal_groups(rows, max_gap=5.0):
    """Group only adjacent equal-date observations within one unchanged video.

    An intervening different date (including simultaneous conflicting readings)
    always breaks the group. A long silent interval is never implied reviewed.
    """
    groups = []
    ordered = sorted(rows, key=lambda row: (row['path'], row['video_id'], row['second'], row['date']))
    for row in ordered:
        if (not groups or groups[-1]['video_id'] != row['video_id']
                or groups[-1]['path'] != row['path'] or groups[-1]['date'] != row['date']
                or row['second'] - groups[-1]['end'] > max_gap):
            groups.append(dict(video_id=row['video_id'], path=row['path'], date=row['date'],
                               start=row['second'], end=row['second'], members=[]))
        groups[-1]['members'].append(row)
        groups[-1]['end'] = row['second']
    for index, group in enumerate(groups):
        group['key'] = 'group:' + finding_key(group['members'][0])
        group['count'] = len(group['members'])
        group['unreviewed'] = sum(not row.get('decision') for row in group['members'])
        group['conflict'] = any(row.get('decision') in ('corrected', 'uncertain') for row in group['members'])
        group['transition'] = False
        for neighbor in groups[max(0, index - 1):index + 2]:
            if neighbor['video_id'] == group['video_id'] and neighbor['path'] == group['path'] and neighbor['date'] != group['date']:
                group['transition'] = True
                if neighbor['start'] <= group['end'] and group['start'] <= neighbor['end']:
                    group['conflict'] = True
    return groups


def group_matches(group, mode='all'):
    if mode == 'unreviewed':
        return bool(group['unreviewed'])
    if mode == 'uncertain':
        return any(row.get('decision') == 'uncertain' for row in group['members'])
    if mode == 'changes':
        return group['transition']
    if mode == 'conflicts':
        return group['conflict']
    return True


def visible_members(group, mode='all'):
    """Filter individual rows only after grouping, preserving hidden boundaries."""
    if mode == 'unreviewed':
        return [row for row in group['members'] if not row.get('decision')]
    if mode == 'uncertain':
        return [row for row in group['members'] if row.get('decision') == 'uncertain']
    return group['members']
