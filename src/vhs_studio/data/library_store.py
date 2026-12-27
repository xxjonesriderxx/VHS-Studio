"""Explicit family notes and manual markers, independent of OCR evidence."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
from vhs_studio.data.archive_layout import sqlite_read_uri
import uuid


def database_for(output):
    """Share one store; keep earlier MCP notes accessible without copying them."""
    from vhs_studio.data.archive_layout import data_folder
    folder=data_folder(Path(output).expanduser().resolve())
    canonical=folder/'VHS-Library.sqlite3'
    legacy=folder/'VHS-Studio.sqlite3'
    if not canonical.is_file() and legacy.is_file():
        with closing(sqlite3.connect(sqlite_read_uri(legacy)+'?mode=ro',uri=True,timeout=.2)) as db:
            for table in ('tape_cards','markers'):
                exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
                if exists and db.execute('SELECT 1 FROM '+table+' LIMIT 1').fetchone():
                    return legacy
    return canonical


def identity_key(path, size, mtime_ns):
    raw = json.dumps([str(path).casefold(), size, mtime_ns])
    return hashlib.sha256(raw.encode('utf8')).hexdigest()


def identity(path):
    path = Path(path).expanduser().resolve()
    stat = path.stat()
    if not path.is_file():
        raise ValueError('Choose a video file.')
    return dict(key=identity_key(path, stat.st_size, stat.st_mtime_ns), path=str(path),
                size=stat.st_size, mtime_ns=stat.st_mtime_ns, device=stat.st_dev, inode=stat.st_ino)


def relocate(database, old_identity, new_video):
    """Rebind metadata only after the engine verified an actual source rename.

    The caller captures identity before publication and verifies transferred
    bytes by hash before calling. This function additionally requires the old
    identity to have left its path, unchanged size/mtime, and the same file ID
    when available. A newly rendered replacement may reuse the old pathname.
    It never transfers metadata to newly rendered video or edits OCR evidence.
    Destination metadata conflicts abort the entire card+marker transaction.
    """
    if not Path(database).is_file():
        return dict(relocated=False, reason='no_library')
    required = {'key', 'path', 'size', 'mtime_ns'}
    if not isinstance(old_identity, dict) or not required.issubset(old_identity):
        raise ValueError('Relocation requires the captured original file identity.')
    old_path = Path(old_identity['path']).resolve()
    if identity_key(old_path, old_identity['size'], old_identity['mtime_ns']) != old_identity['key']:
        raise ValueError('Captured library identity does not match its original path.')
    current = identity(new_video)
    if current['key'] == old_identity['key']:
        return dict(relocated=False, reason='unchanged_path')
    def original_still_at_old_path():
        try:
            stat = old_path.stat()
        except FileNotFoundError:
            return False
        if old_identity.get('inode') and stat.st_ino:
            return (stat.st_dev, stat.st_ino) == (old_identity.get('device'), old_identity['inode'])
        return (stat.st_size, stat.st_mtime_ns) == (old_identity['size'], old_identity['mtime_ns'])
    if original_still_at_old_path():
        raise ValueError('Library relocation requires a moved source, not a copy or new render.')
    if (current['size'], current['mtime_ns']) != (old_identity['size'], old_identity['mtime_ns']):
        raise ValueError('Moved video identity changed; library metadata was not reassigned.')
    if old_identity.get('inode') and current['inode'] and (
            current['device'], current['inode']) != (old_identity.get('device'), old_identity['inode']):
        raise ValueError('Destination is a different file; metadata cannot follow a render or copy.')
    with closing(connect(database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        old_card = db.execute('SELECT * FROM tape_cards WHERE key=?', (old_identity['key'],)).fetchone()
        markers = db.execute('SELECT COUNT(*) FROM markers WHERE tape_key=?', (old_identity['key'],)).fetchone()[0]
        if not old_card and not markers:
            return dict(relocated=False, reason='no_metadata')
        if db.execute('SELECT 1 FROM tape_cards WHERE key=?', (current['key'],)).fetchone() or db.execute(
                'SELECT 1 FROM markers WHERE tape_key=?', (current['key'],)).fetchone():
            raise ValueError('Destination has its own card or markers. Both versions remain unchanged.')
        if old_card:
            db.execute('UPDATE tape_cards SET key=?,path=?,revision=revision+1,updated=? WHERE key=?',
                       (current['key'], current['path'], datetime.now(timezone.utc).isoformat(), old_identity['key']))
        db.execute('UPDATE markers SET tape_key=? WHERE tape_key=?', (current['key'], old_identity['key']))
        if identity(new_video) != current or original_still_at_old_path():
            raise ValueError('Video changed during library relocation. Metadata was not reassigned.')
    return dict(relocated=True, old_key=old_identity['key'], new_key=current['key'], cards=int(bool(old_card)), markers=markers)


def connect(database):
    database = Path(database)
    database.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database, timeout=3)
    db.row_factory = sqlite3.Row
    db.executescript('''CREATE TABLE IF NOT EXISTS tape_cards(
        key TEXT PRIMARY KEY,path TEXT NOT NULL,size INTEGER NOT NULL,mtime_ns INTEGER NOT NULL,
        title TEXT NOT NULL,date_hint TEXT NOT NULL,place TEXT NOT NULL,notes TEXT NOT NULL,
        revision INTEGER NOT NULL,updated TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS markers(
        id INTEGER PRIMARY KEY AUTOINCREMENT,tape_key TEXT NOT NULL,second REAL NOT NULL,
        title TEXT NOT NULL,created TEXT NOT NULL);''')
    return db


def load(database, video):
    current = identity(video)
    result = dict(**current, title='', date_hint='', place='', notes='', revision=0, markers=[])
    if not Path(database).is_file():
        return result
    with closing(sqlite3.connect(sqlite_read_uri(Path(database).resolve())+'?mode=ro',uri=True,timeout=.2)) as db:
        db.row_factory=sqlite3.Row
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN ('tape_cards','markers')")}
        if 'tape_cards' in tables:
            row = db.execute('SELECT * FROM tape_cards WHERE key=?', (current['key'],)).fetchone()
            if row:
                result.update(dict(row))
        if 'markers' in tables:
            result['markers'] = [dict(row) for row in db.execute(
                'SELECT * FROM markers WHERE tape_key=? ORDER BY second,id', (current['key'],))]
    return result


def save(database, video, expected_revision=0, title='', date_hint='', place='', notes=''):
    current = identity(video)
    fields = (title, date_hint, place, notes)
    if any(not isinstance(value, str) for value in fields) or any(len(value) > 12000 for value in fields):
        raise ValueError('Notes must be text, at most 12000 characters per field.')
    with closing(connect(database)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT revision FROM tape_cards WHERE key=?', (current['key'],)).fetchone()
        revision = old[0] if old else 0
        if revision != expected_revision:
            raise ValueError('The card changed in another window. Reload before saving.')
        db.execute('''INSERT OR REPLACE INTO tape_cards VALUES(?,?,?,?,?,?,?,?,?,?)''',
                   (current['key'], current['path'], current['size'], current['mtime_ns'],
                    *fields, revision + 1, datetime.now(timezone.utc).isoformat()))
    return load(database, video)


def add_marker(database, video, second, title, duration):
    if not isinstance(title, str) or not title.strip() or len(title) > 200:
        raise ValueError('A marker needs a title of 1–200 characters.')
    if not all(isinstance(n, (int, float)) and math.isfinite(n) for n in (second, duration)) or duration <= 0 or not 0 <= second < duration:
        raise ValueError('Marker must be inside the video timeline (seconds).')
    current = identity(video)
    with closing(connect(database)) as db, db:
        cursor = db.execute('INSERT INTO markers(tape_key,second,title,created) VALUES(?,?,?,?)',
                            (current['key'], second, title.strip(), datetime.now(timezone.utc).isoformat()))
        return cursor.lastrowid


def remove_marker(database, video, marker_id):
    current = identity(video)
    with closing(connect(database)) as db, db:
        db.execute('DELETE FROM markers WHERE id=? AND tape_key=?', (marker_id, current['key']))


def timestamp(second):
    milliseconds = round(second * 1000)
    minutes, ms = divmod(milliseconds, 60000)
    hours, minute = divmod(minutes, 60)
    seconds, ms = divmod(ms, 1000)
    return f'{hours:02}:{minute:02}:{seconds:02}.{ms:03}'


def export_markers(database, video, target):
    """Export explicitly entered markers as a standalone UTF-8 jump list.

    No automatic OCR conversion, video rewrite, shell command or player script.
    """
    target = Path(target).expanduser().resolve()
    source = Path(video).expanduser().resolve()
    if target == source or target == Path(database).resolve() or target.suffix.lower() != '.txt':
        raise ValueError('Choose a separate .txt file for the jump list.')
    card = load(database, source)
    if not card['markers']:
        raise ValueError('Add explicit markers before exporting.')
    clean = lambda value: ' '.join(value.splitlines())
    lines = ['VHS Studio — manual markers / manuelle Marken',
             clean(card['title'] or source.name), 'Video: ' + source.name,
             'Time base: this exact video / Zeitbasis: genau diese Videofassung', '']
    lines += [f"{timestamp(marker['second'])}  {clean(marker['title'])}" for marker in card['markers']]
    tmp = target.with_name('.' + target.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text('\n'.join(lines) + '\n', encoding='utf8')
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return str(target)
