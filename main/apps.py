from django.apps import AppConfig


class MainConfig(AppConfig):
    name = 'main'

    def ready(self):
        # Registers the check of ACTIVITY_REPORTS, and reads the setting again when a test changes it.
        from main.lib import report_settings  # noqa: F401
        # Registers the check of EVENT_MAP_TILES.
        from main.lib import basemap  # noqa: F401
        # Lets Pillow read HEIC, the format an iPhone saves photos in.
        from pillow_heif import register_heif_opener
        register_heif_opener()
        # Implicitly connect signal handlers decorated with @receiver.
        from . import signals
