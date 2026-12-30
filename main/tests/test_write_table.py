"""Who gets past the permission check of every route that saves, for every kind of user.

The tests read the routes and the methods they answer from the URLconf and the API's router, so a new route needs a
row in WHO_MAY_SAVE, or a place in LEFT_OUT, before the tests pass. Each request has an empty body: a form shown
again or a 400 for the missing fields counts as allowed, as the check has let the user through. So a row says who
gets past the check, and the tests of each page and of the API say what a save may then change. The tests never send
a request that saves to the routes on the paging path or to those that queue a task."""
import tempfile
from unittest import mock

from django.conf import settings
from django.core import mail
from django.db import transaction
from django.test import TestCase, override_settings
from django.urls import URLPattern, get_resolver
from django.utils import timezone
from django_q.models import OrmQ
from model_mommy import mommy
from rest_framework.test import APIClient

from main.models import (AccessCode, Cert, CertSubType, DataFile, Event, EventNotificationsAvailable, Member,
                         MemberPhoto, MemberStatusType, OperationTypesAvailable, Patrol, Period,
                         RadioChannelsAvailable, Role, Unavailable)
from main.tests.test_url_sweep import path_of, written_as_a_path

# The kinds of user. A member or an alum asks for another member's records, and one with "own records" for theirs.
VISITOR, ALUM, ALUM_OWN_RECORDS, DESK = 'visitor', 'alum', 'alum, own records', 'desk'
MEMBER, MEMBER_OWN_RECORDS = 'member', 'member, own records'
# The roles main/rules.py gives a permission to. An officer is a member who has one of them.
SEC, OO, RO, DOS = OFFICERS = ('SEC', 'OO', 'RO', 'DOS')

MEMBERS = {MEMBER, MEMBER_OWN_RECORDS, *OFFICERS}
SIGNED_IN = MEMBERS | {ALUM, ALUM_OWN_RECORDS, DESK}
NO_ONE = set()
WRITE_METHODS = 'POST PUT PATCH DELETE'

# A route, the methods, and the kinds of user who get past its permission check. A row of the API is also for the
# route of one record (api/events/<pk>/).
WHO_MAY_SAVE = (
    ('event/add/', 'POST PUT', MEMBERS | {DESK}),
    ('event/<int:pk>/edit/', 'POST PUT', MEMBERS | {DESK}),
    ('event/<int:pk>/period/add/', WRITE_METHODS, MEMBERS | {DESK}),
    # Reads the event form's Lat/Lon box and saves nothing.
    ('event/lat_lon/', 'POST', SIGNED_IN),
    ('member/<int:pk>/edit', 'POST', {MEMBER_OWN_RECORDS, SEC, OO, RO}),
    ('member/add/', 'POST PUT', {RO}),
    ('member/<int:member>/certs/new/', 'POST PUT', MEMBERS),
    ('certs/new2/', 'POST PUT', MEMBERS),
    ('certs/<int:pk>/edit/', 'POST PUT', {MEMBER_OWN_RECORDS, SEC, OO}),
    ('file/upload/', 'POST PUT', MEMBERS),
    # Downloads, which answer a POST as they do a GET. Anyone signed in may fetch a cert's file.
    ('file_id/<int:id>/', 'POST', MEMBERS),
    ('file/<path:name>', 'POST', MEMBERS),
    ('files/<path:name>', 'POST', MEMBERS),
    ('photos/<int:id>/<str:format>/', 'POST', MEMBERS),
    ('member/<int:member>/certs/<int:cert>/download/<path:name>', 'POST', SIGNED_IN),
    ('certs/<int:cert>/download/', 'POST', SIGNED_IN),

    ('api/events/', 'POST PUT PATCH', MEMBERS | {DESK}),
    ('api/events/', 'DELETE', MEMBERS),
    ('api/periods/', 'POST PUT PATCH', MEMBERS | {DESK}),
    ('api/periods/', 'DELETE', MEMBERS),
    ('api/members/', 'POST', {RO}),
    ('api/members/', 'PUT PATCH', {SEC, OO, RO}),
    ('api/members/', 'DELETE', NO_ONE),
    # Two more views of the members, which save as api/members/ does.
    ('api/member_certs/', 'POST', {RO}),
    ('api/member_certs/', 'PUT PATCH', {SEC, OO, RO}),
    ('api/member_certs/', 'DELETE', NO_ONE),
    ('api/member_availability/', 'POST', {RO}),
    ('api/member_availability/', 'PUT PATCH', {SEC, OO, RO}),
    ('api/member_availability/', 'DELETE', NO_ONE),
    ('api/certs/', 'POST', MEMBERS),
    ('api/certs/', 'PUT PATCH DELETE', {MEMBER_OWN_RECORDS, SEC, OO}),
    ('api/availability/', 'POST', MEMBERS),
    ('api/availability/', 'PUT PATCH DELETE', {MEMBER_OWN_RECORDS}),
    ('api/patrols/', 'POST', MEMBERS),
    ('api/patrols/', 'PUT PATCH DELETE', {MEMBER_OWN_RECORDS}),
    ('api/photos/', 'POST', MEMBERS),
    ('api/photos/', 'PUT PATCH DELETE', {MEMBER_OWN_RECORDS}),
    ('api/files/', 'POST', MEMBERS),
    ('api/files/', 'PUT PATCH DELETE', NO_ONE),
    ('api/access_codes/', WRITE_METHODS, MEMBERS),
    ('api/member_status_types/', WRITE_METHODS, NO_ONE),
    ('api/event_notifications/', WRITE_METHODS, NO_ONE),
    ('api/radio_channels/', WRITE_METHODS, NO_ONE),
    ('api/operation_types/', WRITE_METHODS, NO_ONE),
)

