"""Tests for cloud/backup.py."""

import contextlib
import gzip
import io
import os
import sqlite3
import subprocess
import tempfile
import unittest
from unittest import mock

from cloud import backup

NOW_S = 1_800_000_000
DAY_S = 86400


class Runner:
    """Stands in for subprocess.run and records each call."""

    def __init__(self, returncode=0, error=None):
        self.returncode = returncode
        self.error = error
        self.calls = []

    def __call__(self, argv, **options):
        self.calls.append((argv, options))
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(argv, self.returncode)


class BackupTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = work.name
        self.db_path = os.path.join(self.root, "live.db")
        self.folder = os.path.join(self.root, "my backups")
        self.live = sqlite3.connect(self.db_path, isolation_level=None)
        self.addCleanup(self.live.close)
        self.live.execute("PRAGMA journal_mode=WAL")
        self.live.execute("CREATE TABLE sample (n INTEGER)")
        self.live.executemany(
            "INSERT INTO sample VALUES (?)", [(n,) for n in range(500)]
        )

    def backups(self):
        return sorted(os.listdir(self.folder))

    def rows_in(self, path):
        restored = os.path.join(self.root, "restored.db")
        with gzip.open(path, "rb") as packed, open(restored, "wb") as out:
            out.write(packed.read())
        conn = sqlite3.connect(restored)
        try:
            return conn.execute("SELECT count(*) FROM sample").fetchone()[0]
        finally:
            conn.close()

    def command(self, argv, upload="", runner=None):
        env = {
            "TM_CLOUD_DB": self.db_path,
            "TM_BACKUP_DIR": self.folder,
            "TM_BACKUP_UPLOAD": upload,
        }
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            status = backup.main(argv, env, NOW_S, runner or Runner())
        text = out.getvalue()
        for value in (self.root, "example.com", "uploader"):
            self.assertNotIn(value, text)
        return status, text

    def test_backup_during_a_write_holds_the_committed_rows(self):
        self.live.execute("BEGIN IMMEDIATE")
        self.live.execute("INSERT INTO sample VALUES (500)")
        path = backup.run(self.db_path, self.folder, "", NOW_S)
        self.live.execute("COMMIT")
        self.assertEqual(os.path.basename(path), "tm-20270115T080000Z.db.gz")
        self.assertEqual(self.rows_in(path), 500)
        self.assertEqual(backup.check(path), [])
        self.assertEqual(self.backups(), [os.path.basename(path)])

    def test_the_eighth_backup_removes_the_oldest(self):
        os.makedirs(self.folder)
        other = os.path.join(self.folder, "notes.txt")
        open(other, "w").close()
        made = [
            os.path.basename(
                backup.run(self.db_path, self.folder, "", NOW_S + day * DAY_S)
            )
            for day in range(8)
        ]
        self.assertEqual(self.backups(), ["notes.txt"] + made[1:])

    def test_a_clock_that_went_back_keeps_the_new_backup(self):
        for day in range(7):
            backup.run(self.db_path, self.folder, "", NOW_S + day * DAY_S)
        path = backup.run(self.db_path, self.folder, "", NOW_S - DAY_S)
        self.assertTrue(os.path.exists(path))
        self.assertEqual(len(self.backups()), 7)

    def test_upload_is_split_and_run_without_a_shell(self):
        runner = Runner()
        upload = "uploader --to 'remote.example.com:a b' {file} ; other"
        path = backup.run(self.db_path, self.folder, upload, NOW_S, runner)
        (argv, options), = runner.calls
        self.assertEqual(
            argv,
            ["uploader", "--to", "remote.example.com:a b", path, ";", "other"],
        )
        self.assertFalse(options.get("shell", False))

    def test_failed_upload_keeps_the_file_and_exits_non_zero(self):
        upload = "uploader {file} remote.example.com"
        failures = (
            Runner(returncode=3),
            Runner(error=FileNotFoundError("uploader")),
            Runner(error=subprocess.TimeoutExpired("uploader", 1)),
        )
        for runner in failures:
            status, text = self.command(["run"], upload, runner)
            self.assertEqual(status, 1)
            self.assertIn("upload failed", text)
            self.assertEqual(len(self.backups()), 1)
        for bad in ("uploader 'open", "uploader remote.example.com"):
            self.assertEqual(self.command(["run"], bad)[0], 1)

    def test_run_and_check_commands(self):
        status, text = self.command(["run"], "uploader {file}")
        self.assertEqual(status, 0)
        self.assertIn("uploaded", text)
        path = os.path.join(self.folder, self.backups()[0])
        self.assertEqual(self.command(["check", path])[0], 0)

    def test_missing_database_is_not_created(self):
        self.db_path = os.path.join(self.root, "absent.db")
        status, _ = self.command(["run"])
        self.assertEqual(status, 1)
        self.assertFalse(os.path.exists(self.db_path))
        self.assertEqual(self.backups(), [])

    def test_missing_setting_and_wrong_use(self):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            self.assertEqual(backup.main(["run"], {}, NOW_S), 2)
            self.assertEqual(backup.main(["other"], {}, NOW_S), 2)
        self.assertIn("TM_CLOUD_DB is not set", err.getvalue())

    def test_check_reports_a_damaged_file(self):
        path = backup.run(self.db_path, self.folder, "", NOW_S)
        with open(path, "rb") as source:
            good = source.read()
        plain = gzip.decompress(good)
        middle = len(good) // 2
        damaged = {
            "cut short": good[:middle],
            "changed bytes": good[:middle] + b"\xff" * 16 + good[middle + 16:],
            "not gzip": b"not a backup",
            "empty": gzip.compress(b""),
            "not a database": gzip.compress(b"not a database " * 100),
            "bad page": gzip.compress(plain[:4096] + b"\xff" * (len(plain) - 4096)),
        }
        for label, data in damaged.items():
            with self.subTest(label):
                with open(path, "wb") as target:
                    target.write(data)
                self.assertTrue(backup.check(path))
        status, text = self.command(["check", path])
        self.assertEqual(status, 1)
        self.assertIn("problem:", text)


if __name__ == "__main__":
    unittest.main()
