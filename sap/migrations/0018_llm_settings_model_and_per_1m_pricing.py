# LLM settings: selected model + per-1M token pricing

from decimal import Decimal

from django.db import migrations, models


def convert_pricing_to_per_1m(apps, schema_editor):
    LLMModelPricing = apps.get_model("sap", "LLMModelPricing")
    for row in LLMModelPricing.objects.all():
        row.prompt_price_per_1m = Decimal(row.prompt_price_per_1m) * Decimal("1000")
        row.completion_price_per_1m = Decimal(row.completion_price_per_1m) * Decimal("1000")
        row.save(update_fields=["prompt_price_per_1m", "completion_price_per_1m"])


class Migration(migrations.Migration):

    dependencies = [
        ("sap", "0017_llm_usage_models"),
    ]

    operations = [
        migrations.AddField(
            model_name="llmsettings",
            name="selected_provider",
            field=models.CharField(default="openai", max_length=50),
        ),
        migrations.AddField(
            model_name="llmsettings",
            name="selected_model",
            field=models.CharField(default="gpt-5.4", max_length=100),
        ),
        migrations.RenameField(
            model_name="llmmodelpricing",
            old_name="prompt_price_per_1k",
            new_name="prompt_price_per_1m",
        ),
        migrations.RenameField(
            model_name="llmmodelpricing",
            old_name="completion_price_per_1k",
            new_name="completion_price_per_1m",
        ),
        migrations.AlterField(
            model_name="llmmodelpricing",
            name="prompt_price_per_1m",
            field=models.DecimalField(
                decimal_places=6,
                help_text="USD per 1,000,000 prompt/input tokens",
                max_digits=12,
            ),
        ),
        migrations.AlterField(
            model_name="llmmodelpricing",
            name="completion_price_per_1m",
            field=models.DecimalField(
                decimal_places=6,
                help_text="USD per 1,000,000 completion/output tokens",
                max_digits=12,
            ),
        ),
        migrations.RunPython(convert_pricing_to_per_1m, migrations.RunPython.noop),
    ]