ALLOWED, REFUSED, SERVER_ERROR = 'allowed', 'refused', 'server error'

# KNOWN FAULTS: where the site does not do today what WHO_MAY_SAVE says. The tests hold these requests back until
# someone fixes the fault, and the fix removes the row. Each row gives a route as WHO_MAY_SAVE names it, the methods,
# the kinds of user, what they get today, and the reason.
KNOWN_FAULTS = (
    ('member/<int:member>/certs/new/', 'POST PUT', MEMBERS, SERVER_ERROR,
     'without ?type= naming a cert type, the view does not catch CertType.DoesNotExist'),
    ('certs/new2/', 'POST PUT', MEMBERS, SERVER_ERROR,
     'without ?type= naming a cert type, the view does not catch CertType.DoesNotExist'),
    ('api/periods/', 'POST', MEMBERS | {DESK}, SERVER_ERROR,
     'the API accepts a period without its event, which the database then refuses'),
    ('api/files/', 'POST', MEMBERS, SERVER_ERROR,
     'the API does not refuse a file entry with no file as a bad request'),
    ('api/member_availability/', 'POST', {RO}, SERVER_ERROR,
     'adds a member with no name, then fails to show them'),
    ('certs/<int:pk>/edit/', 'POST PUT', {ALUM_OWN_RECORDS}, ALLOWED,
     'a former member edits their own certs, which they may not see'),
    ('api/certs/', 'PUT PATCH DELETE', {ALUM_OWN_RECORDS}, ALLOWED,
     'a former member changes and deletes their own certs, which they may not see'),
    ('api/availability/', 'PUT PATCH DELETE', {ALUM_OWN_RECORDS}, ALLOWED,
     'a former member changes and deletes their own days away, which they may not see'),
    ('api/patrols/', 'PUT PATCH DELETE', {ALUM_OWN_RECORDS}, ALLOWED,
     'a former member changes and deletes their own patrols, which they may not see'),
    ('api/photos/', 'PUT PATCH DELETE', {ALUM_OWN_RECORDS}, ALLOWED,
     'a former member changes and deletes their own photos, which they may not see'),
    ('api/photos/', 'POST', {ALUM, ALUM_OWN_RECORDS, DESK}, ALLOWED,
     'anyone signed in, member or not, gets past the check to add a photo'),
)

