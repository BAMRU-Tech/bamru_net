"""These tests run the pages' own scripts in a real browser, against a test server on this machine.

The sweep opens every page the URL sweep opens for an officer. It fails on a script error, on a failed request from
the page to the site, and on any request that is not a GET. Then a few tests use the pages with the most script.

The pages load jQuery, Bootstrap, and DataTables from the internet, so the tests skip when the browser cannot fetch
one of them, and when the machine has no browser. In CI they fail where they would skip."""
import os
from datetime import date, timedelta
from unittest import mock

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.db import connections
from django.test import Client, override_settings
from django.utils import timezone
from model_mommy import mommy

try:
    from playwright.sync_api import Error as BrowserError, sync_playwright
except ImportError:
    BrowserError, sync_playwright = Exception, None

from main.models import Event, EventTagsAvailable, Member, MemberStatusType, Participant, Unavailable
from main.tests.migration_data import KeepsMigrationData
from main.tests.test_url_sweep import make_records, path_of

# A script every page loads. If the browser cannot fetch it, no page's scripts run.
LOADED_BY_EVERY_PAGE = 'https://code.jquery.com/jquery-3.3.1.min.js'

# Chrome asks for this on a page that names no icon, and the Chromium that Playwright installs does not, so the tests
# ignore a missing one.
ASKED_FOR_BY_SOME_BROWSERS = '/favicon.ico'

# KNOWN FAULTS: the script errors the pages give today. The tests ignore each one until someone fixes the fault, and
# the fix removes the row. Each row gives the route and a part of each message it gives.
KNOWN_FAULTS = {
    'member/<int:pk>/history': ('UpdateSubheaderBasedOnSettings is not defined',),  # Its table calls it unmade.
}


class BrowserTestCase(KeepsMigrationData, StaticLiveServerTestCase):
    def cannot_run(self, why):
        """Skip the test, or in CI, where the browser tests must run, fail it."""
        if os.environ.get('CI'):
            self.fail(why)
        self.skipTest(why)

    def setUp(self):
        if not sync_playwright:
            self.cannot_run('Playwright is not installed. `pip install -r requirements/test.txt` installs it.')
        # The pages' error reports go nowhere.
        self.enterContext(override_settings(JAVASCRIPT_DSN=''))
        # The browser's driver runs an event loop in this thread. While it runs, Django takes the test for async
        # code and gives it a database connection of its own. So the driver runs only inside each test, and
        # Django sets up and clears the database around it as for any other test.
        self.enterContext(mock.patch.dict(os.environ, DJANGO_ALLOW_ASYNC_UNSAFE='true'))
        self.playwright = sync_playwright().start()
        self.addCleanup(self.playwright.stop)  # Closes the browser too.
        self.addCleanup(connections.close_all)
        self.page = self.launch_browser().new_page(base_url=self.live_server_url)
        try:
            self.page.request.get(LOADED_BY_EVERY_PAGE, timeout=10000)
        except BrowserError:
            self.cannot_run('The pages load their scripts from the internet, which cannot be reached.')
        make_records(self)
        self.log_in(self.officer)
        # What the page did wrong while a test used it, and what it could not fetch from the internet.
        self.faults, self.not_fetched = [], []
        self.page.on('requestfailed', lambda request: self.note_not_fetched(request.url))
        self.page.on('pageerror', lambda error: self.faults.append('script error: {}'.format(error)))
        self.page.on('console', self.note_console_error)
        self.page.on('response', self.note_failed_response)
        self.page.on('request', self.note_request_that_is_not_a_get)

    def launch_browser(self):
        """Playwright's own Chromium, or else the Chrome installed on this machine."""
        try:
            return self.playwright.chromium.launch()
        except BrowserError:
            pass
        try:
            return self.playwright.chromium.launch(channel='chrome')
        except BrowserError:
            self.cannot_run('No browser is installed. `playwright install chromium` installs one.')

    def log_in(self, member):
        client = Client()
        client.force_login(member)
        # The login page also gives the browser the cookie that a page's save must send back.
        client.get(settings.LOGIN_URL)
        self.page.context.add_cookies([{'name': name, 'url': self.live_server_url, 'value': client.cookies[name].value}
                                       for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME)])

    def to_the_site(self, url):
        return url.startswith(self.live_server_url)

    def note_not_fetched(self, url):
        if not self.to_the_site(url):
            self.not_fetched.append(url)

    def note_console_error(self, message):
        url = message.location.get('url', '')
        if message.type != 'error' or url.endswith(ASKED_FOR_BY_SOME_BROWSERS):
            return
        # The browser also reports here each file it could not fetch. Those from the internet are in not_fetched.
        if message.text.startswith('Failed to load resource') and not self.to_the_site(url):
            return
        self.faults.append('console error: {} ({})'.format(message.text, url))

    def note_failed_response(self, response):
        if response.url.endswith(ASKED_FOR_BY_SOME_BROWSERS):
            return
        if response.status >= 400:
            self.note_not_fetched(response.url)
        if self.to_the_site(response.url) and response.status >= 400:
            self.faults.append('{} from {}'.format(response.status, response.url[len(self.live_server_url):]))

    def note_request_that_is_not_a_get(self, request):
        if self.to_the_site(request.url) and request.method != 'GET':
            self.faults.append('{} to {}'.format(request.method, request.url[len(self.live_server_url):]))

    def open(self, path):
        """Open a page and wait until its scripts have fetched what they show."""
        self.page.goto(path)
        self.page.wait_for_load_state('networkidle')
        if self.not_fetched:
            self.cannot_run('The page could not fetch {} from the internet.'.format(', '.join(self.not_fetched)))


