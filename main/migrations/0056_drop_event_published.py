from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0055_event_published_out_of_the_model'),
    ]

    # The model gave up Published in 0055, so only the database changes here.
    operations = [
        migrations.RunSQL(
            'ALTER TABLE main_{} DROP COLUMN published'.format(table),
            'ALTER TABLE main_{} ADD COLUMN published boolean NOT NULL DEFAULT false'.format(table))
        for table in ('event', 'historicalevent')
    ]
