"""Where the runner sends its output.

A sink has these methods. `sim_t` is in seconds from the start of the run.

    publish(sim_t, topic, text, qos, retain)   one message
    sample(sim_t, samples)                     {field name: devices.Sample}
    poll() -> list of (topic, text)            inbound messages since last call
    close()                                    called by the sink's creator
"""
import json
import os
from typing import NamedTuple


class Sink:
    """Base class. It drops everything."""

    def publish(self, sim_t, topic, text, qos, retain):
        pass

    def sample(self, sim_t, samples):
        pass

    def poll(self):
        return []

    def close(self):
        pass


class Message(NamedTuple):
    t: int
    topic: str
    text: str
    qos: int
    retain: bool


class MemorySink(Sink):
    """Keeps everything. Append (topic, text) to `inbox` to send inbound."""

    def __init__(self):
        self.messages = []
        self.samples = []  # (t, {field name: Sample})
        self.inbox = []

    def publish(self, sim_t, topic, text, qos, retain):
        self.messages.append(Message(sim_t, topic, text, qos, retain))

    def sample(self, sim_t, samples):
        self.samples.append((sim_t, samples))

    def poll(self):
        out, self.inbox = self.inbox, []
        return out


class StreamSink(Sink):
    """Writes one JSON object per line to an open text file.

    Message: {"t", "topic", "qos", "retain", "message"}, where the message is
    the published text unchanged, so its decimals stay as sent.
    Samples: {"t", "samples"}, with [state, value, age_ms] for each field.
    """

    def __init__(self, stream):
        self._stream = stream

    def publish(self, sim_t, topic, text, qos, retain):
        self._stream.write(
            '{"t":%d,"topic":%s,"qos":%d,"retain":%s,"message":%s}\n' % (
                sim_t, json.dumps(topic), qos, json.dumps(retain), text))

    def sample(self, sim_t, samples):
        self._stream.write(json.dumps(
            {"t": sim_t, "samples": samples}, separators=(",", ":")) + "\n")

    def close(self):
        self._stream.flush()


class FileSink(StreamSink):
    """A StreamSink on a new file. Missing directories are created."""

    def __init__(self, path):
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        super().__init__(open(path, "w", encoding="utf-8", newline="\n"))

    def close(self):
        self._stream.close()
