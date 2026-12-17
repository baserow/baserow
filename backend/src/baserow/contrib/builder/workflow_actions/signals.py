from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

workflow_action_created = Signal()
workflow_action_deleted = Signal()
workflow_action_updated = Signal()
workflow_actions_reordered = Signal()

# Once per call to `BuilderWorkflowActionService.dispatch_action`, refused and
# failed dispatches included, with the `user` whose permissions applied (an
# anonymous visitor on a published builder), the `workflow_action`, `outcome`
# and `duration_ms`. Sent with `send_robust`: the action already ran, so a
# receiver must not fail it. Receivers must not read the dispatch's data, like
# form values, nor what the action returned.
builder_workflow_action_dispatched = ObservingSignal()
