"""A page from the site's own call down to the requests Twilio and Mailgun would get, and their receipts back.

Twilio's and Anymail's libraries run as they do on the site, with made-up keys. Their requests stop at a stand-in for
the network, so nothing leaves this machine. A new version of either library that changes what the site sends, or
how it reads the answer, fails here."""
import json
from unittest import mock
from urllib.parse import parse_qs

import requests
from django.core import mail
from django.test import override_settings
from django_twilio import client as django_twilio_client
from twilio.request_validator import RequestValidator
from twilio.rest import Client

from main.models import Distribution, Message, OutboundEmail, OutboundSms, Participant
from main.tasks import message_send
from main.tests.paging import HOSTNAME, SIGNING_KEY, SMS_FROM, PagedTestCase, mailgun_receipt, make_member

TWILIO_MESSAGES = 'https://api.twilio.com/2010-04-01/Accounts/ACmadeup/Messages.json'
MAILGUN_MESSAGES = 'https://api.mailgun.net/v3/mail.example/messages'


class FakeNetwork:
    """Answers the requests the libraries make, and keeps what each one sent."""

    def __init__(self):
        self.sent = []  # (address, the fields sent, the request's headers)
        self.answers = {}  # A value of the 'To' or 'to' field -> (status, the JSON to answer with)

    def send(self, request, **kwargs):
        body = request.body.decode() if isinstance(request.body, bytes) else request.body
        fields = {name: values[0] for name, values in parse_qs(body).items()}
        self.sent.append((request.url, fields, request.headers))
        to = fields.get('To') or fields.get('to')
        if to in self.answers:
            status_code, answer = self.answers[to]
            if isinstance(answer, Exception):
                raise answer
        elif request.url == TWILIO_MESSAGES:
            status_code, answer = 201, {'sid': 'SM' + to.strip('+'), 'status': 'queued', 'error_code': None,
                                        'error_message': None}
        elif request.url == MAILGUN_MESSAGES:
            status_code, answer = 200, {'id': '<{}.made-up@mail.example>'.format(len(self.sent)),
                                        'message': 'Queued. Thank you.'}
        else:
            raise AssertionError('A request to {}, which neither library should make.'.format(request.url))
        response = requests.Response()
        response.status_code, response.request, response.url = status_code, request, request.url
        response.headers['Content-Type'] = 'application/json'
        response._content = json.dumps(answer).encode()
        return response


class LibraryTestCase(PagedTestCase):
    def setUp(self):
        super().setUp()
        self.network = FakeNetwork()
        self.enterContext(mock.patch.object(requests.adapters.HTTPAdapter, 'send', self.network.send))
        self.other = make_member(phones=['+16505550142'], emails=['other@example.com'])

    def page_both(self, send_email, send_sms):
        """Page the member and the other member, and run the send."""
        message = Message.objects.create(text='Lost hiker.', format='page', period=self.period,
                                         period_format='invite', rsvp_template=self.question)
        for member in (self.member, self.other):
            Distribution.objects.create(message=message, member=member, send_email=send_email, send_sms=send_sms)
        message.queue()
        message_send(message.id)
        return message


class TwilioTestCase(LibraryTestCase):
    def setUp(self):
        super().setUp()
        # With no folder for texts, the site hands each text to Twilio's library, as it does in production.
        self.enterContext(override_settings(SMS_FILE_PATH=None))
        self.enterContext(mock.patch.object(django_twilio_client, 'twilio_client',
                                            Client('ACmadeup', 'made-up-token')))

    def test_each_text_goes_to_twilio_with_its_number_text_and_receipt_address(self):
        self.page_both(send_email=False, send_sms=True)
        self.assertEqual([address for address, _, _ in self.network.sent], [TWILIO_MESSAGES] * 2)
        (_, first, headers), (_, second, _) = self.network.sent
        self.assertEqual({first['To'], second['To']}, {'+16505550141', '+16505550142'})
        self.assertEqual(first['Body'], 'Lost hiker.')
        self.assertIn(first['From'], SMS_FROM)
        self.assertEqual(first['StatusCallback'], 'http://{}/webhooks/sms_callback/'.format(HOSTNAME))
        self.assertTrue(headers['Authorization'].startswith('Basic '))

    def test_the_site_keeps_the_id_and_status_twilio_answers_with(self):
        self.page_both(send_email=False, send_sms=True)
        sms = OutboundSms.objects.get(phone__member=self.member)
        self.assertEqual((sms.sid, sms.status, sms.error_code, sms.error_message),
                         ('SM16505550141', 'queued', None, ''))
        # Twilio's receipt, which names that id, then marks the text delivered.
        self.client.post('/webhooks/sms_callback/', {'MessageSid': sms.sid, 'MessageStatus': 'delivered'})
        sms.refresh_from_db()
        self.assertTrue(sms.delivered)

    def test_a_text_twilio_refuses_keeps_its_error_and_the_rest_still_go(self):
        self.network.answers['+16505550141'] = (400, {
            'code': 21211, 'message': "Invalid 'To' Phone Number", 'status': 400,
            'more_info': 'https://www.twilio.com/docs/errors/21211'})
        self.page_both(send_email=False, send_sms=True)
        refused = OutboundSms.objects.get(phone__member=self.member)
        self.assertEqual((refused.status, refused.error_code), ('Twilio Error', 21211))
        self.assertIn("Invalid 'To' Phone Number", refused.error_message)
        self.assertEqual(OutboundSms.objects.get(phone__member=self.other).status, 'queued')

    def test_a_text_sent_while_twilio_cannot_be_reached_is_marked_and_the_rest_still_go(self):
        self.network.answers['+16505550141'] = (None, requests.ConnectionError('Twilio did not answer.'))
        self.page_both(send_email=False, send_sms=True)
        failed = OutboundSms.objects.get(phone__member=self.member)
        self.assertEqual(failed.status, 'ERROR')
        self.assertIn('Twilio did not answer.', failed.error_message)
        self.assertEqual(OutboundSms.objects.get(phone__member=self.other).status, 'queued')


