"""Signing in to another site, such as the wiki, with a member's account here (OpenID Connect, /openid/)."""
import base64
import json
from urllib.parse import parse_qs, urlparse

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.test import TestCase
from model_mommy import mommy
from oidc_provider.models import Client, ResponseType, RSAKey

from main.models import Member
from main.tests.test_edit_pages import status

WIKI = 'https://wiki.example.org/callback'


class WikiSignInTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = mommy.make(Member, first_name='Ann', last_name='Van Alder', status=status('TM'),
                                profile_email='ann@example.org')
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        RSAKey.objects.create(key=key.private_bytes(serialization.Encoding.PEM,
                                                    serialization.PrivateFormat.TraditionalOpenSSL,
                                                    serialization.NoEncryption()).decode())
        cls.wiki = Client.objects.create(name='Wiki', client_id='wiki', client_secret='made-up',
                                         client_type='confidential', _redirect_uris=WIKI, require_consent=False)
        cls.wiki.response_types.add(ResponseType.objects.get(value='code'))

    def ask_to_sign_in(self):
        return self.client.get('/openid/authorize', {'client_id': 'wiki', 'response_type': 'code',
                                                     'scope': 'openid profile email', 'redirect_uri': WIKI,
                                                     'state': 'made-up'})

    def test_a_signed_in_member_is_sent_back_to_the_wiki_with_who_they_are(self):
        self.client.force_login(self.member)
        back = urlparse(self.ask_to_sign_in()['Location'])
        self.assertEqual('{}://{}{}'.format(back.scheme, back.netloc, back.path), WIKI)
        answer = parse_qs(back.query)
        self.assertEqual(answer['state'], ['made-up'])

        # The wiki then trades the code for tokens, and asks who the member is.
        tokens = self.client.post('/openid/token', {
            'grant_type': 'authorization_code', 'code': answer['code'][0], 'redirect_uri': WIKI,
            'client_id': 'wiki', 'client_secret': 'made-up'}).json()
        claims = json.loads(base64.urlsafe_b64decode(tokens['id_token'].split('.')[1] + '=='))
        self.assertEqual((claims['aud'], claims['sub']), ('wiki', str(self.member.id)))
        who = self.client.get('/openid/userinfo', HTTP_AUTHORIZATION='Bearer ' + tokens['access_token']).json()
        self.assertEqual((who['preferred_username'], who['name'], who['given_name'], who['family_name'], who['email']),
                         ('Ann.Van.Alder', 'Ann Van Alder', 'Ann', 'Van Alder', self.member.display_email))

    def test_a_visitor_is_sent_to_the_login_page_first(self):
        response = self.ask_to_sign_in()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response['Location'].startswith('/accounts/login/'))

    def test_an_unknown_site_gets_no_code(self):
        self.client.force_login(self.member)
        response = self.client.get('/openid/authorize', {'client_id': 'another', 'response_type': 'code',
                                                         'scope': 'openid', 'redirect_uri': WIKI})
        self.assertNotIn('Location', response)
