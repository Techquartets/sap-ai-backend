# Generated manually for case workflow fields

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('sap', '0006_rule_dynamic_parameters_alter_rule_lifecycle'),
    ]

    operations = [
        migrations.AddField(
            model_name='detectedanomaly',
            name='assignee',
            field=models.CharField(blank=True, default='Unassigned', max_length=255),
        ),
        migrations.AddField(
            model_name='detectedanomaly',
            name='case_status',
            field=models.CharField(
                choices=[
                    ('New', 'New'),
                    ('Investigating', 'Investigating'),
                    ('AI Assisted', 'AI Assisted'),
                    ('Escalated', 'Escalated'),
                    ('Closed', 'Closed'),
                ],
                default='New',
                max_length=32,
            ),
        ),
        migrations.AddField(
            model_name='detectedanomaly',
            name='closure_status',
            field=models.CharField(
                blank=True,
                choices=[
                    ('Confirmed', 'Confirmed'),
                    ('False Positive', 'False Positive'),
                    ('No Action Needed', 'No Action Needed'),
                ],
                max_length=32,
                null=True,
            ),
        ),
    ]
