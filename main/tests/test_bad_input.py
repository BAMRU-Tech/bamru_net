"""The site answers every request without a server error, however bad the input.

The sweep reads the routes and the methods they answer from the URLconf and the API's router, so it covers a new
route as soon as someone adds it. An officer who has every role sends each route every kind of bad input below, once
for each method. When the site refuses the officer, the member who owns the records sends the request again. The
sweep sends a request that saves only where the write table has a row for it, and it never calls the routes on the
paging path or those that queue a task."""
import re
import tempfile
from unittest import mock

from django.core import mail
from django.db import transaction
from django.http import QueryDict
from django.test import TestCase, override_settings
from django.urls import Resolver404, get_resolver, resolve
from django_q.models import OrmQ
from model_mommy import mommy
from rest_framework.test import APIClient

from main.models import Member, MemberStatusType, Role
from main.tests.test_url_sweep import path_of, routes_in, written_as_a_path
from main.tests.test_write_table import LEFT_OUT, WHO_MAY_SAVE, make_records_of, routes_that_save, row_for

# THE KINDS OF BAD INPUT, each with the name KNOWN_FAULTS gives it.
NOTHING = 'no query string and an empty body'
# The sweep puts a bad id in a placeholder, where the route's pattern lets it through: '<pk> unknown'.
BAD_IDS = {'unknown': 987654321, 'not a number': 'junk', 'too large': 10 ** 25}
# The sweep puts a junk value in each query parameter the view reads: '?year junk'.
JUNK_QUERY_VALUES = {'junk': 'junk', 'too large': 10 ** 25}
# The sweep sends a wrong type in place of a record: as the whole body of an API request ('body a list'), in every
# field at once ('every field a string'), and in each field alone ('member a list'), using PATCH, which can change one
# field.
WRONG_TYPES = {'a string': 'junk', 'a list': ['junk']}