# Routes the tests never send a request that saves, by how they start. The tests leave out a new route under one of
# these too, which is the safe side for the paging path. The tests look a route up in WHO_MAY_SAVE first.
LEFT_OUT = (
    # The paging path: pages and the replies to them, callouts and the desk, the DO schedule, the phones to push to.
    # These have a table of their own (test_paging_access), whose tests also check that no request pages anyone.
    'message/',
    'event/<int:event_id>/messages/',
    'action/',
    'unauth_rsvp/',
    'webhooks/',
    'remote/',
    'desk/',
    'do/',
    'do_ahc_status/',
    'api/messages/',
    'api/inbound_sms/',
    'api/callouts/',
    'api/callout_responses/',
    'api/do/',
    'api/devices/',
    # Saving a log entry calls the outgoing webhooks.
    'api/announcement/log/',
    # Queues a task: an AHC tick one that changes the DO group.
    'api/participants/',
    # Signing in and out and passwords, which no permission rule covers. A password reset sends an email.
    'accounts/',
    'api-auth/',
    'api-token-auth/',
    # The event page's lookups, which answer GET alone: a GET may store what outside services answered for the
    # event's point, and never anything a member sends.
    'event/<int:pk>/forecast/',
    'event/<int:pk>/county/',
    'event/<int:pk>/elevation/',
    # Other packages' routes, with rules of their own.
    'admin/',
    'openid/',
    'social/',
)


# The tests also leave out this route alone, and nothing under it: the event page, whose buttons queue a task that
# writes a Google document.
EVENT_PAGE = 'event/<int:pk>/'


def left_out(route):
    return route.startswith(LEFT_OUT) or route == EVENT_PAGE


def routes_that_save(patterns, prefix=''):
    """Each route that answers a method other than GET, with those methods: ('api/events/<pk>/', ['PUT', 'PATCH',
    'DELETE']). A route is written as path() writes it, also where the URLconf has a regular expression."""
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if not isinstance(pattern, URLPattern):
            yield from routes_that_save(pattern.url_patterns, route)
            continue
        # The API answers each of its routes again with a format on the end (events.json).
        if r'\.(?P<format>' in route:
            continue
        view = pattern.callback
        if hasattr(view, 'actions'):
            answered = view.actions
        elif hasattr(view, 'view_class'):
            answered = [name for name in view.view_class.http_method_names if hasattr(view.view_class, name)]
        else:
            # A view that is a function answers any method.
            answered = ['post']
        methods = [method for method in WRITE_METHODS.split() if method.lower() in answered]
        if methods:
            yield written_as_a_path(route), methods


def make_records_of(owner):
    """One record of each kind a route can name, each with its owner's id, so <pk> in any route finds its record."""
    # A training: saving an operation is a callout.
    event = mommy.make(Event, id=owner.id, type='training')
    mommy.make(Period, id=owner.id, event=event, position=2)
    mommy.make(Cert, id=owner.id, member=owner, subtype=mommy.make(CertSubType), cert_file='cert.pdf')
    mommy.make(Patrol, id=owner.id, member=owner, start_at=timezone.now())
    mommy.make(Unavailable, id=owner.id, member=owner)
    mommy.make(MemberPhoto, id=owner.id, member=owner, file='photo.jpg')
    mommy.make(DataFile, id=owner.id, member=owner, file='file.txt', name='file.txt')
    for model in (AccessCode, MemberStatusType, EventNotificationsAvailable, RadioChannelsAvailable,
                  OperationTypesAvailable):
        mommy.make(model, id=owner.id)


def row_for(table, route, method):
    return next((row for row in table if route in (row[0], row[0] + '<pk>/') and method in row[1].split()), None)


def outcome_of(response):
    if response.status_code >= 500:
        return SERVER_ERROR
    # The API answers 404 to someone who may not even see the record.
    if response.status_code in (401, 403, 404):
        return REFUSED
    if response.status_code == 302 and response.url.startswith(settings.LOGIN_URL):
        return REFUSED
    return ALLOWED


