"""No request gets a server error, however bad its input.

The routes and the methods they answer are read from the URLconf and the API's router, so a new route is swept as
soon as it is added. Each route is sent every kind of bad input below, once for each method, by an officer who has
every role. A request the officer is refused is sent again by the member who owns the records. A request that
saves is sent only where the write table has a row for it, and the routes on the paging path and those that queue
a task are never called."""
import re
import tempfile
from unittest import mock

from django.core import mail
from django.db import transaction
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.urls import Resolver404, get_resolver, resolve
from django.utils import timezone
from django_q.models import OrmQ
from model_mommy import mommy
from rest_framework.test import APIClient

from main.models import (AccessCode, Cert, CertSubType, DataFile, Event, EventNotificationsAvailable, Member,
                         MemberPhoto, MemberStatusType, OperationTypesAvailable, Patrol, Period,
                         RadioChannelsAvailable, Role, Unavailable)
from main.tests.test_url_sweep import routes_in
from main.tests.test_write_table import LEFT_OUT, WHO_MAY_SAVE, routes_that_save, row_for

# THE KINDS OF BAD INPUT, each with the name KNOWN_FAULTS gives it.
NOTHING = 'no query string and an empty body'
# In a placeholder, where the route's pattern lets it through: '<pk> unknown'.
BAD_IDS = {'unknown': 987654321, 'not a number': 'junk', 'too large': 10 ** 25}
# In each query parameter the view reads: '?year junk'.
JUNK_QUERY_VALUES = {'junk': 'junk', 'too large': 10 ** 25}
# In place of a record: as the whole body of a request to the API ('body a list'), in every field at once ('every
# field a string') and, by PATCH, which can change one field, in each field alone ('member a list').
WRONG_TYPES = {'a string': 'junk', 'a list': ['junk']}

# KNOWN FAULTS: the requests that get a server error today. They are not sent until the fault is fixed, and the
# fix removes the row. A route (a row of the API is also for the route of one record), the methods, the bad
# inputs, and why.
KNOWN_FAULTS = (
    ('event/participant/add/<int:period>/', 'GET', ('<period> unknown', '<period> too large'),
     'takes the first of the periods found, and there is none'),
    ('member/<int:pk>/edit', 'GET POST', ('<pk> unknown', '<pk> too large'),
     'Member.DoesNotExist is not caught'),
    ('member/<int:pk>/availability/', 'GET', ('<pk> unknown', '<pk> too large'),
     'Member.DoesNotExist is not caught'),
    ('member/<int:pk>/certs/', 'GET', ('<pk> unknown', '<pk> too large'),
     'draws the page for no member, and its link to add a cert has no id to go to'),
    ('member/add/', 'POST', ('every field a string', 'every field a list'),
     'a phone number that cannot be read is not refused by the form'),
    ('availability/', 'GET', ('?year too large', '?month too large', '?day too large'),
     'a year, month and day that do not make a date are not refused'),
    ('availability/', 'GET', ('?days junk',),
     'a number of days that is not a number is not refused'),
    ('member/<int:member>/certs/new/', 'GET POST PUT', (NOTHING, '<member> unknown', '<member> too large'),
     'without ?type= naming a cert type, CertType.DoesNotExist is not caught'),
    ('certs/new2/', 'GET POST PUT', (NOTHING,),
     'without ?type= naming a cert type, CertType.DoesNotExist is not caught'),
    ('reports/roster/BAMRU-<str:roster_type>', 'GET',
     ('<roster_type> unknown', '<roster_type> not a number', '<roster_type> too large'),
     'a roster asked for without a file type on the end, such as .html, is not refused'),
    ('reports/activity-<str:activity_type>/', 'GET', ('?start too large', '?end too large'),
     'a date too large to read is not caught'),
    ('reports/cert/expire/', 'GET', ('?start too large', '?end too large'),
     'a date too large to read is not caught'),
    ('api/periods/', 'POST', (NOTHING,),
     'a period can be sent without its event, which the database then refuses'),
    ('api/patrols/', 'PATCH', ('member a string', 'member a list'),
     'a member who is not given as an object with an id is not refused as a bad request'),
    ('api/member_availability/', 'POST', (NOTHING, 'every field a string', 'every field a list'),
     'adds a member with no name, then fails to show them'),
    ('api/member_availability/', 'GET',
     ('?date_range_start junk', '?date_range_start too large', '?date_range_end junk', '?date_range_end too large'),
     'a date that cannot be read is not refused as a bad request'),
    ('api/files/', 'POST', (NOTHING,),
     'a file entry sent without a file is not refused as a bad request'),
    ('api/files/<pk>/download/', 'GET',
     (NOTHING, '?ordering junk', '?ordering too large', '?search junk', '?search too large'),
     'a file that storage does not have, as it does not have the fixtures\', is not answered with a 404'),
)