@override_settings(EMAIL_BACKEND='anymail.backends.mailgun.EmailBackend', DEFAULT_FROM_EMAIL='pages@mail.example',
                   ANYMAIL={'MAILGUN_API_KEY': 'made-up-key', 'WEBHOOK_SECRET': 'hook:made-up',
                            'MAILGUN_WEBHOOK_SIGNING_KEY': SIGNING_KEY})
class MailgunTestCase(LibraryTestCase):
    def test_each_email_goes_to_mailgun_with_its_address_subject_and_both_bodies(self):
        message = self.page_both(send_email=True, send_sms=False)
        self.assertEqual([address for address, _, _ in self.network.sent], [MAILGUN_MESSAGES] * 2)
        fields = next(fields for _, fields, _ in self.network.sent if fields['to'] == 'member@example.com')
        self.assertEqual(fields['from'], 'pages@mail.example')
        self.assertIn(message.time_slug, fields['subject'])
        self.assertEqual(fields['text'], 'Lost hiker.')
        self.assertIn('/unauth_rsvp/', fields['html'])
        # Django's own outbox stays empty: the email went to the stand-in for Mailgun.
        self.assertEqual(mail.outbox, [])

    def test_the_site_keeps_the_id_mailgun_answers_with_and_its_receipt_finds_the_email(self):
        self.page_both(send_email=True, send_sms=False)
        email = OutboundEmail.objects.get(email__address='member@example.com')
        self.assertRegex(email.sid, r'^<\d\.made-up@mail\.example>$')
        self.assertEqual(email.status, 'queued')
        response = mailgun_receipt(self.client, email.sid, 'delivered')
        self.assertEqual(response.status_code, 200)
        email.refresh_from_db()
        self.assertTrue(email.delivered)

    def test_an_email_mailgun_refuses_is_marked_and_the_rest_still_go(self):
        self.network.answers['member@example.com'] = (401, {'message': 'Forbidden'})
        self.page_both(send_email=True, send_sms=False)
        refused = OutboundEmail.objects.get(email__address='member@example.com')
        self.assertEqual(refused.status, 'Anymail exception')
        self.assertIn('401', refused.error_message)
        self.assertEqual(OutboundEmail.objects.get(email__address='other@example.com').status, 'queued')


# The site turns this check off today (DJANGO_TWILIO_FORGERY_PROTECTION = False, "Temporary fix for #128"). These
# tests turn it on, to show that django-twilio's check works with the site's webhook once the site uses it.
@override_settings(DJANGO_TWILIO_FORGERY_PROTECTION=True)
class TwilioSignatureTestCase(PagedTestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch('django_twilio.decorators.TWILIO_AUTH_TOKEN', 'made-up-token'))

    def reply(self, signed_with):
        distribution = self.page('invite')
        fields = {'To': distribution.outboundsms_set.get().source, 'From': '+16505550141', 'MessageSid': 'SM-made-up',
                  'Body': 'Yes'}
        signature = RequestValidator(signed_with).compute_signature('http://testserver/webhooks/sms/', fields)
        return self.client.post('/webhooks/sms/', fields, HTTP_X_TWILIO_SIGNATURE=signature)

    def test_a_text_signed_with_the_sites_twilio_token_is_accepted(self):
        self.assertEqual(self.reply(signed_with='made-up-token').status_code, 200)
        self.assertTrue(Participant.objects.filter(period=self.period, member=self.member).exists())

    def test_a_text_signed_with_another_token_is_refused(self):
        self.assertEqual(self.reply(signed_with='another-token').status_code, 403)
        self.assertFalse(Participant.objects.filter(period=self.period, member=self.member).exists())
