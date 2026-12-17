import json
import os
import re
import subprocess
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.test.utils import override_settings
from django.urls import reverse
from django.utils import timezone

from dynamic_preferences.registries import global_preferences_registry
from model_mommy import mommy

from main.models import *
from main.tasks import *

@override_settings(EMAIL_BACKEND='anymail.backends.test.EmailBackend')
class OutgoingEmailTestCase(TestCase):
    def setUp(self):
        self.address = 'message_test@example.com'
        self.email = mommy.make(Email,
                                address=self.address,
                                make_m2m=True)
        self.period = mommy.make(Period,
                                 make_m2m=True)
        self.rsvp_template = mommy.make(RsvpTemplate)
        self.distribution = mommy.make(Distribution,
                                       member=self.email.member,
                                       message__period=self.period,
                                       message__format='page',
                                       message__period_format='invite',
                                       message__rsvp_template=self.rsvp_template,
                                       send_email=True,
                                       send_sms=False,
                                       make_m2m=True)
        self.c = Client()

    def follow_link(self, html, index):
        url = re.findall('href="([^"]+)"', html)[index]
        relative = re.search('{}(/.*)'.format(settings.HOSTNAME), url).group(1)

        # Respond to page
        response = self.c.get(relative)
        self.assertEqual(response.status_code, 200)
        return relative

    @unittest.skipUnless(settings.ANYMAIL.get('MAILGUN_API_KEY', False), 'missing config')
    def test_send(self):
        self.distribution.message.queue()
        message_send(self.distribution.message.pk)

        # Test that one message was sent:
        self.assertEqual(len(mail.outbox), 1)

        msg = mail.outbox[0]
        self.assertEqual(msg.to, [self.address])

        # Extract the html part
        html = msg.alternatives[0][0]

        # Second link should be No and have no effect
        self.follow_link(html, 1)
        self.assertFalse(Participant.objects.filter(
            member=self.email.member,
            period=self.period).exists())

        # First link should be Yes
        url_yes = self.follow_link(html, 0)
        url_no = self.follow_link(html, 1)

        # The button on that page would POST yes
        response = self.c.post(url_yes, {'rsvp': 'yes'})
        self.assertEqual(response.status_code, 200)

        # Check that member is added to the event
        self.assertTrue(Participant.objects.filter(
            member=self.email.member,
            period=self.period).exists())

        # POST no
        response = self.c.post(url_no, {'rsvp': 'no'})
        self.assertEqual(response.status_code, 200)

        # Check that member is removed from the event
        self.assertFalse(Participant.objects.filter(
            member=self.email.member,
            period=self.period).exists())


@override_settings(SMS_FILE_PATH='/tmp',
                   TWILIO_SMS_FROM=['+15005550006'],
                   DJANGO_TWILIO_FORGERY_PROTECTION=False)
class OutgoingSmsTestCase(TestCase):
    def setUp(self):
        self.number = '+15551234567'
        self.phone = mommy.make(Phone,
                                number=self.number,
                                make_m2m=True)
        self.distribution = mommy.make(Distribution,
                                       member=self.phone.member,
                                       send_email=False,
                                       send_sms=True,
                                       make_m2m=True)
        self.c = Client()

    @unittest.skipUnless(settings.ANYMAIL.get('MAILGUN_API_KEY', False), 'missing config')
    def test_send(self):
        # Send a generic page
        self.distribution.message.queue()
        message_send(self.distribution.message.pk)

        # Check that it is logged
        f = settings.SMS_FILE_PATH + '/sms.log'
        proc = subprocess.Popen(['tail', '-n', '1', f], stdout=subprocess.PIPE)
        lines = proc.stdout.readlines()
        data = json.loads(lines[0].decode('utf-8'))

        self.assertEqual(data['to'], self.number)
        self.assertEqual(data['body'], self.distribution.message.text)

        # Emulate a status callback
        sms = self.distribution.outboundsms_set.first()
        sms_id = sms.id
        self.assertEqual(sms.delivered, False)
        response = self.c.post(reverse('sms_callback'),
                               {'MessageSid': sms.sid,
                                'MessageStatus': 'delivered',
                                })
        self.assertEqual(response.status_code, 200)

        # Make sure it's now marked as delivered
        sms = OutboundSms.objects.get(id=sms_id)
        self.assertEqual(sms.delivered, True)


