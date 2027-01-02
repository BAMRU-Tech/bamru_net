from django.db import migrations, models

CHOICES = [('none', 'None'), ('private', 'Private'), ('public', 'Private and public')]
PUBLISHED_HELP = ('Published events appear on the public website and the public calendar, as well as the team calendar. '
                  'Only publish events the public should see.')


def keep_published_events_on_both_calendars(apps, schema_editor):
    apps.get_model('main', 'Event').objects.filter(published=True).update(calendars='public')


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0053_event_tags'),
    ]

    operations = [
        migrations.AddField(
            model_name='event',
            name='calendars',
            field=models.CharField(choices=CHOICES, db_default='none', default='none', max_length=7),
        ),
        migrations.AddField(
            model_name='historicalevent',
            name='calendars',
            field=models.CharField(choices=CHOICES, db_default='none', default='none', max_length=7),
        ),
        migrations.RunPython(keep_published_events_on_both_calendars, migrations.RunPython.noop),
        # The database keeps Published's default, so a later build can add events without the column.
        migrations.AlterField(
            model_name='event',
            name='published',
            field=models.BooleanField(db_default=False, default=False, help_text=PUBLISHED_HELP),
        ),
        migrations.AlterField(
            model_name='historicalevent',
            name='published',
            field=models.BooleanField(db_default=False, default=False, help_text=PUBLISHED_HELP),
        ),
    ]
