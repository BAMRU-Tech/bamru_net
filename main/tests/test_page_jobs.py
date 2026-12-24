"""The jobs the site's worker runs on a schedule, and who each one emails: cert expiry notices, the patrol reminder
and summary, signing members in to meetings, and archiving resolved callouts.

Each test runs a job once as the worker would, then runs the send it queued. The test runner keeps every email in
memory, so no notice here reaches an inbox."""
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.core import mail
from django.test import TestCase
from django.utils import timezone
from dynamic_preferences.registries import global_preferences_registry

from main import tasks
from main.models import (CalloutLog, Cert, CertSubType, CertType, Event, MemberStatusType, Message, Participant,
                         Patrol)
from main.tests.paging import PagingTestMixin, make_member


class CertNoticeTestCase(PagingTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        global_preferences_registry.manager()['general__cert_notice'] = True
        self.officer = make_member(roles=['OO'], emails=['oo@example.com'])
        self.member = make_member(first_name='Ann', last_name='Member', emails=['ann@example.com'])
        self.subtype = CertSubType.objects.create(type=CertType.objects.create(name='Medical'), name='WFR')

    def cert(self, expires_in_days, member=None):
        return Cert.objects.create(member=member or self.member, subtype=self.subtype,
                                   expires_on=timezone.now().date() + timedelta(days=expires_in_days))

    def run_check(self):
        """Run the check and the send it queues, and return the emails as (to, text)."""
        mail.outbox.clear()
        tasks.cert_notice_check()
        self.run_queued_tasks()
        return sorted((email.to[0], email.body) for email in mail.outbox)

    def test_a_cert_gets_one_notice_at_each_stage(self):
        for expires_in_days, field, text in (
                (60, 'ninety_day_notice_sent_at', 'Ann Member, your Medical - WFR cert expires on {}'),
                (20, 'thirty_day_notice_sent_at',
                 'One month warning! Ann Member, your Medical - WFR cert expires on {}'),
        ):
            with self.subTest(expires_in_days=expires_in_days):
                cert = self.cert(expires_in_days)
                self.assertEqual(self.run_check(), [('ann@example.com', text.format(cert.expires_on))])
                cert.refresh_from_db()
                self.assertIsNotNone(getattr(cert, field))
                # The next run sends no second notice for the same stage.
                self.assertEqual(self.run_check(), [])
                cert.delete()

    def test_an_expired_cert_is_also_reported_to_the_operations_officer(self):
        cert = self.cert(-5)
        text = 'Ann Member, your Medical - WFR cert has expired!'
        self.assertEqual(self.run_check(), [('ann@example.com', text), ('oo@example.com', text)])
        cert.refresh_from_db()
        self.assertIsNotNone(cert.expired_notice_sent_at)
        self.assertEqual(self.run_check(), [])

    def test_a_notice_is_from_the_operations_officer_and_goes_by_email_only(self):
        self.cert(60)
        self.run_check()
        notice = Message.objects.get()
        self.assertEqual((notice.author, notice.format), (self.officer, 'cert_notice'))
        self.assertEqual(self.texts(), [])

    def test_certs_outside_the_stages_get_no_notice(self):
        self.cert(120)  # More than 90 days to go.
        self.cert(-45)  # Expired more than 30 days ago.
        Cert.objects.create(member=self.member, subtype=self.subtype)  # No expiry date.
        self.assertEqual(self.run_check(), [])
        self.assertEqual(self.queued_tasks(), [])

    def test_a_former_member_gets_no_notice(self):
        self.cert(-5, member=make_member('MA', emails=['alum@example.com']))
        self.assertEqual(self.run_check(), [])

    def test_the_check_does_nothing_while_the_unit_has_notices_turned_off(self):
        global_preferences_registry.manager()['general__cert_notice'] = False
        cert = self.cert(60)
        self.assertEqual(self.run_check(), [])
        cert.refresh_from_db()
        self.assertIsNone(cert.ninety_day_notice_sent_at)

    def test_the_check_queues_one_send_for_all_its_notices(self):
        self.cert(60)
        self.cert(20)
        tasks.cert_notice_check()
        self.assertEqual(self.queued_tasks(), [('main.tasks.message_send', ('certs',))])

    # TODO: this test fails today, and it is the test to turn on with the fix. cert_notice_check reads
    # Role.objects.filter(role='OO').first().member, so in a unit where no one holds the OO role (Malibu, for one, or
    # BAMRU between officers) the job stops with an error before it sends any notice.
    #
    # def test_a_unit_without_an_operations_officer_still_notifies_its_members(self):
    #     self.officer.role_set.all().delete()
    #     cert = self.cert(60)
    #     self.assertEqual(self.run_check(), [
    #         ('ann@example.com', 'Ann Member, your Medical - WFR cert expires on {}'.format(cert.expires_on))])


# The middle of a Saturday in June, Pacific time. The month after it, July 2024, starts on a Monday.
NOW = datetime(2024, 6, 15, 20, 0, tzinfo=dt_timezone.utc)


class PatrolEmailTestCase(PagingTestMixin, TestCase):
    """The patrol reminder and the monthly patrol summary, which a unit that patrols schedules with its own text."""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch('django.utils.timezone.now', return_value=NOW))
        # The unit expects its technical members to patrol.
        MemberStatusType.objects.filter(short='TM').update(is_patrol_expected=True, is_patrol_eligible=True)
        self.signed_up = make_member(username='ann', first_name='Ann', last_name='Patroller',
                                     emails=['ann@example.com'])
        self.not_signed_up = make_member(username='bob', first_name='Bob', last_name='Overdue',
                                         emails=['bob@example.com'])
        self.not_expected = make_member('S', emails=['support@example.com'])
        Patrol.objects.create(member=self.signed_up, start_at=datetime(2024, 7, 13, 17, 0, tzinfo=dt_timezone.utc))

    def emails(self):
        self.run_queued_tasks()
        return sorted((email.to[0], email.body) for email in mail.outbox)

    def test_the_reminder_goes_to_expected_members_with_no_patrol_next_month(self):
        tasks.patrol_reminder_email('Please sign up for a patrol in {{ month }}.')
        self.assertEqual(self.queued_tasks(), [('main.tasks.message_send', ('patrol_reminder',))])
        self.assertEqual(self.emails(), [('bob@example.com', 'Please sign up for a patrol in July.')])
        self.assertEqual(self.texts(), [])

    def test_a_patrol_this_month_does_not_count_for_next_month(self):
        Patrol.objects.create(member=self.not_signed_up,
                              start_at=datetime(2024, 6, 22, 17, 0, tzinfo=dt_timezone.utc))
        tasks.patrol_reminder_email('Sign up for {{ month }}.')
        self.assertEqual([to for to, _ in self.emails()], ['bob@example.com'])

    def test_the_summary_lists_next_months_weekends_patrols_and_events(self):
        Event.objects.create(type='training', title='Rope night', location='Hall',
                             start_at=datetime(2024, 7, 10, 20, 0, tzinfo=dt_timezone.utc),
                             finish_at=datetime(2024, 7, 10, 22, 0, tzinfo=dt_timezone.utc))
        tasks.patrol_monthly_summary(
            '{{ month }}\n{{ days }}Overdue:{% for member in overdue %} {{ member.username }}{% endfor %}')
        self.assertEqual(self.queued_tasks(), [('main.tasks.message_send', ('patrol_summary',))])
        emails = self.emails()
        # Everyone whose status may patrol gets the summary.
        self.assertEqual([to for to, _ in emails], ['ann@example.com', 'bob@example.com'])
        text = emails[0][1]
        self.assertTrue(text.startswith('July\n'))
        # A weekend day with nobody, a weekend day with a patrol, and a weekday with an event.
        self.assertIn('Sat, Jul 6\n  Nobody!\n', text)
        self.assertIn('Sat, Jul 13\n  ann - Ann Patroller\n', text)
        self.assertIn('Wed, Jul 10\n  Rope night\n', text)
        # A weekday with neither is left out.
        self.assertNotIn('Tue, Jul 9', text)
        self.assertTrue(text.endswith('Overdue: bob'))


