"""Profile-aware OCR progress; preserve legacy observations and scan history."""
import json

from vhs_studio.ocr.ocr_options import normalize, profile_id, crop_rects, legacy_profile


def ensure(db):
    db.execute('''CREATE TABLE IF NOT EXISTS ocr_profile_scans(
        video INTEGER,fps REAL,profile_id TEXT,profile_json TEXT,
        next_sample INTEGER DEFAULT 0,done INTEGER DEFAULT 0,
        PRIMARY KEY(video,fps,profile_id))''')
    default=legacy_profile()
    # Legacy scans used precisely this region/format and had no century rule.
    db.execute('''INSERT OR IGNORE INTO ocr_profile_scans
        SELECT video,fps,?,?,next_sample,done FROM ocr_scans''',
        (profile_id(default),json.dumps(default,sort_keys=True)))


def state(db,video,rate,profile):
    ensure(db)
    profile=normalize(profile)
    db.execute('INSERT OR IGNORE INTO ocr_profile_scans(video,fps,profile_id,profile_json) VALUES(?,?,?,?)',
               (video,rate,profile_id(profile),json.dumps(profile,sort_keys=True)))
    return db.execute('SELECT next_sample,done FROM ocr_profile_scans WHERE video=? AND fps=? AND profile_id=?',
                      (video,rate,profile_id(profile))).fetchone()


def advance(db,video,rate,profile,next_sample,done=False):
    db.execute('UPDATE ocr_profile_scans SET next_sample=?,done=? WHERE video=? AND fps=? AND profile_id=?',
               (next_sample,int(done),video,rate,profile_id(profile)))
    if normalize(profile)==legacy_profile():
        db.execute('INSERT OR REPLACE INTO ocr_scans(video,fps,next_sample,done) VALUES(?,?,?,?)',
                   (video,rate,next_sample,int(done)))


def scan_exports(db,video):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ocr_profile_scans'").fetchone():
        ensure(db)
        return [dict(fps=fps,done=bool(done),profile_id=pid,profile=json.loads(profile),next_sample=sample)
                for fps,done,pid,profile,sample in db.execute(
                    'SELECT fps,done,profile_id,profile_json,next_sample FROM ocr_profile_scans WHERE video=? ORDER BY fps,profile_id',(video,))]
    return [dict(fps=fps,done=bool(done)) for fps,done in db.execute('SELECT fps,done FROM ocr_scans WHERE video=?',(video,))]


def frame_filter(profile,rate):
    rects=crop_rects(profile,900,676)
    prefix=f'fps={rate}:start_time=0,scale=900:676,format=gray'
    if len(rects)==1:
        x,y,width,height=rects[0]
        return f'{prefix},crop={width}:{height}:{x}:{y}',width,height
    # Each selected region has the same width. Stack only those regions; no
    # center pixels can leak into a four-corner scan through padding or scaling.
    inputs=''.join(f'[in{index}]' for index in range(len(rects)))
    crops=[]
    for index,(x,y,width,height) in enumerate(rects):
        crops.append(f'[in{index}]crop={width}:{height}:{x}:{y}[crop{index}]')
    outputs=''.join(f'[crop{index}]' for index in range(len(rects)))
    filters=prefix+f',split={len(rects)}'+inputs+';'+';'.join(crops)+';'+outputs+f'vstack=inputs={len(rects)}'
    return filters,rects[0][2],sum(rect[3] for rect in rects)
