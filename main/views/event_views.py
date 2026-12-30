from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Prefetch, Q
from django.forms.models import ModelForm, modelformset_factory
from django.http import HttpResponse, HttpResponseRedirect, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views import generic
from django.views.decorators.http import require_POST
from django.forms.widgets import HiddenInput, Select, Widget, SelectDateWidget
from rules.contrib.views import PermissionRequiredMixin

from dynamic_preferences.registries import global_preferences_registry

from main.lib.gcal import get_gcal_manager
from main.lib.lat_lon import (EXAMPLE_LINES, UNREADABLE, NotAPoint, Unreadable, area_warning, degrees_text,
                              point_text, read_point)
from main.models import DoAvailable, Member, MemberStatusType, Event, EventTagsAvailable, Participant, Period
from main.models.event import every_username, leader_parts
from main.views.api_views import EventFilter
from main.views.member_views import MemberStatusTypeMixin
from main import tasks

from datetime import timedelta
import datetime

import logging
logger = logging.getLogger(__name__)

from django.utils.html import escape, format_html, format_html_join

from django_q.tasks import async_task

class EventListView(PermissionRequiredMixin, generic.ListView):
    """ This view does not do anything anymore, left as an example of a simple view """ 
    template_name = 'event_list.html'
    context_object_name = 'event_list'
    permission_required = 'main.view_event'

    def get_queryset(self):
        """Example: create query set """
        return None

    def get_context_data(self, **kwargs):
        """Example: adding to the context, in addition to the query set """
        context = super().get_context_data(**kwargs)
        context['tags'] = EventTagsAvailable.objects.all()
        return context
        # Add column sort for datatable (zero origin)
        #context['sortOrder'] = '4, "asc"'
        #return context


# Explicitly does NOT include LoginRequiredMixin since this is public
# DO NOT COPY THE LINE BELOW FOR OTHER USES!
class EventPublishedListView(generic.ListView):
    template_name = 'event_published_list.html'
    context_object_name = 'event_list'

    def get_queryset(self):
        f = EventFilter(self.request.GET,
                        queryset=Event.objects.filter(
                            published=True).order_by('start_at'))
        return f.qs


class EventDetailView(PermissionRequiredMixin, generic.DetailView):
    model = Event
    template_name = 'event_detail.html'
    permission_required = 'main.view_event'

    def get_queryset(self):
        return super().get_queryset().prefetch_related(
            Member.prefetch_unavailable('period_set__participant_set__member'),
            'period_set__participant_set__member__email_set',
            'period_set__participant_set__member__phone_set',
        )

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        obj.add_period(True)
        return obj

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        event = context['event']
        if event.leaders is None:
            result = [{ 'name': 'TBD', 'id': 0 }]
        else:
            result = [{ 'name': text, 'id': member_id or 0 }
                      for text, member_id in leader_parts(event.leaders, every_username())]

        context['leaders'] = result
        context['current_do'] = DoAvailable.current_scheduled_do()
        context['esb_spreadsheet_url'] = (
            global_preferences_registry.manager()['general__esb_spreadsheet_url'])
        context['statuses'] = [t.short for t in
            MemberStatusType.displayed.all().order_by('position')]
        return context

    def post(self, request, *args, **kwargs):
        event_id = self.get_object().id
        logger.info(request.POST)
        action = request.POST.get('action', None)
        if action == 'aar':
            logger.info('Calling event_create_aar {}'.format(event_id))
            async_task(tasks.event_create_aar, event_id)
            return HttpResponse('aar')
        if action == 'ahc_log':
            logger.info('Calling event_create_ahc_log {}'.format(event_id))
            async_task(tasks.event_create_ahc_log, event_id)
            return HttpResponse('ahc_log')
        if action == 'logistics_spreadsheet':
            logger.info('Calling event_create_logistics_spreadsheet {}'.format(event_id))
            async_task(tasks.event_create_logistics_spreadsheet, event_id)
            return HttpResponse('logistics_spreadsheet')
        return HttpResponseBadRequest('Error: No action set.')


class TagChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, tag):
        if not tag.note:
            return tag.name
        return format_html('{} <small class="text-muted">({})</small>', tag.name, tag.note)


