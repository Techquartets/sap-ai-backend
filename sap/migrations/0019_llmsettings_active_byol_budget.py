# Active BYOL configuration on LLM settings

import django.db.models.deletion
from django.db import migrations, models


def set_initial_active_byol(apps, schema_editor):
    LLMSettings = apps.get_model("sap", "LLMSettings")
    BYOLLMBudget = apps.get_model("sap", "BYOLLMBudget")

    settings = LLMSettings.objects.filter(pk=1).first()
    first_byol = BYOLLMBudget.objects.order_by("id").first()
    if settings and first_byol and settings.billing_mode == "byol":
        settings.active_byol_budget_id = first_byol.id
        settings.save(update_fields=["active_byol_budget_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("sap", "0018_llm_settings_model_and_per_1m_pricing"),
    ]

    operations = [
        migrations.AddField(
            model_name="llmsettings",
            name="active_byol_budget",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="sap.byollmbudget",
            ),
        ),
        migrations.RunPython(set_initial_active_byol, migrations.RunPython.noop),
    ]
