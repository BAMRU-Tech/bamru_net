from django.db import migrations, models


def keep_published_events_on_the_private_calendar(apps, schema_editor):
    apps.get_model('main', 'Event').objects.filter(published=True).update(private_calendar=True)


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0053_event_tags'),
    ]

    operations = [
        migrations.AddField(
            model_name='event',
            name='private_calendar',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name='historicalevent',
            name='private_calendar',
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.RunPython(keep_published_events_on_the_private_calendar, migrations.RunPython.noop),
    ]
