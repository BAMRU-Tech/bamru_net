"""Event tags: the list an admin keeps, the tick boxes on the event form, and the tags on the event page and in
the API. The browser tests cover the event list and its Filter."""
from django.urls import reverse
from model_mommy import mommy

from main.models import Event, EventTagsAvailable, Member
from main.tests.test_edit_pages import EditPageTestCase, status


class EventTagTestCase(EditPageTestCase):
    data = {'title': 'Rope practice', 'type': 'training', 'location': 'Example Park', 'leaders': 'Pat',
            'start_at_0': '2026-12-12', 'start_at_1': '09:00', 'finish_at_0': '2026-12-12', 'finish_at_1': '15:00'}

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = mommy.make(Member, status=status('TM'), is_staff=True, is_superuser=True)
        cls.event = mommy.make(Event, type='training', title='Knots')

    def offered(self, event=None):
        """The tags that the form to add an event, or to edit this one, offers."""
        url = reverse('event_update', args=[event.id]) if event else reverse('event_add')
        fields = self.request(self.member, url).context['form'].fields
        return [tag.name for tag in fields['tags'].queryset] if 'tags' in fields else None

    def test_a_site_with_no_tags_shows_no_tag_controls(self):
        self.assertIsNone(self.offered())
        self.assertNotContains(self.request(self.member, reverse('event_list')), 'id="filter-tag"')
        self.assertNotContains(self.request(self.member, self.event.get_absolute_url()), 'Tags:')

    def test_an_admin_adds_a_tag_and_the_event_form_offers_it_with_its_note(self):
        response = self.request(self.admin, reverse('admin:main_eventtagsavailable_add'),
                                {'name': 'First tag', 'note': 'What it means', 'position': 1, 'active': 'on'})
        self.assertRedirects(response, reverse('admin:main_eventtagsavailable_changelist'), fetch_redirect_response=False)
        self.assertEqual(self.offered(), ['First tag'])
        self.assertContains(self.request(self.member, reverse('event_add')),
                            'First tag <small class="text-muted">(What it means)</small>')

    def test_an_event_saved_with_two_tags_shows_both_on_its_page_and_in_the_api(self):
        second = mommy.make(EventTagsAvailable, name='Second', position=2)
        first = mommy.make(EventTagsAvailable, name='First', position=1)
        mommy.make(EventTagsAvailable, name='Unused', position=3)
        self.request(self.member, reverse('event_add'), dict(self.data, tags=[second.id, first.id]))
        event = Event.objects.get(title='Rope practice')
        page = self.request(self.member, event.get_absolute_url()).content.decode()
        self.assertLess(page.index('>First</span>'), page.index('>Second</span>'))
        self.assertNotIn('Unused', page)
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse('api:event-detail', args=[event.id])).data['tags'], ['First', 'Second'])
        listed = self.client.get(reverse('api:event-list')).data['results']
        self.assertEqual({row['title']: row['tags'] for row in listed}, {'Rope practice': ['First', 'Second'], 'Knots': []})

    def test_the_event_page_shows_a_tags_note_when_pointed_at(self):
        self.event.tags.add(mommy.make(EventTagsAvailable, name='First', note='What it means'))
        self.assertContains(self.request(self.member, self.event.get_absolute_url()), 'title="What it means">First</span>')

    def test_an_inactive_tag_is_offered_only_to_an_event_that_carries_it_and_a_save_keeps_it(self):
        active = mommy.make(EventTagsAvailable, name='Active')
        inactive = mommy.make(EventTagsAvailable, name='Inactive', active=False)
        self.event.tags.add(inactive)
        self.assertEqual(self.offered(), ['Active'])
        self.assertEqual(self.offered(self.event), ['Active', 'Inactive'])
        self.request(self.member, reverse('event_update', args=[self.event.id]),
                     dict(self.data, tags=[active.id, inactive.id]))
        self.assertEqual([tag.name for tag in self.event.tags.all()], ['Active', 'Inactive'])
        # No one adds an inactive tag to an event that does not carry it.
        response = self.request(self.member, reverse('event_add'), dict(self.data, tags=[inactive.id]))
        self.assertTrue(response.context['form'].errors['tags'])

    def test_the_site_refuses_to_delete_a_tag_until_no_event_carries_it(self):
        tag = mommy.make(EventTagsAvailable, name='First')
        self.event.tags.add(tag)
        delete = reverse('admin:main_eventtagsavailable_delete', args=[tag.id])
        response = self.request(self.admin, delete, {'post': 'yes'})
        self.assertContains(response, 'Cannot delete')
        self.assertContains(response, 'Knots')
        self.assertTrue(EventTagsAvailable.objects.filter(id=tag.id).exists())
        self.event.tags.remove(tag)
        self.request(self.admin, delete, {'post': 'yes'})
        self.assertFalse(EventTagsAvailable.objects.filter(id=tag.id).exists())
        # Deleting an event takes its tags with it and leaves the tag.
        other = mommy.make(EventTagsAvailable, name='Other')
        self.event.tags.add(other)
        self.event.delete()
        self.assertTrue(EventTagsAvailable.objects.filter(id=other.id).exists())
