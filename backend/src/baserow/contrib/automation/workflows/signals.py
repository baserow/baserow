from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

automation_workflow_created = Signal()
automation_workflow_deleted = Signal()
automation_workflow_updated = Signal()
automation_workflow_loaded = Signal()
automation_workflow_published = Signal()
automation_workflows_reordered = Signal()
automation_workflow_dispatch_started = Signal()
automation_workflow_dispatch_cancellation_requested = Signal()
automation_workflow_dispatch_done = Signal()
automation_workflow_before_run = Signal()

# The receivers of the signals below only observe what already happened, for
# analytics. They must not read a run's payload, nor what its nodes returned.

# Once per test run asked for in the editor, with the `user`, the draft `workflow`
# and the node it runs up to, `simulate_until_node`, None for a full test run.
automation_workflow_test_run_started = ObservingSignal()

# Once per published workflow disabled by Baserow, with the published `workflow`
# and the `reason`.
automation_workflow_disabled = ObservingSignal()

# Once per run that ended, whichever way it ended, with its `workflow_history` and
# a `summary` of it that the receivers share, after the transaction that ended it
# committed. Simulations, which run a test up
# to one node to fetch its sample data, are left out.
automation_workflow_run_finished = ObservingSignal()
