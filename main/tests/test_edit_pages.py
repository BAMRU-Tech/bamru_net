"""Who may save on the pages that add and edit members, events, and certs, and what a save stores.

After every request, the tests check that the site sent no email and queued no background task, so a save that
began to send anything fails here. The tests leave out operations, because saving one is a callout and pages the
team."""
import tempfile
from datetime import date, datetime
from pathlib import Path

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ
from model_mommy import mommy

from main.models import CalloutLog, Cert, CertSubType, CertType, DataFile, Event, Member, MemberStatusType, Role


def status(short):
    return MemberStatusType.objects.get(short=short)


class EditPageTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = mommy.make(Member, first_name='A', last_name='Member', status=status('TM'))
        cls.someone = mommy.make(Member, first_name='Some', last_name='One', status=status('TM'))
        cls.alum = mommy.make(Member, first_name='An', last_name='Alum', status=status('MA'))
        cls.ro = mommy.make(Member, first_name='The', last_name='RO', status=status('TM'))
        cls.sec = mommy.make(Member, first_name='The', last_name='Secretary', status=status('TM'))
        mommy.make(Role, member=cls.ro, role='RO')
        mommy.make(Role, member=cls.sec, role='SEC')

    def request(self, user, url, data=None):
        """POST data to url, or GET it without data, as user (None for a visitor). The request must send and
        queue nothing."""
        self.client.logout()
        if user:
            self.client.force_login(user)
        response = self.client.post(url, data) if data is not None else self.client.get(url)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(OrmQ.objects.exists())
        return response


