"""Settings of the cloud service, read from the environment.

Error text names a variable and never holds its value.
"""

import re
from typing import NamedTuple, Optional, Tuple

LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


class ConfigError(ValueError):
    """A setting is missing or wrong."""


class Settings(NamedTuple):
    label: str
    db_path: str
    bind_host: str
    bind_port: int
    mqtt_host: Optional[str]
    mqtt_port: int
    mqtt_ca: Optional[str]
    mqtt_cert: Optional[str]
    mqtt_cert_private: Optional[str]
    access_team: Optional[str]
    access_aud: Optional[str]
    control_emails: Tuple[str, ...]
    dev_email: Optional[str]
    pushover_app: Optional[str]
    pushover_user: Optional[str]
    heartbeat_url: Optional[str]
    backup_dir: Optional[str]
    backup_upload: Optional[str]


def _get(environ, name):
    """The value without surrounding space, or None if absent or empty."""
    return environ.get(name, "").strip() or None


def _require(environ, name):
    value = _get(environ, name)
    if value is None:
        raise ConfigError("%s is required" % name)
    return value


def _port(text, name):
    if not re.fullmatch(r"[0-9]{1,5}", text) or not 0 < int(text) <= 65535:
        raise ConfigError("%s needs a port from 1 to 65535" % name)
    return int(text)


def _bind(text):
    if text is None:
        return "127.0.0.1", 8080
    host, colon, port = text.rpartition(":")
    if not colon:
        raise ConfigError("TM_CLOUD_BIND must be host:port")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host not in LOOPBACK_HOSTS:
        raise ConfigError("TM_CLOUD_BIND must use a loopback host")
    return host, _port(port, "TM_CLOUD_BIND")


def _together(first, second, first_name, second_name):
    if (first is None) != (second is None):
        raise ConfigError("set both %s and %s, or neither"
                          % (first_name, second_name))


def load(environ):
    """Build Settings from a mapping such as os.environ."""
    label = _require(environ, "TM_DEVICE_LABEL")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", label):
        raise ConfigError("TM_DEVICE_LABEL may hold only letters, digits, "
                          "_ and -")
    db_path = _require(environ, "TM_CLOUD_DB")
    bind_host, bind_port = _bind(_get(environ, "TM_CLOUD_BIND"))
    mqtt_port = _get(environ, "TM_MQTT_PORT")
    mqtt_port = 8883 if mqtt_port is None else _port(mqtt_port,
                                                     "TM_MQTT_PORT")
    cert = _get(environ, "TM_MQTT_CERT")
    cert_private = _get(environ, "TM_MQTT_CERT_PRIVATE")
    _together(cert, cert_private, "TM_MQTT_CERT", "TM_MQTT_CERT_PRIVATE")
    team = _get(environ, "TM_ACCESS_TEAM")
    aud = _get(environ, "TM_ACCESS_AUD")
    _together(team, aud, "TM_ACCESS_TEAM", "TM_ACCESS_AUD")
    emails = (_get(environ, "TM_CONTROL_EMAILS") or "").split(",")
    return Settings(
        label=label,
        db_path=db_path,
        bind_host=bind_host,
        bind_port=bind_port,
        mqtt_host=_get(environ, "TM_MQTT_HOST"),
        mqtt_port=mqtt_port,
        mqtt_ca=_get(environ, "TM_MQTT_CA"),
        mqtt_cert=cert,
        mqtt_cert_private=cert_private,
        access_team=team,
        access_aud=aud,
        control_emails=tuple(e.strip().lower() for e in emails if e.strip()),
        dev_email=_get(environ, "TM_AUTH_DEV_EMAIL"),
        pushover_app=_get(environ, "TM_PUSHOVER_APP"),
        pushover_user=_get(environ, "TM_PUSHOVER_USER"),
        heartbeat_url=_get(environ, "TM_HEARTBEAT_URL"),
        backup_dir=_get(environ, "TM_BACKUP_DIR"),
        backup_upload=_get(environ, "TM_BACKUP_UPLOAD"),
    )


def problems(settings, live=True):
    """Words for what is unfit, in a fixed order, for check-env.

    With live=False the words that matter only on the deployed server
    (no_heartbeat, no_backup) are left out.
    """
    found = []
    if settings.dev_email:
        found.append("dev_login")
    elif not (settings.access_team and settings.access_aud):
        found.append("no_login_check")
    if not (settings.pushover_app and settings.pushover_user):
        found.append("no_alerts")
    if live and not settings.heartbeat_url:
        found.append("no_heartbeat")
    if live and not (settings.backup_dir and settings.backup_upload):
        found.append("no_backup")
    if not settings.control_emails:
        found.append("no_control_user")
    return found
