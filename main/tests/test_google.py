"""What the site asks of Google: the calendars, the DO group, Drive documents, members' Google profiles, and map
lookups.

Google's own client libraries run as they do on the site, signing in with a service account whose key the tests make
here. Their requests stop at FakeGoogle, which answers in place of Google's servers, so nothing leaves this machine."""
import contextlib
import io
import json
from unittest import mock
from urllib.parse import urlsplit

import httplib2
import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django_q.models import OrmQ
from dynamic_preferences.registries import global_preferences_registry
from model_mommy import mommy

from main import tasks
from main.lib import admin, gdrive, groups, mapping
from main.lib.gcal import get_gcal_manager
from main.models import DocumentTemplate, Event, Member
from main.tests.test_edit_pages import status

TOKEN_URI = 'https://oauth2.example/token'
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
SERVICE_ACCOUNT = {'type': 'service_account', 'client_email': 'site@example.iam.gserviceaccount.com',
                   'token_uri': TOKEN_URI, 'private_key': KEY, 'private_key_id': 'made-up'}


class FakeGoogle:
    """Answers the requests Google's client libraries make, and keeps them."""
    def __init__(self):
        self.calls = []  # (method, the path asked for, the JSON sent)
        self.answers = {}  # (method, a part of the address) -> (status, the JSON to answer with)

    def request(self, uri, method='GET', body=None, headers=None, **kwargs):
        if uri == TOKEN_URI:
            return self.reply(200, {'access_token': 'made-up', 'expires_in': 3600, 'token_type': 'Bearer'})
        self.calls.append((method, urlsplit(uri).path, json.loads(body) if body else None))
        for (answered_method, part), (status_code, answer) in self.answers.items():
            if answered_method == method and part in uri:
                return self.reply(status_code, answer)
        return self.reply(200, {})

    @staticmethod
    def reply(status_code, answer):
        return httplib2.Response({'status': status_code, 'content-type': 'application/json'}), json.dumps(answer).encode()


class GoogleTestCase(TestCase):
    def setUp(self):
        self.google = FakeGoogle()
        self.enterContext(mock.patch.object(httplib2.Http, 'request', self.google.request))
        # The cache also keeps the settings, and it outlives the test's own database changes.
        self.addCleanup(cache.clear)
        preferences = global_preferences_registry.manager()
        preferences['google__credentials'] = json.dumps(SERVICE_ACCOUNT)
        preferences['google__user'] = 'admin@example.org'
        preferences['google__calendar_id_public'] = 'public'
        preferences['google__calendar_id_private'] = 'private'
        preferences['google__do_group'] = 'do@example.org'


