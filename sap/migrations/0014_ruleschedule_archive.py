from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sap', '0013_schedule_execution_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='ruleschedule',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ruleschedule',
            name='is_archived',
            field=models.BooleanField(default=False),
        ),
    ]
