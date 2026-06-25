from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('sap', '0008_ruleschedule'),
    ]

    operations = [
        migrations.AddField(
            model_name='ruleschedule',
            name='parameter_values',
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text='CDS parameter values per rule ID for scheduled runs',
            ),
        ),
    ]
