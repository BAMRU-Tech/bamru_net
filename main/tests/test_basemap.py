import json

from django.test import Client, SimpleTestCase, override_settings
from django.urls import reverse

from main.lib.basemap import OSM_CREDIT, basemap, check_basemap
from main.tests.helpers import ActivityTestCase

IMAGES = 'https://tiles.example.org/{z}/{x}/{y}.png'


@override_settings(EVENT_MAP_ATTRIBUTION='')
class BasemapTestCase(SimpleTestCase):
    @override_settings(EVENT_MAP_TILES=IMAGES)
    def test_a_service_s_images_are_credited_to_openstreetmap_unless_set(self):
        self.assertEqual(basemap(), {'kind': 'images', 'url': IMAGES, 'attribution': OSM_CREDIT})
        with self.settings(EVENT_MAP_ATTRIBUTION='© Someone'):
            self.assertEqual(basemap()['attribution'], '© Someone')

    @override_settings(EVENT_MAP_TILES='')
    def test_none_is_a_blank_background(self):
        self.assertIsNone(basemap())

    def test_a_setting_that_names_no_base_map_is_warned_of_at_start_up_and_drawn_as_none(self):
        for address in ('https://maps.example.org/wide.pmtiles', 'https://{s}.tiles.example.org/{z}/{x}/{y}.png'):
            with self.settings(EVENT_MAP_TILES=address):
                self.assertIsNone(basemap())
                self.assertEqual([warning.id for warning in check_basemap(None)], ['main.W002'])
        for address in ('', IMAGES):
            with self.settings(EVENT_MAP_TILES=address):
                self.assertEqual(check_basemap(None), [])


@override_settings(EVENT_MAP_TILES=IMAGES, EVENT_MAP_ATTRIBUTION='')
class BasemapPageTestCase(ActivityTestCase):
    def test_the_page_carries_the_base_map_and_tells_a_service_only_the_site(self):
        client = Client()
        client.force_login(self.member)
        response = client.get(reverse('report_event_map'))
        page = response.content.decode()
        base = json.loads(page.split('<script id="map-base" type="application/json">')[1].split('</script>')[0])
        self.assertEqual(base['kind'], 'images')
        self.assertEqual(response['Referrer-Policy'], 'strict-origin-when-cross-origin')
