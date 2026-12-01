import json

from django.test import Client
from django.urls import reverse

from main.lib.event_map import map_figures
from main.models import Event, EventTagsAvailable, Participant, Period
from main.tests.helpers import ActivityTestCase, when


class EventMapTestCase(ActivityTestCase):
    def figures(self):
        return {e['id']: e for e in map_figures()['events']}

    def placed(self, location='Here', lat=None, lon=None, event_type='training', title='Event', **people):
        event = self.make_event(event_type, when(2024, 3, 2), **people)
        Event.objects.filter(id=event.id).update(location=location, lat=lat, lon=lon, title=title)
        return event

    def test_an_event_is_at_its_coordinates_or_virtual_or_has_no_location(self):
        pointed = self.placed('Sometown', '37.5', '-122.2')
        unplaced = self.placed('Sometown')
        figures = self.figures()
        self.assertEqual(figures[pointed.id]['coordinates'], [37.5, -122.2])
        for key in ('coordinates', 'area', 'online'):
            self.assertNotIn(key, figures[unplaced.id])

    def test_an_event_held_online_by_either_location_is_virtual(self):
        for location, private in (('Zoom', ''), ('Online - see email', ''), ('Teleconference', ''), ('Remote', ''),
                                  ('Conference call, 7pm', ''), ('Sometown', 'https://us02web.zoom.us/j/1')):
            event = self.placed(location)
            Event.objects.filter(id=event.id).update(location_private=private)
            self.assertTrue(self.figures()[event.id].get('online'), location)
        in_the_field = self.placed('Remote camp, Sometown')
        self.assertNotIn('online', self.figures()[in_the_field.id])

    def test_coordinates_that_are_not_a_point_are_none(self):
        event = self.placed('Sometown', 'nan', '-122.2')
        self.assertNotIn('coordinates', self.figures()[event.id])

    def test_tests_and_demonstrations_are_left_out_and_operations_that_never_ran_are_not(self):
        test = self.placed(title='Test event')
        never_used = self.make_event('operation', when(2024, 3, 2))
        figures = self.figures()
        self.assertNotIn(test.id, figures)
        self.assertIn(never_used.id, figures)
        self.assertEqual(figures[never_used.id]['times'], {})

    def test_time_is_logged_ahc_only_or_none_for_each_kind_of_person(self):
        guest = self.make_member('Gus', 'G')
        by_member = self.make_event('operation', when(2024, 3, 2), attended=[self.member], ahc=[self.other])
        by_ahc = self.make_event('operation', when(2024, 3, 3), ahc=[self.member], attended=[guest])
        ahc_on_training = self.make_event('training', when(2024, 3, 4), ahc=[self.member])
        by_guest = self.make_event('training', when(2024, 3, 5), attended=[guest])
        listed_only = self.make_event('training', when(2024, 3, 6), no_time=[self.member])
        left_only = self.make_event('operation', when(2024, 3, 7))
        Participant.objects.create(period=left_only.period_set.first(), member=self.member, en_route_at=when(2024, 3, 7))
        figures = self.figures()
        self.assertEqual([figures[e.id]['times'].get('member') for e in (by_member, by_ahc, ahc_on_training, by_guest, listed_only, left_only)],
                         ['logged', 'ahc', 'logged', None, 'none', 'logged'])    # None: no member on it
        self.assertEqual([figures[e.id]['times'].get('guest') for e in (by_member, by_ahc, by_guest)], [None, 'logged', 'logged'])
        self.assertEqual((figures[by_member.id]['members'], figures[by_member.id]['ahc']), ([self.member.id], [self.other.id]))
        # The guest is named, for typed names to find; their time counts only as a guest's.
        self.assertEqual((figures[by_ahc.id]['members'], figures[by_ahc.id]['ahc']), ([guest.id], [self.member.id]))
        self.assertEqual((figures[listed_only.id]['members'], figures[listed_only.id]['listed']), ([], [self.member.id]))

    def test_time_as_ahc_on_one_period_and_in_the_field_on_another_is_logged(self):
        event = self.make_event('operation', when(2024, 3, 2), ahc=[self.member])
        second = Period.objects.create(event=event, position=2)
        Participant.objects.create(period=second, member=self.member, en_route_at=when(2024, 3, 2),
                                   return_home_at=when(2024, 3, 3))
        figures = self.figures()[event.id]
        self.assertEqual((figures['times']['member'], figures['members'], figures['ahc']), ('logged', [self.member.id], []))

    def test_the_leaders_and_the_location_are_carried_as_text(self):
        event = self.make_event('training', when(2024, 3, 2), leaders='Ann Test, Bob Test')
        bare = self.make_event('training', when(2024, 3, 3))
        Event.objects.filter(id=bare.id).update(leaders=None, location=None)
        figures = self.figures()
        self.assertEqual((figures[event.id]['leaders'], figures[bare.id]['leaders']), ('Ann Test, Bob Test', ''))
        self.assertEqual((figures[event.id]['location'], figures[bare.id]['location']), ('Here', ''))

    def test_an_event_s_tags_and_the_tags_on_offer_are_in_the_order_an_admin_keeps(self):
        snow, rock, unused = (EventTagsAvailable.objects.create(name=name, position=position)
                              for name, position in (('Snow', 2), ('Rock', 1), ('Unused', 3)))
        tagged, bare = self.placed(), self.placed()
        tagged.tags.set([snow, rock])
        figures = self.figures()
        self.assertEqual((figures[tagged.id]['tags'], figures[bare.id]['tags']), (['Rock', 'Snow'], []))
        self.assertEqual(map_figures()['tags'], ['Rock', 'Snow', 'Unused'])

    def test_a_member_with_time_on_any_period_is_not_listed_with_none(self):
        event = self.make_event('training', when(2024, 3, 2), attended=[self.member], no_time=[self.other])
        second = Period.objects.create(event=event, position=2)
        Participant.objects.create(period=second, member=self.member)
        figures = self.figures()[event.id]
        self.assertEqual((figures['members'], figures['listed']), ([self.member.id], [self.other.id]))

    def test_the_members_are_all_who_went_by_last_name_but_no_contact_ones_each_with_their_kind(self):
        hidden = self.make_member('Nora', 'MN')
        hidden_guest = self.make_member('Nell', 'GN')
        alum = self.make_member('Al', 'MA')
        guest = self.make_member('Gus', 'G')
        stay_home = self.make_member('Sam', 'FM')
        self.member.last_name, self.other.last_name, alum.last_name, guest.last_name = 'Zed', 'Able', 'Mid', 'Nil'
        for member in (self.member, self.other, alum, guest):
            member.save()
        event = self.make_event('training', when(2024, 3, 2), no_time=[self.other],
                                attended=[self.member, hidden, hidden_guest, alum, guest])
        figures = map_figures()
        self.assertEqual(figures['members'], [[self.other.id, 'Bob Able', 'member'], [alum.id, 'Al Mid', 'alum'],
                                              [guest.id, 'Gus Nil', 'guest'], [self.member.id, 'Ann Zed', 'member']])
        self.assertNotIn(stay_home.id, [m[0] for m in figures['members']])
        # An event names only the members the page can name.
        shown = {e['id']: e for e in figures['events']}[event.id]
        self.assertEqual((sorted(shown['members']), shown['listed']),
                         (sorted([self.member.id, alum.id, guest.id]), [self.other.id]))

    def test_the_date_is_the_local_day_it_started(self):
        event = self.placed()
        self.assertEqual(self.figures()[event.id]['date'], '2024-03-02')


class EventMapPageTestCase(ActivityTestCase):
    def test_members_only(self):
        response = Client().get(reverse('report_event_map'))
        self.assertEqual(response.status_code, 302)
        self.assertIn('login', response['Location'])

    def test_the_page_carries_the_figures_and_the_team_s_usual_area(self):
        self.make_event('training', when(2024, 3, 2), attended=[self.member])
        client = Client()
        client.force_login(self.member)
        response = client.get(reverse('report_event_map'))
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()

        def script(name):
            return json.loads(page.split(f'<script id="{name}" type="application/json">')[1].split('</script>')[0])
        self.assertEqual(len(script('map-figures')['events']), 1)
        south, north, west, east = script('map-usual-area')
        self.assertTrue(south < north and west < east)

    def test_the_page_is_one_of_the_site_s_with_a_button_to_reset_its_filters(self):
        client = Client()
        client.force_login(self.member)
        response = client.get(reverse('report_event_map'))
        self.assertContains(response, 'class="navbar ')
        self.assertContains(response, f'<a href="{reverse("reports_list")}">Reports</a> &gt; Event Map', html=False)
        self.assertContains(response, 'id="reset-filters"')