def make_users():
    """Each kind of user, as {kind: (who they are, whose records they ask for)}, and the two owners of records: a
    member and a former member. The owners' ids are far above those of the records that the requests add."""
    def member(status, **fields):
        return mommy.make(Member, status=MemberStatusType.objects.get(short=status), **fields)

    owning_member, owning_alum = member('TM', id=800001), member('MA', id=800002)
    desk = mommy.make(Member, status=mommy.make(MemberStatusType, short='DESK', is_current=False,
                                                is_available=False))
    users = {
        VISITOR: (None, owning_member),
        ALUM: (member('MA'), owning_member),
        ALUM_OWN_RECORDS: (owning_alum, owning_alum),
        DESK: (desk, owning_member),
        MEMBER: (member('TM'), owning_member),
        MEMBER_OWN_RECORDS: (owning_member, owning_member),
    }
    for role in OFFICERS:
        officer = member('TM')
        mommy.make(Role, member=officer, role=role)
        users[role] = (officer, owning_member)
    return users, owning_member, owning_alum


class WriteTableTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.users, owning_member, owning_alum = make_users()
        # Every record has its owner's id, so <pk> in any route finds its record.
        for owner in (owning_member, owning_alum):
            make_records_of(owner)

    def setUp(self):
        self.push = self.enterContext(mock.patch('main.lib.push.send_push_message'))
        # The test stores a request's file in a folder of its own, and removes the folder afterwards.
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(tempfile.TemporaryDirectory())))

    def test_every_route_that_saves_has_a_row_or_is_left_out(self):
        missing = [(route, method)
                   for route, methods in routes_that_save(get_resolver().url_patterns) for method in methods
                   if not row_for(WHO_MAY_SAVE, route, method) and not left_out(route)]
        self.assertEqual(missing, [], 'Give each a row in WHO_MAY_SAVE, or a place in LEFT_OUT with the reason.')

    def test_every_row_names_a_route_that_saves(self):
        # A row that names no route checks nothing, and a known fault that names none hides nothing.
        answered = {(route, method) for route, methods in routes_that_save(get_resolver().url_patterns)
                    for method in methods}
        for table in (WHO_MAY_SAVE, KNOWN_FAULTS):
            unused = [(row[0], method) for row in table for method in row[1].split()
                      if not any(row_for([row], route, method) for route, answers in answered if answers == method)]
            self.assertEqual(unused, [])

    def test_each_kind_of_user_saves_only_where_the_table_says(self):
        for kind, (user, owner) in self.users.items():
            client = APIClient(raise_request_exception=False)
            if user:
                client.force_login(user)
            # The values that fill a route's placeholders. A route with a placeholder missing from this table fails
            # until someone adds it.
            values = {'pk': owner.id, 'id': owner.id, 'member': owner.id, 'cert': owner.id, 'name': 'file.txt',
                      'format': 'original'}
            for route, methods in routes_that_save(get_resolver().url_patterns):
                for method in methods:
                    row = row_for(WHO_MAY_SAVE, route, method)
                    if not row:
                        continue
                    fault = row_for(KNOWN_FAULTS, route, method)
                    if fault and kind in fault[2]:
                        continue
                    expected = ALLOWED if kind in row[2] else REFUSED
                    path = path_of(route, values)
                    with self.subTest(route=route, method=method, kind=kind), transaction.atomic():
                        # The request runs in a transaction of its own. Without one, a request the database refuses
                        # would stop the checks below from reading.
                        with transaction.atomic():
                            response = getattr(client, method.lower())(path)
                        self.assertEqual(outcome_of(response), expected, 'status {}'.format(response.status_code))
                        self.assertEqual(mail.outbox, [])
                        self.assertFalse(OrmQ.objects.exists())
                        self.push.assert_not_called()
                        # Undo the request, so the next one starts from the same records.
                        transaction.set_rollback(True)
