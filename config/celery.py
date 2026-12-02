# This is the instance of celery.py

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("config")

app.config_from_object("django.conf:settings", namespace="CELERY")

# Load task modules from all registered Django apps.
app.autodiscover_tasks()

# Slow ingestion jobs go to the "bulk" queue (worker-bulk); everything else
# uses the default "celery" queue (worker).
app.conf.task_routes = {
    "apps.ingestion.tasks.*": {"queue": "bulk"},
    # The CPU student does one posting at a time (~40 s): keep extraction on the 2 bulk workers
    "apps.postings.tasks.run_extraction": {"queue": "bulk"},
    "apps.postings.tasks.queue_pending_extractions": {"queue": "bulk"},
}

app.conf.beat_schedule = {
    "daily-digest": {
        "task": "apps.notifications.tasks.send_daily_digest",
        "schedule": crontab(
            minute=0, hour=8
        ),  # Creates daily digest to all users at 8am Chicago Time
    },
    "extract-pending": {
        "task": "apps.postings.tasks.queue_pending_extractions",
        "schedule": crontab(minute=30),  # hourly, between syncs
    },
    "sync-postings": {
        "task": "apps.ingestion.tasks.sync_postings",
        "schedule": crontab(minute=0, hour="*/6"),
    },
}
