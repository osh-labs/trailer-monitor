"""Command line of the simulator.

python3 -m sim list
python3 -m sim run <scenario> [--seed N] [--speed max|N] [--start ISO|now]
    [--sink file:PATH|stdout|mqtt] [--emit messages|samples|both]
"""
import argparse
import os
import sys

from sim import runner, scenario, sinks


def _seed(text):
    if not text.isdecimal():
        raise argparse.ArgumentTypeError("not a whole number: " + text)
    return int(text)


def _speed(text):
    if text == "max":
        return text
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError("must be max or a whole number from 1")
    return int(text)


def _start(text):
    try:
        return text if text == "now" else scenario.parse_utc(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e))


def _sink(text):
    if text not in ("stdout", "mqtt") and not (
            text.startswith("file:") and text != "file:"):
        raise argparse.ArgumentTypeError("must be file:PATH, stdout, or mqtt")
    return text


def _open(where):
    if where == "stdout":
        return sinks.StreamSink(sys.stdout)
    if where == "mqtt":
        from sim.mqtt_sink import MqttSink
        return MqttSink(os.environ)
    return sinks.FileSink(where[len("file:"):])


def _run(args):
    scn = scenario.load(args.scenario)
    sink = _open(args.sink)
    try:
        if args.sink == "mqtt":
            # The sink requires this label and subscribes under it.
            label = os.environ["TM_DEVICE_LABEL"].strip()
            scn = scn._replace(config=dict(scn.config, label=label))
        summary = runner.run(scn, sink, seed=args.seed, speed=args.speed,
                             emit=args.emit, start=args.start)
    finally:
        sink.close()
    print("%d messages, %d bytes, largest %d bytes" % (
        summary.frames, summary.bytes, summary.max_bytes), file=sys.stderr)
    for topic, count in sorted(summary.topics.items()):
        if args.sink == "mqtt":  # leave out the real device label
            topic = topic.split("/", 2)[2]
        print("%8d %s" % (count, topic), file=sys.stderr)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m sim")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the scenarios")
    one = commands.add_parser("run", help="run a scenario")
    one.add_argument("scenario", help="a name from the list, or a .json file")
    one.add_argument("--seed", type=_seed)
    one.add_argument("--speed", type=_speed, default="max",
                     help="max (default), or N times real time")
    one.add_argument("--start", type=_start,
                     help="such as 2027-01-15T00:00:00Z, or now")
    one.add_argument("--sink", type=_sink, default="stdout",
                     help="file:PATH, stdout (default), or mqtt")
    one.add_argument("--emit", choices=runner.EMIT, default="messages")
    args = parser.parse_args(argv)
    if args.command == "list":
        print("\n".join(scenario.names()))
        return 0
    try:
        _run(args)
    except (OSError, ValueError) as e:  # MqttSinkError is a ValueError
        print("error: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
