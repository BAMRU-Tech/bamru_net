# Preferences using django-dynamic-preferences

from string import Formatter

from django.core.exceptions import ValidationError
from dynamic_preferences import types
from dynamic_preferences.preferences import Section
from dynamic_preferences.registries import global_preferences_registry

general = Section('general')
template = Section('template')
webhook = Section('webhook')
google = Section('google')

###############################################################################
# General section

@global_preferences_registry.register
class CertNotice(types.BooleanPreference):
    section = general
    name = 'cert_notice'
    verbose_name = 'Enable sending cert expiration notices'
    default = False

@global_preferences_registry.register
class TitleHeader(types.StringPreference):
    section = general
    name = 'title_heading'
    default = 'BAMRU.net'

@global_preferences_registry.register
class PageSubject(types.StringPreference):
    section = general
    name = 'page_subject'
    verbose_name = 'Page subject'
    help_text = ('The subject of a page sent by email, where {title} is the title heading, {format} the kind of '
                 'page and {time_slug} the code replies quote')
    default = '{title}: {format} [{time_slug}]'

    def validate(self, value):
        # Each placeholder is one of the three names and nothing more: no attribute, index, conversion or format.
        try:
            plain = all(name is None or (name in ('title', 'format', 'time_slug') and not spec and not conversion)
                        for _, name, spec, conversion in Formatter().parse(value))
        except ValueError:
            plain = False
        if not plain:
            raise ValidationError('Use only {title}, {format} and {time_slug}, each in braces.')

@global_preferences_registry.register
class WikiUrl(types.StringPreference):
    section = general
    name = 'wiki_url'
    default = 'https://wiki.bamru.net/mediawiki/index.php?title=Special:UserLogin&returnto=Main+Page'

@global_preferences_registry.register
class EsbSpreadsheetUrl(types.StringPreference):
    section = general
    name = 'esb_spreadsheet_url'
    verbose_name = 'ESB spreadsheet opened after copying ESB details on an event'
    default = ''

@global_preferences_registry.register
class AhcDoDays(types.IntegerPreference):
    section = general
    name = 'ahc_do_days'
    verbose_name = 'Days after an event ends that ticking someone AHC on it still makes them DO'
    default = 90

@global_preferences_registry.register
class AvailabilityDays(types.IntegerPreference):
    section = general
    name = 'availability_days'
    verbose_name = 'Days the Team Availability page shows'
    help_text = 'From 1 to 31. A DO shift is 7 days.'
    default = 7

###############################################################################
# Template section

@global_preferences_registry.register
class TitleHeader(types.LongStringPreference):
    section = template
    name = 'index'
    default = ''

###############################################################################
# Google section

@global_preferences_registry.register
class GoogleCredentials(types.LongStringPreference):
    section = google
    name = 'credentials'
    verbose_name = 'JSON credentials for service account'
    default = ''

@global_preferences_registry.register
class GoogleUser(types.StringPreference):
    section = google
    name = 'user'
    verbose_name = 'Delegated user on GSuite domain'
    default = ''

@global_preferences_registry.register
class DoGroup(types.StringPreference):
    section = google
    name = 'do_group'
    verbose_name = 'Google group to hold DO/AHCs'
    default = ''

@global_preferences_registry.register
class CalendarIdPublic(types.StringPreference):
    section = google
    name = 'calendar_id_public'
    verbose_name = 'Google calendar ID - public'
    default = ''

@global_preferences_registry.register
class CalendarIdPrivate(types.StringPreference):
    section = google
    name = 'calendar_id_private'
    verbose_name = 'Google calendar ID - private'
    default = ''

@global_preferences_registry.register
class FirebaseCredentials(types.LongStringPreference):
    section = google
    name = 'firebase_credentials'
    verbose_name = 'JSON credentials for firebase account'
    default = ''
