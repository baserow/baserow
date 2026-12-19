from django.db import transaction
from django.dispatch import receiver

from baserow.core.signals import workspace_user_deleted


@receiver(workspace_user_deleted)
def unsubscribe_removed_user_from_docs(sender, workspace_user, **kwargs):
    from baserow.contrib.docs.tasks import unsubscribe_user_from_docs_of_workspace

    user_id, workspace_id = workspace_user.user_id, workspace_user.workspace_id
    transaction.on_commit(
        lambda: unsubscribe_user_from_docs_of_workspace.delay(user_id, workspace_id)
    )