@override_settings(EMAIL_BACKEND='anymail.backends.test.EmailBackend')
class PageSubjectTestCase(TestCase):
    def test_the_unit_sets_the_subject_of_a_page_sent_by_email(self):
        # Malibu's subject by default; BAMRU's is its own value of general__page_subject. The preference is cached,
        # which outlasts the test's own transaction.
        self.addCleanup(cache.clear)
        for page_subject, subject in ((None, 'BAMRU.net: Page [{}]'),
                                      ('BAMRU.net page [{time_slug}]', 'BAMRU.net page [{}]')):
            if page_subject:
                global_preferences_registry.manager()['general__page_subject'] = page_subject
            email = mommy.make(OutboundEmail, email__address='subject_test@example.com',
                               distribution__message__format='page', make_m2m=True)
            email.send()
            self.assertEqual(mail.outbox.pop().subject, subject.format(email.distribution.message.time_slug))

    def test_a_subject_may_name_only_the_title_format_and_time_slug(self):
        subject = global_preferences_registry.get(section='general', name='page_subject')
        subject.validate('{title} [{time_slug}]')
        for wrong in ('{name} [{time_slug}]', '{0}', '{}', '{title', '{title.x}', '{title[0]}', '{title!r}',
                      '{title:{time_slug}}', '{title:>9}'):
            with self.subTest(wrong), self.assertRaises(ValidationError):
                subject.validate(wrong)


@override_settings(SMS_FILE_PATH='/tmp',
                   EMAIL_BACKEND='anymail.backends.test.EmailBackend',
                   TWILIO_SMS_FROM=['+15005550006'],
                   DJANGO_TWILIO_FORGERY_PROTECTION=False)
class IncommingSmsTestCase(TestCase):
    def setUp(self):
        self.number = '+15552345678'
        self.phone = mommy.make(Phone,
                                number=self.number,
                                make_m2m=True)
        self.participant = mommy.make(Participant,
                                      member=self.phone.member,
                                      make_m2m=True)
        self.rsvp = mommy.make(RsvpTemplate)
        self.distribution = mommy.make(Distribution,
                                       member=self.phone.member,
                                       message__period=self.participant.period,
                                       message__format='page',
                                       message__period_format='leave',
                                       message__rsvp_template=self.rsvp,
                                       send_email=False,
                                       send_sms=True,
                                       make_m2m=True)
        self.c = Client()
        self.global_preferences = global_preferences_registry.manager()
        self.global_preferences['google__do_group'] = 'do@example.com'

    @unittest.skipUnless(settings.ANYMAIL.get('MAILGUN_API_KEY', False), 'missing config')
    def test_send(self):
        # Send a transit page
        self.distribution.message.queue()
        message_send(self.distribution.message.pk)
        source = self.distribution.outboundsms_set.first().source

        #####
        # First response doesn't match yes/no check
        body = 'unmatched'
        response = self.c.post(reverse('sms'),
                               {'To': source,
                                'From': self.number,
                                'MessageSid': 'FAKE_SID_SMS',
                                'Body': body,
                                })
        self.assertEqual(response.status_code, 200)

        # Test that one message was sent:
        self.assertEqual(len(mail.outbox), 1)

        msg = mail.outbox[0]
        self.assertEquals(self.global_preferences['google__do_group'], msg.to[0])
        self.assertIn(body, msg.body)
        self.assertIn(str(self.number), msg.body)

        # Check no RSVP recorded
        self.assertIsNone(self.participant.en_route_at)

        #####
        # Respond Yes to page
        response = self.c.post(reverse('sms'),
                               {'To': source,
                                'From': self.number,
                                'MessageSid': 'FAKE_SID_SMS',
                                'Body': 'Yes',
                                })
        self.assertEqual(response.status_code, 200)

        # Check that RSVP is now there
        p2 = Participant.objects.get(pk=self.participant.id)
        self.assertIsNotNone(p2.en_route_at)

    def test_extra_info(self):
        self.assertFalse(InboundSms.has_extra_info('y'))
        self.assertFalse(InboundSms.has_extra_info('yes.'))
        self.assertFalse(InboundSms.has_extra_info('yea'))
        self.assertFalse(InboundSms.has_extra_info('yeah'))
        self.assertFalse(InboundSms.has_extra_info('yep '))
        self.assertFalse(InboundSms.has_extra_info('Yes 👍 ')) # emoji

        self.assertFalse(InboundSms.has_extra_info('N'))
        self.assertFalse(InboundSms.has_extra_info('N   '))
        self.assertFalse(InboundSms.has_extra_info('No.'))
        self.assertFalse(InboundSms.has_extra_info('Nope'))

        self.assertTrue(InboundSms.has_extra_info('No x'))
        self.assertTrue(InboundSms.has_extra_info('Not yet'))
        self.assertTrue(InboundSms.has_extra_info('Ok'))
        self.assertTrue(InboundSms.has_extra_info('on'))