class CalendarTestCase(GoogleTestCase):
    def setUp(self):
        super().setUp()
        self.event = mommy.make(Event, type='training', title='Knots', location='Example Park', published=True)

    def test_a_published_event_goes_on_both_calendars(self):
        get_gcal_manager().sync_event(self.event)
        (method, address, sent), (_, private_address, _) = self.google.calls
        self.assertEqual((method, address, private_address),
                         ('POST', '/calendar/v3/calendars/public/events',
                          '/calendar/v3/calendars/private/events'))
        self.assertEqual((sent['summary'], sent['location']), ('Knots', 'Example Park'))

    def test_an_event_already_on_the_calendar_is_updated(self):
        self.google.answers['POST', '/events'] = 409, {'error': {'code': 409, 'message': 'Already there'}}
        get_gcal_manager().sync_event(self.event)
        methods = [method for method, address, sent in self.google.calls]
        self.assertEqual(methods, ['POST', 'PUT', 'POST', 'PUT'])
        _, address, sent = self.google.calls[1]
        self.assertTrue(address.startswith('/calendar/v3/calendars/public/events/'))
        self.assertEqual(sent['summary'], 'Knots')

    def asked(self):
        """What the site asked of each calendar since the last look: [('POST', 'public'), ('DELETE', 'private')]."""
        asked = [(method, address.split('/')[4]) for method, address, sent in self.google.calls]
        self.google.calls.clear()
        return asked

    def test_an_unpublished_event_comes_off_both_calendars(self):
        self.event.calendars = 'none'
        get_gcal_manager().sync_event(self.event)
        self.assertEqual(self.asked(), [('DELETE', 'public'), ('DELETE', 'private')])

    def test_a_private_event_goes_on_the_private_calendar_only(self):
        self.event.calendars = 'private'
        self.event.description_private = 'Gate code'
        get_gcal_manager().sync_event(self.event)
        self.assertEqual(self.google.calls[1][2]['description'], 'Gate code')
        self.assertEqual(self.asked(), [('DELETE', 'public'), ('POST', 'private')])
        # A team with no private calendar has nothing to put it on.
        global_preferences_registry.manager()['google__calendar_id_private'] = ''
        get_gcal_manager().sync_event(self.event)
        self.assertEqual(self.asked(), [('DELETE', 'public')])

    def test_the_event_form_saves_each_choice_of_calendars(self):
        self.client.force_login(mommy.make(Member, status=status('TM')))
        # A new event starts on no calendar.
        self.assertContains(self.client.get(reverse('event_add')), '<option value="none" selected>None</option>')
        edit = reverse('event_update', args=[self.event.id])
        data = {'title': 'Knots', 'type': 'training', 'location': 'Example Park', 'leaders': 'Pat',
                'start_at_0': '2026-12-12', 'start_at_1': '09:00', 'finish_at_0': '2026-12-12', 'finish_at_1': '15:00'}
        for choice, label, published, private, asked in (
                ('private', 'Private', False, True, [('DELETE', 'public'), ('POST', 'private')]),
                ('public', 'Private and public', True, True, [('POST', 'public'), ('POST', 'private')]),
                ('none', 'None', False, False, [('DELETE', 'public'), ('DELETE', 'private')])):
            with self.subTest(choice=choice):
                self.assertEqual(self.client.post(edit, dict(data, calendars=choice)).status_code, 302)
                self.event.refresh_from_db()
                self.assertEqual((self.event.published, self.event.private_calendar), (published, private))
                self.assertEqual(self.asked(), asked)
                self.assertContains(self.client.get(self.event.get_absolute_url()),
                                    '<strong>Calendars:</strong> {}\n'.format(label))
                self.assertContains(self.client.get(edit), '<option value="{}" selected>'.format(choice))

    def test_the_api_puts_an_event_on_each_calendar(self):
        self.client.force_login(mommy.make(Member, status=status('TM')))
        url = reverse('api:event-detail', args=[self.event.id])
        Event.objects.filter(id=self.event.id).update(published=False, private_calendar=False)

        def patch(**sent):
            return self.client.patch(url, sent, content_type='application/json').data

        # An app that knows only Published gets both calendars or neither, as before.
        self.assertEqual(patch(published=True)['private_calendar'], True)
        self.assertEqual(self.asked(), [('POST', 'public'), ('POST', 'private')])
        patch(published=False)
        self.assertEqual(self.asked(), [('DELETE', 'public'), ('DELETE', 'private')])
        patch(private_calendar=True)
        self.assertEqual(self.asked(), [('DELETE', 'public'), ('POST', 'private')])
        listed = self.client.get(reverse('api:event-list'), {'private_calendar': 'true', 'published': 'false'})
        self.assertEqual([event['id'] for event in listed.data['results']], [self.event.id])

    def test_the_bulk_add_fills_each_calendar_with_its_own_events(self):
        mommy.make(Event, type='training', title='Committee', private_calendar=True)
        mommy.make(Event, type='training', title='Unlisted')
        manager = get_gcal_manager()
        manager.client = mock.Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            manager.sync_public(Event.objects.order_by('id'))
            manager.sync_private(Event.objects.order_by('id'))
        self.assertEqual([(call.kwargs['calendarId'], call.kwargs['body']['summary'])
                          for call in manager.client.events().insert.call_args_list],
                         [('public', 'Knots'), ('private', 'Knots'), ('private', 'Committee')])

    def test_saving_an_event_on_its_page_puts_it_on_the_calendar(self):
        member = mommy.make(Member, status=status('TM'))
        self.client.force_login(member)
        data = {'title': 'Rope practice', 'type': 'training', 'location': 'Example Park', 'leaders': 'Pat',
                'start_at_0': '2026-12-12', 'start_at_1': '09:00', 'finish_at_0': '2026-12-12',
                'finish_at_1': '15:00', 'published': 'on'}
        self.assertEqual(self.client.post(reverse('event_add'), data).status_code, 302)
        self.assertEqual([sent['summary'] for method, address, sent in self.google.calls],
                         ['Rope practice', 'Rope practice'])

    def test_a_calendar_error_is_logged_and_not_raised(self):
        self.google.answers['POST', '/events'] = 500, {'error': {'code': 500, 'message': 'Backend error'}}
        with self.assertLogs('main.lib.gcal', 'ERROR'):
            get_gcal_manager().sync_event(self.event)

    def test_without_credentials_nothing_is_asked_of_google(self):
        global_preferences_registry.manager()['google__credentials'] = ''
        get_gcal_manager().sync_event(self.event)
        self.assertEqual(self.google.calls, [])


