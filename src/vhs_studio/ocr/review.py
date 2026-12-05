"""Generate a portable prompt pointing to local OCR evidence."""
from vhs_studio.i18n import translate
from vhs_studio.paths import resource_root
import json
from pathlib import Path
import sqlite3
import sys
import os
from contextlib import closing

SQL = """SELECT v.id AS video_id, v.path AS video_path, s.second, s.date AS camera_date, s.raw,
       COALESCE(r.id, 0) AS latest_review_id, r.decision, r.confirmed_date
FROM ocr_stamps AS s
JOIN ocr_videos AS v ON v.id = s.video
LEFT JOIN ocr_latest_reviews AS r ON r.video=s.video AND r.second=s.second AND r.camera_date=s.date
ORDER BY v.path, s.second;"""

def review_prompt(directory, language="de"):
    folder=Path(directory)
    export=folder/"OCR-Fundstellen.json"
    database=folder/'VHS-Studio.sqlite3'
    if database.exists():
        from vhs_studio.ocr.review_store import export as refresh_export
        with closing(sqlite3.connect(database)) as db:
            refresh_export(db,folder)
    data=json.loads(export.read_text("utf8"))
    summary=[]
    for video in data["videos"]:
        groups={}
        for hit in video["hits"]:
            group=groups.setdefault(hit["date"],{"first":hit["second"],"last":hit["second"],"count":0})
            group["first"]=min(group["first"],hit["second"])
            group["last"]=max(group["last"],hit["second"])
            group["count"]+=1
        summary.append({"path":video["path"],"filename_date":video["expected_date"],"readings":groups})
    intro = translate(language, 'review.prompt.intro', export=export, database=folder / 'VHS-Studio.sqlite3', SQL=SQL)
    command=[sys.executable]
    if not getattr(sys,'frozen',False):
        command.append(str((resource_root()/'app.py')))
    contract = translate(language, 'review.prompt.contract')
    example=dict(tool='submit_ocr_review',arguments=dict(database=str(database),
        video_id='COPY video.id',second='COPY hit.second',camera_date='COPY hit.date',
        expected_review_id='COPY hit.review.id OR 0',decision='uncertain',provider='YOUR PROVIDER',
        model=None,confirmed_date=None,boundary_second=None,uncertainty_second=None,
        evidence='REPLACE with actual visual evidence; this template is not a completed review'))
    return (intro+json.dumps(summary,ensure_ascii=False,indent=2)
        +contract
        +'\nLocal command (argument array, no shell quoting required):\n'
        +json.dumps(command+['--api','ABSOLUTE-request.json','ABSOLUTE-response.json'],ensure_ascii=False)
        +'\nRequest TEMPLATE (replace placeholders and use numeric IDs/timestamps):\n'
        +json.dumps(example,ensure_ascii=False,indent=2)
        +'\nRead the response: ok=true and result.saved=true mean DB saved. '
        +'If exports_updated=false, SQLite is still saved; exports need refresh. '
        +'The GUI reads SQLite and refreshes the Date findings tab automatically.\n')
