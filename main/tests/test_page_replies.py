"""What comes back after a page: a member's answer by email link or by text, and the delivery receipts from Twilio
and Mailgun.

Each test stores a page as the site does, lets the worker send it into the test's own folder and outbox, then posts
to the site what the member's browser, Twilio, or Mailgun would post."""
from datetime import timedelta

from django.core import mail
from django.test import override_settings
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry

from main.models import Distribution, Event, InboundSms, OutboundSms, Participant
from main.tests.paging import SIGNING_KEY, PagedTestCase, mailgun_receipt, make_member


class AnswerByLinkTestCase(PagedTestCase):
    """The Yes and No links in a page's email, which need no login."""

    def answer(self, distribution, answer, posted=None):
        path = '/unauth_rsvp/{}/{}/'.format(distribution.unauth_rsvp_token, answer)
        return self.client.post(path, {'rsvp': posted or answer})

    def test_opening_a_link_shows_a_button_and_records_nothing(self):
        distribution = self.page()
        response = self.client.get('/unauth_rsvp/{}/yes/'.format(distribution.unauth_rsvp_token))
        self.assertEqual(response.status_code, 200)
        # A mail program that opens every link to scan it must not answer for the member.
        distribution.refresh_from_db()
        self.assertFalse(distribution.rsvp)
        self.assertIsNone(self.participant())

    def test_yes_to_an_invitation_signs_the_member_up_and_no_takes_them_off(self):
        distribution = self.page('invite')
        self.assertContains(self.answer(distribution, 'yes'), 'RSVP yes to')
        self.assertIsNotNone(self.participant())
        distribution.refresh_from_db()
        self.assertEqual(distribution.rsvp_display(), 'Yes')

        self.assertContains(self.answer(distribution, 'no'), 'Canceled RSVP to')
        self.assertIsNone(self.participant())
        distribution.refresh_from_db()
        self.assertEqual(distribution.rsvp_display(), 'No')

    def test_no_to_an_invitation_from_someone_not_signed_up_is_recorded(self):
        distribution = self.page('invite')
        self.assertContains(self.answer(distribution, 'no'), 'RSVP no to')
        self.assertIsNone(self.participant())
        distribution.refresh_from_db()
        self.assertEqual(distribution.rsvp_display(), 'No')

    def test_yes_to_a_left_or_returned_page_records_the_time_and_no_clears_it(self):
        Participant.objects.create(period=self.period, member=self.member)
        for period_format, field, name in (('leave', 'en_route_at', 'Departure'),
                                           ('return', 'return_home_at', 'Return')):
            with self.subTest(period_format=period_format):
                distribution = self.page(period_format)
                self.assertContains(self.answer(distribution, 'yes'), '{} time recorded'.format(name))
                self.assertAlmostEqual(getattr(self.participant(), field), timezone.now(),
                                       delta=timedelta(minutes=1))
                self.assertContains(self.answer(distribution, 'no'), '{} time cleared'.format(name))
                self.assertIsNone(getattr(self.participant(), field))

    # TODO: this test fails today, and it is the test to turn on with the fix. For a left, returned, or information
    # page answered by someone who is not signed up, handle_distribution_rsvp logs request.body after the view has
    # read request.POST, which Django refuses. The member's answer is recorded, and the member sees a server error.
    #
    # def test_a_left_page_answered_by_someone_not_signed_up_says_so(self):
    #     distribution = self.page('leave')
    #     self.assertContains(self.answer(distribution, 'yes'), 'You were not found as a participant')
    #     self.assertIsNone(self.participant())

    def test_an_answer_to_an_information_page_changes_no_times(self):
        Participant.objects.create(period=self.period, member=self.member)
        distribution = self.page('info')
        self.assertContains(self.answer(distribution, 'yes'), 'Response yes to')
        self.assertIsNone(self.participant().en_route_at)
        self.assertIsNone(self.participant().return_home_at)

    def test_an_answer_to_a_test_page_signs_no_one_up(self):
        distribution = self.page('test')
        self.assertContains(self.answer(distribution, 'yes'), 'Test message response received.')
        self.assertIsNone(self.participant())
        distribution.refresh_from_db()
        self.assertEqual(distribution.rsvp_display(), 'Yes')

    def test_a_link_stops_working_after_a_day(self):
        distribution = self.page()
        Distribution.objects.filter(id=distribution.id).update(
            unauth_rsvp_expires_at=timezone.now() - timedelta(minutes=1))
        self.assertContains(self.answer(distribution, 'yes'), 'token expired')
        self.assertIsNone(self.participant())
        distribution.refresh_from_db()
        self.assertFalse(distribution.rsvp)

    def test_a_button_that_disagrees_with_its_link_records_nothing(self):
        distribution = self.page()
        self.assertContains(self.answer(distribution, 'yes', posted='no'), 'RSVP mismatch')
        self.assertIsNone(self.participant())

    def test_a_link_the_site_never_sent_is_not_found(self):
        self.page()
        response = self.client.post('/unauth_rsvp/00000000-0000-0000-0000-000000000000/yes/', {'rsvp': 'yes'})
        self.assertEqual(response.status_code, 404)

    def test_an_answer_to_a_repage_also_answers_the_first_page(self):
        first = self.page()
        repage = self.page(ancestry=str(first.message.id), linked_rsvp=first.message)
        self.answer(repage, 'yes')
        first.refresh_from_db()
        self.assertEqual(first.rsvp_display(), 'Yes')

    def test_an_answer_to_the_first_page_also_answers_its_repage(self):
        first = self.page()
        repage = self.page(ancestry=str(first.message.id), linked_rsvp=first.message)
        self.answer(first, 'no')
        repage.refresh_from_db()
        self.assertEqual(repage.rsvp_display(), 'No')

    def test_the_time_to_answer_counts_to_the_first_answer(self):
        distribution = self.page()
        Distribution.objects.filter(id=distribution.id).update(created_at=timezone.now() - timedelta(minutes=10))
        self.answer(distribution, 'yes')
        distribution.refresh_from_db()
        self.assertAlmostEqual(distribution.response_seconds, 600, delta=30)
        Distribution.objects.filter(id=distribution.id).update(created_at=timezone.now() - timedelta(minutes=50))
        self.answer(distribution, 'no')
        distribution.refresh_from_db()
        self.assertAlmostEqual(distribution.response_seconds, 600, delta=30)