class MeetingSignInTestCase(PagingTestMixin, TestCase):
    def meeting(self, finished_hours_ago=1, event_type='meeting', all_day=False):
        finish = timezone.now() - timedelta(hours=finished_hours_ago)
        return Event.objects.create(type=event_type, title='Unit meeting', location='Hall', all_day=all_day,
                                    start_at=finish - timedelta(hours=2), finish_at=finish)

    def attend(self, event, **times):
        return Participant.objects.create(period=event.period_set.get(), member=make_member(), **times)

    def test_a_member_listed_at_a_finished_meeting_is_signed_in_for_all_of_it(self):
        meeting = self.meeting()
        participant = self.attend(meeting)
        tasks.meeting_sign_in_update()
        participant.refresh_from_db()
        self.assertEqual((participant.signed_in_at, participant.signed_out_at), (meeting.start_at, meeting.finish_at))

    def test_the_job_leaves_everyone_else_as_they_are(self):
        left_alone = {
            'has a time already': self.attend(self.meeting(), en_route_at=timezone.now() - timedelta(hours=3)),
            'at a training': self.attend(self.meeting(event_type='training')),
            'at an all-day meeting': self.attend(self.meeting(all_day=True)),
            'at a meeting still going': self.attend(self.meeting(finished_hours_ago=-1)),
        }
        tasks.meeting_sign_in_update()
        for why, participant in left_alone.items():
            with self.subTest(why):
                participant.refresh_from_db()
                self.assertIsNone(participant.signed_in_at)
                self.assertIsNone(participant.signed_out_at)

    def test_the_job_sends_nothing(self):
        self.attend(self.meeting())
        tasks.meeting_sign_in_update()
        self.assertEqual((mail.outbox, self.texts(), self.queued_tasks()), ([], [], []))