@override_settings(EMAIL_BACKEND='anymail.backends.test.EmailBackend',
                   TWILIO_SMS_FROM=['+15005550006'])
class MessageSendTestCase(TestCase):
    """SMS are written to a file of this test's own, and email is kept in mail.outbox."""

    def setUp(self):
        files = tempfile.TemporaryDirectory()
        self.addCleanup(files.cleanup)
        self.sms_log = files.name + '/sms.log'
        sms_to_files = override_settings(SMS_FILE_PATH=files.name)
        sms_to_files.enable()
        self.addCleanup(sms_to_files.disable)
        # Preferences are cached, which outlasts the test's own transaction.
        self.addCleanup(cache.clear)
        self.members = 0

    def make_member(self, **status):
        self.members += 1
        member = mommy.make(Member, status=mommy.make(MemberStatusType, **status))
        mommy.make(Phone, member=member, number='+1555123{:04}'.format(self.members))
        mommy.make(Email, member=member, address='member{}@example.com'.format(self.members))
        return member

    def queue_page(self, members):
        message = mommy.make(Message, format='page')
        for member in members:
            mommy.make(Distribution, message=message, member=member, send_sms=True, send_email=True)
        message.queue()
        return message

    def sms_sent_to(self):
        if not os.path.exists(self.sms_log):
            return []
        with open(self.sms_log) as log:
            return sorted(json.loads(line)['to'] for line in log)

    def emails_sent_to(self):
        return sorted(address for email in mail.outbox for address in email.to)

    def test_a_page_sends_every_one_of_its_sms_and_emails(self):
        members = [self.make_member() for _ in range(3)]
        mommy.make(Phone, member=members[0], number='+15551239999')
        message = self.queue_page(members)
        message_send(message.pk)
        self.assertEqual(self.sms_sent_to(),
                         ['+15551230001', '+15551230002', '+15551230003', '+15551239999'])
        self.assertEqual(self.emails_sent_to(),
                         ['member1@example.com', 'member2@example.com', 'member3@example.com'])
        for outbound in (OutboundSms, OutboundEmail):
            rows = outbound.objects.filter(distribution__message=message)
            self.assertEqual(rows.filter(sending_started=True).exclude(sid='').count(), rows.count())

    def test_sending_one_message_leaves_the_sms_and_emails_of_another_unsent(self):
        message = self.queue_page([self.make_member()])
        other = self.queue_page([self.make_member()])
        message_send(message.pk)
        self.assertEqual(self.sms_sent_to(), ['+15551230001'])
        self.assertEqual(self.emails_sent_to(), ['member1@example.com'])
        for outbound in (OutboundSms, OutboundEmail):
            row = outbound.objects.get(distribution__message=other)
            self.assertEqual((row.sending_started, row.status, row.sid), (False, '', ''))
        message_send(other.pk)
        self.assertEqual(self.sms_sent_to(), ['+15551230001', '+15551230002'])
        self.assertEqual(self.emails_sent_to(), ['member1@example.com', 'member2@example.com'])

    def test_two_workers_that_load_the_same_unsent_sms_send_it_once(self):
        message = self.queue_page([self.make_member()])
        first_worker, second_worker = (OutboundSms.unsent.get(distribution__message=message) for _ in range(2))
        first_worker.send()
        second_worker.send()
        self.assertEqual(self.sms_sent_to(), ['+15551230001'])
        sms = OutboundSms.objects.get(distribution__message=message)
        self.assertEqual((sms.sending_started, sms.status, sms.sid), (True, 'Delivered', first_worker.sid))

    def test_two_workers_that_load_the_same_unsent_email_send_it_once(self):
        message = self.queue_page([self.make_member()])
        first_worker, second_worker = (OutboundEmail.unsent.get(distribution__message=message) for _ in range(2))
        first_worker.send()
        second_worker.send()
        self.assertEqual(self.emails_sent_to(), ['member1@example.com'])
        email = OutboundEmail.objects.get(distribution__message=message)
        self.assertEqual((email.sending_started, email.status, email.sid), (True, 'sent', first_worker.sid))

    def test_running_the_task_of_a_message_twice_sends_it_once(self):
        message = self.queue_page([self.make_member()])
        message_send(message.pk)
        message_send(message.pk)
        self.assertEqual(self.sms_sent_to(), ['+15551230001'])
        self.assertEqual(self.emails_sent_to(), ['member1@example.com'])

    def test_writing_a_page_queues_the_task_for_that_message(self):
        author, member = self.make_member(), self.make_member()
        self.client.force_login(author)
        with mock.patch('main.serializers.async_task') as async_task:
            response = self.client.post('/api/messages/', json.dumps({
                'text': 'A page', 'format': 'page', 'period': None, 'period_format': 'broadcast',
                'rsvp_template': None,
                'distribution_set': [{'member': member.pk, 'send_email': True, 'send_sms': True}],
            }), content_type='application/json')
        self.assertEqual(response.status_code, 201)
        async_task.assert_called_once_with(message_send, Message.objects.get().pk)

    def test_cert_notices_queue_the_task_for_each_notice_and_the_tasks_send_them_all(self):
        global_preferences_registry.manager()['general__cert_notice'] = True
        officer = self.make_member()
        mommy.make(Role, member=officer, role='OO')
        today = timezone.now().date()
        for days in (60, 10, -10):
            mommy.make(Cert, member=self.make_member(), expires_on=today + timedelta(days=days))
        with mock.patch('main.tasks.async_task') as async_task:
            cert_notice_check()
        notices = Message.objects.filter(format='cert_notice').order_by('pk')
        self.assertEqual(notices.count(), 3)
        self.assertEqual(async_task.call_args_list, [mock.call(message_send, notice.pk) for notice in notices])
        for task, message_id in (call.args for call in async_task.call_args_list):
            task(message_id)
        # The officer is copied on the notice of the cert that has expired.
        self.assertEqual(self.emails_sent_to(), ['member1@example.com', 'member2@example.com',
                                                 'member3@example.com', 'member4@example.com'])
        self.assertEqual(self.sms_sent_to(), [])
        self.assertFalse(OutboundEmail.unsent.exists())

    def test_the_patrol_reminder_queues_the_task_for_its_message(self):
        self.make_member(is_patrol_expected=True)
        with mock.patch('main.tasks.async_task') as async_task:
            patrol_reminder_email('Sign up for {{ month }}')
        reminder = Message.objects.get(format='patrol_reminder')
        async_task.assert_called_once_with(message_send, reminder.pk)
        message_send(reminder.pk)
        self.assertEqual(self.emails_sent_to(), ['member1@example.com'])

    def test_the_patrol_summary_queues_the_task_for_its_message(self):
        self.make_member(is_patrol_eligible=True)
        with mock.patch('main.tasks.async_task') as async_task:
            patrol_monthly_summary('Patrols in {{ month }}: {{ days }}')
        summary = Message.objects.get(format='patrol_summary')
        async_task.assert_called_once_with(message_send, summary.pk)
        message_send(summary.pk)
        self.assertEqual(self.emails_sent_to(), ['member1@example.com'])


