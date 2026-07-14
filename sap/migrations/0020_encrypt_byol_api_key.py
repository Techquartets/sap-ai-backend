# Widen the BYOL api_key column to hold Fernet ciphertext and encrypt any
# existing plaintext keys in place.
from django.db import migrations, models


def encrypt_existing_keys(apps, schema_editor):
    from sap.services.llm.crypto import encrypt_secret, is_encrypted

    BYOLLMBudget = apps.get_model("sap", "BYOLLMBudget")
    for budget in BYOLLMBudget.objects.all():
        if budget.api_key and not is_encrypted(budget.api_key):
            budget.api_key = encrypt_secret(budget.api_key)
            budget.save(update_fields=["api_key"])


def noop_reverse(apps, schema_editor):
    # Decryption on reverse is intentionally not supported.
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("sap", "0019_llmsettings_active_byol_budget"),
    ]

    operations = [
        migrations.AlterField(
            model_name="byollmbudget",
            name="api_key",
            field=models.CharField(blank=True, default="", max_length=1024),
        ),
        migrations.RunPython(encrypt_existing_keys, noop_reverse),
    ]
