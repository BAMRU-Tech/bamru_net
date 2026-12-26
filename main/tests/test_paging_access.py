"""Who may open and who may save each route on the paging path, for every kind of user: pages and their lists,
callouts and the desk, the DO schedule, and the phones to push to.

The tests of who may save elsewhere (test_write_table) leave these routes out. The tests here read the routes from
the URLconf, so a new route under PAGING_PATH needs a row in WHO_MAY before the tests pass. Each request that saves
has an empty body: a form shown again or a 400 for the missing fields counts as allowed, as the check has let the
user through. So no request here sends a page, and each test checks that none did. What a page sends, and what the
replies and receipts change, have tests of their own (test_page_send, test_page_replies)."""
from django.core import mail
from django.db import transaction
from django.test import TestCase
from django.urls import URLPattern, get_resolver
from django.utils import timezone
from fcm_django.models import FCMDevice
from rest_framework.test import APIClient

from main.models import (CalloutLog, CalloutResponse, CalloutResponseOption, Distribution, DoAvailable, Event,
                         InboundSms, Message, Participant)
from main.tests import test_write_table
from main.tests.paging import PagingTestMixin
from main.tests.test_url_sweep import path_of, written_as_a_path
from main.tests.test_write_table import (ALLOWED, ALUM_OWN_RECORDS, DESK, DOS, MEMBER_OWN_RECORDS, MEMBERS, NO_ONE,
                                         REFUSED, SIGNED_IN, make_users, outcome_of, routes_that_save)

# How the routes on the paging path start.
PAGING_PATH = (
    'message/', 'event/<int:event_id>/messages/', 'action/', 'unauth_rsvp/', 'webhooks/', 'remote/', 'desk/', 'do/',
    'do_ahc_status/', 'api/messages/', 'api/inbound_sms/', 'api/callouts/', 'api/callout_responses/', 'api/do/',
    'api/devices/', 'api/announcement/log/', 'api/participants/',
)

# These answer without a sign-in: a link in an email, Twilio, Mailgun, and the county's dispatch system. Each proves
# itself with a token, a signature, or a key, which test_page_replies, test_page_libraries, and test_remote check.
NO_SIGN_IN = ('unauth_rsvp/', 'webhooks/', 'remote/')

OWNER = {ALUM_OWN_RECORDS, MEMBER_OWN_RECORDS}
MEMBERS_AND_DESK = MEMBERS | {DESK}
SAVES = 'POST PUT PATCH DELETE'

