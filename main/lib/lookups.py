"""Answers from outside services for the event page, such as USGS's elevation and the weather service's
forecast. No request waits on one: a request gets the answer kept for it, or, with none kept, starts it
being fetched in the background and says it isn't ready, so the page asks again. The forecast is kept in
the 'lookups' cache, which the server's processes share, apart from the rest of the site's; the county and
the elevation in the database (main.models.point). A failure is kept in the cache either way."""
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import requests
from django.core.cache import caches
from django.db import connections
from django.utils.connection import ConnectionProxy
from urllib3.exceptions import ReadTimeoutError

SECONDS = 10            # how long the page keeps asking for an answer before it shows nothing
# Seconds an outside service has to connect, and then to send each part of its answer. A short connect
# leaves time, within the page's SECONDS, to ask a second service when the first doesn't answer.
TIMEOUT = (4, 10)
# Seconds the 'fetching' mark holds off a second fetch of the same key: longer than a fetch waits its turn and
# runs. A fetch takes its mark away when it ends, so the mark only lasts this long when a server process stops.
MARKED = 5 * 60
AT_ONCE = 4             # fetches running at once in one server process; more wait their turn
AGAIN_AFTER = 2         # seconds before asking once more after a server error or a failed connection
THREADS = 'lookup'      # the start of each background fetch thread's name

# What asking a service raises when it gives no answer, or one in a shape the asking can't read.
NO_ANSWER = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError)

logger = logging.getLogger(__name__)
cache = ConnectionProxy(caches, 'lookups')      # as Django's own `cache` is the 'default' one
pool = ThreadPoolExecutor(AT_ONCE, thread_name_prefix=THREADS)


def failed_for_a_moment(problem):
    """A server error (5xx) or a failed connection, which asking once more may get past. Not a timeout:
    asking again would only wait as long again."""
    # requests raises two timeouts as a ConnectionError: a ConnectTimeout, which is a Timeout too, and an
    # answer that stops part-way, which holds urllib3's ReadTimeoutError.
    if isinstance(problem, requests.Timeout) or any(isinstance(part, ReadTimeoutError) for part in problem.args):
        return False
    if isinstance(problem, requests.HTTPError):
        return problem.response is not None and problem.response.status_code >= 500
    return isinstance(problem, requests.ConnectionError)


def get(url, **kwargs):
    """requests.get with the TIMEOUT, raising an error status, and asked once more after AGAIN_AFTER seconds
    when the service fails for a moment (failed_for_a_moment)."""
    for last_try in (False, True):
        try:
            response = requests.get(url, timeout=TIMEOUT, **kwargs)
            response.raise_for_status()
            return response
        except requests.RequestException as problem:
            if last_try or not failed_for_a_moment(problem):
                raise
            logger.info('Asking %s once more: %s', url, problem)
            time.sleep(AGAIN_AFTER)


def answer(key, ask, kept_for, retry_after):
    """As started(), with what ask() returns kept in the cache for `key` for kept_for seconds."""
    return started(key, ask, lambda found: cache.set(key, {'value': found}, kept_for), retry_after)


def started(key, ask, keep, retry_after):
    """(True, value) when an answer is kept in the cache for `key`, or (True, None) when a failure is.
    Otherwise (False, None), with ask() started in the background unless it is running already, and keep()
    given its answer. When ask() gets no answer, or either fails, the failure is kept for retry_after seconds,
    so the service isn't asked again at once."""
    found = cache.get(key)
    if found is not None:
        return True, found['value']
    mark = uuid.uuid4().hex
    if cache.add('fetching:' + key, mark, MARKED):
        pool.submit(fetched, key, ask, keep, retry_after, mark)
    return False, None


def fetched(key, ask, keep, retry_after, mark):
    """Runs ask() and keep() on its answer. On a failure, keeps None for `key`, but never in place of an
    answer kept already (another fetch of the same key may have succeeded). Logs a failure as an error unless
    ask() raised one of NO_ANSWER: keeping an answer meets no outage. Takes away its own 'fetching' mark, and
    never one a later fetch set after this one's ran out."""
    try:
        try:
            found = ask()
        except NO_ANSWER as problem:
            # The page shows nothing, and an outage isn't an error.
            logger.info('No answer for %s: %s', key, problem)
            cache.add(key, {'value': None}, retry_after)
            return
        keep(found)
    except Exception:
        logger.exception('Fetching %s failed', key)
        cache.add(key, {'value': None}, retry_after)
    finally:
        if cache.get('fetching:' + key) == mark:
            cache.delete('fetching:' + key)
        if threading.current_thread().name.startswith(THREADS):
            connections.close_all()         # a background thread's own, which no request closes
