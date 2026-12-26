"""The web paths of the Now, Trends, Alarms, Health, and Settings views."""
import re

from cloud import auth, query
from cloud.web import Error

LIMIT_DEFAULT = 100


def _integer(values, name, default=None):
    text = values.get(name)
    if text is None:
        return default
    if not re.fullmatch(r"[0-9]{1,18}", text):
        raise query.BadArgument("bad number")
    return int(text)


def _limit(request):
    return _integer(request.query, "limit", LIMIT_DEFAULT)


def _checked(handler):
    """Answer 400 for an argument that the handler or its query refuses."""
    def checked(request):
        try:
            return handler(request)
        except query.BadArgument:
            raise Error(400, "bad_request") from None
    return checked


def routes(conn, label, clock, ingest, notices):
    """Return the read routes.

    `clock` returns the time in UTC seconds, `ingest` has the newest live message,
    and `notices` returns a list of words.
    """
    def me(request):
        return {"email": request.email, "role": request.role, "notices": list(notices())}

    def now(request):
        return query.now(conn, label, clock(), ingest.live)

    def trend(request):
        return query.trend(conn, label, clock(), request.query.get("range"),
                           request.query.get("fields", "").split(","))

    def alarms(request):
        return query.alarms(conn, label, request.query.get("state", "open"), _limit(request),
                            _integer(request.query, "before"))

    def events(request):
        return query.events(conn, label, _limit(request), _integer(request.query, "before_s"))

    def health(request):
        return query.health(conn, label, clock())

    def config(request):
        return query.config(conn, label)

    def requests(request):
        return query.requests(conn, label, _limit(request))

    return [("GET", "/api/" + handler.__name__, auth.VIEW, _checked(handler))
            for handler in (me, now, trend, alarms, events, health, config, requests)]
