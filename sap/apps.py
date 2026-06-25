from django.apps import AppConfig


class SapConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'sap'

    def ready(self):
        from sap.scheduler import should_start_scheduler, start_scheduler
        if should_start_scheduler():
            start_scheduler()
