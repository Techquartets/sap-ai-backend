# Generated manually for RuleSchedule model
from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [
        ('sap', '0007_detectedanomaly_case_workflow_fields'),
    ]

    operations = [
        migrations.CreateModel(
            name='RuleSchedule',
            fields=[
                ('id', models.CharField(max_length=100, primary_key=True, serialize=False)),
                ('rule_ids', models.JSONField(default=list, help_text='List of rule IDs to execute')),
                ('schedule_type', models.CharField(choices=[('ONE_TIME', 'One-Time'), ('RECURRING', 'Recurring')], max_length=20)),
                ('environment', models.CharField(max_length=50)),
                ('frequency', models.CharField(blank=True, choices=[('DAILY', 'Daily'), ('WEEKLY', 'Weekly'), ('MONTHLY', 'Monthly')], max_length=20, null=True)),
                ('day_of_week', models.CharField(blank=True, choices=[('MON', 'Monday'), ('TUE', 'Tuesday'), ('WED', 'Wednesday'), ('THU', 'Thursday'), ('FRI', 'Friday'), ('SAT', 'Saturday'), ('SUN', 'Sunday')], max_length=3, null=True)),
                ('day_of_month', models.PositiveSmallIntegerField(blank=True, null=True)),
                ('from_date', models.DateField(blank=True, null=True)),
                ('to_date', models.DateField(blank=True, null=True)),
                ('end_date', models.DateField(blank=True, null=True)),
                ('cron_expression', models.CharField(blank=True, default='', max_length=100)),
                ('is_active', models.BooleanField(default=True)),
                ('last_run_at', models.DateTimeField(blank=True, null=True)),
                ('next_run_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'ordering': ['-created_at'],
                'indexes': [models.Index(fields=['is_active', 'next_run_at'], name='sap_rulesch_is_acti_idx')],
            },
        ),
    ]
