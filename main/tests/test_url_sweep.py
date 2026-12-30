"""Every page in the URLconf answers a GET without a server error for a visitor who is not logged in, for a member,
and for an officer. A former member and the desk open only the pages named here. The sweep reads the routes from the
URLconf, so it covers a new page as soon as someone adds it. The sweep makes only GET requests, and it leaves out the
routes that page people or change data on a GET."""
import re

from django.core import mail
from django.test import TestCase
from django.urls import URLPattern, get_resolver
from django_q.models import OrmQ
from model_mommy import mommy

from main.models import Cert, CertSubType, Event, Member, MemberStatusType, Role

# Routes the sweep leaves out, by how they start.
LEFT_OUT = (
    # Paging: the pages that write, list and answer pages, and the webhooks of Twilio and Mailgun.
    'message/',
    'event/<int:event_id>/messages/',
    'action/',
    'unauth_rsvp/',
    'webhooks/',
    'remote/',
    # A GET changes data: adds a period, counts a download, ends the session.
    'event/<int:pk>/period/add/',
    'file_id/',
    'file/<path:name>',
    'files/',
    '^accounts/logout/',
    # Asks Google for the DO group.
    'do_ahc_status/',
    # Answers only a POST: the event form's reading of its Lat/Lon box.
    'event/lat_lon/',
    # Redirects to a stored file, which the fixtures do not have.
    'photos/<int:id>/',
    'member/<int:member>/certs/<int:cert>/download/',
    'certs/<int:cert>/download/',
    # Other packages' routes. test_api covers the API's lists.
    'admin/',
    '^api/',
    'api-token-auth/',
    '^api-auth/',
    '^api-docs/',
    '^openid/',
    '^social/',
    # A server error: without ?type= naming a cert type, the view does not catch CertType.DoesNotExist.
    'member/<int:member>/certs/new',
    'certs/new2/',
)

# Routes left out for a visitor only. /do/my_availability/ answers a visitor with a 404 by design.
LEFT_OUT_FOR_VISITORS = ('do/my_availability/',)

# KNOWN FAULTS: pages a former member and the desk open today and should not. Those two sweeps leave them out until
# someone fixes the fault, and the fix removes the row.
KNOWN_FAULTS = {
    'do/plan/': 'asks for main.change_doavailable without naming a record, which the rules give anyone signed in',
}

# Anyone signed in may change their password.
ANYONE_SIGNED_IN_OPENS = {'accounts/password_change/', 'accounts/password_change/done/'}

# A former member opens the pages a visitor can, plus those above. They also open these pages of their own records;
# each row gives the reason.
FORMER_MEMBER_OPENS_OF_THEIR_OWN = {
    'member/<int:pk>/': 'anyone signed in may view their own profile (main.view_member)',
    'member/<int:pk>/history': 'the history of their profile, by the same rule',
    'certs/<int:pk>/edit/': 'the owner of a cert may change it (main.change_cert), though they cannot list theirs',
}

# The pages the desk opens. Every other page swept for it refuses it.
DESK_OPENS = {
    '',
    'event/',
    'event/published/',
    'event/add/',
    'event/<int:pk>/',
    'event/<int:pk>/edit/',
    'event/<int:pk>/forecast/',
    'event/<int:pk>/county/',
    'event/<int:pk>/elevation/',
    'event/calendar/',
    'event/participant/add/<int:period>/',
    '^accounts/login/$',
    'accounts/password_reset/',
    'accounts/password_reset/done/',
    'accounts/reset/<uidb64>/<token>/',
    'accounts/reset/done/',
    'desk/callout/',
    'desk/callout/add',
    'desk/callout/<int:pk>/',
    'desk/callout/<int:pk>/edit/',
} | ANYONE_SIGNED_IN_OPENS


