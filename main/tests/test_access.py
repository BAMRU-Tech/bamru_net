from django.test import TestCase
from django.urls import reverse

from main.models import Member, MemberStatusType, RsvpTemplate
from main.tests.test_member import MemberTestMixin


class AccessTestCase(MemberTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        RsvpTemplate.objects.get_or_create(name='Test',defaults={'prompt':'test'})
        self.urls = [
            reverse('available_list'),
            '/availability/',
            '/member/',
            '/member/{}/'.format(self.user.id),
            '/member/{}/availability/'.format(self.user.id),
            '/file/',
            '/file/upload/',
            '/photos/',
            '/cert/',
            '/member/{}/certs/'.format(self.user.id),
            '/member/{}/certs/new/'.format(self.user.id),
            '/do/schedule/',
            '/message/',
            '/message/add/?page_format=info',
            '/message/test/',
            '/message/inbound/',
            '/action/become_do/',
        ]
        self.user_urls = [
            '/do/my_availability/',
        ]
        self.desk_urls = [
            '/',
            '/event/add/',
            '/desk/callout/',
        ]
        self.event_urls = [
            '/event/',
        ]
        self.all_urls = self.user_urls + self.desk_urls + self.event_urls
        self.remote_urls = [ # need API key for any user
            'remote/server/',
            'remote/callout-created/',
            'remote/callout-log/',
            'remote/callout-resolved/',
        ]

    def test_not_logged_in(self):
        for url in self.all_urls + self.remote_urls:
            response = self.client.get(url)
            self.assertIn(response.status_code, [302,404], url)

    def test_logged_in(self):
        self.client.force_login(self.user)
        for url in self.all_urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_desk(self):
        self.client.force_login(self.desk)
        for url in self.urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)
        for url in self.desk_urls + self.event_urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_available_member(self):
        self.client.force_login(self.available_member)
        for url in self.urls + self.user_urls + self.desk_urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)
        for url in self.event_urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)

    def test_alum(self):
        # An alum, or anyone else who is not a current member, is refused every page, the reports included.
        alum = Member.objects.create(first_name='Al', last_name='Alum', username='al',
                                     status=MemberStatusType.objects.get(short='MA'))
        self.client.force_login(alum)
        for url in self.urls + self.all_urls + ['/reports/', '/reports/activity-unit/']:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, url)
        # Their own page opens, without the link to the activity report they may not read.
        own_page = self.client.get('/member/{}/'.format(alum.id))
        self.assertEqual(own_page.status_code, 200)
        self.assertNotContains(own_page, 'Activity report')
        self.client.force_login(self.user)
        self.assertContains(self.client.get('/member/{}/'.format(self.user.id)), 'Activity report')