# KNOWN FAULTS: the requests that get a server error today. The sweep holds each one back until someone fixes the
# fault, and the fix removes the row. Each row gives a route (a row for the API also covers the route of one record),
# the methods, the bad inputs, and the reason.
KNOWN_FAULTS = (
    ('event/participant/add/<int:period>/', 'GET', ('<period> unknown', '<period> too large'),
     'takes the first of the periods found, and there is none'),
    ('member/<int:pk>/edit', 'GET POST', ('<pk> unknown', '<pk> too large'),
     'the view does not catch Member.DoesNotExist'),
    ('member/<int:pk>/availability/', 'GET', ('<pk> unknown', '<pk> too large'),
     'the view does not catch Member.DoesNotExist'),
    ('member/<int:pk>/certs/', 'GET', ('<pk> unknown', '<pk> too large'),
     'draws the page for no member, and its link to add a cert has no id to go to'),
    ('member/add/', 'POST', ('every field a string', 'every field a list'),
     'the form does not refuse a phone number it cannot read'),
    ('availability/', 'GET', ('?year too large', '?month too large', '?day too large'),
     'the view does not refuse a year, month, and day that do not make a date'),
    ('availability/', 'GET', ('?days junk',),
     'the view does not refuse a number of days that is not a number'),
    ('member/<int:member>/certs/new/', 'GET POST PUT', (NOTHING, '<member> unknown', '<member> too large'),
     'without ?type= naming a cert type, the view does not catch CertType.DoesNotExist'),
    ('certs/new2/', 'GET POST PUT', (NOTHING,),
     'without ?type= naming a cert type, the view does not catch CertType.DoesNotExist'),
    ('reports/roster/BAMRU-<str:roster_type>', 'GET',
     ('<roster_type> unknown', '<roster_type> not a number', '<roster_type> too large'),
     'the view does not refuse a roster request with no file type on the end, such as .html'),
    ('reports/activity-<str:activity_type>/', 'GET', ('?start too large', '?end too large'),
     'the view does not catch a date too large to read'),
    ('reports/cert/expire/', 'GET', ('?start too large', '?end too large'),
     'the view does not catch a date too large to read'),
    ('api/periods/', 'POST', (NOTHING,),
     'the API accepts a period without its event, which the database then refuses'),
    ('api/patrols/', 'PATCH', ('member a string', 'member a list'),
     'the API does not refuse, as a bad request, a member who is not an object with an id'),
    ('api/member_availability/', 'POST', (NOTHING, 'every field a string', 'every field a list'),
     'adds a member with no name, then fails to show them'),
    ('api/member_availability/', 'GET',
     ('?date_range_start junk', '?date_range_start too large', '?date_range_end junk', '?date_range_end too large'),
     'the API does not refuse a date it cannot read as a bad request'),
    ('api/files/', 'POST', (NOTHING,),
     'the API does not refuse a file entry with no file as a bad request'),
    ('api/files/<pk>/download/', 'GET',
     (NOTHING, '?ordering junk', '?ordering too large', '?search junk', '?search too large'),
     "the API does not answer with a 404 for a file that storage lacks, as it lacks the fixtures'"),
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


class BadInputSweep:
    """The sweep itself, for a test case that gives it the users to send as (officer_then_member), the values that
    fill a route's placeholders (values), and the rows that hold requests back (known_faults, never_answered)."""
    known_faults = never_answered = ()

    def values_for(self, route):
        """The values that fill the route's placeholders."""
        return self.values

    def setUp(self):
        self.clients = []
        for user in self.officer_then_member:
            client = APIClient(raise_request_exception=False)
            client.force_login(user)
            self.clients.append(client)
        self.push = self.enterContext(mock.patch('main.lib.push.send_push_message'))
        # The test stores a request's file in a folder of its own, and removes the folder afterwards.
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(mock.patch('django.core.handlers.wsgi.QueryDict', NamesRead))
        # The kinds of bad input the sweep sent, and the bad inputs that a row of KNOWN_FAULTS or NEVER_ANSWERED held
        # back.
        self.kinds_sent, self.held_back = set(), set()

    def check_nothing_went_out(self, route):
        self.assertEqual(mail.outbox, [])
        self.assertFalse(OrmQ.objects.exists())
        self.push.assert_not_called()

    def send(self, route, method, bad_input, path, body=None):
        """Send the request as the officer and, if the site refuses the officer, as the member, and check that the
        answer is not a server error. Skip a request that NEVER_ANSWERED or KNOWN_FAULTS names."""
        row = (row_naming(self.never_answered, route, method, bad_input)
               or row_naming(self.known_faults, route, method, bad_input))
        if row:
            self.held_back.add((row[0], bad_input))
            return None
        self.kinds_sent.add(kind_of(bad_input))
        with self.subTest(route=route, method=method, bad_input=bad_input):
            for client in self.clients:
                request = getattr(client, method.lower())
                # The request runs in a transaction of its own. Without one, a request the database refuses would stop
                # the checks below from reading.
                with transaction.atomic():
                    with transaction.atomic():
                        if body is None:
                            response = request(path)
                        else:
                            response = request(path, body, format='json' if route.startswith('api/') else 'multipart')
                    self.check_nothing_went_out(route)
                    # Undo the request, so the next one starts from the same records.
                    transaction.set_rollback(True)
                if response.status_code != 403:
                    break
            self.assertLess(response.status_code, 500,
                            'A server error. Fix it, or give it a row in KNOWN_FAULTS with the reason.')
        return response

    def sweep(self, routes):
        """Send every kind of bad input to each route, once for each of its methods."""
        for route, methods in routes:
            def path_with(**bad_ids):
                return path_of(route, {**self.values_for(route), **bad_ids})

            path = path_with()
            NamesRead.names.clear()
            answers = {method: self.send(route, method, NOTHING, path) for method in methods}

            for placeholder in re.findall(r'<(?:\w+:)?(\w+)>', route):
                for kind, bad_id in BAD_IDS.items():
                    bad_path = path_with(**{placeholder: bad_id})
                    # Django answers a path the pattern refuses with a 404 before any view runs. A path that leads to
                    # another route belongs to that route's sweep.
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
                page = answers['GET'].content.decode() if answers.get('GET') else ''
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
        # A row that holds nothing back names a request the sweep does not make: someone mistyped it, or it is out of
        # date.
        named = {(row[0], bad_input) for row in self.known_faults + self.never_answered for bad_input in row[2]}
        self.assertEqual(named - self.held_back, set())


class BadInputTestCase(BadInputSweep, TestCase):
    known_faults, never_answered = KNOWN_FAULTS, NEVER_ANSWERED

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

        make_records_of(member)
        # The values that fill a route's placeholders. A route with a placeholder missing from this table fails until
        # someone adds it.
        cls.values = {
            'pk': member.id, 'id': member.id, 'member': member.id, 'cert': member.id, 'period': member.id,
            'name': 'file.txt', 'format': 'original', 'roster_type': 'full.html', 'activity_type': 'summary',
        }

    def test_no_request_gets_a_server_error_whatever_it_sends(self):
        self.sweep(routes_and_methods())
