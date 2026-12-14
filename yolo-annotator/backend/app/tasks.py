import os

from celery import Celery


celery_app = Celery("annotator", broker=os.getenv("REDIS_URL", "redis://redis:6379/0"))
celery_app.conf.update(
    task_serializer="json", accept_content=["json"], result_serializer="json",
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True, broker_transport_options={"visibility_timeout": 7200},
    task_soft_time_limit=3300, task_time_limit=3600, timezone="UTC",
    beat_schedule={"maintenance": {"task": "annotator.maintenance", "schedule": 60.0}},
)


@celery_app.task(name="annotator.run_job")
def run_job(job_id):
    from .services import Services
    service = Services(initialize=False)
    try:
        service.run_job(job_id)
    finally:
        service.engine.dispose()


@celery_app.task(name="annotator.maintenance")
def maintenance():
    from .services import Services
    service = Services(initialize=False)
    try:
        service.maintenance()
    finally:
        service.engine.dispose()
