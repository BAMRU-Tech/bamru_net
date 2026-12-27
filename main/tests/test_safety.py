"""The test runner (bamru_net/test_runner.py) keeps every test from sending a message or connecting to another
machine."""
import os
import socket
import tempfile
from unittest import mock

import sentry_sdk
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from bamru_net.test_runner import (SAFE_ENVIRONMENT, OutsideConnectionRefused, SafeTestRunner,
                                   check_databases_are_local, connections_allowed_to, is_this_machine,
                                   note_allowed_addresses, refuse_if_outside)

# Every key the application reads that could send email, SMS or error reports, or reach Google, with the value a
# test run gives it. Written out here, so that a key dropped from the runner's own list fails the test.
KEYS_THAT_COULD_SEND = {
    'TWILIO_ACCOUNT_SID': '', 'TWILIO_AUTH_TOKEN': '',
    'MAILGUN_API_KEY': '', 'SENDINBLUE_API_KEY': '', 'GOOGLE_CREDENTIALS_FILE': '', 'GOOGLE_MAPS_API_KEY': '',
    'USE_SENTRY': 'False', 'USE_RAVEN': 'False', 'SENTRY_DSN': '', 'RAVEN_DSN': '',
}


class SafeTestRunnerTestCase(SimpleTestCase):
    def test_another_machine_is_refused(self):
        # Neither address can reach anyone, even if the guard is missing: .invalid names never resolve, and
        # 192.0.2.0/24 is reserved for documentation.
        for address in (('example.invalid', 443), ('192.0.2.1', 443)):
            with self.subTest(address=address), socket.socket() as sock:
                sock.settimeout(1)
                with self.assertRaises(OutsideConnectionRefused):
                    sock.connect(address)

    def test_a_named_host_is_allowed_only_inside_its_block(self):
        # The test asks the guard about the address and opens no connection, so it does not depend on the network.
        found = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.0.2.1', 443))]

        def ask_the_guard():
            refuse_if_outside(socket.AF_INET, '192.0.2.1')

        with connections_allowed_to('named.example'):
            note_allowed_addresses('other.example', found)
            self.assertRaises(OutsideConnectionRefused, ask_the_guard)
            note_allowed_addresses('named.example', found)
            ask_the_guard()
        self.assertRaises(OutsideConnectionRefused, ask_the_guard)

    def test_a_refusal_is_not_an_exception_the_site_would_catch(self):
        with self.assertRaises(OutsideConnectionRefused):
            try:
                refuse_if_outside(socket.AF_INET, '192.0.2.1')
            except Exception:
                pass

    def test_this_machine_is_allowed(self):
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen()
            socket.create_connection(server.getsockname(), timeout=1).close()

    def test_no_key_that_could_send_is_set(self):
        for name, value in KEYS_THAT_COULD_SEND.items():
            with self.subTest(name=name):
                self.assertEqual(SAFE_ENVIRONMENT.get(name), value)
                self.assertEqual(os.environ[name], value)
        self.assertEqual([name for name in settings.ANYMAIL if name.endswith('_API_KEY')], [])
        self.assertEqual((settings.GOOGLE_CREDENTIALS_FILE, settings.GOOGLE_MAPS_API_KEY), ('', ''))
        self.assertIsNone(sentry_sdk.get_client().transport)

    def test_email_stays_in_memory_and_sms_goes_to_a_file(self):
        self.assertEqual(settings.EMAIL_BACKEND, 'django.core.mail.backends.locmem.EmailBackend')
        self.assertTrue(os.path.isdir(settings.SMS_FILE_PATH))
        self.assertEqual(os.environ['MESSAGE_FILE_PATH'], settings.SMS_FILE_PATH)

    def test_only_this_machine_counts_as_local(self):
        for host in ('', 'localhost', '127.0.0.1', '::1', '/var/run/postgresql'):
            with self.subTest(host=host):
                self.assertTrue(is_this_machine(host))
        for host in ('db.example.com', '10.0.0.5', '203.0.113.7'):
            with self.subTest(host=host):
                self.assertFalse(is_this_machine(host))

    def test_a_database_on_another_machine_is_refused(self):
        postgres = {'ENGINE': 'django.db.backends.postgresql', 'HOST': 'db.example.com'}
        sqlite = {'ENGINE': 'django.db.backends.sqlite3'}
        with self.assertRaises(ImproperlyConfigured):
            check_databases_are_local({'default': postgres})
        check_databases_are_local({'default': dict(postgres, HOST='127.0.0.1'), 'other': sqlite})

    def test_the_runner_will_not_set_up_with_a_database_on_another_machine(self):
        elsewhere = {'default': {'ENGINE': 'django.db.backends.postgresql', 'HOST': '192.0.2.1'}}
        # Making the message folder is the first thing the runner does once the databases pass, so a runner that
        # skipped the check fails here with nothing changed.
        went_on = mock.patch.object(tempfile, 'mkdtemp', side_effect=AssertionError('The runner went on to set up.'))
        with mock.patch.object(settings, 'DATABASES', elsewhere), went_on, self.assertRaises(ImproperlyConfigured):
            SafeTestRunner().setup_test_environment()
