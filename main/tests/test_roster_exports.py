"""The roster exports, built from fixed made-up members.

Other programs read the CSV and the vCard, so the tests compare them with the saved copies in snapshots/ to the
character. When one changes, the test fails and the PR shows the change line by line. To accept an intended change,
run `UPDATE_SNAPSHOTS=1 python manage.py test main.tests.test_roster_exports` and commit the new copies.

For the rosters that people read, the tests check only who is on them, so their layout and wording can change."""
import os
import re
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from unittest import mock

from django.test import TestCase

from main.models import Address, Email, EmergencyContact, Member, MemberStatusType, Phone, Role

SNAPSHOTS = Path(__file__).parent / 'snapshots'
NOW = datetime(2026, 6, 15, 20, 0, tzinfo=dt_timezone.utc)


class RosterExportTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        def member(first, last, status, **fields):
            return Member.objects.create(first_name=first, last_name=last, username='{} {}'.format(first, last).lower(),
                                         status=MemberStatusType.objects.get(short=status), **fields)

        cls.ann = member('Ann', 'Alder', 'TM', ham='K6AAA', v9='V9-001', dl='D0000001',
                         profile_email='ann@example.com')
        Role.objects.create(member=cls.ann, role='UL')
        Phone.objects.create(member=cls.ann, type='Mobile', number='+16505550101')
        Phone.objects.create(member=cls.ann, type='Home', number='+16505550102')
        Email.objects.create(member=cls.ann, type='Personal', address='ann@example.com')
        Address.objects.create(member=cls.ann, type='Home', address1='1 Example Way', address2='Apt 2',
                               city='Exampleton', state='CA', zip='94000')
        EmergencyContact.objects.create(member=cls.ann, type='Mobile', name='Ed Alder', number='+16505550103')

        bea = member('Bea', 'Birch', 'FM')
        Role.objects.create(member=bea, role='SEC')
        Phone.objects.create(member=bea, type='Mobile', number='+16505550104')
        Email.objects.create(member=bea, type='Work', address='bea@example.com')
        Address.objects.create(member=bea, type='Work', address1='2 Sample Street', city='Sampleville', state='CA',
                               zip='94001')

        cal = member('Cal', 'Cedar', 'T')
        Phone.objects.create(member=cal, type='Mobile', number='+16505550105')

        # A reserve is current and not pro-eligible: on every roster but the one of names.
        member('Fay', 'Fir', 'R')

        # Neither a former member nor a guest is on the rosters.
        member('Dee', 'Dogwood', 'MA')
        member('Eve', 'Elm', 'G')

    def assertMatchesSnapshot(self, url, name):
        self.client.force_login(self.ann)
        with mock.patch('django.utils.timezone.now', return_value=NOW):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        text = response.content.decode()
        path = SNAPSHOTS / name
        # newline='' keeps the CSV's and VCF's \r\n line ends, which the formats call for.
        if os.environ.get('UPDATE_SNAPSHOTS'):
            path.write_text(text, newline='')
        self.assertEqual(text, path.read_text(newline=''),
                         '{} changed. If that is meant, run UPDATE_SNAPSHOTS=1 python manage.py test '
                         'main.tests.test_roster_exports and commit the new copy.'.format(url))

    def test_the_csv_and_the_vcard_match_their_saved_copies(self):
        for name in ('BAMRU-roster.csv', 'BAMRU-roster.vcf'):
            with self.subTest(name=name):
                self.assertMatchesSnapshot('/reports/roster/' + name, name)

    def test_each_roster_to_read_lists_the_right_members(self):
        self.client.force_login(self.ann)
        for name, listed in (('BAMRU-full.html', {'Alder', 'Birch', 'Cedar', 'Fir'}),
                             ('BAMRU-field.html', {'Alder', 'Birch', 'Cedar', 'Fir'}),
                             ('BAMRU-wallet.html', {'Alder', 'Birch', 'Cedar', 'Fir'}),
                             ('BAMRU-names.html', {'Alder', 'Birch', 'Cedar'})):
            with self.subTest(name=name):
                response = self.client.get('/reports/roster/' + name)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(set(re.findall(r'\b(Alder|Birch|Cedar|Fir|Dogwood|Elm)\b', response.content.decode())),
                                 listed)
