#!/bin/sh

cd $APP_PATH

python manage.py migrate

# The task worker sends pages with links to this slot's hostname. Staging shares
# production's database, so it sets RUN_QCLUSTER=false and production sends them all.
if [ "${RUN_QCLUSTER:-true}" != "false" ]; then
    python manage.py qcluster &
fi

gunicorn --workers 4 --threads 1 --timeout 30 --access-logfile '/home/LogFiles/gunicorn-access.log' --error-logfile '/home/LogFiles/gunicorn-error.log' --bind=0.0.0.0:8000 --chdir=. bamru_net.wsgi -c deploy/gunicorn.config.py
