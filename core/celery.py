import os
from celery import Celery

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

app = Celery('core')
# El modo de ejecución lo decide settings.py:
#   - sin REDIS_URL  → CELERY_TASK_ALWAYS_EAGER=True (síncrono, sin worker)
#   - con REDIS_URL  → cola real en Redis, procesada por el worker de start.sh
# No forzar task_always_eager aquí: eso anulaba la configuración de Redis.
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()