class DoGroupTestCase(GoogleTestCase):
    def test_the_groups_members_are_listed_added_and_removed(self):
        self.google.answers['GET', '/members'] = 200, {'members': [
            {'email': 'a@example.org', 'role': 'MEMBER'}, {'email': 'owner@example.org', 'role': 'OWNER'}]}
        group = groups.get_do_group()
        self.assertEqual([member['email'] for member in group.list()], ['a@example.org'])
        group.insert('b@example.org')
        group.delete('a@example.org')
        self.assertEqual(self.google.calls[1:], [
            ('POST', '/admin/directory/v1/groups/do%40example.org/members', {'email': 'b@example.org'}),
            ('DELETE', '/admin/directory/v1/groups/do%40example.org/members/a%40example.org', None)])

    def test_adding_someone_already_in_the_group_is_only_logged(self):
        self.google.answers['POST', '/members'] = 409, {'error': {'code': 409, 'message': 'Member already exists'}}
        with self.assertLogs('main.lib.groups', 'ERROR'):
            groups.get_do_group().insert('a@example.org')


class DriveTestCase(GoogleTestCase):
    def test_a_document_is_copied_from_its_template_and_shared(self):
        self.google.answers['POST', '/copy'] = 200, {'id': 'the-copy'}
        drive = gdrive.GoogleDrive()
        self.assertEqual(drive.file_copy('the-template', 'the-folder', 'Knots AAR'), 'the-copy')
        drive.add_writer('the-copy', 'a@example.org')
        (_, copy_address, copy), (_, share_address, share) = self.google.calls
        self.assertTrue(copy_address.startswith('/drive/v3/files/the-template/copy'))
        self.assertEqual(copy, {'name': 'Knots AAR', 'parents': ['the-folder']})
        self.assertTrue(share_address.startswith('/drive/v3/files/the-copy/permissions'))
        self.assertEqual(share, {'type': 'user', 'role': 'writer', 'emailAddress': 'a@example.org'})


