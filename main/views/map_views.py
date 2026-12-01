from django.utils.decorators import method_decorator
from django.views import generic
from django.views.decorators.gzip import gzip_page

from dynamic_preferences.registries import global_preferences_registry
from rules.contrib.views import PermissionRequiredMixin

from main.lib.basemap import basemap
from main.lib.event_map import map_figures
from main.lib.lat_lon import area_edges


# Every event is in the page, which compresses to a small part of its size.
@method_decorator(gzip_page, name='dispatch')
class EventMapView(PermissionRequiredMixin, generic.TemplateView):
    template_name = 'reports/event-map.html'
    permission_required = 'main.view_report'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['figures'] = map_figures()
        context['basemap'] = basemap()
        # The team's usual area, [south, north, west, east] (the event_area setting): the map opens on the
        # marks inside it.
        context['usual_area'] = area_edges(global_preferences_registry.manager()['general__event_area'])
        return context

    def render_to_response(self, context, **kwargs):
        # A map service, openstreetmap.org's among them, asks to be told the site using its images: this page
        # tells it the site's own address, never the page's, which holds the filters.
        response = super().render_to_response(context, **kwargs)
        response['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        return response
