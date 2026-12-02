from django.db import migrations, models


def set_flags(apps, schema_editor):
    MemberStatusType = apps.get_model('main', 'MemberStatusType')
    for status in MemberStatusType.objects.all():
        status.is_guest = status.short in ('G', 'GA', 'GN')
        status.is_no_contact = status.short in ('MN', 'GN')
        status.save()


class Migration(migrations.Migration):

    dependencies = [
        ('main', '0050_accesscode_last_verified_at_accesscode_notes_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='memberstatustype',
            name='is_guest',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='memberstatustype',
            name='is_no_contact',
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(set_flags, migrations.RunPython.noop),
    ]