class GoogleProfileTestCase(GoogleTestCase):
    def test_a_members_google_profile_is_updated(self):
        admin.AdminDirectory().update_user('a@example.org', {'name': {'givenName': 'A'}})
        self.assertEqual(self.google.calls, [
            ('PUT', '/admin/directory/v1/users/a%40example.org', {'name': {'givenName': 'A'}})])

    def test_the_sync_sends_each_current_member_with_a_google_account_and_their_status(self):
        member = mommy.make(Member, first_name='Ann', last_name='Member', status=status('TM'),
                            profile_email='ann@example.org')
        member.phone_set.create(type='Mobile', number='+16505550121')
        mommy.make(Member, status=status('TM'), profile_email='')  # No Google account.
        mommy.make(Member, status=status('MA'), profile_email='alum@example.org')  # Not a current member.
        tasks.member_update_all_google_profiles()
        self.assertEqual(self.google.calls, [('PUT', '/admin/directory/v1/users/ann%40example.org', {
            'name': {'givenName': 'Ann', 'familyName': 'Member'},
            'organizations': [{'name': 'BAMRU', 'title': 'TM'}],
            'phones': [{'type': 'mobile', 'value': '+16505550121'}],
            'emails': [],
            'addresses': [],
        })])

    def test_saving_a_members_edit_page_updates_their_google_profile(self):
        member = mommy.make(Member, status=status('TM'), profile_email='ann@example.org')
        self.client.force_login(member)
        fields = {'member-status': member.status_id, 'member-ham': 'K6ABC', 'member-v9': '', 'member-dl': ''}
        for formset in ('phones', 'emails', 'addresses', 'contacts'):
            fields[formset + '-TOTAL_FORMS'] = fields[formset + '-INITIAL_FORMS'] = 0
        response = self.client.post(reverse('member_edit', args=[member.id]), fields)
        self.assertRedirects(response, reverse('member_detail', args=[member.id]), fetch_redirect_response=False)
        self.assertEqual([address for _, address, _ in self.google.calls],
                         ['/admin/directory/v1/users/ann%40example.org'])


class EventDocumentTestCase(GoogleTestCase):
    def setUp(self):
        super().setUp()
        self.member = mommy.make(Member, status=status('TM'))
        self.event = mommy.make(Event, type='training', title='Knots')
        DocumentTemplate.objects.create(type='AAR', fileId='the-template', destinationId='the-folder')

    def test_the_event_pages_button_queues_the_document_and_asks_nothing_of_google(self):
        self.client.force_login(self.member)
        response = self.client.post(reverse('event_detail', args=[self.event.id]), {'action': 'aar'})
        self.assertEqual(response.content, b'aar')
        self.assertEqual([queued.func() for queued in OrmQ.objects.all()], ['main.tasks.event_create_aar'])
        self.assertEqual(self.google.calls, [])

    def test_the_queued_task_copies_the_template_once(self):
        self.google.answers['POST', '/copy'] = 200, {'id': 'the-copy'}
        tasks.event_create_aar(self.event.id)
        tasks.event_create_aar(self.event.id)
        self.assertEqual(self.event.aar.fileId, 'the-copy')
        (method, address, sent), = self.google.calls
        self.assertEqual((method, address, sent['parents']), ('POST', '/drive/v3/files/the-template/copy', ['the-folder']))
        self.assertIn('Knots', sent['name'])


class GeocodeTestCase(SimpleTestCase):
    """Looking up an address with Google Maps, with a stand-in for the network."""
    def lookup(self, status_code, answer):
        def answered(adapter, request, **kwargs):
            self.asked = request.url
            response = requests.Response()
            response.status_code, response._content = status_code, json.dumps(answer).encode()
            return response
        with mock.patch.object(requests.adapters.HTTPAdapter, 'send', answered):
            return mapping.geocode('1 Example Way, Exampleton')

    def test_an_address_found_gives_its_coordinates(self):
        found = {'results': [{'geometry': {'location': {'lat': 37.5, 'lng': -122.3}}}]}
        self.assertEqual(self.lookup(200, found), (37.5, -122.3))
        self.assertIn('address=1%20Example%20Way,%20Exampleton', self.asked)

    def test_an_address_not_found_or_an_error_gives_nothing(self):
        self.assertIsNone(self.lookup(200, {'results': []}))
        self.assertIsNone(self.lookup(500, {}))
