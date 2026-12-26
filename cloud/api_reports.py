"""The web paths for event reports and energy per day."""
import re

from cloud import auth, reports
from cloud.web import Error
from telemetry import registry

DAYS_DEFAULT = 30
TZ_MIN_LIMIT = 14 * 60


def _integer(query, name, default, low, high):
    text = query.get(name)
    if text is None:
        return default
    if not re.fullmatch(r"-?[0-9]{1,9}", text) or not low <= int(text) <= high:
        raise Error(400, "bad_request")
    return int(text)


def routes(conn, label, clock):
    """Return the report and energy routes. `clock` returns the time in UTC seconds."""
    fields = registry.load().fields
    energy_decimals = {name: fields[name].decimals for name in reports.TOTALS}
    amps, percent = fields["load_a"].decimals, fields["soc_pct"].decimals
    summary_decimals = dict(energy_decimals, load_w_avg=0, load_a_avg=amps, load_a_peak=amps,
                            soc_start=percent, soc_end=percent)

    def report_list(request):
        return {"reports": reports.listing(conn, label)}

    def report_start(request):
        try:
            return {"id": reports.start(conn, label, request.body.get("name"),
                                        request.email, clock())}
        except reports.Conflict:
            raise Error(409, "conflict") from None
        except ValueError:
            raise Error(422, "bad_name") from None

    def report_stop(request):
        report_id = request.params["id"]
        try:
            reports.stop(conn, report_id, request.email, clock())
        except LookupError:
            raise Error(404, "not_found") from None
        except reports.Conflict:
            raise Error(409, "conflict") from None
        return {"id": report_id}

    def report_summary(request):
        try:
            out = reports.summary(conn, request.params["id"], clock())
        except LookupError:
            raise Error(404, "not_found") from None
        return dict(out, decimals=summary_decimals)

    def energy(request):
        days = _integer(request.query, "days", DAYS_DEFAULT, 1, 10 ** 9)
        tz_min = _integer(request.query, "tz_min", 0, -TZ_MIN_LIMIT, TZ_MIN_LIMIT)
        return {"days": reports.daily(conn, label, clock(), days, tz_min),
                "decimals": energy_decimals}

    return [
        ("GET", "/api/reports", auth.VIEW, report_list),
        ("POST", "/api/reports", auth.CONTROL, report_start),
        ("POST", "/api/reports/<id>/stop", auth.CONTROL, report_stop),
        ("GET", "/api/reports/<id>", auth.VIEW, report_summary),
        ("GET", "/api/energy", auth.VIEW, energy),
    ]
