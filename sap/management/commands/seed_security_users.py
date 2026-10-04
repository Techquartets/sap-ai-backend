from django.contrib.auth.models import User
from django.core.management.base import BaseCommand

from sap.models import SecurityUser


DEMO_USERS = [
    {
        "email": "admin@corp.com",
        "password": "admin",
        "name": "Admin",
        "role": "Admin",
    },
    {
        "email": "analyst@corp.com",
        "password": "analyst",
        "name": "Analyst",
        "role": "Analyst",
    },
]


class Command(BaseCommand):
    help = "Create demo SecurityUser accounts for local login"

    def handle(self, *args, **options):
        for item in DEMO_USERS:
            email = item["email"]
            user, created = User.objects.get_or_create(
                username=email,
                defaults={
                    "email": email,
                    "first_name": item["name"],
                },
            )
            if created:
                user.set_password(item["password"])
                user.save()
            else:
                user.email = email
                user.first_name = user.first_name or item["name"]
                user.set_password(item["password"])
                user.save()

            SecurityUser.objects.update_or_create(
                user=user,
                defaults={
                    "role": item["role"],
                    "status": "Active",
                    "is_locked": False,
                },
            )
            self.stdout.write(self.style.SUCCESS(f"Ready: {email} / {item['password']} ({item['role']})"))
