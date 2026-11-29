"""Offline tests for cooperative job control and portable provenance."""
import json
import os
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

import local_jobs
import preferences
from archive_pass import document
from engine import encode_options


class FakeProcess:
    def __init__(self, pid=None): pass
    def create_time(self): return 10
    def is_running(self): return True


class LocalJobs(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="vhs-jobs-test-")
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        self.environment=patch.dict(os.environ,VHS_STUDIO_STATE_DIR=str(self.base/"state"))
        self.environment.start();self.addCleanup(self.environment.stop)
        self.psutil=types.SimpleNamespace(Process=FakeProcess,NoSuchProcess=ProcessLookupError,AccessDenied=PermissionError)
        self.modules=patch.dict("sys.modules",psutil=self.psutil)
        self.modules.start();self.addCleanup(self.modules.stop)

    def register(self):
        workspace=self.base/"temporary-gui";workspace.mkdir()
        source=self.base/"source.mkv";source.write_text("identity fixture, not video")
        cfg=dict(source=str(self.base),output=str(self.base/"out"),scan_only=False,
                 jobs=[dict(path=str(source),input=str(source)),dict(path=str(source),input=str(source))])
        config=workspace/"config.json";config.write_text(json.dumps(cfg),encoding="utf8")
        record,mirror=local_jobs.register(config,workspace/"events.jsonl")
        self.addCleanup(mirror.close)
        return record,mirror,source,workspace

    def test_gui_mirror_survives_workspace_and_resume_keeps_only_remaining(self):
        record,mirror,source,workspace=self.register()
        mirror.write(json.dumps(dict(event="paused",next_index=1,remaining=1))+"\n");mirror.flush()
        with patch.object(FakeProcess,"is_running",return_value=False):
            cfg=local_jobs.resume_config(record["id"])
        self.assertEqual(len(cfg["jobs"]),1)
        self.assertFalse(cfg["startup"])
        self.assertTrue((local_jobs.location(record["id"])/"events.jsonl").is_file())
        source.write_text("changed after pause")
        with patch.object(FakeProcess,"is_running",return_value=False):
            with self.assertRaisesRegex(ValueError,"changed"):
                local_jobs.resume_config(record["id"])

    def test_signal_targets_live_worker_and_refuses_reused_pid(self):
        record,mirror,source,workspace=self.register()
        local_jobs.signal(record["id"],"pause")
        self.assertTrue((workspace/"pause").is_file())
        with patch.object(FakeProcess,"create_time",return_value=20):
            with self.assertRaisesRegex(ValueError,"stopped"):
                local_jobs.signal(record["id"],"stop")
        self.assertFalse((workspace/"stop").exists())
        with self.assertRaises(ValueError):local_jobs.location("../escape")

    def test_profiles_and_archive_pass_are_explicit_and_portable(self):
        restoration=encode_options()
        compatible=encode_options(profile="compatible")
        av1=encode_options('fixture',profile='av1')
        self.assertIn("libx265",restoration);self.assertIn("yuv420p10le",restoration)
        self.assertIn("libx264",compatible);self.assertIn("yuv420p",compatible)
        self.assertNotIn("hvc1",compatible)
        self.assertIn("+faststart",compatible)
        self.assertIn('libaom-av1',av1);self.assertIn('yuv420p10le',av1)
        self.assertNotIn('hvc1',av1)
        self.assertIn('+faststart',av1);self.assertIn('comment=fixture',av1)
        with self.assertRaises(ValueError):encode_options(profile="unknown")
        info=dict(seconds=2,video=dict(width=720,height=576))
        config=dict(method="BWDIF",deinterlace=True,output_profile="compatible",source="private-source",output="private-output")
        data=document(Path("parent")/"source.mkv","a"*64,"restored.mp4","b"*64,info,config,"Deinterlaced")
        text=json.dumps(data)
        self.assertNotIn("private-source",text);self.assertNotIn("private-output",text)
        self.assertEqual(data["source"]["filename"],"source.mkv")
        self.assertEqual(data["processing"]["output_profile"],"compatible")

    def test_priority_change_preserves_config_and_is_retained_on_resume(self):
        record,mirror,source,workspace=self.register()
        config=preferences.read_json(workspace/'config.json')
        local_jobs.set_policy(record['id'],mode='full')
        self.assertEqual(preferences.read_json(workspace/'config.json'),config)
        self.assertEqual(preferences.read_json(workspace/'policy.json'),dict(mode='full'))
        mirror.write(json.dumps(dict(event='policy',mode='full',cpu_applied=True,io_applied=True,warnings=[]))+'\n')
        mirror.write(json.dumps(dict(event='paused',next_index=1,remaining=1))+'\n');mirror.flush()
        with patch.object(FakeProcess,'is_running',return_value=False):
            self.assertEqual(local_jobs.resume_config(record['id'])['cpu_mode'],'full')
        self.assertEqual(local_jobs.status(record['id'])['policy']['mode'],'full')


if __name__=="__main__":unittest.main()
