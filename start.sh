#!/usr/bin/env bash
# Arranque en Render: worker Celery + Beat en segundo plano y Gunicorn en primer plano.
# IMPORTANTE: este archivo debe tener finales de linea LF (ver .gitattributes).
set -e

# Worker + Beat (pool solo para el plan gratuito). Escucha la cola por defecto
# y la cola 'erp_django' que usa CELERY_BEAT_SCHEDULE.
celery -A core worker --beat -l info --pool=solo \
    -Q celery,erp_django \
    --schedule=/tmp/celerybeat-schedule &

# Gunicorn en primer plano: si termina, Render reinicia el servicio.
exec gunicorn core.wsgi:application \
    --bind "0.0.0.0:${PORT:-10000}" \
    --workers "${WEB_CONCURRENCY:-1}" \
    --timeout 120 \
    --log-file -
