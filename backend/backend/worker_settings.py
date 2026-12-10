from .production_settings import *  # noqa: F403, F401
from .production_settings import DATABASES

if DATABASES['default']['ENGINE'] == 'django.db.backends.postgresql':
    DATABASES['default']['OPTIONS'] = {  # type: ignore
        'options': '-c statement_timeout=150000'  # in milliseconds
    }
    # The worker polls for tasks every second, and reconnecting for each poll opened a connection a second
    DATABASES['default']['CONN_MAX_AGE'] = 600
    DATABASES['default']['CONN_HEALTH_CHECKS'] = True
