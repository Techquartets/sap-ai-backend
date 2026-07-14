# Generated migration for BYOL notification types

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sap", "0020_encrypt_byol_api_key"),
    ]

    operations = [
        migrations.AlterField(
            model_name="notification",
            name="notification_type",
            field=models.CharField(
                choices=[
                    ("SCHEDULE_FAILED", "Schedule Failed"),
                    ("SCHEDULER_STOPPED", "Scheduler Stopped"),
                    ("CASE_ASSIGNED", "Critical Case Assigned"),
                    ("LLM_BUDGET_WARNING", "LLM Budget Warning"),
                    ("LLM_BUDGET_EXHAUSTED", "LLM Budget Exhausted"),
                    ("LLM_USER_ALLOCATION_EXHAUSTED", "LLM User Allocation Exhausted"),
                    ("BYOL_INVALID_API_KEY", "BYOL Invalid API Key"),
                    ("BYOL_CREDITS_EXHAUSTED", "BYOL Credits Exhausted"),
                ],
                max_length=50,
            ),
        ),
    ]
