"""Who the Page form lists for each kind of page, before the author changes anything.

The form's list is who gets paged unless the author unticks someone, so a change to these lists changes who a real
page reaches. Each test opens the form as a member and reads the list the page was given."""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from main.models import Distribution, Event, Message, Participant, RsvpTemplate, Unavailable
from main.tests.paging import PagingTestMixin, make_member


class PageFormTestCase(PagingTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.author = make_member(username='author')
        self.on_event = make_member(username='on-event')
        self.left_already = make_member(username='left-already')
        self.back_already = make_member(username='back-already')
        self.not_on_event = make_member(username='not-on-event')
        self.guest = make_member('G', username='guest')
        self.alum = make_member('MA', username='alum')
        event = Event.objects.create(type='operation', title='Lost hiker', location='Trailhead',
                                     start_at=timezone.now(), finish_at=timezone.now() + timedelta(hours=4))
        self.period = event.period_set.get()
        now = timezone.now()
        Participant.objects.create(period=self.period, member=self.on_event)
        Participant.objects.create(period=self.period, member=self.left_already, en_route_at=now)
        Participant.objects.create(period=self.period, member=self.back_already, en_route_at=now, return_home_at=now)
        Participant.objects.create(period=self.period, member=self.guest)
        for name in ('Heads Up', 'Available?', 'Left?', 'Returned?', 'Test'):
            RsvpTemplate.objects.create(name=name, prompt=name)
        self.client.force_login(self.author)

    def listed(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return {member.username for member in response.context['member_list'] or ()}, response.context

    def page_form(self, page_format):
        return self.listed('/message/add/?page_format={}&period={}'.format(page_format, self.period.id))

    def test_an_invitation_lists_every_member_who_takes_callouts(self):
        everyone = {'author', 'on-event', 'left-already', 'back-already', 'not-on-event'}
        for page_format, question in (('available', 'Available?'), ('headsUp', 'Heads Up')):
            with self.subTest(page_format=page_format):
                listed, context = self.page_form(page_format)
                # Members already on the event get the page too, and guests and former members do not.
                self.assertEqual(listed, everyone)
                self.assertEqual((context['period_format'], context['rsvp_template'].name), ('invite', question))

    def test_a_broadcast_lists_every_member_who_takes_callouts_and_asks_nothing(self):
        listed, context = self.page_form('broadcast')
        self.assertEqual(listed, {'author', 'on-event', 'left-already', 'back-already', 'not-on-event'})
        self.assertNotIn('rsvp_template', context)

    def test_a_left_page_lists_those_on_the_event_who_have_not_left(self):
        listed, context = self.page_form('leave')
        self.assertEqual(listed, {'on-event', 'guest'})
        self.assertEqual(context['rsvp_template'].name, 'Left?')

    def test_a_returned_page_lists_those_on_the_event_who_are_not_back(self):
        listed, context = self.page_form('return')
        self.assertEqual(listed, {'on-event', 'left-already', 'guest'})
        self.assertEqual(context['rsvp_template'].name, 'Returned?')

    def test_an_information_page_lists_everyone_on_the_event_guests_too(self):
        listed, _ = self.page_form('info')
        self.assertEqual(listed, {'on-event', 'left-already', 'back-already', 'guest'})

    def test_a_test_page_for_an_event_lists_only_the_members_on_it(self):
        listed, _ = self.page_form('test')
        self.assertEqual(listed, {'on-event', 'left-already', 'back-already'})

    def test_the_test_page_form_lists_only_its_author(self):
        listed, context = self.listed('/message/test/')
        self.assertEqual(listed, {'author'})
        self.assertEqual((context['period_format'], context['type']), ('test', 'test'))
        self.assertTrue(context['input'].startswith('Test page: '))

    def test_a_form_for_an_event_that_does_not_exist_is_not_found(self):
        self.assertEqual(self.client.get('/message/add/?page_format=info&period=987654321').status_code, 404)

    def page(self, period_format, answered=(), not_answered=()):
        message = Message.objects.create(author=self.author, text='Lost hiker.', format='page', period=self.period,
                                         period_format=period_format,
                                         rsvp_template=RsvpTemplate.objects.get(name='Available?'))
        for members, rsvp in ((answered, True), (not_answered, False)):
            for member in members:
                Distribution.objects.create(message=message, member=member, rsvp=rsvp, rsvp_answer=rsvp or None)
        return message

    def test_a_repage_lists_those_who_have_not_answered(self):
        message = self.page('leave', answered=[self.on_event], not_answered=[self.left_already, self.guest])
        listed, context = self.listed('/message/{}/repage/'.format(message.id))
        self.assertEqual(listed, {'left-already', 'guest'})
        self.assertEqual(context['input'], 'Repage: Lost hiker.')
        # The repage carries the first page's kind and question, and answers to either count for both.
        self.assertEqual((context['period_format'], context['rsvp_template'].name), ('leave', 'Available?'))
        self.assertEqual((context['linked_rsvp_id'], context['ancestry']), (message.id, str(message.id)))

    def test_a_repage_of_an_invitation_leaves_out_members_who_are_away_today(self):
        today = timezone.localdate()
        Unavailable.objects.create(member=self.not_on_event, start_on=today, end_on=today)
        message = self.page('invite', not_answered=[self.on_event, self.not_on_event])
        listed, _ = self.listed('/message/{}/repage/'.format(message.id))
        self.assertEqual(listed, {'on-event'})

    def test_a_repage_of_a_repage_names_every_page_before_it(self):
        first = self.page('invite', not_answered=[self.on_event])
        second = self.page('invite', not_answered=[self.on_event])
        Message.objects.filter(id=second.id).update(ancestry=str(first.id))
        _, context = self.listed('/message/{}/repage/'.format(second.id))
        self.assertEqual(context['ancestry'], '{}, {}'.format(first.id, second.id))

    def test_the_do_handover_form_lists_the_members_who_can_be_do(self):
        listed, context = self.listed('/action/become_do/')
        self.assertEqual(listed, {'author', 'on-event', 'left-already', 'back-already', 'not-on-event'})
        self.assertEqual((context['format'], context['period_format']), ('do_shift_starting', 'broadcast'))
        self.assertIn(self.author.full_name, context['input'])
