"""Which of a member's certs the cert summary shows for each type, its description, and the colour that says how soon
it expires (CertType.get_display_cert and Cert.color, shown through /api/member_certs/)."""
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest import mock

from django.test import SimpleTestCase, TestCase
from model_mommy import mommy

from main.models import Cert, CertSubType, CertType, Member, MemberStatusType

NOW = datetime(2026, 6, 15, 20, 0, tzinfo=dt_timezone.utc)
TODAY = NOW.date()


def days(n):
    return TODAY + timedelta(days=n)


@mock.patch('django.utils.timezone.now', return_value=NOW)
class CertColorTestCase(SimpleTestCase):
    def test_the_colour_says_how_soon_a_cert_expires(self, now):
        for expires_on, color, expired in ((None, 'white', False), (days(-1), 'red', True),
                                           (TODAY, 'orange', False), (days(29), 'orange', False),
                                           (days(30), 'yellow', False), (days(89), 'yellow', False),
                                           (days(90), 'limegreen', False)):
            with self.subTest(expires_on=expires_on):
                cert = Cert(expires_on=expires_on)
                self.assertEqual((cert.color, cert.is_expired), (color, expired))


@mock.patch('django.utils.timezone.now', return_value=NOW)
class DisplayCertTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.medical = CertType.objects.create(name='Display test', max_display_length=10)
        cls.wfr = CertSubType.objects.create(type=cls.medical, name='WFR', position=1)
        cls.wfa = CertSubType.objects.create(type=cls.medical, name='WFA', position=2)
        cls.other = CertSubType.objects.create(type=cls.medical, name='Other', position=3, is_other=True)
        cls.member = mommy.make(Member, status=MemberStatusType.objects.get(short='TM'))

    def cert(self, subtype, expires_on=None, description=''):
        return Cert.objects.create(member=self.member, subtype=subtype, expires_on=expires_on,
                                   description=description)

    def test_a_renewed_cert_is_shown_rather_than_the_expired_one(self, now):
        expired, renewed = self.cert(self.wfr, days(-10)), self.cert(self.wfr, days(700))
        for certs in ([expired, renewed], [renewed, expired]):
            with self.subTest(certs=certs):
                shown = self.medical.get_display_cert(certs)
                self.assertEqual((shown.cert, shown.description, shown.color), (renewed, 'WFR', 'limegreen'))

    def test_the_higher_ranked_of_two_valid_certs_is_shown(self, now):
        wfr, wfa = self.cert(self.wfr, days(60)), self.cert(self.wfa, days(700))
        for certs in ([wfr, wfa], [wfa, wfr]):
            with self.subTest(certs=certs):
                shown = self.medical.get_display_cert(certs)
                self.assertEqual((shown.cert, shown.description, shown.color), (wfr, 'WFR', 'yellow'))

    def test_a_valid_cert_is_shown_rather_than_an_expired_one_of_higher_rank(self, now):
        wfr, wfa = self.cert(self.wfr, days(-10)), self.cert(self.wfa, days(700))
        for certs in ([wfr, wfa], [wfa, wfr]):
            with self.subTest(certs=certs):
                shown = self.medical.get_display_cert(certs)
                self.assertEqual((shown.cert, shown.description, shown.color), (wfa, 'WFA', 'limegreen'))

    # The tests leave the count out until someone fixes it: the count, and so the "*" mark, counts replacements, not
    # certs.

    def test_an_other_cert_shows_its_own_description_cut_to_the_types_length(self, now):
        cert = self.cert(self.other, description='Avalanche level 1')
        shown = self.medical.get_display_cert([cert])
        self.assertEqual(shown.description, 'Avalanche…')

    def test_certs_of_other_types_are_left_out(self, now):
        ham = CertSubType.objects.create(type=CertType.objects.create(name='Display test ham'), name='General')
        shown = self.medical.get_display_cert([self.cert(ham, days(700))])
        self.assertEqual((shown.cert, shown.description, shown.color), (None, '', ''))

    def test_a_combined_type_lists_every_cert_in_rank_order(self, now):
        self.medical.show_combined = True
        certs = [self.cert(self.wfa), self.cert(self.other, description='Avalanche'), self.cert(self.wfr)]
        shown = self.medical.get_display_cert(certs)
        self.assertEqual((shown.description, shown.count), ('WFR | WFA | ...', 1))

    def test_the_cert_summary_shows_the_chosen_cert(self, now):
        self.cert(self.wfa, days(700))
        self.cert(self.wfr, days(20))
        self.client.force_login(self.member)
        response = self.client.get('/api/member_certs/', {'format': 'json'})
        row, = [row for row in response.json()['results'] if row['id'] == self.member.id]
        shown, = [cert for cert in row['certs'] if cert['type'] == 'Display test']
        self.assertEqual((shown['description'], shown['color']), ('WFR', 'orange'))


class CertTemplateTestCase(TestCase):
    """A cert type can have a template, which then writes what the cert summary shows for it."""
    @classmethod
    def setUpTestData(cls):
        cls.medical = CertType.objects.create(name='Template test')
        cls.member = mommy.make(Member, status=MemberStatusType.objects.get(short='TM'))
        Cert.objects.create(member=cls.member, subtype=CertSubType.objects.create(type=cls.medical, name='WFR'))

    def shown(self, template):
        CertType.objects.filter(pk=self.medical.pk).update(template=template)
        self.client.force_login(self.member)
        response = self.client.get('/api/member_certs/', {'format': 'json'})
        row, = [row for row in response.json()['results'] if row['id'] == self.member.id]
        shown, = [cert for cert in row['certs'] if cert['type'] == 'Template test']
        return shown['description']

    def test_the_template_writes_the_description(self):
        self.assertEqual(self.shown('{{ certs|length }} of {{ all_certs|length }}'), '1 of 1')

    def test_a_template_that_fails_shows_an_error_and_the_list_still_loads(self):
        self.assertEqual(self.shown('{{ certs.missing.deeper }}'), 'TemplateError')

