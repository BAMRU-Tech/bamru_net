#
#           Event Model
#
import re
from django.db import models
from django.urls import reverse
from django.utils import timezone

from datetime import timedelta
from simple_history.models import HistoricalRecords

from .base import BaseModel, BasePositionModel
from .documents import Aar, AhcLog, LogisticsSpreadsheet
from .member import Member, Role


class EventNotificationsAvailable(BasePositionModel):
    name = models.CharField(max_length=255)

    def __str__(self):
        return self.name


class RadioChannelsAvailable(BasePositionModel):
    name = models.CharField(max_length=255)
    is_primary = models.BooleanField(default=False)
    is_additional = models.BooleanField(default=False)

    def __str__(self):
        return self.name

class OperationTypesAvailable(BasePositionModel):
    name = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)
    icon = models.CharField(max_length=255, blank=True)
    color = models.CharField(max_length=15, default=None, blank=True, null=True)

    def __str__(self):
        return self.name

class EventTagsAvailable(BasePositionModel):
    """A tag an admin offers for events, such as a kind of training."""
    name = models.CharField(max_length=255, unique=True)
    note = models.CharField(max_length=255, blank=True, help_text='What the tag means. Shown beside the tag.')
    active = models.BooleanField(
        default=True,
        help_text='Only an active tag is offered for new events. Events that carry an inactive tag keep it.')

    class Meta(BasePositionModel.Meta):
        ordering = ['position', 'name']

    def __str__(self):
        return self.name


def _username_pattern(usernames):
    """What reads leaders texts for these usernames, [(username, id)]:
    ({username, lower case and single-spaced: id}, a pattern that matches any
    of them as whole words, with any spacing, ignoring case, the longer
    first). Of two usernames that differ only by case or spacing, the first
    given is kept."""
    ids = {}
    for username, member_id in usernames:
        words = username.lower().split()
        if words:
            ids.setdefault(' '.join(words), member_id)
    if not ids:
        return ids, re.compile(r'(?!)')
    alternatives = '|'.join(r'\s+'.join(re.escape(word) for word in username.split())
                            for username in sorted(ids, key=len, reverse=True))
    # A username stands alone: no letter or digit runs on from either end, nor
    # a name joined to its start by a hyphen or an apostrophe, or to its end
    # by a hyphen, so that "ann lee" is not named inside "Mary-Ann Lee",
    # "D'Ann Lee" or "Ann Lee-Fox"; "Ann Lee's" is hers. The lookarounds are
    # written so that an underscore ends one too, and stand once around all
    # the usernames, which is many times quicker than once around each.
    return ids, re.compile(r"(?<![^\W_])(?<![^\W_][-'\u2019])(?:" + alternatives + r')(?![^\W_])(?!-[^\W_])',
                           re.IGNORECASE)


def _cut(text, ids, pattern):
    """A leaders text cut into [(text, member id or None)] by the usernames
    in it. The text is read left to right: the first username to start
    wins, and of two that start at one place the longer; so "Ann Lee
    Fox" is "ann lee" and then plain "Fox", though "lee fox" is a
    member too, and "Ann Lee" is "ann lee" and not "lee"."""
    parts, start = [], 0
    for match in pattern.finditer(text):
        if match.start() > start:
            parts.append((text[start:match.start()], None))
        # Unicode can match a username ignoring case without lowering to
        # it (a long s for an s); that text stays unlinked.
        parts.append((match.group(), ids.get(' '.join(match.group().lower().split()))))
        start = match.end()
    if start < len(text):
        parts.append((text[start:], None))
    return parts


def leader_parts(text, usernames):
    """A leaders text cut into [(text, member id or None)] by these
    usernames, [(username, id)], so that each username in it can be linked.
    However the text is written, a leader is a member whose username appears
    in it (see _cut for which, where two could)."""
    return _cut(text, *_username_pattern(usernames))


def members_named(texts, usernames):
    """{text: the ids of the members it names} for each of these leaders
    texts, by the rule of leader_parts, with the usernames read into one
    pattern for them all."""
    ids, pattern = _username_pattern(usernames)
    return {text: {member_id for _, member_id in _cut(text, ids, pattern) if member_id is not None}
            for text in set(texts) if text}


def every_username():
    """Every member's (username, id), whatever their status, in id order, for
    leader_parts and members_named to read leaders texts by: so of two
    usernames alike, the member with the lower id is the leader."""
    return Member.objects.order_by('id').values_list('username', 'id')


