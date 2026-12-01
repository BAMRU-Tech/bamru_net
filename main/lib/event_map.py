"""The event map's figures: every event of the four types, where it was, who led it and who logged time on
it, for the page's script to filter and draw.

An event is where its coordinates (its Lat/Lon) say; without them it has no location yet, or was held online.
The page's script can also draw an event that has only an area, roughly where it was, as a blurred mark:
nothing gives events areas yet (see prepareEvents in js/event-map-logic.js). Tests and
demonstrations are left out by their titles, as on the activity reports. Operations that never ran and
cancelled trainings stay in: nobody logged time on them, so the page shows them only when asked for events
with none logged; and so do operations only the AHC logged time on, shown only when asked for too."""
import re
from collections import defaultdict

from django.db.models import BooleanField, ExpressionWrapper
from django.utils import timezone

from main.lib.counting import ANY_TIME, EARLIEST, EVENT_TYPES, IN_FIELD, LATEST, TYPES
from main.lib.report_settings import report_settings
from main.models import Event, EventTag, EventTagsAvailable, Member, Participant

# An event held online, by either of its locations. "Remote" counts only as the whole location: within one, it
# may be the backcountry.
ONLINE = re.compile(r'\b(online|zoom|virtual|webinar|google meet|meet\.google|microsoft teams|teams\.microsoft|webex|teleconference|'
                    r'conference call)\b|^\W*remote\W*$', re.I)
# The types on the map, in its key and its filter, top to bottom.
MAP_ORDER = ('operation', 'training', 'community', 'meeting')


def events():
    """The events the map shows, as a queryset of Event: the four types, but for tests and demonstrations."""
    return (Event.objects.filter(type__in=TYPES, start_at__gte=EARLIEST, start_at__lte=LATEST)
            .exclude(title__iregex=report_settings().TEST_TITLE))


def _entries(shown):
    """For each event, the members who logged time on it other than as AHC, those whose only time on it was
    as AHC, and those listed on it with none: three {event id: {member ids}}. The AHC counts only on
    operations, as on the activity reports (IN_FIELD)."""
    logged, ahc, listed = defaultdict(set), defaultdict(set), defaultdict(set)
    rows = (Participant.objects.filter(period__event__in=shown)
            .annotate(timed=ExpressionWrapper(ANY_TIME, output_field=BooleanField()),
                      in_field=ExpressionWrapper(IN_FIELD, output_field=BooleanField()))
            .values_list('period__event_id', 'member_id', 'timed', 'in_field'))
    for event_id, member_id, timed, in_field in rows:
        (logged if timed and in_field else ahc if timed else listed)[event_id].add(member_id)
    for event_id in set(ahc) | set(listed):
        ahc[event_id] -= logged[event_id]
        listed[event_id] -= logged[event_id] | ahc[event_id]
    return logged, ahc, listed


def _kind(current, guest):
    """Whom Include picks a member among, by their status: 'member' on the roster now, 'guest', or 'alum'."""
    return 'member' if current else 'guest' if guest else 'alum'


def map_figures():
    """What the page's script reads: {'events': [...], 'members': [[id, name, kind]], 'types':
    [[key, label, label for one]], 'tags': [name]}, the types in MAP_ORDER and the tags in the order an admin
    keeps them. An event's leaders and location are its text, '' for none, and its tags their names in that
    order. An event's times are, for each kind of person (member, alum, guest) listed on it: 'logged' when one
    of that kind logged time on it other than as AHC; 'ahc' when only as AHC; otherwise 'none'. The
    members are everyone listed on any, each of kind 'member' (on the roster now), 'alum' or 'guest', but
    never a no-contact one, whose name the reports never show; each event names only
    them."""
    shown = events()
    logged, ahc, listed = _entries(shown)
    went = set().union(*logged.values(), *ahc.values(), *listed.values())
    people = list(Member.objects.filter(id__in=went).order_by('last_name', 'first_name').values_list(
        'id', 'first_name', 'last_name', 'status__is_current', 'status__is_guest', 'status__is_no_contact'))
    kind_of = {member_id: _kind(current, guest) for member_id, _, _, current, guest, _ in people}
    members = [[member_id, f'{first} {last}', kind_of[member_id]] for member_id, first, last, _, _, unnamed in people
               if not unnamed]
    pickable = {member_id for member_id, _, _ in members}
    rows = list(shown.order_by('-start_at').values_list('id', 'type', 'title', 'leaders', 'location',
                                                        'location_private', 'lat', 'lon', 'start_at'))
    tags = defaultdict(list)
    for event_id, name in (EventTag.objects.filter(event__in=shown).order_by('tag__position', 'tag__name')
                           .values_list('event_id', 'tag__name')):
        tags[event_id].append(name)
    figures = []
    for event_id, event_type, title, leaders, location, private, lat, lon, start_at in rows:
        coordinates = Event(lat=lat, lon=lon).point
        if coordinates:
            where = {'coordinates': [round(coordinates[0], 6), round(coordinates[1], 6)]}     # lat, lon
        else:
            where = {'online': True} if ONLINE.search(location or '') or ONLINE.search(private or '') else {}
        logged_by, ahc_by, listed_by = ({kind_of[i] for i in ids[event_id]} for ids in (logged, ahc, listed))
        times = {kind: 'logged' if kind in logged_by else 'ahc' if kind in ahc_by else 'none'
                 for kind in logged_by | ahc_by | listed_by}
        figures.append(dict(where, id=event_id, type=event_type, tags=tags[event_id], title=title, leaders=leaders or '',
                            location=location or '', date=timezone.localtime(start_at).date().isoformat(), times=times,
                            members=sorted(logged[event_id] & pickable), ahc=sorted(ahc[event_id] & pickable),
                            listed=sorted(listed[event_id] & pickable)))
    one, labels = dict(Event.TYPES), dict(EVENT_TYPES)
    return {'events': figures,
            'members': members,
            'types': [[key, labels[key], one[key]] for key in MAP_ORDER],
            'tags': list(EventTagsAvailable.objects.values_list('name', flat=True))}
