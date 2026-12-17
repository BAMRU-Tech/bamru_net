"""Who a callout tells: the push messages to members' phones and the outgoing webhooks, from the desk's form and
from the log.

The site's own push call is replaced, so each test reads who the site meant to tell (test_push covers the call down
to Firebase). The outgoing webhooks run for real, and their requests stop at a stand-in for the network."""
import json
from datetime import timedelta
from unittest import mock

import requests
from django.test import TestCase
from django.utils import timezone

from main.models import CalloutLog, Event, OperationTypesAvailable, Webhook
from main.tests.paging import PagingTestMixin, make_member


class CalloutNoticeTestCase(PagingTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.desk = make_member('DESK')
        self.member = make_member()
        self.other = make_member()
        self.alum = make_member('MA')
        self.operation_type = OperationTypesAvailable.objects.create(name='Search', enabled=True)
        self.posted = []  # (address, the JSON sent) for each outgoing webhook.
        self.enterContext(mock.patch.object(requests.adapters.HTTPAdapter, 'send', self.answer))

    def answer(self, request, **kwargs):
        self.posted.append((request.url, json.loads(request.body)))
        if 'broken' in request.url:
            raise requests.ConnectionError('The other system did not answer.')
        response = requests.Response()
        response.status_code, response.request, response.url, response._content = 200, request, request.url, b'{}'
        return response

    def pushes(self):
        """Each push the site asked for since the last call, as (title, the ids of the members to tell, critical)."""
        asked = [(call.kwargs['title'], set(call.kwargs['member_ids']), call.kwargs.get('critical', False))
                 for call in self.push.call_args_list]
        self.push.reset_mock()
        return asked

    def callout_from_the_desk(self, **fields):
        self.client.force_login(self.desk)
        response = self.client.post('/desk/callout/add', {
            'title': 'Hiker overdue', 'operation_type': self.operation_type.id, 'location': 'Trailhead', **fields})
        return response, Event.objects.filter(type='operation').order_by('id').last()

    def test_a_callout_from_the_desk_alerts_every_member_who_takes_callouts(self):
        response, callout = self.callout_from_the_desk()
        self.assertRedirects(response, '/desk/callout/{}/'.format(callout.id))
        self.assertEqual((callout.status, callout.created_by, callout.title), ('active', self.desk, 'Hiker overdue'))
        self.assertAlmostEqual(callout.start_at, timezone.now(), delta=timedelta(minutes=1))
        # The alert is critical, so it sounds on a silenced phone. The desk and former members get none.
        self.assertEqual(self.pushes(), [('New Callout', {self.member.id, self.other.id}, True)])

    def test_a_second_callout_within_half_an_hour_needs_the_desk_to_confirm_it(self):
        self.callout_from_the_desk()
        self.pushes()
        response, _ = self.callout_from_the_desk(title='Second call')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'There is already a callout active')
        self.assertFalse(Event.objects.filter(title='Second call').exists())
        self.assertEqual(self.pushes(), [])
        response, callout = self.callout_from_the_desk(title='Second call', force='on')
        self.assertEqual((response.status_code, callout.title), (302, 'Second call'))
        self.assertEqual([title for title, _, _ in self.pushes()], ['New Callout'])

    def test_resolving_and_reopening_a_callout_each_tell_the_team(self):
        _, callout = self.callout_from_the_desk()
        self.pushes()
        callout.status, callout.resolution = 'resolved', 'Found safe.'
        callout.save()
        team = {self.member.id, self.other.id}
        self.assertEqual(self.pushes(), [('Callout Resolved', team, False), ('Callout updated - System', team, False)])
        callout.status = 'active'
        callout.save()
        self.assertEqual(self.pushes()[0], ('Callout reactivated', team, True))

    def test_a_log_entry_tells_everyone_on_callouts_but_its_author(self):
        _, callout = self.callout_from_the_desk()
        self.pushes()
        CalloutLog.objects.create(type='message', event=callout, member=self.member, message='On scene.')
        self.assertEqual(self.pushes(), [('Callout log - {}'.format(self.member.username), {self.other.id}, False)])

    def test_an_announcement_tells_every_current_member_but_its_author(self):
        CalloutLog.objects.create(type='message', event=None, member=self.member, message='Gear check on Sunday.')
        self.assertEqual(self.pushes(),
                         [('Announcement - {}'.format(self.member.username), {self.other.id}, False)])

    def test_a_log_entry_on_an_archived_callout_tells_no_one(self):
        _, callout = self.callout_from_the_desk()
        Event.objects.filter(id=callout.id).update(status='archived')
        self.pushes()
        CalloutLog.objects.create(type='message', event=Event.objects.get(id=callout.id), member=self.member,
                                  message='Tidying the record.')
        self.assertEqual(self.pushes(), [])

    def test_each_outgoing_webhook_gets_the_callout_the_log_entry_and_the_resolution(self):
        for hook in ('callout_created', 'callout_log', 'callout_resolved'):
            Webhook.objects.create(hook=hook, url='https://other-system.example/{}'.format(hook))
        _, callout = self.callout_from_the_desk()
        (address, sent), = self.posted
        self.assertEqual(address, 'https://other-system.example/callout_created')
        self.assertEqual((sent['id'], sent['title'], sent['status']), (callout.id, 'Hiker overdue', 'active'))

        del self.posted[:]
        CalloutLog.objects.create(type='message', event=callout, member=self.member, message='On scene.')
        (address, sent), = self.posted
        self.assertEqual(address, 'https://other-system.example/callout_log')
        self.assertEqual((sent['message'], sent['event']['id']), ('On scene.', callout.id))

        del self.posted[:]
        callout.status, callout.resolution = 'resolved', 'Found safe.'
        callout.save()
        resolved = [sent for address, sent in self.posted if address.endswith('/callout_resolved')]
        self.assertEqual([(sent['id'], sent['status']) for sent in resolved], [(callout.id, 'resolved')])

    def test_a_webhook_that_does_not_answer_stops_neither_the_callout_nor_the_other_webhooks(self):
        Webhook.objects.create(hook='callout_created', url='https://broken.example/hook')
        Webhook.objects.create(hook='callout_created', url='https://other-system.example/hook')
        response, callout = self.callout_from_the_desk()
        self.assertEqual(response.status_code, 302)
        self.assertEqual([address for address, _ in self.posted],
                         ['https://broken.example/hook', 'https://other-system.example/hook'])
        self.assertEqual([title for title, _, _ in self.pushes()], ['New Callout'])
