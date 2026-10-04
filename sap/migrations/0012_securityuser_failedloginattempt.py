import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("sap", "0011_ruleschedule"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SecurityUser",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "role",
                    models.CharField(
                        choices=[
                            ("Admin", "Admin"),
                            ("Investigator", "Investigator"),
                            ("Analyst", "Analyst"),
                            ("Manager", "Manager"),
                            ("Task Processor", "Task Processor"),
                        ],
                        default="Analyst",
                        max_length=50,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[("Active", "Active"), ("Locked", "Locked")],
                        default="Active",
                        max_length=20,
                    ),
                ),
                ("ip_address", models.CharField(default="0.0.0.0", max_length=100)),
                ("is_locked", models.BooleanField(default=False)),
                ("created_by", models.CharField(default="System", max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "user",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.CASCADE,
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="FailedLoginAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("email", models.EmailField(max_length=254)),
                ("ip_address", models.CharField(max_length=100)),
                ("attempts", models.IntegerField(default=0)),
                ("last_attempt", models.DateTimeField(auto_now=True)),
                ("blocked", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
    ]