class MemberAddTestCase(EditPageTestCase):
    data = {'first_name': 'Pat', 'last_name': 'Example', 'email': 'pat@example.com', 'phone': '650-555-0100'}

    def test_an_ro_adds_a_guest_who_cannot_sign_in(self):
        response = self.request(self.ro, reverse('member_add'), self.data)
        guest = Member.objects.get(first_name='Pat', last_name='Example')
        self.assertRedirects(response, guest.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual((guest.username, guest.status.short, guest.is_active), ('pat example', 'G', False))
        self.assertEqual([(e.address, e.pagable) for e in guest.email_set.all()], [('pat@example.com', True)])
        self.assertEqual([(p.number, p.pagable) for p in guest.phone_set.all()], [('+16505550100', True)])

    def test_adding_a_name_already_there_adds_nothing(self):
        self.request(self.ro, reverse('member_add'), self.data)
        self.request(self.ro, reverse('member_add'), dict(self.data, email='new@example.com', phone='650-555-0199'))
        guest = Member.objects.get(first_name='Pat', last_name='Example')
        self.assertEqual((guest.email_set.count(), guest.phone_set.count()), (1, 1))

class MemberEditTestCase(EditPageTestCase):
    def edit(self, user, member, **fields):
        data = {'member-status': member.status_id, 'member-ham': '', 'member-v9': '', 'member-dl': ''}
        data.update({'member-' + name: value for name, value in fields.items()})
        for formset in ('phones', 'emails', 'addresses', 'contacts'):
            data[formset + '-TOTAL_FORMS'] = data[formset + '-INITIAL_FORMS'] = 0
        return self.request(user, reverse('member_edit', args=[member.id]), data)

    def test_a_member_edits_their_own_record(self):
        response = self.edit(self.member, self.member, ham='K6ABC')
        self.assertRedirects(response, reverse('member_detail', args=[self.member.id]), fetch_redirect_response=False)
        self.member.refresh_from_db()
        self.assertEqual(self.member.ham, 'K6ABC')

    def test_a_member_cannot_change_their_own_status(self):
        response = self.edit(self.member, self.member, status=status('MA').id, ham='K6ABC')
        self.assertEqual(response.status_code, 200)
        self.member.refresh_from_db()
        self.assertEqual((self.member.status.short, self.member.ham), ('TM', None))

    def test_the_secretary_and_ro_change_anyones_status(self):
        for user, new_status in ((self.sec, 'FM'), (self.ro, 'T')):
            with self.subTest(user=user):
                response = self.edit(user, self.someone, status=status(new_status).id)
                self.assertEqual(response.status_code, 302)
                self.someone.refresh_from_db()
                self.assertEqual(self.someone.status.short, new_status)

class EventEditTestCase(EditPageTestCase):
    data = {'title': 'Rope practice', 'type': 'training', 'location': 'Example Park', 'leaders': 'Pat',
            'start_at_0': '2026-12-12', 'start_at_1': '09:00', 'finish_at_0': '2026-12-12', 'finish_at_1': '15:00'}

    def test_a_member_adds_an_event(self):
        response = self.request(self.member, reverse('event_add'), self.data)
        event = Event.objects.get(title='Rope practice')
        self.assertRedirects(response, event.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual((event.type, event.location, event.leaders, event.published),
                         ('training', 'Example Park', 'Pat', False))
        self.assertEqual(timezone.localtime(event.start_at).replace(tzinfo=None), datetime(2026, 12, 12, 9))
        self.assertEqual(timezone.localtime(event.finish_at).replace(tzinfo=None), datetime(2026, 12, 12, 15))
        self.assertEqual(event.period_set.count(), 1)

    def test_an_event_cannot_finish_before_it_starts(self):
        response = self.request(self.member, reverse('event_add'), dict(self.data, finish_at_1='08:00'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['form'].errors)
        self.assertFalse(Event.objects.filter(title='Rope practice').exists())

    def test_an_event_with_no_start_starts_now_so_it_cannot_finish_in_the_past(self):
        no_start = dict(self.data, start_at_0='', start_at_1='')
        response = self.request(self.member, reverse('event_add'), dict(no_start, finish_at_0='2000-01-01'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('finish_at', response.context['form'].errors)
        before = timezone.now()
        self.request(self.member, reverse('event_add'), dict(no_start, finish_at_0='2099-01-01'))
        self.assertTrue(before <= Event.objects.get(title='Rope practice').start_at <= timezone.now())

    def test_any_member_edits_an_event(self):
        event = mommy.make(Event, type='training', title='Knots')
        response = self.request(self.member, reverse('event_update', args=[event.id]), self.data)
        self.assertRedirects(response, event.get_absolute_url(), fetch_redirect_response=False)
        event.refresh_from_db()
        self.assertEqual((event.title, event.location), ('Rope practice', 'Example Park'))
        self.assertEqual(event.period_set.count(), 1)

    def test_a_member_adds_a_period(self):
        event = mommy.make(Event, type='training')
        response = self.request(self.member, reverse('event_period_add', args=[event.id]))
        self.assertRedirects(response, event.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(event.period_set.count(), 2)

class CertEditTestCase(EditPageTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.wfr = CertSubType.objects.get_or_create(type=CertType.objects.get_or_create(name='Medical')[0],
                                                    name='WFR')[0]

    def add(self, user, member):
        data = {'subtype': self.wfr.id, 'description': 'typed', 'expires_on': '2028-06-30', 'comment': ''}
        return self.request(user, reverse('member_cert_new', args=[member.id]) + '?type=Medical', data)

    def edit(self, user, cert):
        data = {'subtype': self.wfr.id, 'expires_on': '2029-06-30', 'comment': 'renewed'}
        return self.request(user, reverse('cert_edit', args=[cert.id]), data)

    def bulk_add(self, user, *members):
        data = {'subtype': self.wfr.id, 'expires_on': '2028-06-30', 'comment': ''}
        query = '?type=Medical' + ''.join('&m={}'.format(member.id) for member in members)
        return self.request(user, reverse('cert_bulk_new2') + query, data)

    def test_a_member_adds_their_own_cert_and_the_secretary_anyones(self):
        for user, member in ((self.member, self.member), (self.sec, self.someone)):
            with self.subTest(user=user):
                response = self.add(user, member)
                self.assertRedirects(response, reverse('member_cert_list', args=[member.id]),
                                     fetch_redirect_response=False)
                cert = Cert.objects.get(member=member)
                # The site keeps a description only for an "other" subtype, and WFR is not one.
                self.assertEqual((cert.subtype, cert.expires_on, cert.description),
                                 (self.wfr, date(2028, 6, 30), ''))

    def test_the_owner_and_the_secretary_edit_a_cert(self):
        for user in (self.member, self.sec):
            with self.subTest(user=user):
                cert = mommy.make(Cert, member=self.member, subtype=self.wfr, expires_on=date(2027, 6, 30))
                response = self.edit(user, cert)
                self.assertRedirects(response, reverse('member_cert_list', args=[self.member.id]),
                                     fetch_redirect_response=False)
                cert.refresh_from_db()
                self.assertEqual((cert.expires_on, cert.comment), (date(2029, 6, 30), 'renewed'))

    def test_the_secretary_adds_a_cert_for_several_members(self):
        response = self.bulk_add(self.sec, self.member, self.someone)
        self.assertRedirects(response, reverse('cert_list'), fetch_redirect_response=False)
        self.assertEqual(sorted(Cert.objects.values_list('member', flat=True)),
                         sorted([self.member.id, self.someone.id]))


class FileUploadTestCase(EditPageTestCase):
    def test_a_member_uploads_a_file_and_is_sent_to_the_file_list(self):
        # The test stores the upload in a folder of its own, and removes the folder afterwards.
        uploads = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=uploads))
        response = self.request(self.member, reverse('file_upload'),
                                {'file': SimpleUploadedFile('notes.txt', b'Notes'), 'caption': 'Meeting notes'})
        self.assertRedirects(response, reverse('file_list'), fetch_redirect_response=False)
        entry = DataFile.objects.get()
        self.assertEqual((entry.member, entry.name, entry.extension, entry.size, entry.caption, entry.event),
                         (self.member, 'notes.txt', 'txt', 5, 'Meeting notes', None))
        self.assertEqual(Path(uploads, entry.file.name).read_bytes(), b'Notes')
        self.assertFalse(CalloutLog.objects.exists())
