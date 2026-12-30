import os
import stat
import tempfile
import threading
from concurrent.futures import wait
from unittest import mock

import requests
from django.core.cache import caches
from django.core.cache.backends.filebased import FileBasedCache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from urllib3.exceptions import ReadTimeoutError

from bamru_net.settings import lookups_cache
from main.lib import lookups
from main.lib.lookups import AGAIN_AFTER, cache
from main.models import Event, Member, MemberStatusType
from main.tests.lookup_support import FetchedAtOnce, http_error, in_memory


@in_memory
class LookupsTestCase(FetchedAtOnce, SimpleTestCase):
    def test_not_ready_until_fetched_then_kept(self):
        fetch = mock.Mock(return_value=3847)
        self.assertEqual(lookups.answer('elevation:a', fetch, 60, 10), (False, None))
        self.assertEqual(lookups.answer('elevation:a', fetch, 60, 10), (True, 3847))
        self.assertEqual(lookups.answer('elevation:a', fetch, 60, 10), (True, 3847))
        fetch.assert_called_once_with()
        self.assertIsNone(cache.get('fetching:elevation:a'))      # the mark goes with the fetch

    def test_kept_in_the_lookups_cache_apart_from_the_sites(self):
        lookups.answer('elevation:m', mock.Mock(return_value=3847), 60, 10)
        self.assertEqual(caches['lookups'].get('elevation:m'), {'value': 3847})
        self.assertIsNone(caches['default'].get('elevation:m'))

    def test_an_answer_of_none_is_kept_too(self):
        fetch = mock.Mock(return_value=None)
        lookups.answer('elevation:b', fetch, 60, 10)
        self.assertEqual(lookups.answer('elevation:b', fetch, 60, 10), (True, None))
        fetch.assert_called_once_with()

    def test_one_fetch_at_a_time_for_a_key(self):
        cache.set('fetching:elevation:c', 'another fetch', 30)
        fetch = mock.Mock(return_value=1)
        self.assertEqual(lookups.answer('elevation:c', fetch, 60, 10), (False, None))
        fetch.assert_not_called()

    def test_a_fetch_takes_away_its_own_mark_and_no_later_ones(self):
        # A fetch that waited longer than its mark lasts may end after a second fetch of the key has set its own.
        cache.set('fetching:elevation:d', 'a later fetch', 30)
        lookups.fetched('elevation:d', mock.Mock(return_value=1), mock.Mock(), 10, 'this fetch')
        self.assertEqual(cache.get('fetching:elevation:d'), 'a later fetch')

    def test_an_answer_kept_while_it_is_asked_for_is_never_taken_for_a_failure(self):
        # The fetch running in the background keeps its answer just after this ask first reads the cache.
        cache.set('fetching:forecast:g', 'a fetch under way', 30)
        read = cache.get

        def reading(key, *args):
            found = read(key, *args)
            if key == 'forecast:g' and found is None:
                cache.set(key, {'value': ['periods']}, 60)
            return found
        with mock.patch.object(cache, 'get', side_effect=reading):
            self.assertNotEqual(lookups.answer('forecast:g', mock.Mock(), 60, 10), (True, None))

    def test_no_answer_is_kept_briefly_and_logged_as_information(self):
        for problem in (requests.Timeout('slow'), requests.ConnectionError('down'), KeyError('value'), ValueError('json')):
            cache.clear()
            fetch = mock.Mock(side_effect=problem)
            with self.assertLogs('main.lib.lookups', 'INFO') as logged, \
                    mock.patch.object(cache, 'add', wraps=cache.add) as kept:
                lookups.answer('forecast:e', fetch, 3600, 600)
            self.assertEqual(logged.records[0].levelname, 'INFO', problem)
            self.assertEqual(kept.call_args.args[1:], ({'value': None}, 600), problem)
            self.assertEqual(lookups.answer('forecast:e', fetch, 3600, 600), (True, None), problem)
            fetch.assert_called_once_with()

    def test_an_unexpected_error_is_logged_as_an_error(self):
        # Keeping an answer meets no outage, so even an error a service's reply could raise is a fault there.
        for ask, keep in ((mock.Mock(side_effect=ZeroDivisionError), mock.Mock()),
                          (mock.Mock(return_value=3847), mock.Mock(side_effect=TypeError('an unexpected keyword')))):
            cache.clear()
            with self.assertLogs('main.lib.lookups', 'ERROR'):
                lookups.started('elevation:f', ask, keep, 600)
            self.assertEqual(lookups.started('elevation:f', ask, keep, 600), (True, None))
            ask.assert_called_once_with()

    def test_a_server_error_or_failed_connection_is_asked_once_more_after_a_pause(self):
        url, answer = 'https://service.example/query', mock.Mock()
        for problem, once_more in ((http_error(503, 'Service Unavailable'), True), (requests.ConnectionError(), True),
                                   (requests.Timeout(), False), (requests.ConnectTimeout(), False),
                                   # as requests raises an answer that stops part-way and times out
                                   (requests.ConnectionError(ReadTimeoutError(None, url, 'Read timed out.')), False),
                                   (http_error(404, 'Not Found'), False)):
            for second in (answer, problem):            # the service answers the second time, or fails again
                self.paused.reset_mock()
                with mock.patch.object(lookups.requests, 'get', mock.Mock(side_effect=[problem, second])) as get:
                    if once_more and second is answer:
                        self.assertIs(lookups.get(url, params={'x': 1}), answer)
                    else:
                        with self.assertRaises(type(problem)):
                            lookups.get(url, params={'x': 1})
                self.assertEqual(get.call_count, 2 if once_more else 1, problem)
                self.assertEqual(self.paused.call_args_list, [mock.call(AGAIN_AFTER)] if once_more else [], problem)
                get.assert_called_with(url, timeout=lookups.TIMEOUT, params={'x': 1})

    def test_a_failed_fetch_never_replaces_an_answer_kept_already(self):
        for problem in (requests.Timeout, ZeroDivisionError):     # no answer, and an unexpected error
            cache.set('county:l', {'value': 'Placer'}, 60)
            with self.assertLogs('main.lib.lookups'):
                lookups.fetched('county:l', mock.Mock(side_effect=problem), mock.Mock(), 10, 'mark')
            self.assertEqual(cache.get('county:l'), {'value': 'Placer'}, problem)


