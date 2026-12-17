"""Sending a page: what the site stores and queues when a member posts one, and the texts and emails its worker
then sends.

The tests post a page as the Page form does (to /api/messages/), then run the queued task as the worker would. The
test runner keeps every text in a file and every email in memory, so no page here reaches a phone or an inbox."""
from datetime import timedelta
from unittest import mock

from anymail.message import AnymailMessage
from django.core import mail
from django.utils import timezone
from rest_framework.test import APITestCase

from main.models import Distribution, Email, Event, Message, OutboundEmail, OutboundSms, Phone, RsvpTemplate
from main.tasks import message_send
from main.tests.paging import HOSTNAME, SMS_FROM, PagingTestMixin, make_member


class SendAPageTestCase(PagingTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.author = make_member(first_name='Ada', last_name='Author')
        self.ann = make_member(phones=['+16505550121'], emails=['ann@example.com'])
        self.bob = make_member(phones=['+16505550122'], emails=['bob@example.com'])
        self.event = Event.objects.create(type='operation', title='Lost hiker', location='Trailhead',
                                          start_at=timezone.now(), finish_at=timezone.now() + timedelta(hours=4))
        self.period = self.event.period_set.get()
        self.question = RsvpTemplate.objects.create(name='Available?', prompt='Are you available?',
                                                    yes_prompt='Yes, I can go', no_prompt='No, I cannot')
        self.client.force_login(self.author)

    def post_page(self, to, text='Lost hiker at the trailhead.', rsvp_template=None, page_format='page', **fields):
        """Post a page as the Page form does. `to` gives each member's (send_email, send_sms)."""
        body = {'text': text, 'format': page_format, 'period': self.period.id, 'period_format': 'invite',
                'rsvp_template': rsvp_template,
                'distribution_set': [{'member': member.id, 'send_email': send_email, 'send_sms': send_sms}
                                     for member, (send_email, send_sms) in to.items()],
                **fields}
        response = self.client.post('/api/messages/', body, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        return Message.objects.get(id=response.json()['id'])

    def test_posting_a_page_stores_it_and_queues_one_send(self):
        message = self.post_page({self.ann: (True, True), self.bob: (True, True)})
        self.assertEqual(message.author, self.author)
        self.assertEqual({distribution.member for distribution in message.distribution_set.all()},
                         {self.ann, self.bob})
        self.assertEqual(OutboundSms.unsent.count(), 2)
        self.assertEqual(OutboundEmail.unsent.count(), 2)
        self.assertEqual(self.queued_tasks(), [('main.tasks.message_send', (message.id,))])
        # The request itself sends nothing: the worker does.
        self.assertEqual(self.texts(), [])
        self.assertEqual(mail.outbox, [])

    def test_the_worker_sends_each_member_one_text_and_one_email(self):
        message = self.post_page({self.ann: (True, True), self.bob: (True, True)})
        self.run_queued_tasks()

        texts = self.texts()
        self.assertEqual(sorted(text['to'] for text in texts), ['+16505550121', '+16505550122'])
        for text in texts:
            self.assertEqual(text['body'], 'Lost hiker at the trailhead.')
            self.assertIn(text['from_'], SMS_FROM)
            self.assertEqual(text['status_callback'], 'http://{}/webhooks/sms_callback/'.format(HOSTNAME))

        self.assertEqual(sorted(email.to[0] for email in mail.outbox), ['ann@example.com', 'bob@example.com'])
        for email in mail.outbox:
            self.assertEqual(email.body, 'Lost hiker at the trailhead.')
            self.assertIn(message.time_slug, email.subject)
            html = email.alternatives[0][0]
            self.assertIn('http://{}/event/{}/'.format(HOSTNAME, self.event.id), html)
            self.assertIn('Ada Author', html)

        for sent in list(OutboundSms.objects.all()) + list(OutboundEmail.objects.all()):
            self.assertTrue(sent.sending_started)
            self.assertTrue(sent.sid)
            self.assertEqual(sent.error_message, '')
        self.assertEqual({sms.destination for sms in OutboundSms.objects.all()}, {'+16505550121', '+16505550122'})

    def test_a_member_gets_only_the_kinds_of_page_the_author_ticked(self):
        self.post_page({self.ann: (True, False), self.bob: (False, True)})
        self.run_queued_tasks()
        self.assertEqual([text['to'] for text in self.texts()], ['+16505550122'])
        self.assertEqual([email.to for email in mail.outbox], [['ann@example.com']])

    def test_a_phone_or_address_that_is_not_for_pages_gets_nothing(self):
        Phone.objects.create(member=self.ann, number='+16505550131', pagable=False)
        Email.objects.create(member=self.ann, address='ann-not-for-pages@example.com', pagable=False)
        Phone.objects.create(member=self.ann, number='+16505550132', pagable=True)
        self.post_page({self.ann: (True, True)})
        self.run_queued_tasks()
        self.assertEqual(sorted(text['to'] for text in self.texts()), ['+16505550121', '+16505550132'])
        self.assertEqual([email.to for email in mail.outbox], [['ann@example.com']])

    def test_running_the_send_again_sends_nothing_more(self):
        self.post_page({self.ann: (True, True)})
        self.run_queued_tasks()
        message_send(0)
        self.assertEqual(len(self.texts()), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_a_send_picks_up_every_page_that_is_waiting(self):
        self.post_page({self.ann: (True, True)}, text='First page.')
        self.post_page({self.bob: (True, True)}, text='Second page.')
        message_send(0)
        self.assertEqual(sorted(text['body'] for text in self.texts()), ['First page.', 'Second page.'])
        self.assertEqual(sorted(email.body for email in mail.outbox), ['First page.', 'Second page.'])

    def test_a_page_with_a_question_emails_a_link_for_each_answer(self):
        message = self.post_page({self.ann: (True, False)}, rsvp_template='Available?')
        self.assertEqual(message.rsvp_template, self.question)
        self.run_queued_tasks()
        distribution = Distribution.objects.get(message=message, member=self.ann)
        html = mail.outbox[0].alternatives[0][0]
        for answer, prompt in (('yes', 'Yes, I can go'), ('no', 'No, I cannot')):
            link = '<a href="http://{}/unauth_rsvp/{}/{}/">{}</a>'.format(
                HOSTNAME, distribution.unauth_rsvp_token, answer, prompt)
            self.assertIn(link, html)
        # The links work for a day.
        expires_in = distribution.unauth_rsvp_expires_at - timezone.now()
        self.assertAlmostEqual(expires_in.total_seconds(), 24 * 3600, delta=60)

    def test_a_page_without_a_question_emails_no_answer_links(self):
        self.post_page({self.ann: (True, False)})
        self.run_queued_tasks()
        self.assertNotIn('unauth_rsvp', mail.outbox[0].alternatives[0][0])

    def test_pages_with_a_question_take_turns_between_the_numbers(self):
        # A reply by text names no page, so the site matches it to the last question sent from the number replied
        # to. Two questions in a row therefore come from different numbers.
        for _ in range(2):
            self.post_page({self.ann: (False, True)}, rsvp_template='Available?')
        self.run_queued_tasks()
        first, second = (text['from_'] for text in self.texts())
        self.assertNotEqual(first, second)
        self.assertEqual({first, second}, set(SMS_FROM))

    def test_pages_without_a_question_stay_on_one_number(self):
        for _ in range(2):
            self.post_page({self.ann: (False, True)})
        self.run_queued_tasks()
        first, second = (text['from_'] for text in self.texts())
        self.assertEqual(first, second)

    def test_a_question_the_site_does_not_know_still_sends_the_page(self):
        message = self.post_page({self.ann: (True, True)}, rsvp_template='No such question')
        self.assertIsNone(message.rsvp_template)
        self.run_queued_tasks()
        self.assertEqual(len(self.texts()), 1)
        self.assertEqual(len(mail.outbox), 1)

    def test_a_do_shift_page_also_queues_making_its_author_the_do(self):
        message = self.post_page({self.ann: (True, True)}, page_format='do_shift_starting')
        self.assertEqual(self.queued_tasks(), [('main.tasks.message_send', (message.id,)),
                                               ('main.tasks.set_do', (self.author.id, True))])

    def test_any_other_page_leaves_the_do_alone(self):
        self.post_page({self.ann: (True, True)})
        self.assertNotIn('main.tasks.set_do', [name for name, _ in self.queued_tasks()])

    def test_an_email_the_mail_service_refuses_is_marked_and_the_rest_still_go(self):
        send = AnymailMessage.send

        def refuse_ann(email, *args, **kwargs):
            if email.to == ['ann@example.com']:
                raise ConnectionError('The mail service did not answer.')
            return send(email, *args, **kwargs)

        self.post_page({self.ann: (True, False), self.bob: (True, False)})
        with mock.patch.object(AnymailMessage, 'send', refuse_ann):
            self.run_queued_tasks()
        self.assertEqual([email.to for email in mail.outbox], [['bob@example.com']])
        refused = OutboundEmail.objects.get(email__address='ann@example.com')
        self.assertEqual(refused.status, 'Anymail exception')
        self.assertEqual(refused.error_message, 'The mail service did not answer.')
        # The site does not try the refused email again by itself.
        message_send(0)
        self.assertEqual(len(mail.outbox), 1)

    # TODO: this test fails today, and it is the test to turn on with the fix. OutboundSms.send() reads the number
    # before its try block, so a number the site cannot read stops message_send with an error. The texts and emails
    # after it wait until the worker runs the task again, which is at least 200 seconds later (Q_CLUSTER's retry).
    # A phone saved through the site always has a number the site can read; one changed in the database, or
    # imported, may not.
    #
    # def test_a_number_the_site_cannot_read_does_not_stop_the_other_texts(self):
    #     Phone.objects.filter(member=self.ann).update(number='not a number')
    #     self.post_page({self.ann: (False, True), self.bob: (False, True)})
    #     self.run_queued_tasks()
    #     self.assertEqual([text['to'] for text in self.texts()], ['+16505550122'])