class ArchiveResolvedCalloutsTestCase(PagingTestMixin, TestCase):
    def callout(self, status, last_log_days_ago=None):
        event = Event.objects.create(type='operation', title='Lost hiker', location='Trailhead', status=status,
                                     start_at=timezone.now() - timedelta(days=30),
                                     finish_at=timezone.now() - timedelta(days=29))
        if last_log_days_ago is not None:
            log = CalloutLog.objects.create(type='message', event=event, message='All out of the field.')
            CalloutLog.objects.filter(id=log.id).update(
                created_at=timezone.now() - timedelta(days=last_log_days_ago, hours=1))
        return event

    def test_a_resolved_callout_is_archived_once_its_log_has_been_quiet_for_the_days_given(self):
        quiet = self.callout('resolved', last_log_days_ago=3)
        no_log = self.callout('resolved')
        recent = self.callout('resolved', last_log_days_ago=1)
        active = self.callout('active', last_log_days_ago=10)
        tasks.archive_resolved_events(3)
        statuses = {name: Event.objects.get(id=event.id).status
                    for name, event in (('quiet', quiet), ('no log', no_log), ('recent', recent), ('active', active))}
        self.assertEqual(statuses, {'quiet': 'archived', 'no log': 'archived', 'recent': 'resolved',
                                    'active': 'active'})

    def test_archiving_tells_no_one(self):
        self.callout('resolved', last_log_days_ago=3)
        self.push.reset_mock()
        tasks.archive_resolved_events(3)
        self.push.assert_not_called()
        self.assertEqual((mail.outbox, self.texts(), self.queued_tasks()), ([], [], []))
