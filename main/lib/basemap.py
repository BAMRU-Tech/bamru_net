"""The base map under the event map's marks, as the EVENT_MAP_TILES setting names it: what the page's script
draws it from (js/event-map-base.js). Nothing else in the map knows which it is, so the setting alone swaps
one for another.

The setting is one address of a service's map images, with {z}, {x} and {y} in it: openstreetmap.org's own,
https://tile.openstreetmap.org/{z}/{x}/{y}.png, another service's, or images the site serves itself. They
are credited as EVENT_MAP_ATTRIBUTION says, by default to OpenStreetMap's contributors. Another kind of base
map, such as map files kept with the site or a service's vector style, is a kind basemap() returns here and
an entry in event-map-base.js's KINDS."""
import re

from django.conf import settings
from django.core import checks

OSM_CREDIT = '<a href="https://www.openstreetmap.org/copyright">© OpenStreetMap contributors</a>'


def basemap():
    """{'kind': 'images', 'url': ..., 'attribution': ...}, or None when the setting is empty or names no base
    map the page can draw."""
    url = settings.EVENT_MAP_TILES
    if set(re.findall(r'\{(.*?)\}', url)) == {'z', 'x', 'y'}:   # no {s} or {r}, which the map cannot fill in
        return {'kind': 'images', 'url': url, 'attribution': settings.EVENT_MAP_ATTRIBUTION or OSM_CREDIT}
    return None


@checks.register()
def check_basemap(app_configs, **kwargs):
    """EVENT_MAP_TILES at start-up: a warning when it is set and names no base map the page can draw. A warning,
    not an error, so that the site still starts; the map shows no base map."""
    if settings.EVENT_MAP_TILES and not basemap():
        return [checks.Warning('EVENT_MAP_TILES is not an address with {z}, {x} and {y} alone: the event map shows no '
                               'base map.', id='main.W002')]
    return []
