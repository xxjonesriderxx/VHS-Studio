"""Offline checks for large job histories and nonblocking snapshot delivery."""
import json
import threading
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from vhs_studio.jobs import local_jobs


class JobRefresh(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="vhs-job-refresh-")
        self.addCleanup(self.directory.cleanup)
        self.folder = Path(self.directory.name)
        self.path = self.folder / "events.jsonl"
        with local_jobs._summary_lock:
            local_jobs._summary_cache.clear()
        self.addCleanup(local_jobs._summary_cache.clear)

    def test_long_unchanged_history_is_not_parsed_again(self):
        with self.path.open("w", encoding="utf8") as stream:
            for index in range(20000):
                stream.write(json.dumps(dict(event="progress", progress=index/20000))+"\n")
            stream.write(json.dumps(dict(event="result", status="Fertig", index=0))+"\n")
            stream.write(json.dumps(dict(event="done", failed=0))+"\n")
        first = local_jobs._event_summary(self.folder)
        self.assertEqual(first["completion"]["event"], "done")
        self.assertEqual(len(first["results"]), 1)
        self.assertLess(len(json.dumps(first)), 1000)
        with patch.object(local_jobs.json, "loads", side_effect=AssertionError("history reparsed")):
            second = local_jobs._event_summary(self.folder)
        self.assertEqual(first, second)
        first["results"].clear()
        self.assertEqual(len(local_jobs._event_summary(self.folder)["results"]), 1)

    def test_append_truncate_replace_and_delete_invalidate_cache(self):
        self.path.write_text('{"event":"progress","progress":0.1}\n', encoding="utf8")
        self.assertIsNone(local_jobs._event_summary(self.folder)["completion"])

        with self.path.open("a", encoding="utf8") as stream:
            stream.write('{"event":"paused","next_index":1}\n')
        self.assertEqual(local_jobs._event_summary(self.folder)["completion"]["event"], "paused")
        self.path.write_text('{"event":"done"}\n', encoding="utf8")
        self.assertEqual(local_jobs._event_summary(self.folder)["completion"]["event"], "done")
        replacement = self.folder / "new.jsonl"
        replacement.write_text('{"event":"fatal"}\n', encoding="utf8")
        replacement.replace(self.path)
        self.assertEqual(local_jobs._event_summary(self.folder)["completion"]["event"], "fatal")
        self.path.unlink()
        self.assertIsNone(local_jobs._event_summary(self.folder)["completion"])

    def test_corrected_result_updates_status_and_preserves_raw_history(self):
        entries=[dict(event='result',index=0,status='Fehler',detail='old receipt failure'),
                 dict(event='result',index=1,status='Fertig'),
                 dict(event='paused',next_index=2),
                 dict(event='result',index=0,status='Fertig',correction=True)]
        self.path.write_text(''.join(json.dumps(row)+'\n' for row in entries),encoding='utf8')
        summary=local_jobs._event_summary(self.folder)
        self.assertEqual(summary['results'],[entries[3],entries[1]])
        self.assertEqual(summary['completion'],entries[2])
        self.assertEqual(local_jobs.events(self.folder),entries)

    def test_cache_has_entry_and_item_limits(self):
        with patch.object(local_jobs, "_SUMMARY_CACHE_LIMIT", 3):
            for index in range(5):
                folder = self.folder / str(index)
                folder.mkdir()
                (folder / "events.jsonl").write_text('{"event":"done"}\n', encoding="utf8")
                local_jobs._event_summary(folder)
            self.assertEqual(len(local_jobs._summary_cache), 3)
        self.path.write_text(json.dumps(dict(event="plan", jobs=["x" * 150000]))+"\n", encoding="utf8")
        local_jobs._event_summary(self.folder)
        self.assertNotIn(str(self.path.resolve()), local_jobs._summary_cache)

    def take_with_deadline(self, reader):
        deadline = time.monotonic()+2
        while time.monotonic()<deadline:
            result = reader.take()
            if result is not None:
                return result
            time.sleep(.005)
        self.fail("Snapshot worker did not return before deadline")

    def test_slow_reader_keeps_caller_responsive_and_does_not_overlap(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        threads = []
        def load():
            threads.append(threading.get_ident())
            entered.set()
            try:
                if not release.wait(2):
                    raise RuntimeError("test reader timed out")
                return [dict(id="fixture")]
            finally:
                finished.set()
        reader = local_jobs.JobSnapshotReader(load)
        self.addCleanup(reader.close)
        self.addCleanup(release.set)
        self.assertTrue(reader.request())
        self.assertTrue(entered.wait(1))
        self.assertFalse(reader.request())
        self.assertIsNone(reader.take())
        self.assertNotEqual(threads[0], threading.get_ident())
        release.set()
        self.assertEqual(self.take_with_deadline(reader), ([dict(id="fixture")], None))
        self.assertTrue(finished.is_set())
        reader.close()
        self.assertFalse(reader.request())

    def test_error_is_delivered_and_close_does_not_wait_for_disk(self):
        def broken():
            raise OSError("fixture read failed")
        reader = local_jobs.JobSnapshotReader(broken)
        self.addCleanup(reader.close)
        self.assertTrue(reader.request())
        self.assertEqual(self.take_with_deadline(reader), (None, "fixture read failed"))
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def blocked():
            entered.set()
            try:
                release.wait(2)
                return []
            finally:
                finished.set()
        reader = local_jobs.JobSnapshotReader(blocked)
        self.addCleanup(release.set)
        self.addCleanup(reader.close)
        reader.request()
        self.assertTrue(entered.wait(1))
        reader.close()
        self.assertFalse(reader.request())
        self.assertFalse(finished.is_set())
        release.set()
        self.assertTrue(finished.wait(1))
        self.assertIsNone(reader.take())


if __name__ == "__main__":
    unittest.main()