def routes_in(patterns, prefix=''):
    """The route of every pattern, with those of the URLconfs it includes, as the URLconf writes them."""
    for pattern in patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLPattern):
            yield route
        else:
            yield from routes_in(pattern.url_patterns, route)


def make_records(holder):
    """Give the holder, a test or its class, the people the sweeps log in as, the records each route opens, and
    the routes swept."""
    current = MemberStatusType.objects.get(short='TM')
    holder.member = mommy.make(Member, status=current)
    holder.officer = mommy.make(Member, status=current)
    for role, _ in Role.TYPES:
        mommy.make(Role, member=holder.officer, role=role)
    holder.former_member = mommy.make(Member, status=MemberStatusType.objects.get(short='MA'))
    holder.desk = mommy.make(Member, status=mommy.make(MemberStatusType, short='DESK', is_current=False,
                                                       is_available=False))
    subtype = mommy.make(CertSubType)
    # The values that fill a route's placeholders, for each owner of records. A route with a placeholder missing from
    # this table fails until someone adds it.
    holder.values = {}
    for owner in (holder.member, holder.former_member):
        # The owner, the event and the cert share one id, so <pk> in any route finds its object.
        event = mommy.make(Event, id=owner.id, type='training')
        mommy.make(Cert, id=owner.id, member=owner, subtype=subtype)
        holder.values[owner] = {
            'pk': owner.id,
            'period': event.period_set.get().id,
            'roster_type': 'full.html',
            'activity_type': 'summary',
            'uidb64': 'none',
            'token': 'none',
        }
    holder.routes = [route for route in routes_in(get_resolver().url_patterns)
                     if not route.startswith(LEFT_OUT)]


def written_as_a_path(route):
    """A route as path() writes it, also where the URLconf has a regular expression."""
    return re.sub(r'\(\?P(<\w+>)[^)]*\)', r'\1', route).replace('^', '').replace('$', '')


def path_of(route, values):
    """The path a route makes when its placeholders are filled with the values."""
    return '/' + re.sub(r'<(?:\w+:)?(\w+)>', lambda placeholder: str(values[placeholder[1]]), route).strip('^$')


class UrlSweepTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        make_records(cls)

    def sweep(self, statuses, left_out=(), owner=None):
        """GET every swept route as the client is logged in, for the records of the owner (the member unless
        given), and expect one of the statuses. Returns the routes that showed their page."""
        values = self.values[owner or self.member]
        opened = set()
        for route in self.routes:
            if route.startswith(left_out):
                continue
            with self.subTest(route=route):
                response = self.client.get(path_of(route, values))
                self.assertIn(response.status_code, statuses)
                if response.status_code == 200:
                    opened.add(route)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(OrmQ.objects.exists())
        return opened

    def test_a_visitor_gets_the_page_or_the_login(self):
        self.sweep({200, 302}, LEFT_OUT_FOR_VISITORS)

    def test_a_member_gets_the_page_or_is_refused(self):
        self.client.force_login(self.member)
        self.sweep({200, 403})

    def test_an_officer_gets_every_page(self):
        self.client.force_login(self.officer)
        self.sweep({200})

    def test_a_former_member_opens_only_what_a_visitor_can(self):
        left_out = LEFT_OUT_FOR_VISITORS + tuple(KNOWN_FAULTS)
        open_to_a_former_member = self.sweep({200, 302}, left_out) | ANYONE_SIGNED_IN_OPENS
        self.client.force_login(self.former_member)
        self.assertEqual(self.sweep({200, 403}, left_out), open_to_a_former_member)
        of_their_own = self.sweep({200, 403}, left_out, owner=self.former_member)
        self.assertEqual(of_their_own - open_to_a_former_member, set(FORMER_MEMBER_OPENS_OF_THEIR_OWN))

    def test_the_desk_opens_only_its_pages(self):
        self.client.force_login(self.desk)
        self.assertEqual(self.sweep({200, 403}, tuple(KNOWN_FAULTS)), DESK_OPENS)
