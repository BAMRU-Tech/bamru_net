"""A member adds photos and certs to their own profile only; an officer who edits certs adds certs to anyone's."""
import io
import os
import tempfile

from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from main.models import Cert, CertSubType, CertType, Member, MemberPhoto, MemberStatusType, Role


class AddForOwnProfileTestCase(APITestCase):
    def setUp(self):
        # The test stores uploads in a folder of its own, and removes the folder afterwards.
        self.uploads = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(MEDIA_ROOT=self.uploads))
        self.member = self.make_member('Ann')
        self.other = self.make_member('Bob')
        self.client.force_login(self.member)

    def make_member(self, name, role=None):
        member = Member.objects.create(first_name=name, last_name='Test', username=name.lower(),
                                       status=MemberStatusType.objects.get(short='FM'))
        if role:
            Role.objects.create(member=member, role=role)
        return member

    def add_photo(self, to):
        picture = io.BytesIO()
        Image.new('RGB', (2, 2)).save(picture, 'PNG')
        picture.seek(0)
        picture.name = 'me.png'
        return self.client.post('/api/photos/', {'member': to.id, 'file': picture}, format='multipart')

    def files_uploaded(self):
        return [name for _, _, names in os.walk(self.uploads) for name in names]

    def test_a_member_can_add_a_photo_to_their_own_profile(self):
        self.assertEqual(self.add_photo(to=self.member).status_code, 201)
        self.assertEqual(MemberPhoto.objects.get().member, self.member)
        self.assertEqual(self.files_uploaded(), ['me.png'])

    def test_a_member_cannot_add_a_photo_to_another_members_profile(self):
        self.assertEqual(self.add_photo(to=self.other).status_code, 403)
        self.assertFalse(MemberPhoto.objects.exists())
        self.assertEqual(self.files_uploaded(), [])

    def test_a_member_cannot_move_their_photo_to_another_members_profile(self):
        photo = MemberPhoto.objects.create(member=self.member, name='me.png', extension='png',
                                           content_type='image/png', size=1)
        self.client.patch('/api/photos/{}/'.format(photo.id), {'member': self.other.id}, format='json')
        self.assertEqual(MemberPhoto.objects.get().member, self.member)

    def test_an_officer_cannot_add_a_photo_to_another_members_profile(self):
        for role in ('SEC', 'OO', 'RO'):
            with self.subTest(role=role):
                self.client.force_login(self.make_member(role, role=role))
                self.assertEqual(self.add_photo(to=self.other).status_code, 403)
                self.assertFalse(MemberPhoto.objects.exists())

    def add_cert(self, to):
        medical, _ = CertType.objects.get_or_create(name='Medical')
        wfr, _ = CertSubType.objects.get_or_create(type=medical, name='WFR')
        return self.client.post('/api/certs/', {'member': to.id, 'subtype': wfr.id, 'expires_on': '2030-01-01'},
                                format='json')

    def test_a_member_can_add_a_cert_to_their_own_profile_but_not_to_another_members(self):
        self.assertEqual(self.add_cert(to=self.other).status_code, 403)
        self.assertFalse(Cert.objects.exists())
        self.assertEqual(self.add_cert(to=self.member).status_code, 201)
        self.assertEqual(Cert.objects.get().member, self.member)

    def test_an_officer_who_edits_certs_can_add_a_cert_to_another_members_profile(self):
        self.client.force_login(self.make_member('Sec', role='SEC'))
        self.assertEqual(self.add_cert(to=self.other).status_code, 201)
        self.assertEqual(Cert.objects.get().member, self.other)
