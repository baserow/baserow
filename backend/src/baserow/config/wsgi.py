"""
WSGI config for baserow project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/2.2/howto/deployment/wsgi/
"""

from django.core.wsgi import get_wsgi_application

from baserow.config.helpers import check_lazy_loaded_libraries, log_env_warnings
from baserow.core.encryption import get_key_ring
from baserow.core.telemetry.telemetry import (
    setup_django_lifecycle_instrumentation,
    setup_telemetry,
)

# The telemetry instrumentation library setup needs to run prior to django's setup.
setup_telemetry(add_django_instrumentation=True)

application = get_wsgi_application()
setup_django_lifecycle_instrumentation()

# Only management commands stop on a failing system check, so stop the server here.
get_key_ring()

# Check that libraries meant to be lazy-loaded haven't been imported at startup.
# This runs after Django is fully loaded, so it catches imports from all apps.
check_lazy_loaded_libraries()

# Finally log any warnings about the environment variables that can help debug issues.
log_env_warnings()