@in_memory
class LookupsInTheBackgroundTestCase(SimpleTestCase):
    def setUp(self):
        cache.clear()
        # Each fetch finishes before the test does, so none writes to a cache after it.
        self.submitted, submit = [], lookups.pool.submit

        def submitting(*args):
            self.submitted.append(submit(*args))
            return self.submitted[-1]
        patched = mock.patch.object(lookups.pool, 'submit', submitting)
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(self.all_fetched)

    def all_fetched(self):
        self.assertFalse(wait(self.submitted, timeout=10).not_done)

    def test_the_ask_returns_while_the_service_is_still_answering(self):
        answering, answered = threading.Event(), threading.Event()
        self.addCleanup(answering.set)

        def fetch():
            answering.wait(10)
            answered.set()
            return 3847
        self.assertEqual(lookups.answer('elevation:i', fetch, 60, 10), (False, None))
        self.assertFalse(answered.is_set())
        answering.set()
        self.all_fetched()
        self.assertEqual(lookups.answer('elevation:i', fetch, 60, 10), (True, 3847))
        self.assertEqual(len(self.submitted), 1)

    def test_a_background_fetch_closes_its_own_database_connections(self):
        with mock.patch.object(lookups, 'connections') as connections:
            lookups.answer('elevation:j', mock.Mock(return_value=3847), 60, 10)
            self.all_fetched()
        connections.close_all.assert_called_once_with()

    def test_four_fetches_run_at_once_and_more_wait_their_turn(self):
        answering, lock, running = threading.Event(), threading.Lock(), []
        self.addCleanup(answering.set)
        all_running = threading.Event()

        def fetch():
            with lock:
                running.append(1)
                if len(running) == lookups.AT_ONCE:
                    all_running.set()
            answering.wait(5)
            return 3847

        for n in range(lookups.AT_ONCE + 1):
            lookups.answer('elevation:at-once-{}'.format(n), fetch, 60, 10)
        self.assertEqual(lookups.AT_ONCE, 4)
        self.assertTrue(all_running.wait(10))
        fifth = self.submitted[-1]
        self.assertFalse(fifth.running() or fifth.done())   # the fifth waits its turn
        self.assertEqual(len(running), lookups.AT_ONCE)
        answering.set()
        self.all_fetched()
        self.assertEqual(lookups.answer('elevation:at-once-4', fetch, 60, 10), (True, 3847))


