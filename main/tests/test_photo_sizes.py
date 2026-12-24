"""A member's photo, from the upload to the three resized copies the site's pages show.

Pages never show the uploaded file itself. They show a copy that django-imagekit and pilkit make with Pillow the
first time someone asks for it, so a version of any of the three that cannot work with the others fails here."""
import io
import tempfile

from django.test import override_settings
from model_mommy import mommy
from PIL import Image
from rest_framework.test import APITestCase

from main.models import Member, MemberPhoto
from main.tests.test_edit_pages import status

# The copy's name on the model, and the largest width and height the site makes it.
SIZES = {'thumbnail': (100, 100), 'medium': (250, 250), 'gallery_thumb': (50, 50)}


class PhotoSizesTestCase(APITestCase):
    def setUp(self):
        self.enterContext(override_settings(MEDIA_ROOT=self.enterContext(tempfile.TemporaryDirectory())))
        self.member = mommy.make(Member, status=status('TM'))
        self.client.force_login(self.member)

    def upload(self, image_format):
        """Upload a 400 by 300 picture as the member, and return the stored photo."""
        picture = io.BytesIO()
        Image.new('RGB', (400, 300), 'navy').save(picture, image_format)
        picture.seek(0)
        picture.name = 'portrait.' + image_format.lower()
        response = self.client.post('/api/photos/', {'member': self.member.id, 'file': picture}, format='multipart')
        self.assertEqual(response.status_code, 201, response.content)
        return MemberPhoto.objects.get(id=response.json()['id'])

    def test_each_page_size_of_an_uploaded_photo_is_made_as_a_jpeg(self):
        for image_format in ('JPEG', 'PNG'):
            photo = self.upload(image_format)
            for name, (width, height) in SIZES.items():
                with self.subTest(uploaded=image_format, size=name):
                    # The address the pages use redirects to the copy, which the site makes on this first request.
                    response = self.client.get('/photos/{}/{}/'.format(photo.id, name))
                    self.assertEqual(response.status_code, 302)
                    with getattr(photo, name).storage.open(getattr(photo, name).name) as stored:
                        copy = Image.open(stored)
                        self.assertEqual(copy.format, 'JPEG')
                        self.assertLessEqual(copy.width, width)
                        self.assertLessEqual(copy.height, height)
                        self.assertIn((width, height), ((copy.width, height), (width, copy.height)))
