"""The web paths that send a request to the trailer or acknowledge an alarm."""
import json

from cloud import auth, db
from cloud.outbound import Refused
from cloud.web import Error


def _only(body, name):
    """Return the one value of a body. A name we do not know could be a mistake."""
    if set(body) != {name}:
        raise Error(400, "bad_request")
    return body[name]


def routes(conn, label, clock, outbound):
    """Return the write routes. `clock` returns the time in UTC seconds."""

    def live(request):
        return {"request": outbound.send_live(request.email, clock())}

    def mode(request):
        word = _only(request.body, "mode")
        try:
            return {"request": outbound.send_mode(word, request.email, clock())}
        except Refused as e:
            raise Error(422, e.word) from None

    def thresholds(request):
        value = _only(request.body, "thresholds")
        try:
            # json writes the shortest text of a float, so 35.1 stays 35.1.
            return {"request": outbound.send_thresholds(json.dumps(value), request.email,
                                                        clock())}
        except Refused as e:
            raise Error(422, e.word, {"problems": e.problems}) from None
        except RecursionError:  # from dumps, for a deeply nested body
            raise Error(400, "bad_request") from None

    def acknowledge(request):
        alarm_id = request.params["id"]
        if conn.execute("SELECT 1 FROM alarm WHERE id = ? AND label = ?",
                        (alarm_id, label)).fetchone() is None:
            raise Error(404, "not_found")
        return {"acked": db.ack_alarm(conn, alarm_id, request.email, "dashboard", clock())}

    return [
        ("POST", "/api/live", auth.VIEW, live),
        ("POST", "/api/mode", auth.CONTROL, mode),
        ("POST", "/api/thresholds", auth.CONTROL, thresholds),
        ("POST", "/api/alarms/<id>/ack", auth.CONTROL, acknowledge),
    ]
