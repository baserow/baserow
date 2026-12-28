from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

dashboard_loaded = Signal()

# Once per load of a public dashboard by its slug, with the `dashboard` and its
# `widgets`. Not sent when a member opens the slug of a dashboard that isn't
# public. Sent with `send_robust`: a receiver must not fail the page, nor learn
# anything about the visitor.
public_dashboard_viewed = ObservingSignal()

# Once per wrong password entered on a password protected public dashboard, with
# the `dashboard`. Sent with `send_robust`, and never with the password.
public_dashboard_auth_failed = ObservingSignal()
