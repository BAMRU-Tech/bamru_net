"""Who may change events, periods, participants, members, certs, and availability through the API, what a change
stores, and which members each list of members holds. The site's pages and the phone app save through these endpoints.

After every request, the tests check that the site sent no email, queued no background task, and sent no push
message. The tests leave out callouts and operations, whose saves page the team; marking someone AHC, which queues a
change to the DO group; and messages, DO, devices, and files."""
from datetime import date, datetime, timezone as dt_timezone
from unittest import mock

from django.core import mail
from django.urls import reverse
from django_q.models import OrmQ
from model_mommy import mommy
from rest_framework.test import APIClient

from main.models import Cert, CertSubType, CertType, Event, Member, Participant, Unavailable
from main.tests.test_edit_pages import EditPageTestCase, status


class ApiTestCase(EditPageTestCase):
    """The members of the edit-page tests, calling the API."""
    client_class = APIClient

    def setUp(self):
        push = mock.patch('main.lib.push.send_push_message')
        self.push = push.start()
        self.addCleanup(push.stop)

    def call(self, user, method, url, data=None):
        """Call url with the method ('get', 'post', 'patch', or 'delete') as user (None for a visitor). The request
        must send and queue nothing."""
        self.client.logout()
        if user:
            self.client.force_login(user)
        response = getattr(self.client, method)(url, data, format='json')
        self.assertEqual(mail.outbox, [])
        self.assertFalse(OrmQ.objects.exists())
        self.push.assert_not_called()
        return response

    def assertRefused(self, response, user):
        self.assertEqual(response.status_code, 403 if user else 401)


class EventApiTestCase(ApiTestCase):
    data = {'title': 'Rope practice', 'type': 'training', 'location': 'Example Park', 'leaders': 'Pat',
            'start_at': '2026-12-12T09:00:00-08:00', 'finish_at': '2026-12-12T15:00:00-08:00'}

    def test_a_member_adds_an_event(self):
        response = self.call(self.member, 'post', reverse('api:event-list'), self.data)
        self.assertEqual(response.status_code, 201)
        event = Event.objects.get(id=response.data['id'])
        self.assertEqual((event.title, event.type, event.location, event.leaders),
                         ('Rope practice', 'training', 'Example Park', 'Pat'))
        self.assertEqual((event.start_at, event.finish_at), (datetime(2026, 12, 12, 17, tzinfo=dt_timezone.utc),
                                                             datetime(2026, 12, 12, 23, tzinfo=dt_timezone.utc)))
        self.assertEqual(event.period_set.count(), 1)

    def test_any_member_changes_an_event_and_its_periods_and_deletes_it(self):
        event = mommy.make(Event, type='training', title='Knots')
        period = event.period_set.get()
        response = self.call(self.member, 'patch', reverse('api:event-detail', args=[event.id]), {'title': 'Ropes'})
        self.assertEqual(response.status_code, 200)
        response = self.call(self.member, 'patch', reverse('api:period-detail', args=[period.id]),
                             {'start_at': '2026-12-12T09:00:00-08:00'})
        self.assertEqual(response.status_code, 200)
        event.refresh_from_db()
        period.refresh_from_db()
        self.assertEqual((event.title, period.start_at), ('Ropes', datetime(2026, 12, 12, 17, tzinfo=dt_timezone.utc)))
        response = self.call(self.member, 'delete', reverse('api:event-detail', args=[event.id]))
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Event.objects.filter(id=event.id).exists())

class ParticipantApiTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.period = mommy.make(Event, type='training').period_set.get()

    def test_a_member_adds_people_to_a_period_once(self):
        people = [{'period': self.period.id, 'member': member.id} for member in (self.someone, self.sec)]
        response = self.call(self.member, 'post', reverse('api:participant-list'), people)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(sorted(self.period.participant_set.values_list('member', 'ahc')),
                         sorted([(self.someone.id, False), (self.sec.id, False)]))
        response = self.call(self.member, 'post', reverse('api:participant-list'), people[0])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.period.participant_set.count(), 2)

    def test_a_member_changes_and_removes_a_participant(self):
        participant = mommy.make(Participant, period=self.period, member=self.someone)
        url = reverse('api:participant-detail', args=[participant.id])
        response = self.call(self.member, 'patch', url, {'ol': True, 'en_route_at': '2026-12-12T09:00:00-08:00'})
        self.assertEqual(response.status_code, 200)
        participant.refresh_from_db()
        self.assertEqual((participant.ol, participant.en_route_at),
                         (True, datetime(2026, 12, 12, 17, tzinfo=dt_timezone.utc)))
        self.assertEqual(self.call(self.member, 'delete', url).status_code, 204)
        self.assertFalse(Participant.objects.exists())

    def test_an_alum_and_a_visitor_change_no_participant(self):
        participant = mommy.make(Participant, period=self.period, member=self.someone)
        url = reverse('api:participant-detail', args=[participant.id])
        for user in (self.alum, None):
            for method, address, data in (('post', reverse('api:participant-list'),
                                           {'period': self.period.id, 'member': self.sec.id}),
                                          ('patch', url, {'ol': True}),
                                          ('delete', url, None)):
                with self.subTest(user=user, method=method):
                    self.assertRefused(self.call(user, method, address, data), user)
        self.assertEqual(list(Participant.objects.values_list('member', 'ol')), [(self.someone.id, False)])


