"""Command line of the cloud service. Settings come from the environment.

python3 -m cloud serve [--clock wall|data]
python3 -m cloud replay FILE [--start ISO]
python3 -m cloud initdb
python3 -m cloud check-env

--db PATH and --label NAME, after the command, override TM_CLOUD_DB and TM_DEVICE_LABEL.
"""
import argparse
import logging
import os
import sqlite3
import sys

from cloud import config, db, service


def _start(text):
    try:
        return service.parse_utc(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a time like 2027-01-15T00:00:00Z") from None


def _parser():
    parser = argparse.ArgumentParser(prog="python3 -m cloud")
    commands = parser.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", metavar="PATH", help="instead of TM_CLOUD_DB")
    common.add_argument("--label", metavar="NAME", help="instead of TM_DEVICE_LABEL")
    one = commands.add_parser("serve", parents=[common], help="run the service")
    one.add_argument("--clock", choices=("wall", "data"), default="wall",
                     help="data: show a stored database at its newest time, web only")
    one = commands.add_parser("replay", parents=[common], help="store a simulator file")
    one.add_argument("file")
    one.add_argument("--start", type=_start, metavar="ISO",
                     help="time of t = 0, such as 2027-01-15T00:00:00Z")
    commands.add_parser("initdb", parents=[common], help="create or update the database")
    commands.add_parser("check-env", parents=[common], help="list what is unfit for a server")
    return parser


def _run(args, environ):
    environ = dict(environ)
    if args.db is not None:
        environ["TM_CLOUD_DB"] = args.db
    if args.label is not None:
        environ["TM_DEVICE_LABEL"] = args.label
    settings = config.load(environ)
    if args.command == "serve":
        return service.run(settings, args.clock)
    if args.command == "check-env":
        found = config.problems(settings)
        print("\n".join(found) if found else "OK")
        return 1 if found else 0
    conn = db.open(settings.db_path)
    try:
        if args.command == "initdb":
            print("the database is ready")
            return 0
        counts = service.replay(conn, settings, args.file, args.start)
    finally:
        conn.close()
    for name, count in counts.items():
        print("%8d %s" % (count, name))
    return 1 if counts["failed"] else 0


def main(argv=None, environ=None):
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        return _run(args, os.environ if environ is None else environ)
    except sqlite3.Error as e:
        problem = "the database cannot be used: " + type(e).__name__
    except OSError as e:  # its full text would hold a path
        problem = e.strerror or type(e).__name__
    except ValueError as e:  # ConfigError is one
        problem = str(e)
    print("error: " + problem, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
