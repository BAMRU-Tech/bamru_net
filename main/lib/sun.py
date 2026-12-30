"""Sunrise, sunset and dark (the end of civil twilight) at an event's point, for a flat horizon, in the point's
own time zone."""
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import tzfpy
from astral import Observer
from astral.sun import dusk, sunrise, sunset
from django.utils import timezone


def point_zone(lat, lon):
    """The time zone at the point, such as America/Phoenix for an event in Arizona; the site's own at sea, where
    the zone is only an offset from UTC (Etc/GMT+8), or for a zone this server's time zone database lacks."""
    try:
        name = tzfpy.get_tz(lon, lat)
        return timezone.get_current_timezone() if name.startswith('Etc/') else ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return timezone.get_current_timezone()


def sun_times(lat, lon, day, zone):
    """The day's sunrise, sunset and dark at the point, in degrees, in `zone` to the nearest minute, with the
    zone's abbreviation, such as MST, on a day the site's time zone has another; dark is None far enough north
    in summer that it never gets dark. None on a day the sun doesn't rise and set there."""
    observer, times = Observer(lat, lon), {}
    for name, when in (('sunrise', sunrise), ('sunset', sunset), ('dark_by', dusk)):
        try:
            times[name] = (when(observer, day, tzinfo=zone) + timedelta(seconds=30)).replace(second=0, microsecond=0)
        except ValueError:
            times[name] = None
    if not (times['sunrise'] and times['sunset']):
        return None
    zone_name = times['sunrise'].tzname()
    times['zone_name'] = zone_name if zone_name != timezone.localtime(times['sunrise']).tzname() else None
    return times
