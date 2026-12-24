"""The test runner behind `python manage.py test`: no test can send a message or connect to another machine.

This holds whatever .env is loaded. Before any test module is imported, the runner:
- blanks every key that could send email, SMS or error reports, or reach Google;
- writes SMS to a temporary folder;
- turns Sentry off;
- refuses connections to anything but this machine, in parallel workers too.

Twilio's test credentials stay, as they deliver nothing. A test that uses them names Twilio's host with
connections_allowed_to().

It will not start when the database is on another machine, because Django would make its test database there."""
import contextlib
import ipaddress
import os
import shutil
import socket
import tempfile

import sentry_sdk
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test.runner import DiscoverRunner, ParallelTestSuite

# Tests get these values instead of the real ones. Parallel workers inherit the environment and build their
# settings from it.
SAFE_ENVIRONMENT = {
    'TWILIO_ACCOUNT_SID': '', 'TWILIO_AUTH_TOKEN': '',
    'MAILGUN_API_KEY': '', 'SENDINBLUE_API_KEY': '', 'GOOGLE_CREDENTIALS_FILE': '', 'GOOGLE_MAPS_API_KEY': '',
    'USE_SENTRY': 'False', 'USE_RAVEN': 'False', 'SENTRY_DSN': '', 'RAVEN_DSN': '',
}


class OutsideConnectionRefused(BaseException):
    """A test tried to connect to another machine. The site catches Exception around much of what it sends, and
    this is not one, so the refusal reaches the test and fails it."""


def is_this_machine(host):
    """Whether a host is this machine: localhost, a loopback address, or a Unix socket's folder."""
    if host in ('', 'localhost') or host.startswith('/'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_databases_are_local(databases):
    for alias, database in databases.items():
        if database['ENGINE'] != 'django.db.backends.sqlite3' and not is_this_machine(database.get('HOST', '')):
            raise ImproperlyConfigured(
                'The {} database is on {}. Tests make their own database on the same server, so they run only '
                'against a database on this machine.'.format(alias, database['HOST']))


# Hosts a test has named with connections_allowed_to(), and the addresses they resolved to meanwhile.
allowed_hosts = set()
allowed_addresses = set()


@contextlib.contextmanager
def connections_allowed_to(host):
    """Let the code inside connect to one named host on another machine."""
    allowed_hosts.add(host)
    try:
        yield
    finally:
        allowed_hosts.discard(host)
        allowed_addresses.clear()


def note_allowed_addresses(host, found):
    """Remember the addresses a lookup found, if a test has named the host."""
    if host in allowed_hosts:
        for entry in found:
            allowed_addresses.add(entry[4][0])


def refuse_if_outside(family, host):
    """Refuse an address on another machine, unless a test has named its host."""
    outside = family in (socket.AF_INET, socket.AF_INET6) and not is_this_machine(host)
    if outside and host not in allowed_addresses:
        raise OutsideConnectionRefused(
            'A test tried to connect to {}. Tests may connect only to this machine.'.format(host))


def refuse_outside_connections(*args):
    """Make every socket in this process refuse to connect to another machine. Takes and ignores the arguments
    Django passes to a parallel worker's setup."""
    resolve = socket.getaddrinfo
    if not getattr(resolve, 'notes_allowed_addresses', False):
        def noting(host, *args, **kwargs):
            found = resolve(host, *args, **kwargs)
            note_allowed_addresses(host, found)
            return found

        noting.notes_allowed_addresses = True
        socket.getaddrinfo = noting

    for name in ('connect', 'connect_ex'):
        original = getattr(socket.socket, name)
        if getattr(original, 'refuses_outside_connections', False):
            continue

        def guarded(sock, address, original=original):
            refuse_if_outside(sock.family, address[0])
            return original(sock, address)

        guarded.refuses_outside_connections = True
        setattr(socket.socket, name, guarded)


class SafeParallelTestSuite(ParallelTestSuite):
    # Runs first in each worker that starts afresh (the "spawn" start method, as on macOS); forked workers
    # inherit the guard.
    process_setup = refuse_outside_connections


class SafeTestRunner(DiscoverRunner):
    parallel_test_suite = SafeParallelTestSuite

    def setup_test_environment(self, **kwargs):
        check_databases_are_local(settings.DATABASES)
        self.message_folder = tempfile.mkdtemp(prefix='bamru-test-messages-')
        os.environ |= SAFE_ENVIRONMENT | {'MESSAGE_FILE_PATH': self.message_folder}
        settings.SMS_FILE_PATH = self.message_folder
        settings.GOOGLE_CREDENTIALS_FILE = settings.GOOGLE_MAPS_API_KEY = ''
        settings.ANYMAIL = {name: value for name, value in settings.ANYMAIL.items() if not name.endswith('_API_KEY')}
        if sentry_sdk.get_client().is_active():
            sentry_sdk.init()  # With SENTRY_DSN now blank, the new client sends nothing.
        refuse_outside_connections()
        super().setup_test_environment(**kwargs)  # Django's own setup keeps email in an in-memory outbox.

    def teardown_test_environment(self, **kwargs):
        super().teardown_test_environment(**kwargs)
        shutil.rmtree(self.message_folder, ignore_errors=True)
