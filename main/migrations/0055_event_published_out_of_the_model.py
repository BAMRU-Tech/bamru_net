from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0054_event_calendars'),
    ]

    # The model stops using Published, and the columns stay in the database: the build in production reads them
    # until the swap. A later migration drops them.
    operations = [
        migrations.SeparateDatabaseAndState(state_operations=[
            migrations.RemoveField(model_name='event', name='published'),
            migrations.RemoveField(model_name='historicalevent', name='published'),
        ]),
    ]
