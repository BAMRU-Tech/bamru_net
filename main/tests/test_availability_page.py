"""The Team Availability page: how many days it shows, and which of them a member is away for."""
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry
from model_mommy import mommy

from main.models import Member, Unavailable
from main.tests.test_edit_pages import status


class AvailabilityPageTestCase(TestCase):
    def setUp(self):
        # The cache also keeps the settings, and it outlives the test's own database changes.
        self.addCleanup(cache.clear)
        self.member = mommy.make(Member, first_name='Ann', last_name='Member', status=status('TM'))
        self.client.force_login(self.member)
        self.today = timezone.now().today().date()

    def days_shown(self, query=''):
        response = self.client.get('/availability/' + query)
        self.assertEqual(response.status_code, 200)
        return response.context['headers']

    def row(self):
        """The member's row as the page draws it."""
        rows = self.client.get('/availability/').context['member_list']
        return next(member for member in rows if member.id == self.member.id)

    def test_the_page_shows_a_week_from_today(self):
        self.assertEqual(self.days_shown(), [self.today + timedelta(days=day) for day in range(7)])

    def test_the_page_shows_the_number_of_days_the_unit_has_set(self):
        global_preferences_registry.manager()['general__availability_days'] = 10
        self.assertEqual(len(self.days_shown()), 10)

    def test_the_address_can_ask_for_another_number_of_days(self):
        self.assertEqual(len(self.days_shown('?days=3')), 3)

    def test_a_number_of_days_the_page_cannot_show_gives_the_units_number(self):
        for days in ('abc', '0', '-2', '400', ''):
            with self.subTest(days=days):
                self.assertEqual(len(self.days_shown('?days=' + days)), 7)

    def test_a_setting_out_of_range_still_shows_a_page(self):
        for setting, shown in ((0, 1), (400, 31)):
            with self.subTest(setting=setting):
                global_preferences_registry.manager()['general__availability_days'] = setting
                self.assertEqual(len(self.days_shown()), shown)

    def test_time_away_that_ends_on_the_last_day_shows_on_that_day_only(self):
        Unavailable.objects.create(member=self.member, start_on=self.today + timedelta(days=6),
                                   end_on=self.today + timedelta(days=6), comment='Trip')
        member = self.row()
        self.assertEqual(member.days, [''] * 6 + ['Trip'])
        self.assertFalse(getattr(member, 'end_date', None))

    def test_time_away_that_runs_past_the_last_day_shows_its_return_date(self):
        back = self.today + timedelta(days=9)
        Unavailable.objects.create(member=self.member, start_on=self.today + timedelta(days=5), end_on=back,
                                   comment='Trip')
        member = self.row()
        self.assertEqual(member.days, [''] * 5 + ['Trip'] * 2)
        self.assertEqual(member.end_date, back)
