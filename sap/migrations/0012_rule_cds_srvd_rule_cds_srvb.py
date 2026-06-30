# Generated manually on 2026-06-26

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sap', '0011_merge_20260626_1008'),
    ]

    operations = [
        migrations.AddField(
            model_name='rule',
            name='cds_srvd',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='rule',
            name='cds_srvb',
            field=models.TextField(blank=True, null=True),
        ),
    ]