class BrowserSweepTestCase(BrowserTestCase):
    def test_no_page_has_a_script_error(self):
        client = Client()
        client.force_login(self.officer)
        for route in self.routes:
            path = path_of(route, self.values[self.member])
            # A download or a redirect has no scripts to run.
            if not client.get(path).get('Content-Type', '').startswith('text/html'):
                continue
            with self.subTest(route=route):
                self.faults.clear()
                self.not_fetched.clear()
                self.open(path)
                known = KNOWN_FAULTS.get(route, ())
                unknown = [fault for fault in self.faults if not any(part in fault for part in known)]
                self.assertEqual(unknown, [], 'Fix it, or name it in KNOWN_FAULTS with the reason.')


class BrowserPagesTestCase(BrowserTestCase):
    def setUp(self):
        super().setUp()
        Member.objects.filter(pk=self.member.pk).update(first_name='Bea', last_name='Browser')
        tomorrow = timezone.now() + timedelta(days=1)
        # The member's event shares the member's id (make_records).
        Event.objects.filter(pk=self.member.pk).update(title='Browser training', start_at=tomorrow,
                                                       finish_at=tomorrow + timedelta(hours=2))
        self.event = Event.objects.get(pk=self.member.pk)

    def test_the_event_list_shows_a_coming_event(self):
        self.open('/event/')
        self.assertIn('Browser training', self.page.locator('#Upcoming').inner_text())
        self.assertEqual(self.faults, [])

    def test_the_filter_hides_a_type_of_event_from_more_events_only(self):
        tomorrow = timezone.now() + timedelta(days=1)
        # make_records gives its events ids of its own choosing, so this one takes the next id itself.
        mommy.make(Event, id=Event.objects.order_by('-id').first().id + 1, type='operation', title='Browser search',
                   location='Trailhead', start_at=tomorrow, finish_at=tomorrow + timedelta(hours=2))
        self.open('/event/')
        more_events = self.page.locator('#dTbl')
        self.page.locator('#All-hdr').click()
        self.assertIn('Browser search', more_events.inner_text())
        self.page.get_by_role('button', name='Filter').click()
        # The widget lists each type under Show. A click on one moves it to Hide.
        self.page.locator('#show-filter .ms-selectable li', has_text='Operation').click()
        self.assertNotIn('Browser search', more_events.inner_text())
        self.assertIn('Browser training', more_events.inner_text())
        # Current events still lists the operation.
        self.assertIn('Browser search', self.page.locator('#Upcoming').inner_text())
        self.assertEqual(self.faults, [])

    def test_the_event_list_shows_tags_and_the_filter_hides_events_by_tag(self):
        tomorrow = timezone.now() + timedelta(days=1)
        first = mommy.make(EventTagsAvailable, name='First tag')
        second = mommy.make(EventTagsAvailable, name='Second tag')
        next_id = Event.objects.order_by('-id').first().id + 1
        both = mommy.make(Event, id=next_id, type='training', title='Both tags', start_at=tomorrow, finish_at=tomorrow)
        both.tags.set([first, second])
        mommy.make(Event, id=next_id + 1, type='training', title='One tag', start_at=tomorrow,
                   finish_at=tomorrow).tags.set([first])
        self.open('/event/')
        self.assertIn('training \u00b7 First tag, Second tag',
                      self.page.locator('#Upcoming tr', has_text='Both tags').inner_text())
        more_events = self.page.locator('#dTbl')
        self.page.locator('#All-hdr').click()
        self.page.get_by_role('button', name='Filter').click()

        def listed():
            return {title for title in ('Both tags', 'One tag', 'Browser training') if title in more_events.inner_text()}

        def click(column, tag):
            self.page.locator('#show-filter .ms-container').nth(1).locator(column + ' li:visible', has_text=tag).click()

        # An event with a hidden tag leaves the list, whatever other tags it carries.
        click('.ms-selectable', 'Second tag')
        self.assertEqual(listed(), {'One tag', 'Browser training'})
        click('.ms-selectable', 'No tag')
        self.assertEqual(listed(), {'One tag'})
        click('.ms-selection', 'Second tag')
        self.assertEqual(listed(), {'Both tags', 'One tag'})
        self.assertEqual(self.faults, [])

    def test_the_member_list_shows_a_member(self):
        self.open('/member/')
        self.assertIn('Bea Browser', self.page.locator('table').first.inner_text())
        self.assertEqual(self.faults, [])

    def test_the_event_page_shows_who_is_on_a_period(self):
        mommy.make(Participant, member=self.member, period=self.event.period_set.get())
        self.open('/event/{}/'.format(self.event.id))
        self.assertIn('Bea Browser', self.page.locator('#dTbl1').inner_text())
        self.assertEqual(self.faults, [])

    def test_a_long_location_wraps_and_hides_no_column_on_a_laptop_screen(self):
        # In a year of the team's events, the longest location ran to 140 characters and the longest list of
        # leaders to 68.
        Event.objects.filter(pk=self.event.pk).update(
            location='Trailhead parking by the ranger station, then the fire road to the saddle, the north ridge '
                     'to the summit, and the east gully back down to the lake',
            leaders='Bea Browser, Another Leader, A Third Leader, and A Fourth Leader too')
        # The other events have made-up titles of 255 characters, which no real event has.
        Event.objects.exclude(pk=self.event.pk).update(title='Another event')
        self.page.set_viewport_size({'width': 1280, 'height': 800})
        self.open('/event/')
        self.page.locator('#All-hdr').click()
        for table in ('#Upcoming', '#dTbl'):
            with self.subTest(table=table):
                shown = self.page.locator(table + ' thead th:visible').all_inner_texts()
                self.assertEqual(shown, ['Title', 'Location', 'Leaders', 'Start', 'Type'])
                cells = self.page.locator(table + ' tbody tr', has_text='Browser training').first.locator('td')
                # The location takes as many lines as it needs, and the title stays on one.
                wraps = [cells.nth(column).evaluate('cell => getComputedStyle(cell).whiteSpace') for column in (0, 1)]
                self.assertEqual(wraps, ['nowrap', 'normal'])
        # Neither table is wider than the screen.
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'), 1280)
        self.assertEqual(self.faults, [])

    def test_the_new_event_form_starts_today_and_cannot_finish_before_it_starts(self):
        self.open('/event/add/')
        start, finish = self.page.locator('#id_start_at_0'), self.page.locator('#id_finish_at_0')
        today = date.today()
        self.assertEqual((start.input_value(), finish.input_value()), (today.isoformat(), today.isoformat()))
        later = (today + timedelta(days=3)).isoformat()
        start.fill(later)
        start.blur()
        self.assertEqual(finish.input_value(), later)

    def test_the_event_edit_form_keeps_the_events_dates(self):
        self.open('/event/{}/edit/'.format(self.event.id))
        shown = (self.page.locator('#id_start_at_0').input_value(), self.page.locator('#id_finish_at_0').input_value())
        saved = (timezone.localtime(self.event.start_at).date().isoformat(),
                 timezone.localtime(self.event.finish_at).date().isoformat())
        self.assertEqual(shown, saved)
        self.assertEqual(self.faults, [])

    def test_a_status_shown_again_on_the_participant_add_page_leaves_out_members_on_the_period(self):
        Member.objects.filter(pk=self.officer.pk).update(first_name='Olly', last_name='Officer')
        period = self.event.period_set.get()
        mommy.make(Participant, member=self.member, period=period)
        self.open('/event/participant/add/{}/'.format(period.id))
        self.page.get_by_role('button', name='Filter').click()
        # A click on a status under Show moves it to Hide, and a click there moves it back.
        self.page.locator('.ms-selectable li:visible', has_text='Technical Member').click()
        self.page.locator('#dTbl').get_by_text('No participants selected').wait_for(timeout=5000)
        self.page.locator('.ms-selection li:visible', has_text='Technical Member').click()
        self.page.locator('#dTbl').get_by_text('Olly Officer').wait_for(timeout=5000)
        self.assertNotIn('Bea Browser', self.page.locator('#dTbl').inner_text())

    def test_a_row_expanded_on_a_phone_shows_each_days_whole_comment(self):
        today = timezone.localdate()
        mommy.make(Unavailable, member=self.member, start_on=today, end_on=today, comment='Visiting family in Oregon')
        self.page.set_viewport_size({'width': 375, 'height': 800})
        self.open('/availability/')
        row = self.page.locator('#dTbl tbody tr', has_text='Bea Browser')
        # The day's cell has room for a mark only.
        self.assertNotIn('Visiting', row.inner_text())
        row.locator('td').first.click()
        self.assertIn('Visiting family in Oregon', self.page.locator('#dTbl tr.child').inner_text())
        self.assertEqual(self.faults, [])

    def test_enter_in_the_busy_period_dialog_adds_the_period(self):
        self.log_in(self.member)
        self.open('/member/{}/availability/'.format(self.member.id))
        self.page.get_by_role('button', name='Add').click()
        self.page.locator('#start_on').fill('2030-01-05')
        self.page.locator('#end_on').fill('2030-01-09')
        self.page.locator('#comment').fill('Away')
        self.page.locator('#comment').press('Enter')
        self.page.locator('#dTbl').get_by_text('Away').wait_for(timeout=5000)
        self.assertEqual(self.page.url, self.live_server_url + '/member/{}/availability/'.format(self.member.id))
        self.assertEqual(Unavailable.objects.get().comment, 'Away')

    def test_a_status_added_through_the_availability_filter_gets_a_cell_for_each_day(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        reserve = mommy.make(Member, first_name='Rae', last_name='Reserve',
                             status=MemberStatusType.objects.get(short='R'))
        mommy.make(Unavailable, member=reserve, start_on=tomorrow, end_on=tomorrow, comment='Trip')
        warnings = []
        # DataTables reports a row that does not fit its table in an alert.
        self.page.on('dialog', lambda dialog: (warnings.append(dialog.message), dialog.dismiss()))
        self.open('/availability/?days=3')
        self.page.get_by_role('button', name='Filter').click()
        # The widget lists the statuses the page hides under Hide. A click on one shows it.
        self.page.locator('#show-filter .ms-selection li', has_text='Reserve').click()
        row = self.page.locator('#dTbl tbody tr', has_text='Rae Reserve')
        row.wait_for()
        self.assertEqual(warnings, [])
        # Name, Status, Roles, the three days, and Return: the two columns that hold sort orders are hidden.
        cells = row.locator('td')
        self.assertEqual(cells.count(), self.page.locator('#dTbl thead th').count())
        self.assertEqual(cells.count(), 7)
        self.assertEqual(cells.nth(4).inner_text().strip(), 'Trip')
        self.assertIn('orange', cells.nth(4).get_attribute('style') or '')
        self.assertEqual(self.faults, [])
