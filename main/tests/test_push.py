"""A push message to the phone app, from the site's own call down to the request Firebase would get.

Firebase's and Google's libraries run as they do on the site, with a service account whose key the tests make here.
Their requests stop at a stand-in for the network, so nothing leaves this machine and the tests reach no phone."""
import json
from unittest import mock

import firebase_admin
import requests
from django.core.cache import cache
from django.test import TestCase
from dynamic_preferences.registries import global_preferences_registry
from fcm_django.models import FCMDevice
from model_mommy import mommy

from main.lib import push
from main.models import Member
from main.tests.test_edit_pages import status
from main.tests.test_google import SERVICE_ACCOUNT, TOKEN_URI


class PushTestCase(TestCase):
    def setUp(self):
        self.sent = []  # The message in each request to Firebase.
        self.enterContext(mock.patch.object(requests.adapters.HTTPAdapter, 'send', self.answer))
        self.addCleanup(lambda: [firebase_admin.delete_app(app) for app in list(firebase_admin._apps.values())])
        # The cache also keeps the settings, and it outlives the test's own database changes.
        self.addCleanup(cache.clear)
        global_preferences_registry.manager()['google__firebase_credentials'] = json.dumps(
            dict(SERVICE_ACCOUNT, project_id='example-project'))
        self.member, self.other = (mommy.make(Member, status=status('TM')) for _ in range(2))
        for member, token in ((self.member, 'phone-of-the-member'), (self.other, 'phone-of-the-other')):
            FCMDevice.objects.create(user=member, registration_id=token, type='android', active=True)

    def answer(self, request, **kwargs):
        response = requests.Response()
        response.status_code, response.request, response.url = 200, request, request.url
        response.headers['Content-Type'] = 'application/json'
        if request.url == TOKEN_URI:
            answer = {'access_token': 'made-up', 'expires_in': 3600, 'token_type': 'Bearer'}
        else:
            self.assertEqual(request.url, 'https://fcm.googleapis.com/v1/projects/example-project/messages:send')
            self.sent.append(json.loads(request.body)['message'])
            answer = {'name': 'projects/example-project/messages/made-up'}
        response._content = json.dumps(answer).encode()
        return response

    def test_a_push_goes_to_the_phones_of_the_members_named(self):
        push.send_push_message('Callout', 'Hiker overdue', member_ids=[self.member.id], channel='callout',
                               critical=True)
        message, = self.sent
        self.assertEqual(message['token'], 'phone-of-the-member')
        self.assertEqual(message['data'], {'title': 'Callout', 'body': 'Hiker overdue', 'channel': 'callout',
                                           'critical': '1'})
        self.assertEqual(message['android']['priority'], 'high')
        self.assertEqual(message['apns']['headers'], {'apns-priority': '10'})
        self.assertEqual(message['apns']['payload']['aps']['alert'], {'title': 'Callout', 'body': 'Hiker overdue'})

    def test_a_long_body_is_cut_to_120_characters(self):
        push.send_push_message('Callout', 'x' * 200, member_ids=[self.member.id])
        self.assertEqual(self.sent[0]['apns']['payload']['aps']['alert']['body'], 'x' * 119 + '…')

    def test_without_credentials_nothing_is_sent(self):
        global_preferences_registry.manager()['google__firebase_credentials'] = ''
        push.send_push_message('Callout', 'Hiker overdue', member_ids=[self.member.id])
        self.assertEqual(self.sent, [])
