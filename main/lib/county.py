"""The county an event's point is in, and the counties within the site setting's miles of it, from USGS's
county layer in The National Map, a copy of the Census Bureau's county lines and the faster of the two;
when it gives no answer, from the Census Bureau's own TIGERweb service. Asked for in the background once
for each point, and again when the setting's miles change, and stored as the services answered
(main.models.point)."""
import logging
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait

import requests
from django.db import transaction
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry

from main.lib import lookups
from main.models import County, PointLookup

# Each service's county layer, the first asked first: its query URL, and the fields holding the county's name
# and its five-digit FIPS code, as its replies name them (USGS's in lower case).
SERVICES = (
    ('https://carto.nationalmap.gov/arcgis/rest/services/govunits/MapServer/23/query',
     'county_name', 'stco_fipscode'),
    ('https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/tigerWMS_Current/MapServer/82/query',
     'BASENAME', 'GEOID'),
)
RETRY_AFTER = 10 * 60               # seconds before asking again when neither service gave an answer
STATES = dict(pair.split(':') for pair in (
    '01:AL 02:AK 04:AZ 05:AR 06:CA 08:CO 09:CT 10:DE 11:DC 12:FL 13:GA 15:HI 16:ID 17:IL 18:IN 19:IA 20:KS '
    '21:KY 22:LA 23:ME 24:MD 25:MA 26:MI 27:MN 28:MS 29:MO 30:MT 31:NE 32:NV 33:NH 34:NJ 35:NM 36:NY 37:NC '
    '38:ND 39:OH 40:OK 41:OR 42:PA 44:RI 45:SC 46:SD 47:TN 48:TX 49:UT 50:VT 51:VA 53:WA 54:WV 55:WI 56:WY '
    '60:AS 66:GU 69:MP 72:PR 78:VI').split())

logger = logging.getLogger(__name__)


def county_text(lat, lon):
    """(ready, text): the county the point is in, and any within the site setting's miles of it (text_for);
    None for a point in no county, offshore or beyond the US. Not ready while it is being asked in the
    background."""
    miles = global_preferences_registry.manager()['general__event_county_border_miles']
    found = PointLookup.at(lat, lon)
    asked = found is not None and found.counties_asked_at is not None
    inside = named([found.county]) if asked and found.county else []
    if asked and found.near_miles == miles:
        return True, text_for(inside, named(found.counties_near.all()))
    ready, _ = lookups.started('county:{}:{}:{}'.format(lat, lon, miles), lambda: ask_counties(lat, lon, miles),
                               lambda answer: store_counties(lat, lon, miles, *answer), RETRY_AFTER)
    # When the setting's new miles get no answer, the county the point is in stands: the miles don't change it.
    return ready, text_for(inside, []) if ready else None


def named(counties):
    """(name, state's letters) of each county, for text_for."""
    return [(county.name, STATES.get(county.fips[:2], county.fips[:2])) for county in counties]


def store_counties(lat, lon, miles, inside, near):
    """Stores the point's counties, as ask_counties() answered, all at once, so a request never finds half."""
    with transaction.atomic():
        found = {fips: County.objects.update_or_create(fips=fips, defaults={'name': name})[0]
                 for fips, name in set(inside + near)}
        point = PointLookup.store(lat, lon, county=found[inside[0][0]] if inside else None, near_miles=miles,
                                  counties_asked_at=timezone.now())
        point.counties_near.set(found[fips] for fips, _ in near)


def ask_counties(lat, lon, miles):
    """(inside, near): the (FIPS code, name) of the county the point is in and of those near it, from the
    first service that answers with a county; the last service's answer stands when it has none, offshore or
    beyond the US. A service's two questions are asked at once; when either fails, the next service is asked
    without waiting for the other. With the setting at 0 miles the one question answers both."""
    for url, name_field, fips_field in SERVICES:
        both = ThreadPoolExecutor(2)
        try:
            asked = [both.submit(counties, url, name_field, fips_field, lat, lon, within)
                     for within in ((0, miles) if miles else (0,))]
            answered, _ = wait(asked, return_when=FIRST_EXCEPTION)
            for question in answered:
                question.result()           # raises what a failed question raised
            inside, near = asked[0].result(), asked[-1].result()
        except lookups.NO_ANSWER as problem:
            logger.info('No counties from %s for %s, %s: %s', url, lat, lon, problem)
            last_problem = problem
            continue
        finally:
            both.shutdown(wait=False)
        if inside or url == SERVICES[-1][0]:
            return inside, near
        logger.info('No county from %s for %s, %s', url, lat, lon)
    raise last_problem


def counties(url, name_field, fips_field, lat, lon, miles):
    """(FIPS code, name) of each county the point is in, or within `miles` of it."""
    params = {'geometry': '{},{}'.format(lon, lat), 'geometryType': 'esriGeometryPoint', 'inSR': 4326,
              'spatialRel': 'esriSpatialRelIntersects', 'outFields': name_field + ',' + fips_field,
              'returnGeometry': 'false', 'f': 'json'}
    if miles:
        params = dict(params, distance=miles, units='esriSRUnit_StatuteMile')
    response = requests.get(url, params=params, timeout=lookups.TIMEOUT)
    response.raise_for_status()
    # A refused query comes back as {"error": ...} with no features, which raises KeyError here.
    return [(county['attributes'][fips_field], county['attributes'][name_field]) for county in response.json()['features']]


def names_text(names):
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def text_for(inside, near):
    """'Contra Costa'; near a county line, 'Placer, bordering Nevada'; with counties in another state near,
    'Placer, bordering El Dorado, Carson City (NV) and Douglas (NV)': its own state's in name order, then
    other states' by state. None in no county."""
    if not inside:
        return None
    name, state = inside[0]
    others = sorted(set(near) - {inside[0]}, key=lambda county: (county[1] != state, county[1], county[0]))
    if not others:
        return name
    return '{}, bordering {}'.format(name, names_text(
        [other if other_state == state else '{} ({})'.format(other, other_state) for other, other_state in others]))
