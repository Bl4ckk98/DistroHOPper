"""Human-readable sizes, durations and dates, following the interface language."""

from __future__ import annotations

import time
from datetime import datetime

from distrohopper.core.i18n import _, language, ngettext

_UNITS = ("B", "kB", "MB", "GB", "TB", "PB")


def _decimal(value: float, digits: int = 1) -> str:
    text = f"{value:.{digits}f}"
    return text.replace(".", ",") if language() in ("it", "de", "fr", "es", "pt", "nl") else text


def size(n: int | float | None) -> str:
    """Decimal units (1 GB = 1000^3 bytes), the same ones printed on disks."""
    if n is None:
        return ""
    n = float(n)
    if n < 1000:
        return f"{int(n)} B"
    for unit in _UNITS[1:]:
        n /= 1000
        if n < 1000 or unit == _UNITS[-1]:
            return f"{_decimal(n, 0 if n >= 100 else 1)} {unit}"
    return ""


def rate(bytes_per_second: float) -> str:
    return _("{size}/s").format(size=size(bytes_per_second)) if bytes_per_second > 0 else ""


def duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return ngettext("{n} second", "{n} seconds", seconds).format(n=seconds)
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return _("{m} min {s} s").format(m=minutes, s=sec) if sec and minutes < 10 else _("{m} min").format(m=minutes)
    hours, minutes = divmod(minutes, 60)
    return _("{h} h {m} min").format(h=hours, m=minutes)


def when(timestamp: float | None, now: float | None = None) -> str:
    """Relative day plus time: 'today at 21:40', 'yesterday at 08:05', or a date."""
    if not timestamp:
        return _("never")
    now = time.time() if now is None else now
    then = datetime.fromtimestamp(timestamp)
    today = datetime.fromtimestamp(now).date()
    clock = then.strftime("%H:%M")
    days = (today - then.date()).days
    if days == 0:
        return _("today at {time}").format(time=clock)
    if days == 1:
        return _("yesterday at {time}").format(time=clock)
    if 1 < days < 7:
        return _("{days} days ago").format(days=days)
    return then.strftime("%d/%m/%Y" if language() != "en" else "%Y-%m-%d")


def date_time(timestamp: float | None) -> str:
    if not timestamp:
        return ""
    fmt = "%d/%m/%Y %H:%M" if language() != "en" else "%Y-%m-%d %H:%M"
    return datetime.fromtimestamp(timestamp).strftime(fmt)
