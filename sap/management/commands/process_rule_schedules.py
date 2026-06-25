"""
Manual entry point for processing due rule schedules.

APScheduler runs this automatically every 60s when the Django server is running.
Use this command only for debugging or if APScheduler is disabled.
"""
from django.core.management.base import BaseCommand
from sap.schedule_service import process_due_schedules


class Command(BaseCommand):
    help = 'Process due rule schedules (APScheduler handles this automatically in normal operation)'

    def handle(self, *args, **options):
        processed = process_due_schedules()

        if not processed:
            self.stdout.write('No due schedules.')
            return

        for item in processed:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Processed schedule {item['scheduleId']}: "
                    f"{len(item['results'])} rule(s)"
                )
            )