# A route, the methods, and the kinds of user who get past its permission check.
WHO_MAY = (
    # Pages: only members write, send, and read them.
    ('message/', 'GET', MEMBERS),
    ('message/<int:pk>/', 'GET', MEMBERS),
    ('message/<int:pk>/repage/', 'GET', MEMBERS),
    ('message/inbox/<int:member_id>/', 'GET', MEMBERS),
    ('message/add/', 'GET', MEMBERS),
    ('message/test/', 'GET', MEMBERS),
    ('message/inbound/', 'GET', MEMBERS),
    ('event/<int:event_id>/messages/', 'GET', MEMBERS),
    ('api/messages/', 'GET POST', MEMBERS),
    ('api/messages/<pk>/', 'GET', MEMBERS),
    # No one changes or deletes a page once it is stored.
    ('api/messages/<pk>/', 'PUT PATCH DELETE', NO_ONE),
    ('api/inbound_sms/', 'GET', MEMBERS),
    ('api/inbound_sms/<pk>/', 'GET', MEMBERS),
    # Only Twilio's webhook stores a text that came in.
    ('api/inbound_sms/', 'POST', NO_ONE),
    ('api/inbound_sms/<pk>/', 'PUT PATCH DELETE', NO_ONE),

    # Callouts: members and the desk start and update them, and only members delete one.
    ('desk/callout/', 'GET', MEMBERS_AND_DESK),
    ('desk/callout/add', 'GET POST PUT', MEMBERS_AND_DESK),
    ('desk/callout/<int:pk>/', 'GET', MEMBERS_AND_DESK),
    ('desk/callout/<int:pk>/edit/', 'GET POST PUT', MEMBERS_AND_DESK),
    ('api/callouts/', 'GET POST', MEMBERS_AND_DESK),
    ('api/callouts/<pk>/', 'GET PUT PATCH', MEMBERS_AND_DESK),
    ('api/callouts/<pk>/', 'DELETE', MEMBERS),
    ('api/callouts/<parent_lookup_event>/log/', 'GET POST', MEMBERS_AND_DESK),
    ('api/callouts/<parent_lookup_event>/log/<pk>/', 'GET', MEMBERS_AND_DESK),
    # No one changes or deletes a log entry.
    ('api/callouts/<parent_lookup_event>/log/<pk>/', 'PUT PATCH DELETE', NO_ONE),
    ('api/announcement/log/', 'GET POST', MEMBERS),
    ('api/announcement/log/<pk>/', 'GET', MEMBERS),
    ('api/announcement/log/<pk>/', 'PUT PATCH DELETE', NO_ONE),
    # The answers a member can give to a callout, which anyone signed in may read and no one changes here.
    ('api/callout_responses/', 'GET', SIGNED_IN),
    ('api/callout_responses/<pk>/', 'GET', SIGNED_IN),
    ('api/callout_responses/', 'POST', NO_ONE),
    ('api/callout_responses/<pk>/', 'PUT PATCH DELETE', NO_ONE),
    # Who is on an event. Ticking AHC on a recent event makes that member the DO (test_ahc_do).
    ('api/participants/', 'GET POST', MEMBERS_AND_DESK),
    ('api/participants/<pk>/', 'GET PUT PATCH', MEMBERS_AND_DESK),
    ('api/participants/<pk>/', 'DELETE', MEMBERS),

    # The DO: members read the schedule and give their own weeks, and the DO scheduler changes anyone's.
    ('do/schedule/', 'GET', MEMBERS),
    ('do/availability/<int:pk>', 'GET', MEMBERS),
    ('do/my_availability/', 'GET', MEMBERS),
    ('action/become_do/', 'GET', MEMBERS),
    # Any member may take someone off the DO list from this page.
    ('do_ahc_status/', 'GET POST', MEMBERS),
    ('api/do/', 'GET POST', MEMBERS),
    ('api/do/<pk>/', 'GET', MEMBERS),
    ('api/do/<pk>/', 'DELETE', NO_ONE),

    # The phones the app registers for push messages: anyone signed in adds theirs, and only its owner sees or
    # changes one. The package fcm_django sets these rules.
    ('api/devices/', 'GET POST', SIGNED_IN),
    ('api/devices/<registration_id>/', 'GET PUT PATCH DELETE', OWNER),
)

# KNOWN FAULTS: where the site does not do today what the row says it should. The tests hold these requests back
# until someone fixes the fault, and the fix moves the row up into WHO_MAY. Each row gives a route, the methods, the
# kinds of user who should get past the check, and what happens today.
KNOWN_FAULTS = (
    ('do/plan/', 'GET', MEMBERS,
     'the page asks for main.change_doavailable without naming a record, which the rules give anyone signed in, so '
     'a former member and the desk open it'),
    ('api/do/<pk>/', 'PUT PATCH', {MEMBER_OWN_RECORDS, DOS},
     'a former member also changes their own DO weeks, as the rule asks only who owns the record'),
    ('api/callouts/<pk>/respond/', 'POST', MEMBERS_AND_DESK,
     'an answer with no "response" in it gives a server error, where a 400 would say what is missing'),
)

# A route that needs a query string to show its page.
QUERY = {
    # Without ?page_format= the Page form gives a server error (issue #727).
    'message/add/': '?page_format=info',
}


def methods_answered(patterns, prefix=''):
    """Each route with the methods it answers, GET among them: ('api/do/<pk>/', ['GET', 'PUT', 'PATCH', 'DELETE'])."""
    saves = dict(routes_that_save(patterns))

    def answers_get(pattern):
        view = pattern.callback
        if hasattr(view, 'actions'):
            return 'get' in view.actions
        if hasattr(view, 'view_class'):
            return hasattr(view.view_class, 'get')
        return True  # A view that is a function answers any method.

    def walk(patterns, prefix):
        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if not isinstance(pattern, URLPattern):
                yield from walk(pattern.url_patterns, route)
            # The API answers each of its routes again with a format on the end (messages.json).
            elif r'\.(?P<format>' not in route:
                route = written_as_a_path(route)
                yield route, (['GET'] if answers_get(pattern) else []) + saves.get(route, [])

    return walk(patterns, prefix)