class LookupsCacheTestCase(SimpleTestCase):
    def test_kept_in_files_that_every_server_process_shares(self):
        # Each of the server's processes has its own memory; kept there, each would fetch every answer itself.
        self.assertIsInstance(caches['lookups'], FileBasedCache)

    def test_in_memory_when_another_user_may_write_to_the_files_folder(self):
        # Django reads the files back with pickle. The site still starts, with the cache in each process's memory.
        with tempfile.TemporaryDirectory() as parent:
            made = lookups_cache(os.path.join(parent, 'lookups'))
            self.assertEqual((made['BACKEND'], stat.S_IMODE(os.stat(made['LOCATION']).st_mode)),
                             ('django.core.cache.backends.filebased.FileBasedCache', 0o700))
            os.chmod(parent, 0o777)                 # as anyone may make a folder in /tmp, and write to it
            open(os.path.join(parent, 'a-file'), 'w').close()
            for path in (parent, os.path.join(parent, 'a-file', 'lookups')):      # and one it can't make
                with self.assertLogs('bamru_net.settings', 'ERROR'):
                    self.assertEqual(lookups_cache(path)['BACKEND'], 'django.core.cache.backends.locmem.LocMemCache')


class EventPageFailuresTestCase(TestCase):
    """Nothing that fails in Weather and location at the Lat/Lon reaches the rest of the event page."""
    def setUp(self):
        self.client.force_login(Member.objects.create(
            username='jane roe', first_name='Jane', last_name='Roe', status=MemberStatusType.objects.get(short='T')))
        self.event = Event.objects.create(type='training', title='Snow camp', location='Mount Diablo',
                                          start_at=timezone.now(), lat='37.8817', lon='-121.9142')

    def test_the_page_loads_when_the_section_fails(self):
        with mock.patch('main.views.event_views.sun_times', side_effect=ZeroDivisionError), \
                self.assertLogs('main.views.event_views', 'ERROR'):
            response = self.client.get('/event/{}/'.format(self.event.id))
        self.assertContains(response, 'Weather and location at the Lat/Lon')
        self.assertContains(response, "whenReady('/event/{}/county/'".format(self.event.id))
        self.assertNotContains(response, 'Daylight:')

    def test_a_line_that_fails_or_answers_a_number_that_is_not_finite_answers_nothing(self):
        for line, answer, nothing in (('county', 'county_text', {'county': None}),
                                      ('elevation', 'elevation_feet', {'feet': None, 'band': None, 'note': None}),
                                      ('forecast', 'forecast_days', {'html': ''})):
            for failure in ({'side_effect': ZeroDivisionError}, {'return_value': (True, float('nan'))}):
                with mock.patch('main.views.event_views.' + answer, **failure), \
                        self.assertLogs('main.views.event_views', 'ERROR'):
                    response = self.client.get('/event/{}/{}/'.format(self.event.id, line))
                self.assertEqual(response.json(), dict(nothing, ready=True), (line, failure))