class MemberApiTestCase(ApiTestCase):
    def test_the_secretary_changes_anyones_details_but_not_their_status(self):
        response = self.call(self.sec, 'patch', reverse('api:member-detail', args=[self.someone.id]),
                             {'ham': 'K6ABC', 'dl': 'D1234567', 'emp': 'V9-1', 'status': 'MA'})
        self.assertEqual(response.status_code, 200)
        self.someone.refresh_from_db()
        self.assertEqual((self.someone.ham, self.someone.dl, self.someone.v9, self.someone.status.short),
                         ('K6ABC', 'D1234567', 'V9-1', 'TM'))

class MemberListsApiTestCase(ApiTestCase):
    def test_each_list_of_members_holds_only_the_members_it_is_for(self):
        not_displayed = mommy.make(Member, status=status('MN'))
        current = {self.member, self.someone, self.ro, self.sec}
        # Everyone, those whose status is displayed (the cert summary), and the current members.
        for name, members in (('api:member-list', current | {self.alum, not_displayed}),
                              ('api:member-cert-list', current | {self.alum}),
                              ('api:member-availability-list', current)):
            with self.subTest(name=name):
                response = self.call(self.member, 'get', reverse(name))
                self.assertEqual({row['id'] for row in response.data['results']}, {member.id for member in members})


class CertApiTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        wfr = CertSubType.objects.get_or_create(type=CertType.objects.get_or_create(name='Medical')[0], name='WFR')[0]
        self.cert = mommy.make(Cert, member=self.member, subtype=wfr, expires_on=date(2027, 6, 30), comment='')
        self.url = reverse('api:cert-detail', args=[self.cert.id])

    def test_the_owner_and_the_secretary_change_a_cert_but_not_whose_it_is(self):
        for user, comment in ((self.member, 'renewed'), (self.sec, 'checked')):
            with self.subTest(user=user):
                response = self.call(user, 'patch', self.url,
                                     {'expires_on': '2029-06-30', 'comment': comment, 'member': self.someone.id})
                self.assertEqual(response.status_code, 200)
                self.cert.refresh_from_db()
                self.assertEqual((self.cert.expires_on, self.cert.comment, self.cert.member),
                                 (date(2029, 6, 30), comment, self.member))

    def test_the_owner_deletes_a_cert(self):
        self.assertEqual(self.call(self.member, 'delete', self.url).status_code, 204)
        self.assertFalse(Cert.objects.exists())

class AvailabilityApiTestCase(ApiTestCase):
    def test_a_member_adds_changes_and_removes_their_own_unavailability(self):
        response = self.call(self.member, 'post', reverse('api:member-unavailable-list'),
                             {'member': self.member.id, 'start_on': '2026-12-20', 'end_on': '2026-12-27',
                              'comment': 'Away'})
        self.assertEqual(response.status_code, 201)
        url = reverse('api:member-unavailable-detail', args=[response.data['id']])
        response = self.call(self.member, 'patch', url, {'comment': 'Away all week', 'member': self.someone.id})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(Unavailable.objects.values_list('member', 'start_on', 'end_on', 'comment')),
                         [(self.member.id, date(2026, 12, 20), date(2026, 12, 27), 'Away all week')])
        self.assertEqual(self.call(self.member, 'delete', url).status_code, 204)
        self.assertFalse(Unavailable.objects.exists())

class SettingsListsApiTestCase(ApiTestCase):
    lists = ('api:memberstatustype-list', 'api:event_notification-list', 'api:radio_channel-list',
             'api:operation_type-list', 'api:callout_response-list')

    def test_anyone_signed_in_reads_the_lists_and_no_one_adds_to_them(self):
        for name in self.lists:
            with self.subTest(name=name):
                self.assertEqual(self.call(self.alum, 'get', reverse(name)).status_code, 200)
                self.assertRefused(self.call(None, 'get', reverse(name)), None)
                self.assertRefused(self.call(self.sec, 'post', reverse(name), {'name': 'New'}), self.sec)
