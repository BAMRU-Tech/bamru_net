"""The ground elevation at a point, in feet, from the USGS Elevation Point Query Service, asked for in
the background once for each point and stored as USGS answered (main.models.point)."""
import math

from django.utils import timezone

from main.lib import lookups
from main.models import PointLookup

SERVICE = 'https://epqs.nationalmap.gov/v1/json'
RETRY_AFTER = 10 * 60               # seconds before asking again when USGS gave no answer
OUTSIDE_THE_US = -1000              # USGS answers -1000000 for a point outside the US

# Light shading for an elevation in feet, in the same shades as the forecast's heat bands, from the risk of
# altitude illness for someone coming up from below 4,000 ft: at 8,000 ft and up anyone not acclimatized is
# at risk, and a first night at 9,000 to 11,150 ft is moderate risk and above 11,150 ft high risk (CDC Yellow
# Book 2026, High-Altitude Travel and Altitude Illness, Table 3.5.1). The Wilderness Medical Society names
# rescue teams working hard soon after arriving above 3,500 m (11,500 ft) as very high risk (2024 guidelines).
ALTITUDE_BANDS = (
    (11150, 'danger', 'High risk of altitude sickness sleeping here the first night, higher still working hard soon after arriving'),
    (9000, 'extreme-caution', 'Moderate risk of altitude sickness sleeping here the first night'),
    (8000, 'caution', 'Altitude sickness possible for anyone not acclimatized, more so sleeping here'),
)


def altitude_band(feet):
    """The band an elevation falls in and what it means, or (None, None)."""
    for at_least, band, note in ALTITUDE_BANDS:
        if feet is not None and feet >= at_least:
            return band, note
    return None, None


def elevation_feet(lat, lon):
    """(ready, feet): whole feet at the point, or None outside the US, off land (USGS answers 0) or with no
    answer. Not ready while USGS is being asked in the background."""
    found = PointLookup.at(lat, lon)
    if found and found.elevation_asked_at:
        value = found.elevation_feet
        # As USGS answered it, which a value it never sends, such as one cleared by hand, leaves out too.
        shown = value is not None and math.isfinite(value) and value != 0 and value >= OUTSIDE_THE_US
        return True, round(value) if shown else None
    return lookups.started(
        'elevation:{}:{}'.format(lat, lon), lambda: ask_usgs(lat, lon),
        lambda feet: PointLookup.store(lat, lon, elevation_feet=feet, elevation_asked_at=timezone.now()), RETRY_AFTER)


def ask_usgs(lat, lon):
    """USGS's answer in feet; ValueError for one that isn't a finite number."""
    response = lookups.get(SERVICE, params={'x': lon, 'y': lat, 'wkid': 4326, 'units': 'Feet', 'includeDate': 'false'})
    feet = float(response.json()['value'])
    if not math.isfinite(feet):
        raise ValueError('USGS answered {}'.format(feet))
    return feet
