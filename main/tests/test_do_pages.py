"""The DO schedule and the page that takes someone off the DO list: what each request stores and queues.

Becoming the DO goes through a page or an AHC tick (test_page_send, test_ahc_do), and test_do covers the task that
changes the DO's Google group. The tests here stop at the queue, so none of them reaches Google."""
from django.core import mail
from rest_framework.test import APITestCase

from main.models import DoAvailable
from main.tests.paging import PagingTestMixin, make_member


class DoPagesTestCase(PagingTestMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.member = make_member()
        self.scheduler = make_member(roles=['DOS'])
        self.do = make_member(is_current_do=True)
        self.client.force_login(self.member)

    def test_the_status_page_shows_who_is_do_now(self):
        response = self.client.get('/do_ahc_status/')
        self.assertEqual(list(response.context['current_dos']), [self.do])

    def test_taking_someone_off_the_do_list_queues_the_change_for_the_worker(self):
        response = self.client.post('/do_ahc_status/', {'id': self.do.id})
        self.assertEqual((response.status_code, response.content), (200, b'removed'))
        self.assertEqual(self.queued_tasks(), [('main.tasks.set_do', (self.do.id, False))])
        # The request itself changes nothing and tells no one.
        self.do.refresh_from_db()
        self.assertTrue(self.do.is_current_do)
        self.assertEqual((mail.outbox, self.texts()), ([], []))

    def test_a_request_that_names_no_one_queues_nothing(self):
        self.assertEqual(self.client.post('/do_ahc_status/').status_code, 400)
        self.assertEqual(self.queued_tasks(), [])

    def test_asking_for_a_members_quarter_makes_a_row_for_each_of_its_weeks(self):
        path = '/api/do/?member={}&year=2024&quarter=1'.format(self.member.id)
        for _ in range(2):  # The second request finds the rows and adds none.
            self.assertEqual(self.client.get(path).status_code, 200)
            weeks = DoAvailable.objects.filter(member=self.member, year=2024, quarter=1)
            self.assertEqual(sorted(weeks.values_list('week', flat=True)), list(DoAvailable.weeks(2024, 1)))

    def test_a_member_says_which_weeks_they_can_take_and_only_the_scheduler_assigns_one(self):
        week = DoAvailable.objects.create(member=self.member, year=2024, quarter=1, week=1)
        path = '/api/do/{}/'.format(week.id)
        self.assertEqual(self.client.patch(path, {'available': True, 'assigned': True}, format='json').status_code, 200)
        week.refresh_from_db()
        self.assertEqual((week.available, week.assigned), (True, False))

        self.client.force_login(self.scheduler)
        self.assertEqual(self.client.patch(path, {'assigned': True}, format='json').status_code, 200)
        week.refresh_from_db()
        self.assertTrue(week.assigned)

    def test_no_one_moves_a_week_to_another_member_or_date(self):
        week = DoAvailable.objects.create(member=self.member, year=2024, quarter=1, week=1)
        self.client.force_login(self.scheduler)
        self.client.patch('/api/do/{}/'.format(week.id), {'member': self.do.id, 'week': 2, 'year': 2025},
                          format='json')
        week.refresh_from_db()
        self.assertEqual((week.member, week.week, week.year), (self.member, 1, 2024))
