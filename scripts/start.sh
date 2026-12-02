#!/bin/sh
set -eu
umask 077
python manage.py migrate --noinput
python manage.py createcachetable
python manage.py collectstatic --noinput
python manage.py check --deploy --fail-level WARNING
exec gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 1 --worker-class sync --timeout 30 --access-logfile /dev/null