class Event(BaseModel):
    TYPES = (
        ('meeting', 'Meeting'),
        ('operation', 'Operation'),
        ('training', 'Training'),
        ('community', 'Community'))
    STATUS_TYPES = (
        ('active', 'Active'),
        ('resolved', 'Resolved'),
        ('archived', 'Archived'))
    type = models.CharField(choices=TYPES, max_length=255)
    operation_type = models.ForeignKey(OperationTypesAvailable, null=True, on_delete=models.PROTECT)
    title = models.CharField(max_length=255)
    leaders = models.CharField(max_length=255, blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    description_private = models.TextField(
        blank=True, null=True, verbose_name='Additional private description',
        help_text='This text will be added to the description text above.')
    location = models.CharField(max_length=255, blank=True, null=True)
    location_private = models.CharField(
        max_length=255, blank=True, default='',
        verbose_name='Private version of location',
        help_text='Replaces location field on internal calendar.')
    lat = models.CharField(max_length=255, blank=True, null=True)
    lon = models.CharField(max_length=255, blank=True, null=True)
    location_address = models.CharField(max_length=255, blank=True, null=True)
    location_city = models.CharField(max_length=255, blank=True, null=True)
    location_state = models.CharField(max_length=255, blank=True, null=True)
    location_zip = models.CharField(max_length=255, blank=True, null=True)
    subject = models.CharField(max_length=255, blank=True, null=True)
    subject_contact = models.CharField(max_length=255, blank=True, null=True)
    informant = models.CharField(max_length=255, blank=True, null=True)
    informant_contact = models.CharField(max_length=255, blank=True, null=True)
    radio_channel = models.CharField(max_length=255, blank=True, null=True)  # primary
    additional_radio_channels = models.ManyToManyField(RadioChannelsAvailable, blank=True)
    handling_unit = models.CharField(max_length=255, blank=True, null=True)
    notifications_made = models.ManyToManyField(EventNotificationsAvailable, blank=True)
    tags = models.ManyToManyField(EventTagsAvailable, blank=True, through='EventTag')
    status = models.CharField(
        choices=STATUS_TYPES, max_length=255,
        blank=True, null=True)
    resolution = models.CharField(max_length=255, blank=True, null=True)
    start_at = models.DateTimeField(blank=True, null=True)
    finish_at = models.DateTimeField(blank=True, null=True)
    all_day = models.BooleanField(
        default=False,
        help_text='All Day events do not have a start or end time.')
    created_by = models.ForeignKey(Member, null=True, on_delete=models.SET_NULL)
    published = models.BooleanField(
        default=False,
        help_text=(
            'Published events appear on the public website and the public calendar, '
            'as well as the team calendar. '
            'Only publish events the public should see.'
        )
    )
    # On the private calendar. A published event is on the public calendar and the private one.
    # The database keeps the default too, so the previous build can still add events during a release.
    private_calendar = models.BooleanField(default=False, db_default=False)
    gcal_id = models.CharField(max_length=255, blank=True, null=True)  # deprecated: we are switching to gcal event IDs derived from our own event IDs
    gcal_id_private = models.CharField(max_length=255, blank=True, null=True)  # deprecated: we are switching to gcal event IDs derived from our own event IDs
    history = HistoricalRecords(m2m_fields=[notifications_made])

    def save(self, *args, **kwargs):
        if not self.start_at:
            self.start_at = timezone.now()
        if not self.finish_at:
            self.finish_at = self.start_at
        if self.published:
            self.private_calendar = True
        if self.type == 'operation' and self.status == 'resolved':
            try:
                old = Event.objects.get(pk=self.pk)
            except:  # being created now
                self.finish_at = timezone.now()
            else:
                if old.status == 'active':
                    self.finish_at = timezone.now()
        super(Event, self).save(*args, **kwargs)
        self.add_period(True)

    def __str__(self):
        return self.title

    CALENDAR_CHOICES = (('none', 'None'), ('private', 'Private'), ('public', 'Private and public'))

    @property
    def calendars(self):
        """The CALENDAR_CHOICES key for the calendars this event is on."""
        return 'public' if self.published else 'private' if self.private_calendar else 'none'

    @calendars.setter
    def calendars(self, choice):
        self.published, self.private_calendar = choice == 'public', choice != 'none'

    def get_calendars_display(self):
        return dict(self.CALENDAR_CHOICES)[self.calendars]

    @property
    def point(self):
        """The event's (lat, lon) in degrees, or None without both as numbers on the globe."""
        try:
            lat, lon = float(self.lat), float(self.lon)
        except (TypeError, ValueError):
            return None
        # A comparison with nan is false, so nan is refused here too.
        return (lat, lon) if abs(lat) <= 90 and abs(lon) <= 180 else None

    def add_period(self, only_if_empty=False):
        q = self.period_set.all().aggregate(models.Max('position'))
        current = q['position__max']
        if current:
            next = current + 1
            if not only_if_empty:
                self.period_set.create(position=next)
        else:
            self.period_set.create()

    def get_absolute_url(self):
        return reverse('event_detail', args=[str(self.id)])

    def members(self):
        return Member.objects.filter( participant__period__event=self.id )

    def create_aar(self):
        if not hasattr(self, 'aar'):
            aar = Aar(event=self)
            aar.save()
            aar.add_writers(self.members())
        return self.aar

    def create_ahc_log(self):
        if not hasattr(self, 'ahc_log'):
            ahc_log = AhcLog(event=self)
            ahc_log.save()
            ahc_log.add_writers(self.members())
        return self.ahc_log

    def create_logistics_spreadsheet(self):
        if not hasattr(self, 'logistics_spreadsheet'):
            logistics_spreadsheet = LogisticsSpreadsheet(event=self)
            logistics_spreadsheet.save()
        return self.logistics_spreadsheet


class EventTag(models.Model):
    """One tag on one event. A tag that any event carries cannot be deleted."""
    event = models.ForeignKey(Event, on_delete=models.CASCADE)
    tag = models.ForeignKey(EventTagsAvailable, on_delete=models.PROTECT)

    class Meta:
        verbose_name = 'tagged event'
        constraints = [models.UniqueConstraint(fields=['event', 'tag'], name='each_tag_once_per_event')]

    def __str__(self):
        return str(self.event)


class PeriodManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().select_related('event')

class Period(BasePositionModel):
    objects = PeriodManager()

    event = models.ForeignKey(Event, on_delete=models.CASCADE)
    start_at = models.DateTimeField(blank=True, null=True)
    finish_at = models.DateTimeField(blank=True, null=True)
    history = HistoricalRecords()

    def __str__(self):
        return "{} OP{}".format(self.event.title, self.position)

    def members_for_left_page(self):
        return Member.objects.filter(
            participant__period=self.id,
            participant__en_route_at__isnull=True)

    def members_for_returned_page(self):
        return Member.objects.filter(
            participant__period=self.id,
            participant__return_home_at__isnull=True)

    def prefetched_members_for_info_page(self):
        # used in event_detail
        # Ideally we'd do a Member query directly, or a select_related() or
        # prefetch_related() on the participant_set. But, when
        # participant_set__member has already been prefetched, that actually
        # makes things worse, triggering a new query per period when all the
        # relevant objects are already loaded! Possibly we could inspect
        # self._fields_cache to figure out whether we need to do more
        # prefetching... but currently this is only used in one place, so
        # just make the name explicit for now.
        return [p.member for p in self.participant_set.all()]


class Participant(BaseModel):
    period = models.ForeignKey(Period, on_delete=models.CASCADE)
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    ahc = models.BooleanField(default=False)
    ol = models.BooleanField(default=False)
    logistics = models.BooleanField(default=False)
    comment = models.CharField(max_length=255, blank=True, null=True)
    en_route_at = models.DateTimeField(blank=True, null=True)
    return_home_at = models.DateTimeField(blank=True, null=True)
    signed_in_at = models.DateTimeField(blank=True, null=True)
    signed_out_at = models.DateTimeField(blank=True, null=True)
    history = HistoricalRecords()

    def __str__(self):
        return "{} ({})".format(self.member, self.period)

    @property
    def timedelta(self):
        if self.en_route_at is not None and self.return_home_at is not None:
            return self.return_home_at - self.en_route_at
        if self.signed_in_at is not None and self.signed_out_at is not None:
            return self.signed_out_at - self.signed_in_at
        return timedelta()

    @property
    def hours(self):
        return self.timedelta.total_seconds() / 3600


class Patrol(BaseModel):
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    start_at = models.DateTimeField()
    finish_at = models.DateTimeField(blank=True, null=True)
    description = models.TextField(blank=True, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['member', 'start_at'], name='unique_patrol')
        ]

    def __str__(self):
        return '{} - {}'.format(self.start_at.strftime('%Y-%m-%d'), self.member.username)

