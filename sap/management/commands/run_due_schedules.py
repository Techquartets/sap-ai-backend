from django.core.management.base import BaseCommand

from sap.schedule_views import run_due_schedules


class Command(BaseCommand):
    help = (
        "Execute due ONE_TIME rule schedules: call each rule's OData endpoint "
        "and persist detected anomalies."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit",
            type=int,
            default=50,
            help="Max number of due schedules to process in one run",
        )

    def handle(self, *args, **options):
        limit = options["limit"]
        result = run_due_schedules(limit=limit)
        self.stdout.write(
            self.style.SUCCESS(
                f"Due={result['due']} processed={result['processed']}"
            )
        )
        for item in result.get("results", []):
            if item.get("success"):
                summary = item.get("summary") or {}
                self.stdout.write(
                    f"  OK schedule={item.get('scheduleId')} "
                    f"count={summary.get('count')} created={summary.get('created')}"
                )
            else:
                self.stdout.write(
                    self.style.ERROR(f"  FAIL: {item.get('error')}")
                )