class AnswerByTextTestCase(PagedTestCase):
    """A text the member sends back, which Twilio posts to /webhooks/sms/."""

    def setUp(self):
        super().setUp()
        global_preferences_registry.manager()['google__do_group'] = 'do@example.com'

    def reply(self, body, distribution=None, sender='+16505550141', to=None):
        """Post the member's text as Twilio does, to the number that the page came from."""
        if to is None:
            to = distribution.outboundsms_set.get().source
        mail.outbox.clear()
        response = self.client.post('/webhooks/sms/', {'To': to, 'From': sender, 'MessageSid': 'SM-made-up',
                                                       'Body': body})
        self.assertEqual(response.status_code, 200)
        return response

    def test_yes_signs_the_member_up_and_no_takes_them_off(self):
        distribution = self.page('invite')
        self.assertContains(self.reply('Yes', distribution), 'RSVP yes to')
        self.assertIsNotNone(self.participant())
        self.assertContains(self.reply('n', distribution), 'Canceled RSVP to')
        self.assertIsNone(self.participant())
        # A plain yes or no needs no one's attention.
        self.assertEqual(mail.outbox, [])

    def test_the_site_keeps_each_text_with_who_sent_it_and_the_page_it_answers(self):
        distribution = self.page('invite')
        self.reply('Yes', distribution)
        text = InboundSms.objects.get()
        self.assertEqual((text.member, text.outbound, text.body),
                         (self.member, distribution.outboundsms_set.get(), 'Yes'))
        self.assertEqual((text.yes, text.no, text.extra_info), (True, False, False))

    def test_an_answer_with_more_to_say_is_recorded_and_forwarded_to_the_do(self):
        distribution = self.page('invite')
        self.assertContains(self.reply('Yes, 40 minutes out', distribution), 'RSVP yes to')
        self.assertIsNotNone(self.participant())
        forwarded, = mail.outbox
        self.assertEqual(forwarded.to, ['do@example.com'])
        self.assertIn('Yes, 40 minutes out', forwarded.body)
        self.assertIn('+16505550141', forwarded.body)
        self.assertIn(distribution.message.time_slug, forwarded.subject)

    def test_a_text_that_is_neither_yes_nor_no_is_forwarded_and_records_no_answer(self):
        distribution = self.page('invite')
        self.assertContains(self.reply('On my way', distribution), 'Could not parse yes/no')
        self.assertIsNone(self.participant())
        distribution.refresh_from_db()
        self.assertFalse(distribution.rsvp)
        self.assertEqual(mail.outbox[0].to, ['do@example.com'])

    def test_a_text_after_a_page_without_a_question_is_forwarded_with_the_member_named(self):
        distribution = self.page('info', question=False)
        self.assertContains(self.reply('Yes', distribution), 'response ignored')
        self.assertEqual(InboundSms.objects.get().member, self.member)
        self.assertIn(str(self.member), mail.outbox[0].body)
        distribution.refresh_from_db()
        self.assertFalse(distribution.rsvp)

    def test_a_text_from_a_number_the_site_did_not_page_is_forwarded(self):
        distribution = self.page('invite')
        self.assertContains(self.reply('Yes', distribution, sender='+16505550199'), 'response ignored')
        self.assertIsNone(InboundSms.objects.get().member)
        self.assertIsNone(self.participant())
        self.assertIn('+16505550199', mail.outbox[0].body)

    def test_a_text_answers_the_newest_question_from_the_number_it_went_to(self):
        other_event = Event.objects.create(type='operation', title='Second search', location='Ridge',
                                           start_at=timezone.now(), finish_at=timezone.now() + timedelta(hours=4))
        first = self.page('invite')
        self.period = other_event.period_set.get()
        second = self.page('invite')
        # Questions take turns between the numbers, so each number leads back to one question.
        self.assertNotEqual(first.outboundsms_set.get().source, second.outboundsms_set.get().source)
        self.reply('Yes', first)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.rsvp, second.rsvp), (True, False))

    def test_a_text_does_not_answer_a_question_more_than_a_day_old(self):
        distribution = self.page('invite')
        OutboundSms.objects.update(created_at=timezone.now() - timedelta(hours=25))
        self.assertContains(self.reply('Yes', distribution), 'response ignored')
        self.assertIsNone(self.participant())

    # TODO: this test fails today, and it is the test to turn on with the fix. The site sets
    # DJANGO_TWILIO_FORGERY_PROTECTION = False ("Temporary fix for #128"), so it does not check Twilio's signature
    # on a text.
    #
    # def test_a_text_that_twilio_did_not_sign_is_refused(self):
    #     distribution = self.page('invite')
    #     response = self.client.post('/webhooks/sms/', {
    #         'To': distribution.outboundsms_set.get().source, 'From': '+16505550141', 'MessageSid': 'SM-forged',
    #         'Body': 'Yes'})
    #     self.assertEqual(response.status_code, 403)
    #     self.assertIsNone(self.participant())


