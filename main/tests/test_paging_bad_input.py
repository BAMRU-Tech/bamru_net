"""The paging path answers every request without a server error, and pages no one, however bad the input.

The sweep is the one test_bad_input runs for the rest of the site. Here an officer who has every role sends each
route on the paging path every kind of bad input: nothing at all, bad ids, junk in each query parameter, and wrong
types in the body. The routes that need no sign-in get the same."""
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import get_resolver
from model_mommy import mommy

from main.models import CalloutLog, Member, MemberStatusType, Role
from main.tests.paging import SIGNING_KEY, PagingTestMixin
from main.tests.test_bad_input import NOTHING, BadInputSweep
from main.tests.test_paging_access import (NO_SIGN_IN, PAGING_PATH, WHO_MAY, make_paging_records_of,
                                           methods_answered, row_for)
from main.tests.test_paging_access import KNOWN_FAULTS as ACCESS_FAULTS

# KNOWN FAULTS: the requests that get a server error today. The sweep holds each one back until someone fixes the
# fault, and the fix removes the row. Each row gives a route, the methods, the bad inputs, and the reason.
KNOWN_FAULTS = (
    ('do/schedule/', 'GET', ('?year too large',), 'the view does not refuse a year too large to make a date'),
    ('do/plan/', 'GET', ('?year too large',), 'the view does not refuse a year too large to make a date'),
    ('message/<int:pk>/repage/', 'GET', ('<pk> unknown', '<pk> too large'),
     'for a page that does not exist, the view fails while writing its own log line, before it can answer 404'),
    ('message/add/', 'GET', (NOTHING,),
     'the Page form does not refuse a missing or unknown page format (issue #727)'),
    ('message/test/', 'GET', ('?page_format junk', '?page_format too large'),
     'the Page form does not refuse an unknown page format (issue #727)'),
    ('webhooks/sms_callback/', 'GET POST', (NOTHING,),
     'the view does not catch OutboundSms.DoesNotExist for a receipt that names no text the site sent'),
    ('webhooks/sms/', 'GET POST', (NOTHING,),
     'the view does not refuse a request that has no text in it'),
    ('api/callouts/<pk>/respond/', 'POST',
     (NOTHING, '<pk> not a number', 'body a string', 'body a list', 'every field a string', 'every field a list'),
     'the API does not refuse, as a bad request, an answer with no "response" in it or with one that is not text'),
    ('api/callouts/<parent_lookup_event>/log/', 'POST', ('body a string', 'body a list'),
     'the API does not refuse, as a bad request, a body that is not an object'),
    ('api/announcement/log/', 'POST', ('body a string',),
     'the API does not refuse, as a bad request, a body that is not an object'),
)


# The webhooks the site uses. Anymail's URLs also answer for some twenty mail services the site does not use; each
# of those gives a server error to any request, as the site has no settings for it.
WEBHOOKS_USED = ('webhooks/sms/', 'webhooks/sms_callback/', 'webhooks/anymail/mailgun/tracking/')


def routes_and_methods():
    """Each route on the paging path with the methods the sweep sends it. The sweep sends a request that saves only
    where the table of who may save has a row for it, or the route needs no sign-in."""
    for route, methods in methods_answered(get_resolver().url_patterns):
        if not route.startswith(PAGING_PATH) or (route.startswith('webhooks/') and route not in WEBHOOKS_USED):
            continue
        if not route.startswith(NO_SIGN_IN):
            methods = [method for method in methods
                       if row_for(WHO_MAY, route, method) or row_for(ACCESS_FAULTS, route, method)]
        if methods:
            yield route, methods


class PagingBadInputTestCase(PagingTestMixin, BadInputSweep, TestCase):
    known_faults = KNOWN_FAULTS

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
        cls.values = make_paging_records_of(member)
        cls.values |= {'token': member.distribution_set.get().unauth_rsvp_token, 'rsvp': 'yes'}
        # An announcement is a log entry with no callout.
        cls.announcement = CalloutLog.objects.create(type='message', event=None, member=member, message='Hi.')

    def setUp(self):
        super().setUp()
        # Mailgun's webhook needs its signing key to check a request at all.
        self.enterContext(override_settings(ANYMAIL={'WEBHOOK_SECRET': 'hook:made-up',
                                                     'MAILGUN_WEBHOOK_SIGNING_KEY': SIGNING_KEY}))

    def values_for(self, route):
        # The callout's log entry has the member's id, so the announcement has an id of its own.
        if route == 'api/announcement/log/<pk>/':
            return self.values | {'pk': self.announcement.id}
        return self.values

    def check_nothing_went_out(self, route):
        pushed, self.push.call_args_list[:] = list(self.push.call_args_list), []
        # A PATCH that sets one text field of a callout to 'junk' is a change the site accepts, and it tells the
        # team's phones that the callout has changed.
        if route != 'api/callouts/<pk>/':
            self.assertEqual(pushed, [])
        # A text Twilio posts with no page to answer goes on to the DO by email: that is the site working.
        emailed, mail.outbox[:] = list(mail.outbox), []
        if route != 'webhooks/sms/':
            self.assertEqual(emailed, [])
        self.assertEqual((self.texts(), self.queued_tasks()), ([], []))

    def test_no_request_gets_a_server_error_or_pages_anyone_whatever_it_sends(self):
        self.push.reset_mock()
        self.sweep(routes_and_methods())
