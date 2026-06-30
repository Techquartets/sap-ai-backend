from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('sap', '0012_rule_cds_srvd_rule_cds_srvb'),
    ]

    operations = [
        migrations.AddField(
            model_name='ruleschedule',
            name='execution_time',
            field=models.TimeField(
                blank=True,
                help_text='Clock time for scheduled runs (local timezone)',
                null=True,
            ),
        ),
        migrations.AddField(
            model_name='ruleschedule',
            name='name',
            field=models.CharField(blank=True, default='', max_length=255),
        ),
        migrations.AddField(
            model_name='ruleexecution',
            name='case_ids',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name='ruleexecution',
            name='environment',
            field=models.CharField(blank=True, default='', max_length=50),
        ),
        migrations.AddField(
            model_name='ruleexecution',
            name='schedule',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='executions',
                to='sap.ruleschedule',
            ),
        ),
    ]