class TextReceiptTestCase(PagedTestCase):
    """Twilio's report on each text, posted to /webhooks/sms_callback/."""

    def receipt(self, sid, status, **fields):
        return self.client.post('/webhooks/sms_callback/', {'MessageSid': sid, 'MessageStatus': status, **fields})

    def test_a_delivered_receipt_marks_the_text_delivered(self):
        sms = self.page().outboundsms_set.get()
        self.assertFalse(sms.delivered)
        self.assertEqual(self.receipt(sms.sid, 'sent').status_code, 200)
        sms.refresh_from_db()
        self.assertEqual((sms.status, sms.delivered), ('sent', False))
        self.assertEqual(self.receipt(sms.sid, 'delivered').status_code, 200)
        sms.refresh_from_db()
        self.assertEqual((sms.status, sms.delivered), ('delivered', True))

    def test_a_failed_receipt_keeps_twilios_error_code(self):
        sms = self.page().outboundsms_set.get()
        self.assertEqual(self.receipt(sms.sid, 'undelivered', ErrorCode='30003').status_code, 200)
        sms.refresh_from_db()
        self.assertEqual((sms.status, sms.delivered, sms.error_code), ('undelivered', False, 30003))

    def test_the_message_page_counts_the_delivered_copies(self):
        distribution = self.page()
        self.receipt(distribution.outboundsms_set.get().sid, 'delivered')
        self.client.force_login(make_member())
        response = self.client.get('/message/{}/'.format(distribution.message.id))
        self.assertEqual(response.context['stats'], '1 sent, 1 delivered, 0 RSVPed')

    # TODO: this test fails today, and it is the test to turn on with the fix. sms_callback looks the text up with
    # OutboundSms.objects.get(), so a receipt for a text the site does not know gives a server error, and Twilio
    # reports a failing webhook.
    #
    # def test_a_receipt_for_a_text_the_site_does_not_know_is_not_a_server_error(self):
    #     self.page()
    #     self.assertLess(self.receipt('SM-not-ours', 'delivered').status_code, 500)