def paging_routes():
    return [(route, methods) for route, methods in methods_answered(get_resolver().url_patterns)
            if route.startswith(PAGING_PATH) and not route.startswith(NO_SIGN_IN)]


def row_for(table, route, method):
    return next((row for row in table if row[0] == route and method in row[1].split()), None)


def make_paging_records_of(owner):
    """One record of each kind a paging route can name, each with its owner's id, and the values that fill the
    routes' placeholders for that owner."""
    event = Event.objects.create(id=owner.id, type='operation', title='Callout', location='Trailhead',
                                 start_at=timezone.now(), finish_at=timezone.now())
    period = event.period_set.get()
    answer = 'Responding {}'.format(owner.id)
    CalloutResponseOption.objects.create(id=owner.id, response=answer, is_attending=True)
    # Saving an answer to a callout also puts the member on the event, and logs the answer.
    CalloutResponse.objects.create(period=period, member=owner, response=answer)
    Participant.objects.filter(period=period, member=owner).update(id=owner.id)
    CalloutLog.objects.filter(event=event).delete()
    CalloutLog.objects.create(id=owner.id, type='message', event=event, member=owner, message='On scene.')
    message = Message.objects.create(id=owner.id, author=owner, text='Callout.', format='page', period=period,
                                     period_format='invite')
    # Queueing a page starts the day in which its answer links work.
    Distribution.objects.create(message=message, member=owner, send_email=True, send_sms=True).queue(None)
    InboundSms.objects.create(id=owner.id, member=owner, body='Yes')
    DoAvailable.objects.create(id=owner.id, member=owner, year=2024, quarter=1, week=1)
    FCMDevice.objects.create(user=owner, registration_id='phone-of-{}'.format(owner.id), type='android')
    return {'pk': owner.id, 'member_id': owner.id, 'event_id': owner.id, 'parent_lookup_event': owner.id,
            'registration_id': 'phone-of-{}'.format(owner.id)}


class PagingAccessTestCase(PagingTestMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.users, owning_member, owning_alum = make_users()
        cls.values = {owner: make_paging_records_of(owner) for owner in (owning_member, owning_alum)}
        # An announcement is a log entry with no callout.
        cls.announcement = CalloutLog.objects.create(type='message', event=None, member=owning_member, message='Hi.')

    def test_the_other_write_tests_leave_the_paging_path_out(self):
        self.assertEqual([start for start in PAGING_PATH if start not in test_write_table.LEFT_OUT], [])

    def test_every_route_on_the_paging_path_has_a_row(self):
        missing = [(route, method) for route, methods in paging_routes() for method in methods
                   if not row_for(WHO_MAY, route, method) and not row_for(KNOWN_FAULTS, route, method)]
        self.assertEqual(missing, [], 'Give each a row in WHO_MAY.')

    def test_every_row_names_a_route_on_the_paging_path(self):
        # A row that names no route checks nothing, and a known fault that names none hides nothing.
        answered = {(route, method) for route, methods in paging_routes() for method in methods}
        unused = [(row[0], method) for row in WHO_MAY + KNOWN_FAULTS for method in row[1].split()
                  if (row[0], method) not in answered]
        self.assertEqual(unused, [])

    def test_each_kind_of_user_opens_and_saves_only_where_the_table_says(self):
        self.push.reset_mock()
        for kind, (user, owner) in self.users.items():
            client = APIClient(raise_request_exception=False)
            if user:
                client.force_login(user)
            for route, methods in paging_routes():
                values = dict(self.values[owner])
                if route == 'api/announcement/log/<pk>/':
                    values['pk'] = self.announcement.id
                path = path_of(route, values) + QUERY.get(route, '')
                for method in methods:
                    row = row_for(WHO_MAY, route, method)
                    if not row:
                        continue
                    expected = ALLOWED if kind in row[2] else REFUSED
                    with self.subTest(route=route, method=method, kind=kind), transaction.atomic():
                        # The request runs in a transaction of its own. Without one, a request the database refuses
                        # would stop the checks below from reading.
                        with transaction.atomic():
                            response = getattr(client, method.lower())(path)
                        self.assertEqual(outcome_of(response), expected, 'status {}'.format(response.status_code))
                        # A request with an empty body pages no one.
                        self.assertEqual((mail.outbox, self.texts(), self.queued_tasks()), ([], [], []))
                        self.push.assert_not_called()
                        # Undo the request, so the next one starts from the same records.
                        transaction.set_rollback(True)
