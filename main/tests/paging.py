"""What the tests of the paging path share: people to page, the texts and emails a test's pages produce, and the
tasks the site queued.

The test runner (bamru_net/test_runner.py) already keeps every text in a file and every email in memory. Each test
here also gets a folder of its own for its texts, so it reads only what it sent."""
import hashlib
import hmac
import json
import os
import tempfile
from base64 import b64encode
from datetime import timedelta
from importlib import import_module
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from django_q.models import OrmQ
from model_mommy import mommy

from main.models import (Distribution, Email, Event, Member, MemberStatusType, Message, Participant, Phone, Role,
                         RsvpTemplate)
from main.tasks import message_send

# The numbers the site texts from. Two, so that a test can tell which one a page used.
SMS_FROM = ['+16505550100', '+16505550101']
HOSTNAME = 'site.example'
# The key Mailgun signs its receipts with, in the tests that post one.
SIGNING_KEY = 'made-up-signing-key'


def status(short):
    return MemberStatusType.objects.get(short=short)


def desk_status():
    """The status of the desk's account, which is not a member."""
    return MemberStatusType.objects.get_or_create(short='DESK',
                                                  defaults={'is_current': False, 'is_available': False})[0]


def make_member(short='TM', phones=('+16505550111',), emails=None, roles=(), **fields):
    """A member with that status, a phone to text for each number, and an email address to page for each address.
    Without addresses, the member gets one made from their id."""
    member_status = desk_status() if short == 'DESK' else status(short)
    member = mommy.make(Member, status=member_status, **fields)
    for number in phones:
        Phone.objects.create(member=member, number=number, pagable=True)
    for address in ['member{}@example.com'.format(member.id)] if emails is None else emails:
        Email.objects.create(member=member, address=address, pagable=True)
    for role in roles:
        Role.objects.create(member=member, role=role)
    return member


class PagingTestMixin:
    """Gives a test a folder for its texts, the two numbers to text from, and a name for the site."""

    def setUp(self):
        super().setUp()
        self.text_folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(override_settings(SMS_FILE_PATH=self.text_folder, TWILIO_SMS_FROM=SMS_FROM,
                                            HOSTNAME=HOSTNAME))
        # A push to the phone app has tests of its own (test_push); here each test reads the calls.
        self.push = self.enterContext(mock.patch('main.lib.push.send_push_message'))
        # The cache keeps the site's preferences, and it outlives the test's own database changes.
        self.addCleanup(cache.clear)

    def texts(self):
        """Each text the test's pages sent, as the site would hand it to Twilio: to, from_, body, status_callback."""
        log = os.path.join(self.text_folder, 'sms.log')
        if not os.path.exists(log):
            return []
        with open(log) as lines:
            return [json.loads(line) for line in lines]

    def queued_tasks(self):
        """Each task the site queued for its worker, as (name of the function, arguments), with the named
        arguments as a third part when the task has any."""
        tasks = []
        for queued in OrmQ.objects.order_by('id'):
            task = queued.task
            function = task['func']
            name = function if isinstance(function, str) else '{}.{}'.format(function.__module__, function.__name__)
            named = task.get('kwargs') or {}
            tasks.append((name, tuple(task['args']), named) if named else (name, tuple(task['args'])))
        return tasks

    def run_queued_tasks(self):
        """Run each queued task as the worker would, and empty the queue. Returns what queued_tasks() gave."""
        tasks = self.queued_tasks()
        OrmQ.objects.all().delete()
        for name, arguments, *named in tasks:
            module, function = name.rsplit('.', 1)
            getattr(import_module(module), function)(*arguments, **(named[0] if named else {}))
        return tasks


class PagedTestCase(PagingTestMixin, TestCase):
    """A member, an event, and a way to page the member about it."""

    def setUp(self):
        super().setUp()
        self.member = make_member(phones=['+16505550141'], emails=['member@example.com'])
        self.event = Event.objects.create(type='operation', title='Lost hiker', location='Trailhead',
                                          start_at=timezone.now(), finish_at=timezone.now() + timedelta(hours=4))
        self.period = self.event.period_set.get()
        self.question = RsvpTemplate.objects.create(name='Available?', prompt='Are you available?',
                                                    yes_prompt='Yes', no_prompt='No')

    def page(self, period_format='invite', question=True, member=None, **fields):
        """Page the member by text and email, and return their copy of the page."""
        message = Message.objects.create(text='Lost hiker.', format='page', period=self.period,
                                         period_format=period_format,
                                         rsvp_template=self.question if question else None, **fields)
        distribution = Distribution.objects.create(message=message, member=member or self.member, send_email=True,
                                                   send_sms=True)
        message.queue()
        message_send(message.id)
        return distribution

    def participant(self):
        return Participant.objects.filter(period=self.period, member=self.member).first()


def mailgun_receipt(client, message_id, event, key=SIGNING_KEY, password='made-up', **event_data):
    """Post an event to the site as Mailgun does: signed with the signing key, and with the webhook's name and
    password. The test sets ANYMAIL's WEBHOOK_SECRET to 'hook:made-up' and its signing key to SIGNING_KEY."""
    timestamp, token = '1700000000', 'made-up-token'
    signature = hmac.new(key.encode(), (timestamp + token).encode(), hashlib.sha256).hexdigest()
    body = {'signature': {'timestamp': timestamp, 'token': token, 'signature': signature},
            'event-data': {'event': event, 'timestamp': 1700000000.0, 'recipient': 'member@example.com',
                           'message': {'headers': {'message-id': message_id.strip('<>')}}, **event_data}}
    return client.post('/webhooks/anymail/mailgun/tracking/', json.dumps(body), content_type='application/json',
                       HTTP_AUTHORIZATION='Basic ' + b64encode('hook:{}'.format(password).encode()).decode())
