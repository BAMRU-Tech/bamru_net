from django.test import Client, TestCase
from django.utils import timezone
from model_mommy import mommy

from main.models import DoAvailable, Member, MemberStatusType
from main.tasks import set_do

from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch


class DoBasicTestCase(TestCase):
    def assertDoYearStarts(self, year, month, day):
        date = DoAvailable.year_start(year)
        self.assertEqual(date.month, month)
        self.assertEqual(date.day, day)

    def test_historical_year_start(self):
        # Test that we're maintaining consistency with history
        self.assertDoYearStarts(2004, 1, 6)
        self.assertDoYearStarts(2005, 1, 4)
        self.assertDoYearStarts(2006, 1, 3)
        self.assertDoYearStarts(2007, 1, 2)
        self.assertDoYearStarts(2008, 1, 1)
        self.assertDoYearStarts(2009, 1, 6)
        self.assertDoYearStarts(2010, 1, 5)
        self.assertDoYearStarts(2011, 1, 4)
        self.assertDoYearStarts(2012, 1, 3)
        self.assertDoYearStarts(2013, 1, 1)
        self.assertDoYearStarts(2014, 12, 31)
        self.assertDoYearStarts(2015, 12, 30)
        self.assertDoYearStarts(2016, 12, 29)
        self.assertDoYearStarts(2017, 12, 27)
        self.assertDoYearStarts(2018, 12, 26)
        self.assertDoYearStarts(2019, 12, 25)
        self.assertDoYearStarts(2020, 12, 31)
        self.assertDoYearStarts(2021, 12, 29)

    def test_every_minute_of_a_shift_belongs_to_that_shift(self):
        # The first and the last minute of every shift from 2020 to 2031, which takes in each change of DO year,
        # each change of quarter, a year of 53 weeks (2024), and both changes of the clocks.
        wrong = []
        for year in range(2020, 2032):
            for quarter in range(1, 5):
                for week in DoAvailable.weeks(year, quarter):
                    shift = {'year': year, 'quarter': quarter, 'week': week}
                    for minute in (DoAvailable.shift_start(**shift), DoAvailable.shift_end(**shift)):
                        # The site's clock gives the time in UTC, so the test does too.
                        now = timezone.make_aware(minute).astimezone(dt_timezone.utc)
                        found = DoAvailable.current_shift_dict(now)
                        if found != shift:
                            wrong.append((minute.isoformat(), shift, found))
        self.assertEqual(wrong, [])

    def test_the_first_morning_of_the_do_year_has_its_scheduled_do(self):
        # 29 December 2026 at 10:00 Pacific: two hours into the first shift of the 2027 DO year.
        now = timezone.make_aware(datetime(2026, 12, 29, 10, 0)).astimezone(dt_timezone.utc)
        do = mommy.make(Member)
        next_do = mommy.make(Member)
        DoAvailable.objects.create(member=do, year=2027, quarter=1, week=1, available=True, assigned=True)
        DoAvailable.objects.create(member=next_do, year=2027, quarter=1, week=2, available=True, assigned=True)
        with patch('django.utils.timezone.now', return_value=now):
            self.assertEqual(DoAvailable.current_scheduled_do(), do)
            self.assertEqual(DoAvailable.next_scheduled_do(), next_do)

    def test_shifts(self):
        shifts = [(y, q, w)
                  for y in range(2004, 2100)
                  for q in range(1, 5)
                  for w in range(1, DoAvailable.num_weeks_in_quarter(y, q)+1)]

        for shift, next_shift in zip(shifts, shifts[1:]):
            shift_start = DoAvailable.shift_start(shift[0], shift[1], shift[2])
            self.assertEqual(shift_start.weekday(), 1)

            shift_end = DoAvailable.shift_end(shift[0], shift[1], shift[2])
            next_shift_start = DoAvailable.shift_start(next_shift[0], next_shift[1], next_shift[2])
            self.assertEqual(shift_end, next_shift_start - timedelta(minutes=1))


    def check_current(self, dt, year, quarter, week):
        tz = timezone.make_aware(dt)
        with patch.object(timezone, 'now', return_value=tz):
            self.assertEqual(DoAvailable.current_year(), year)
            self.assertEqual(DoAvailable.current_quarter(), quarter)
            self.assertEqual(DoAvailable.current_week(), week)

    def test_current(self):
        # Check that some dates would show the correct y,q,w
        self.check_current(datetime(2020, 4, 1), 2020, 2, 1)
        self.check_current(datetime(2020, 1, 1), 2020, 1, 1)
        self.check_current(datetime(2019, 12, 25), 2019, 4, 14)
        self.check_current(datetime(2018, 12, 31), 2019, 1, 1)
        self.check_current(datetime(2012, 1, 1), 2011, 4, 13)


class SetDoTestCase(TestCase):
    """set_do makes only current members DO. Removing works for anyone."""
    def set_do(self, member, is_do):
        with patch('main.tasks.groups.get_do_group') as get_do_group, patch('main.tasks.DoLog.current_do_log'):
            set_do(member.pk, is_do)
        member.refresh_from_db()
        return get_do_group

    def testCurrentMemberBecomesDo(self):
        member = mommy.make(Member, status=MemberStatusType.objects.get(short='FM'), is_current_do=False)
        self.set_do(member, True)
        self.assertTrue(member.is_current_do)

    def testOthersDoNot(self):
        for status in ('MA', 'MN', 'G', 'GA', 'GN'):
            with self.subTest(status=status):
                member = mommy.make(Member, status=MemberStatusType.objects.get(short=status), is_current_do=False)
                get_do_group = self.set_do(member, True)
                self.assertFalse(member.is_current_do)
                get_do_group.assert_not_called()

    def testMemberAlumIsStillRemoved(self):
        member = mommy.make(Member, status=MemberStatusType.objects.get(short='MA'), is_current_do=True)
        self.set_do(member, False)
        self.assertFalse(member.is_current_do)