@override_settings(TWILIO_SMS_FROM=['+15005550006'])
class OutgoingSmsTwilioTestCase(TestCase):
    def send_number_expect_code(self, number, code):
        self.number = number
        self.phone = mommy.make(Phone,
                                number=self.number,
                                make_m2m=True)
        self.distribution = mommy.make(Distribution,
                                       member=self.phone.member,
                                       send_email=False,
                                       send_sms=True,
                                       make_m2m=True)
        self.distribution.message.queue()
        message_send(self.distribution.message.pk)
        self.sms = self.distribution.outboundsms_set.first()
        self.assertEqual(self.sms.error_code, code)

    @unittest.skipUnless(os.environ['TWILIO_TEST_AUTH_TOKEN'], 'missing config')
    def test_send(self):
        old_path = settings.SMS_FILE_PATH
        settings.SMS_FILE_PATH = None
        # We need to override the client setting, but it is set up at
        # module load. Thus we need to overide the created
        # twilio_clent object.
        from django_twilio import client
        from twilio.rest import Client
        client.twilio_client = Client(os.environ['TWILIO_TEST_ACCOUNT_SID'],
                                      os.environ['TWILIO_TEST_AUTH_TOKEN'])

        self.send_number_expect_code('+15005550001', 21211) # invalid #
        self.send_number_expect_code('+15005550009', 21614) # incapable
        self.send_number_expect_code('+14058675309', None)  # Success

        settings.SMS_FILE_PATH = old_path
