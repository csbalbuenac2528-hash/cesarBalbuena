#!/usr/bin/env bash
celery -A core worker -l info --pool=solo --beat --schedule=/tmp/celerybeat-schedule &
gunicorn core.wsgi:application