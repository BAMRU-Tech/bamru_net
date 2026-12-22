"""The links to files kept in Azure storage, which the site uses in production."""
import base64
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlparse

from django.test import SimpleTestCase
from django.utils import timezone

from bamru_net.backend import AzureMediaStorage, AzureStaticStorage


class AzureLinksTestCase(SimpleTestCase):
    """The site's storage classes, given a made-up account. Making a link asks nothing of Azure."""
    account = {'account_name': 'example', 'account_key': base64.b64encode(b'made-up').decode()}

    def test_a_link_to_a_members_file_is_signed_and_lasts_an_hour(self):
        link = urlparse(AzureMediaStorage(**self.account).url('images/1/original/me.png'))
        self.assertEqual((link.netloc, link.path), ('example.blob.core.windows.net', '/media/images/1/original/me.png'))
        signed = parse_qs(link.query)
        self.assertIn('sig', signed)
        self.assertEqual(signed['sp'], ['r'])
        lasts = datetime.fromisoformat(signed['se'][0].replace('Z', '+00:00')) - timezone.now()
        self.assertTrue(timedelta(minutes=59) < lasts <= timedelta(hours=1))

    def test_a_link_to_a_static_file_is_not_signed(self):
        link = urlparse(AzureStaticStorage(**self.account).url('css/site.css'))
        self.assertEqual((link.netloc, link.path, link.query), ('example.blob.core.windows.net', '/static/css/site.css', ''))