@override_settings(ANYMAIL={'WEBHOOK_SECRET': 'hook:made-up', 'MAILGUN_WEBHOOK_SIGNING_KEY': SIGNING_KEY})
class EmailReceiptTestCase(PagedTestCase):
    """Mailgun's report on each email, posted to /webhooks/anymail/mailgun/tracking/."""

    def receipt(self, message_id, event, **fields):
        return mailgun_receipt(self.client, message_id, event, **fields)

    def sent_email(self):
        """The member's email of a page, with the id Mailgun would give it."""
        email = self.page().outboundemail_set.get()
        email.sid = '<20240615.made-up@mail.example>'
        email.save()
        return email

    def test_a_delivered_receipt_marks_the_email_delivered(self):
        email = self.sent_email()
        self.assertEqual(self.receipt(email.sid, 'delivered').status_code, 200)
        email.refresh_from_db()
        self.assertEqual((email.status, email.delivered, email.opened), ('delivered', True, False))

    def test_an_opened_receipt_marks_the_email_opened(self):
        email = self.sent_email()
        self.assertEqual(self.receipt(email.sid, 'opened').status_code, 200)
        email.refresh_from_db()
        self.assertEqual((email.status, email.opened), ('opened', True))

    def test_a_failed_receipt_keeps_mailguns_reason(self):
        email = self.sent_email()
        response = self.receipt(email.sid, 'failed', severity='permanent', reason='bounce',
                                **{'delivery-status': {'description': 'No such mailbox'}})
        self.assertEqual(response.status_code, 200)
        email.refresh_from_db()
        self.assertEqual((email.status, email.delivered), ('bounced', False))
        self.assertEqual(email.error_message, 'No such mailbox')

    def test_a_receipt_signed_with_another_key_is_refused(self):
        email = self.sent_email()
        self.assertEqual(self.receipt(email.sid, 'delivered', key='another-key').status_code, 400)
        email.refresh_from_db()
        self.assertFalse(email.delivered)

    def test_a_receipt_with_the_wrong_password_is_refused(self):
        email = self.sent_email()
        self.assertEqual(self.receipt(email.sid, 'delivered', password='wrong').status_code, 400)
        email.refresh_from_db()
        self.assertFalse(email.delivered)

    # TODO: this test fails today, and it is the test to turn on with the fix. handle_outbound_email_tracking looks
    # the email up with OutboundEmail.objects.get(), so a receipt for an email that is not a page (a password reset,
    # for one) gives a server error, and Mailgun keeps sending the receipt again.
    #
    # def test_a_receipt_for_an_email_that_is_not_a_page_is_not_a_server_error(self):
    #     self.sent_email()
    #     self.client.raise_request_exception = False
    #     self.assertLess(self.receipt('<not-a-page@mail.example>', 'delivered').status_code, 500)