# Requests the sweep does not send, as the site would not answer them. The columns are those of KNOWN_FAULTS.
NEVER_ANSWERED = (
    ('availability/', 'GET', ('?days too large',),
     'builds a list that many days long for each member'),
)



def row_naming(table, route, method, bad_input):
    return next((row for row in table if route in (row[0], row[0] + '<pk>/') and method in row[1].split()
                 and bad_input in row[2]), None)


def kind_of(bad_input):
    """Which of the kinds of bad input at the top of this file a request carries."""
    if bad_input == NOTHING:
        return 'nothing'
    for start, kind in (('<', 'a bad id'), ('?', 'a junk query value'), ('body ', 'a wrong body'),
                        ('every field ', 'every field wrong')):
        if bad_input.startswith(start):
            return kind
    return 'one field wrong'


class NamesRead(QueryDict):
    """A query string that notes the name of each parameter a view asks it for."""
    names = set()

    def __getitem__(self, name):
        self.names.add(name)
        return super().__getitem__(name)

    def __contains__(self, name):
        self.names.add(name)
        return super().__contains__(name)

    def getlist(self, name, default=None):
        self.names.add(name)
        return super().getlist(name, default)


def written_as_a_path(resolver_route):
    """A route as path() writes it, also where the URLconf has a regular expression."""
    return re.sub(r'\(\?P(<\w+>)[^)]*\)', r'\1', resolver_route).replace('^', '').replace('$', '')


def routes_and_methods():
    """Each route with the methods the sweep sends it: ('api/events/<pk>/', ['GET', 'PUT', 'PATCH', 'DELETE'])."""
    patterns = get_resolver().url_patterns
    methods_that_save = dict(routes_that_save(patterns))
    for resolver_route in routes_in(patterns):
        # The API answers each of its routes again with a format on the end (events.json).
        if r'\.(?P<format>' in resolver_route:
            continue
        route = written_as_a_path(resolver_route)
        methods = [method for method in methods_that_save.get(route, []) if row_for(WHO_MAY_SAVE, route, method)]
        if not route.startswith(LEFT_OUT):
            methods.insert(0, 'GET')
        if methods:
            yield route, methods


class BadInputTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        current = MemberStatusType.objects.get(short='TM')
        # The member owns every record, and each record has the member's id, so a placeholder in any route finds
        # its record. The id is far above those of the records that the requests add.
        member = mommy.make(Member, id=800001, status=current)
        officer = mommy.make(Member, status=current)
        for role, _ in Role.TYPES:
            mommy.make(Role, member=officer, role=role)
        cls.officer_then_member = (officer, member)

        # A training: saving an operation is a callout.
        event = mommy.make(Event, id=member.id, type='training')
        mommy.make(Period, id=member.id, event=event, position=2)
        mommy.make(Cert, id=member.id, member=member, subtype=mommy.make(CertSubType), cert_file='cert.pdf')
        mommy.make(Patrol, id=member.id, member=member, start_at=timezone.now())
        mommy.make(Unavailable, id=member.id, member=member)
        mommy.make(MemberPhoto, id=member.id, member=member, file='photo.jpg')
        mommy.make(DataFile, id=member.id, member=member, file='file.txt', name='file.txt')
        for model in (AccessCode, MemberStatusType, EventNotificationsAvailable, RadioChannelsAvailable,
                      OperationTypesAvailable):
            mommy.make(model, id=member.id)
        # What a route's placeholders are filled with. A route with one not named here fails until it is.
        cls.values = {
            'pk': member.id, 'id': member.id, 'member': member.id, 'cert': member.id, 'period': member.id,
            'name': 'file.txt', 'format': 'original', 'roster_type': 'full.html', 'activity_type': 'summary',
        }

    def setUp(self):
        self.clients = []
        for user in self.officer_then_member:
            client = APIClient(raise_request_exception=False)
            client.force_login(user)
            self.clients.append(client)
        self.push = self.enterContext(mock.patch('main.lib.push.send_push_message'))
        # A file a request stores lands in a folder of the test's own, removed afterwards.
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(mock.patch('django.core.handlers.wsgi.QueryDict', NamesRead))
        # The kinds of bad input sent, and the bad inputs that a row of KNOWN_FAULTS or NEVER_ANSWERED held back.
        self.kinds_sent, self.held_back = set(), set()

    def send(self, route, method, bad_input, path, body=None):
        """Send the request as the officer and, if the officer is refused, as the member. The answer is not a
        server error. A request that NEVER_ANSWERED or KNOWN_FAULTS names is not sent."""
        row = row_naming(NEVER_ANSWERED, route, method, bad_input) or row_naming(KNOWN_FAULTS, route, method, bad_input)
        if row:
            self.held_back.add((row[0], bad_input))
            return None
        self.kinds_sent.add(kind_of(bad_input))
        with self.subTest(route=route, method=method, bad_input=bad_input):
            for client in self.clients:
                request = getattr(client, method.lower())
                # The request has a transaction of its own: one the database refuses would otherwise stop the
                # checks below from reading.
                with transaction.atomic():
                    with transaction.atomic():
                        if body is None:
                            response = request(path)
                        else:
                            response = request(path, body, format='json' if route.startswith('api/') else 'multipart')
                    self.assertEqual(mail.outbox, [])
                    self.assertFalse(OrmQ.objects.exists())
                    self.push.assert_not_called()
                    # Undo the request, so the next one starts from the same records.
                    transaction.set_rollback(True)
                if response.status_code != 403:
                    break
            self.assertLess(response.status_code, 500,
                            'A server error. Fix it, or give it a row in KNOWN_FAULTS with the reason.')
        return response

    def test_no_request_gets_a_server_error_whatever_it_sends(self):
        for route, methods in routes_and_methods():
            def path_with(**bad_ids):
                values = {**self.values, **bad_ids}
                return '/' + re.sub(r'<(?:\w+:)?(\w+)>', lambda placeholder: str(values[placeholder[1]]), route)

            path = path_with()
            NamesRead.names.clear()
            answers = {method: self.send(route, method, NOTHING, path) for method in methods}

            for placeholder in re.findall(r'<(?:\w+:)?(\w+)>', route):
                for kind, bad_id in BAD_IDS.items():
                    bad_path = path_with(**{placeholder: bad_id})
                    # A path the pattern refuses is a 404 before any view, and a path that leads to another route
                    # is that route's to sweep, or to leave out.
                    try:
                        if written_as_a_path(resolve(bad_path).route) != route:
                            continue
                    except Resolver404:
                        continue
                    for method in methods:
                        self.send(route, method, '<{}> {}'.format(placeholder, kind), bad_path)

            if 'GET' in methods:
                for name in sorted(NamesRead.names):
                    for kind, junk in JUNK_QUERY_VALUES.items():
                        self.send(route, 'GET', '?{} {}'.format(name, kind), '{}?{}={}'.format(path, name, junk))

            methods_with_a_body = [method for method in methods if method in ('POST', 'PUT', 'PATCH')]
            if not methods_with_a_body:
                continue
            if route.startswith('api/'):
                # The API lists a route's fields to a user who may send them.
                fields = {name for client in self.clients
                          for fields in client.options(path).json().get('actions', {}).values() for name in fields}
            else:
                page = answers['GET'].content.decode() if answers['GET'] else ''
                fields = set(re.findall(r'<(?:input|select|textarea)[^>]* name="([^"]+)"', page))
                fields.discard('csrfmiddlewaretoken')
            for method in methods_with_a_body:
                for kind, wrong in WRONG_TYPES.items():
                    if route.startswith('api/'):
                        self.send(route, method, 'body ' + kind, path, wrong)
                    if fields:
                        self.send(route, method, 'every field ' + kind, path, dict.fromkeys(fields, wrong))
                    if method == 'PATCH':
                        for name in sorted(fields):
                            self.send(route, method, '{} {}'.format(name, kind), path, {name: wrong})

        # The sweep finds what to send by reading the site. If it could no longer find one kind, it would send
        # none of it and still pass.
        self.assertEqual(self.kinds_sent, {'nothing', 'a bad id', 'a junk query value', 'a wrong body',
                                           'every field wrong', 'one field wrong'})
        # A row that holds nothing back names a request the sweep does not make: it is mistyped, or out of date.
        named = {(row[0], bad_input) for row in KNOWN_FAULTS + NEVER_ANSWERED for bad_input in row[2]}
        self.assertEqual(named - self.held_back, set())
