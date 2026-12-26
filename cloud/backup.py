"""Back up the database while the service runs, and check a backup.

    python3 -m cloud.backup run
    python3 -m cloud.backup check FILE

`run` reads TM_CLOUD_DB, TM_BACKUP_DIR, and TM_BACKUP_UPLOAD from the
environment. No message holds a setting value: paths and the upload command
can name private places, and these messages end up in the system log.
"""

import datetime
import gzip
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zlib

KEEP = 7
UPLOAD_TIMEOUT_S = 3600

_NAME = re.compile(r"tm-\d{8}T\d{6}Z\.db\.gz")


class BackupError(Exception):
    """A backup could not be made."""


class UploadError(BackupError):
    """The backup was made and kept, but the upload failed."""

    def __init__(self, message, path):
        super().__init__(message)
        self.path = path


def _file_name(now_s):
    when = datetime.datetime.fromtimestamp(int(now_s), datetime.timezone.utc)
    return when.strftime("tm-%Y%m%dT%H%M%SZ.db.gz")


def _integrity_problems(conn):
    rows = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    return [] if rows == ["ok"] else rows


def _snapshot(db_path, copy_path):
    """Copy the live database with the SQLite online backup interface."""
    # Connecting to a missing file would create an empty database.
    if not os.path.isfile(db_path):
        raise BackupError("the database file does not exist")
    source = sqlite3.connect(db_path)
    try:
        copy = sqlite3.connect(copy_path)
        try:
            source.backup(copy)
            # A restored backup is then one file, with no -wal beside it.
            copy.execute("PRAGMA journal_mode=DELETE")
            if _integrity_problems(copy):
                raise BackupError("the copy failed the integrity check")
        finally:
            copy.close()
    finally:
        source.close()


def _compress(source_path, target_path):
    descriptor = os.open(target_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with open(descriptor, "wb") as target:
        with open(source_path, "rb") as source:
            with gzip.GzipFile(filename="", mode="wb", fileobj=target) as packed:
                shutil.copyfileobj(source, packed)
        target.flush()
        os.fsync(target.fileno())


def _prune(folder, newest):
    """Keep KEEP backups. The one just made stays even if the clock went back."""
    older = sorted(
        name for name in os.listdir(folder)
        if _NAME.fullmatch(name) and name != newest
    )
    for name in older[:max(0, len(older) - (KEEP - 1))]:
        os.remove(os.path.join(folder, name))


def _upload(command, path, runner):
    try:
        words = shlex.split(command)
    except ValueError:
        raise UploadError("the upload command cannot be split", path) from None
    if not any("{file}" in word for word in words):
        raise UploadError("the upload command has no {file}", path)
    # Replaced after the split, so a path with spaces stays one argument.
    argv = [word.replace("{file}", path) for word in words]
    try:
        # The command's own output can name the destination, so it is dropped.
        done = runner(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=UPLOAD_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise UploadError("the upload command timed out", path) from None
    except OSError:
        raise UploadError("the upload command could not start", path) from None
    if done.returncode != 0:
        raise UploadError(
            "the upload command exited with %d" % done.returncode, path
        )


def run(db_path, folder, upload, now_s, runner=subprocess.run):
    """Make one backup in `folder`, upload it, and return its path.

    An empty `upload` skips the upload. Raises UploadError, with the local
    file kept, if the upload fails.
    """
    os.makedirs(folder, mode=0o700, exist_ok=True)
    name = _file_name(now_s)
    path = os.path.join(folder, name)
    # The file gets its final name only when complete.
    with tempfile.TemporaryDirectory(prefix=".tmp-", dir=folder) as work:
        copy_path = os.path.join(work, "copy.db")
        _snapshot(db_path, copy_path)
        packed_path = os.path.join(work, name)
        _compress(copy_path, packed_path)
        os.replace(packed_path, path)
    # Before the upload, so failing uploads do not fill the disk.
    _prune(folder, name)
    if upload and upload.strip():
        _upload(upload, path, runner)
    return path


def check(path):
    """Return the list of problems in a backup file. Empty means it is good."""
    with tempfile.TemporaryDirectory() as work:
        copy_path = os.path.join(work, "copy.db")
        try:
            with gzip.open(path, "rb") as packed:
                with open(copy_path, "wb") as copy:
                    shutil.copyfileobj(packed, copy)
        except (OSError, EOFError, zlib.error):
            return ["the file cannot be read as gzip"]
        try:
            conn = sqlite3.connect(copy_path)
            try:
                problems = _integrity_problems(conn)
                tables = conn.execute(
                    "SELECT count(*) FROM sqlite_master WHERE type = 'table'"
                ).fetchone()[0]
            finally:
                conn.close()
        except sqlite3.DatabaseError:
            return ["the file does not hold a readable database"]
    if not tables:
        problems.append("the database has no tables")
    return problems


def main(argv=None, env=None, now_s=None, runner=subprocess.run):
    """Run the command line. Returns the exit status."""
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    if len(argv) == 2 and argv[0] == "check":
        problems = check(argv[1])
        for problem in problems:
            print("problem: %s" % problem)
        if not problems:
            print("the backup is good")
        return 1 if problems else 0
    if argv != ["run"]:
        print("usage: python3 -m cloud.backup run | check FILE", file=sys.stderr)
        return 2
    for setting in ("TM_CLOUD_DB", "TM_BACKUP_DIR"):
        if not env.get(setting):
            print("%s is not set" % setting, file=sys.stderr)
            return 2
    upload = env.get("TM_BACKUP_UPLOAD", "")
    try:
        path = run(
            env["TM_CLOUD_DB"],
            env["TM_BACKUP_DIR"],
            upload,
            int(time.time()) if now_s is None else now_s,
            runner,
        )
    except UploadError as error:
        print("made %s, kept locally" % os.path.basename(error.path))
        print("upload failed: %s" % error, file=sys.stderr)
        return 1
    except BackupError as error:
        print("backup failed: %s" % error, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        # The error text can hold a path, so only its type is printed.
        print("backup failed: %s" % type(error).__name__, file=sys.stderr)
        return 1
    done = "uploaded" if upload.strip() else "no upload is set"
    print("made %s, %s" % (os.path.basename(path), done))
    return 0


if __name__ == "__main__":
    sys.exit(main())