class EventForm(ModelForm):
    # One box for the event's point, read in any common form and saved as lat and lon.
    lat_lon = forms.CharField(
        required=False, label='Lat/Lon',
        help_text='The command post or meeting point, in any form, such as decimal degrees, degrees and minutes, '
                  'UTM or USNG.')

    tags = TagChoiceField(queryset=EventTagsAvailable.objects.none(), required=False,
                          widget=forms.CheckboxSelectMultiple)

    calendars = forms.ChoiceField(
        choices=Event.CALENDAR_CHOICES, required=False,
        help_text='Private: the calendar members subscribe to, with the private location and description. '
                  'Public: anyone can see the event, its location, description, and leaders.')

    class Meta:
        model = Event
        fields = ['title', 'description', 'description_private', 'type', 'tags',
                  'location', 'location_private', 'lat_lon', 'leaders',
                  'start_at', 'finish_at',
                  'all_day', 'calendars',
                  ]
        field_classes = {
            'start_at': forms.SplitDateTimeField,
            'finish_at': forms.SplitDateTimeField,
        }
        widgets = {
            'start_at': forms.SplitDateTimeWidget(
                time_format='%H:%M',
                date_attrs={'type': 'date', 'pattern': '[0-9]{4}-[0-9]{2}-[0-9]{2}',
                            'oninvalid': "this.setCustomValidity('Enter valid date yyyy-mm-dd')"},
                time_attrs={'type': 'time', 'pattern': '[0-9]{2}:[0-9]{2}',
                            'oninvalid': "this.setCustomValidity('Enter valid time 24H: hh:mm')"},
            ),
            'finish_at': forms.SplitDateTimeWidget(
                time_format='%H:%M',
                date_attrs={'type': 'date', 'pattern': '[0-9]{4}-[0-9]{2}-[0-9]{2}',
                            'oninvalid': "this.setCustomValidity('Enter valid date yyyy-mm-dd')"},
                time_attrs={'type': 'time', 'pattern': '[0-9]{2}:[0-9]{2}',
                            'oninvalid': "this.setCustomValidity('Enter valid time 24H: hh:mm')"},
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.lat and self.instance.lon:
            self.initial['lat_lon'] = '{}, {}'.format(self.instance.lat, self.instance.lon)
        self.initial['calendars'] = self.instance.calendars
        # An edit page opened before the box existed posts no box; it leaves the point as stored.
        if self.is_bound and 'lat_lon' not in self.data:
            self.fields['lat_lon'].disabled = True
        # The form offers the active tags, and any inactive tag this event already carries, so that a save keeps it.
        offered = Q(active=True)
        if self.instance.pk:
            offered |= Q(event=self.instance)
        tags = EventTagsAvailable.objects.filter(offered).distinct()
        if tags:
            self.fields['tags'].queryset = tags
        else:
            del self.fields['tags']

    def clean_lat_lon(self):
        """The point as lat and lon text to store, or None for no point. A saved point the member
        left untouched is kept exactly as stored."""
        if 'lat_lon' not in self.changed_data:
            return None
        try:
            point = read_point(self.cleaned_data['lat_lon'])
        except NotAPoint as problem:
            # The box turns red, and the message under it stays in the page's text colour.
            examples = format_html('<ul class="mb-0">{}</ul>', format_html_join(
                '', '<li>{}</li>', ((line,) for line in EXAMPLE_LINES))) if isinstance(problem, Unreadable) else ''
            raise forms.ValidationError(format_html('<div class="text-body">{}{}</div>', str(problem), examples))
        self.point_warning = point and area_warning(point.lat, point.lon)
        return point and (degrees_text(point.lat), degrees_text(point.lon))

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get('start_at')
        finish = cleaned_data.get('finish_at')
        # An event saved with no Start starts now (Event.save).
        if 'start_at' in cleaned_data and finish and finish < (start or timezone.now()):
            self.add_error('finish_at', 'Finish time must not be earlier than start time')
        return cleaned_data

    point_warning = None

    def clean_calendars(self):
        # An edit page opened before the choice existed posts its Published checkbox in place of the choice.
        if 'calendars' not in self.data:
            return 'public' if self.data.get('published') else 'none'
        return self.cleaned_data['calendars'] or 'none'

    def save(self, commit=True):
        self.instance.calendars = self.cleaned_data['calendars']
        if 'lat_lon' in self.changed_data:
            self.instance.lat, self.instance.lon = self.cleaned_data['lat_lon'] or (None, None)
        return super().save(commit)


@login_required
@require_POST
def event_lat_lon(request):
    """The Lat/Lon box's text read as the event form reads it, before the member saves. Decimal
    degrees inside the team's usual area save as they stand. Any other form, or a point outside the
    area, needs the member to confirm the point in decimal degrees, which the form asks for with Use."""
    try:
        point = read_point(request.POST.get('text'))
    except Unreadable:
        return JsonResponse({'error': UNREADABLE, 'forms': EXAMPLE_LINES})
    except NotAPoint as problem:
        return JsonResponse({'error': str(problem)})
    if not point:
        return JsonResponse({'value': ''})
    warning = area_warning(point.lat, point.lon)
    return JsonResponse({'value': point_text(point.lat, point.lon), 'warning': warning,
                         'confirm': point.form != 'decimal degrees' or bool(warning)})


class PointWarningMixin:
    """After saving the event form, the page it goes to shows the point's warning, if it has one."""
    def form_valid(self, form):
        if form.point_warning:
            messages.warning(self.request, 'Lat/Lon: ' + form.point_warning)
        return super().form_valid(form)


class EventUpdateView(PermissionRequiredMixin, PointWarningMixin, generic.edit.UpdateView):
    model = Event
    form_class = EventForm
    template_name = 'event_create.html'
    permission_required = 'main.change_event'

    def get_form(self):
        form = super(EventUpdateView, self).get_form()

        # Mark required fields
        form.fields['title'].label = "Title*"
        form.fields['type'].label = "Type*"
        form.fields['location'].label = "Location*"
        form.fields['start_at'].label = "Start*"

        return form


    # Abuse get_success_url to do a calendar update after updating the object.
    def get_success_url(self, *args, **kwargs):
        get_gcal_manager().sync_event(self.object)
        return super(EventUpdateView, self).get_success_url(*args, **kwargs)


    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['action'] = 'Update'
        return context


class EventCreateView(PermissionRequiredMixin, PointWarningMixin, generic.edit.CreateView):
    model = Event
    form_class = EventForm
    template_name = 'event_create.html'
    permission_required = 'main.add_event'

    def get_form(self):
        form = super(EventCreateView, self).get_form()

        # Mark required fields
        form.fields['title'].label = "Title*"
        form.fields['type'].label = "Type*"
        form.fields['location'].label = "Location*"
        form.fields['start_at'].label = "Start*"

        type = self.request.GET.get('type')
        form.fields['type'].initial = type
        form.fields['description'].widget.attrs = { 'rows':4 }

        return form


    # Abuse get_success_url to do a calendar update after creating the object.
    def get_success_url(self, *args, **kwargs):
        get_gcal_manager().sync_event(self.object)
        return super(EventCreateView, self).get_success_url(*args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['action'] = 'Create'
        return context


class EventPeriodAddView(PermissionRequiredMixin, generic.base.RedirectView):
    pattern_name = 'event_detail'
    permission_required = 'main.add_period'
    def get_redirect_url(self, *args, **kwargs):
        e = get_object_or_404(Event, pk=kwargs.get('pk'))
        e.add_period()
        return super().get_redirect_url(*args, **kwargs)


class PeriodParticipantCreateView(PermissionRequiredMixin, MemberStatusTypeMixin, generic.ListView):    
    model = Participant
    fields = ['member', 'ahc', 'ol', 'period']
    context_object_name = 'member_list'
    template_name = 'period_participant_add.html'
    permission_required = 'main.add_participant'

    def get_queryset(self):
        """Return the member list."""
        period_id = self.kwargs.get('period')
        members = (Member.members
                   .exclude(participant__period=period_id))
        return members

    def get_success_url(self):
        return self.object.period.event.get_absolute_url()

    def get_initial(self):
        period = get_object_or_404(Period, pk=self.kwargs.get('period'))
        return {
            'period':period,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        pid = self.kwargs.get('period')
        period = Period.objects.filter(id=pid)[0]
        context['title'] = str(period)
        context['period_id'] = pid
        context['members_on_period'] = list(period.participant_set.values_list('member_id', flat=True))
        context['period_position'] = period.position
        context['event_id'] = period.event.id
        return context

class EventCalendarView(PermissionRequiredMixin, generic.base.TemplateView):
    template_name = 'event_calendar.html'
    permission_required = 'main.view_event'
