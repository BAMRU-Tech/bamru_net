"""Signing in with Google, from the link on the login page to the member's session. The tests make up
Google's two answers, so nothing leaves this machine."""
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.test import TestCase, override_settings
from django.urls import reverse
from model_mommy import mommy
from social_core.backends.google import GoogleOAuth2
from social_django.models import UserSocialAuth

from main.models import Member
from main.tests.test_edit_pages import status


@override_settings(SOCIAL_AUTH_GOOGLE_OAUTH2_KEY='test-key', SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET='test-secret')
class GoogleSignInTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = mommy.make(Member, first_name='A', last_name='Member', status=status('TM'),
                                profile_email='a.member@example.org')

    def sign_in(self, email):
        """Follow the login page's Google link, then come back as Google sends an account with this email."""
        begin = self.client.get(reverse('social:begin', args=['google-oauth2']))
        state = parse_qs(urlparse(begin['Location']).query)['state'][0]
        account = {'sub': '108000000000000000001', 'email': email, 'email_verified': True, 'name': 'A Member'}
        token = mock.patch.object(GoogleOAuth2, 'request_access_token', return_value={'access_token': 'made-up'})
        details = mock.patch.object(GoogleOAuth2, 'user_data', return_value=account)
        with token, details:
            return self.client.get(reverse('social:complete', args=['google-oauth2']),
                                   {'code': 'made-up', 'state': state})

    def signed_in_member(self):
        return self.client.session.get('_auth_user_id')

    def test_a_member_signs_in_with_google_for_the_first_time(self):
        self.assertFalse(UserSocialAuth.objects.exists())
        self.sign_in('A.Member@example.org')
        self.assertEqual(self.signed_in_member(), str(self.member.pk))

    def test_a_member_signs_in_with_google_again(self):
        self.sign_in('a.member@example.org')
        self.client.logout()
        self.sign_in('a.member@example.org')
        self.assertEqual(self.signed_in_member(), str(self.member.pk))
        self.assertEqual(UserSocialAuth.objects.filter(user=self.member).count(), 1)

    def test_a_google_account_matching_no_member_does_not_sign_in(self):
        self.sign_in('stranger@example.org')
        self.assertIsNone(self.signed_in_member())
        self.assertFalse(UserSocialAuth.objects.exists())
