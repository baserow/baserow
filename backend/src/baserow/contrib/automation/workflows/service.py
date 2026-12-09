from typing import List, Optional

from django.contrib.auth.models import AbstractUser

from baserow.contrib.automation.handler import AutomationHandler
from baserow.contrib.automation.models import Automation, AutomationWorkflow
from baserow.contrib.automation.nodes.handler import AutomationNodeHandler
from baserow.contrib.automation.operations import OrderAutomationWorkflowsOperationType
from baserow.contrib.automation.workflows.exceptions import (
    AutomationWorkflowNotificationRecipientsInvalid,
)
from baserow.contrib.automation.workflows.handler import AutomationWorkflowHandler
from baserow.contrib.automation.workflows.operations import (
    CreateAutomationWorkflowOperationType,
    DeleteAutomationWorkflowOperationType,
    DuplicateAutomationWorkflowOperationType,
    PublishAutomationWorkflowOperationType,
    ReadAutomationWorkflowOperationType,
    UpdateAutomationWorkflowOperationType,
)
from baserow.contrib.automation.workflows.signals import (
    automation_workflow_created,
    automation_workflow_deleted,
    automation_workflow_published,
    automation_workflow_test_run_started,
    automation_workflow_updated,
    automation_workflows_reordered,
)
from baserow.contrib.automation.workflows.types import UpdatedAutomationWorkflow
from baserow.core.exceptions import UntrustedContentCannotBePublished
from baserow.core.handler import CoreHandler
from baserow.core.jobs.handler import JobHandler
from baserow.core.models import Job
from baserow.core.user.identity import is_human
from baserow.core.utils import ChildProgressBuilder, Progress


class AutomationWorkflowService:
    def __init__(self):
        self.handler: AutomationWorkflowHandler = AutomationWorkflowHandler()

    def _validate_notification_recipients(self, workspace, notification_recipient_ids):
        if notification_recipient_ids is None:
            return None

        recipients = list(
            workspace.users.filter(id__in=notification_recipient_ids).order_by("id")
        )
        if len(recipients) != len(set(notification_recipient_ids)):
            raise AutomationWorkflowNotificationRecipientsInvalid(
                "All notification recipients must belong to the workflow workspace."
            )
        return recipients

    def _map_notification_recipient_ids(self, workspace, values):
        values = values.copy()
        notification_recipient_ids = values.pop("notification_recipient_ids", None)
        if notification_recipient_ids is None:
            return values

        recipients = self._validate_notification_recipients(
            workspace, notification_recipient_ids
        )
        if recipients is not None:
            values["notification_recipients"] = recipients
        return values

    def get_workflow(self, user: AbstractUser, workflow_id: int) -> AutomationWorkflow:
        """
        Returns an AutomationWorkflow instance by its ID.

        :param user: The user requesting the workflow.
        :param workflow_id: The ID of the workflow.
        :param published: Whether to return the published version of the workflow.
        :return: An instance of AutomationWorkflow.
        """

        workflow = self.handler.get_workflow(workflow_id)

        CoreHandler().check_permissions(
            user,
            ReadAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow,
        )

        return workflow

    def list_workflows(
        self, user: AbstractUser, automation_id: int
    ) -> List[AutomationWorkflow]:
        """
        Lists all the workflows that belong to the given automation.

        :param user: The user requesting the workflows.
        :param automation_id: The automation to which the workflows belong.
        :return: A list of AutomationWorkflow instances.
        """

        automation = AutomationHandler().get_automation(automation_id)

        all_workflows = self.handler.get_workflows(
            automation, base_queryset=AutomationWorkflow.objects
        )

        return CoreHandler().filter_queryset(
            user,
            ReadAutomationWorkflowOperationType.type,
            all_workflows,
            workspace=automation.workspace,
        )

    def create_workflow(
        self,
        user: AbstractUser,
        automation_id: int,
        name: str,
        notification_recipient_ids=None,
    ) -> AutomationWorkflow:
        """
        Returns a new instance of AutomationWorkflow.

        :param user: The user trying to create the workflow.
        :param automation_id: The automation workflow belongs to.
        :param name: The name of the workflow.
        :param notification_recipient_ids: The ids of the user recipient of the
          workflow notifications.
        :return: The newly created AutomationWorkflow instance.
        """

        automation = AutomationHandler().get_automation(automation_id)

        CoreHandler().check_permissions(
            user,
            CreateAutomationWorkflowOperationType.type,
            workspace=automation.workspace,
            context=automation,
        )

        workflow = self.handler.create_workflow(automation, name)
        recipients = self._validate_notification_recipients(
            automation.workspace,
            ([user.id] if is_human(user) else [])
            if notification_recipient_ids is None
            else notification_recipient_ids,
        )
        if recipients is not None:
            workflow.notification_recipients.set(recipients)

        automation_workflow_created.send(self, workflow=workflow, user=user)

        return workflow

    def delete_workflow(
        self, user: AbstractUser, workflow_id: int
    ) -> AutomationWorkflow:
        """
        Deletes the specified workflow.

        :param user: The user trying to delete the workflow.
        :param workflow_id: The AutomationWorkflow ID that must be deleted.
        """

        workflow = self.handler.get_workflow(workflow_id)

        CoreHandler().check_permissions(
            user,
            DeleteAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow,
        )

        self.handler.delete_workflow(user, workflow)

        automation_workflow_deleted.send(
            self, automation=workflow.automation, workflow_id=workflow.id, user=user
        )

        return workflow

    def update_workflow(
        self, user: AbstractUser, workflow_id: int, **kwargs
    ) -> UpdatedAutomationWorkflow:
        """
        Updates fields of a workflow.

        :param user: The user trying to update the workflow.
        :param workflow_id: The workflow that should be updated.
        :param kwargs: The fields that should be updated with their corresponding value
        :return: The updated workflow.
        """

        workflow = self.handler.get_workflow(workflow_id)

        CoreHandler().check_permissions(
            user,
            UpdateAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow,
        )

        kwargs = self._map_notification_recipient_ids(
            workflow.automation.workspace, kwargs
        )

        updated_workflow = self.handler.update_workflow(
            workflow, triggered_by=user, **kwargs
        )
        automation_workflow_updated.send(
            self, user=user, workflow=updated_workflow.workflow
        )

        return updated_workflow

    def order_workflows(
        self, user: AbstractUser, automation: Automation, order: List[int]
    ) -> List[int]:
        """
        Assigns a new order to the workflows in an Automation application.

        :param user: The user trying to order the workflows.
        :param automation: The automation that the workflows belong to.
        :param order: The new order of the workflows.
        :return: The new order of the workflows.
        """

        CoreHandler().check_permissions(
            user,
            OrderAutomationWorkflowsOperationType.type,
            workspace=automation.workspace,
            context=automation,
        )

        all_workflows = self.handler.get_workflows(
            automation, base_queryset=AutomationWorkflow.objects
        )

        user_workflows = CoreHandler().filter_queryset(
            user,
            OrderAutomationWorkflowsOperationType.type,
            all_workflows,
            workspace=automation.workspace,
        )

        full_order = self.handler.order_workflows(automation, order, user_workflows)

        automation_workflows_reordered.send(
            self, automation=automation, order=full_order, user=user
        )

        return full_order

    def duplicate_workflow(
        self,
        user: AbstractUser,
        workflow: AutomationWorkflow,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> AutomationWorkflow:
        """
        Duplicates an existing AutomationWorkflow instance.

        :param user: The user initiating the workflow duplication.
        :param workflow: The workflow that is being duplicated.
        :param progress_builder: A ChildProgressBuilder instance that can be
            used to report progress.
        :raises ValueError: When the provided workflow is not an instance of
            AutomationWorkflow.
        :return: The duplicated workflow.
        """

        CoreHandler().check_permissions(
            user,
            DuplicateAutomationWorkflowOperationType.type,
            workflow.automation.workspace,
            context=workflow,
        )

        workflow_clone = self.handler.duplicate_workflow(workflow, progress_builder)

        automation_workflow_created.send(self, workflow=workflow_clone, user=user)

        return workflow_clone

    def async_publish(self, user: AbstractUser, workflow_id: int) -> Job:
        """
        Starts an async job to publish the given automation workflow if the
        user has the right permission.

        :param user: The user publishing the workflow.
        :param workflow_id: The automation workflow the user wants to publish.
        """

        from baserow.contrib.automation.workflows.job_types import (
            PublishAutomationWorkflowJobType,
        )

        workflow = self.handler.get_workflow(workflow_id)

        CoreHandler().check_permissions(
            user,
            PublishAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow.automation,
        )

        if workflow.untrusted_content:
            raise UntrustedContentCannotBePublished()

        job = JobHandler().create_and_start_job(
            user,
            PublishAutomationWorkflowJobType.type,
            automation_workflow=workflow,
        )

        return job

    def publish(
        self,
        user: AbstractUser,
        workflow: AutomationWorkflow,
        progress: Progress | None = None,
    ) -> AutomationWorkflow:
        """
        Publish the automation for the given automation workflow if the
        user has the right permission.

        :param user: The user publishing the workflow.
        :param workflow: The workflow the user wants to publish.
        :param progress: An object to track the publishing progress.
        :return: The published workflow.
        """

        CoreHandler().check_permissions(
            user,
            PublishAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow.automation,
        )

        is_first_publish = (
            self.handler.get_published_workflow(workflow, with_cache=False) is None
        )
        published_workflow = self.handler.publish(workflow, progress)

        automation_workflow_published.send(
            self,
            user=user,
            workflow=published_workflow,
            is_first_publish=is_first_publish,
        )

        return published_workflow

    def toggle_test_run(
        self,
        user: AbstractUser,
        workflow_id: int | None = None,
        simulate_until_node_id: int | None = None,
    ):
        """Trigger a test run of the given workflow or cancel the planned run."""

        if simulate_until_node_id is not None:
            simulate_until_node = AutomationNodeHandler().get_node(
                simulate_until_node_id
            )
            workflow = simulate_until_node.workflow
        else:
            simulate_until_node = None
            workflow = self.handler.get_workflow(workflow_id)

        CoreHandler().check_permissions(
            user,
            UpdateAutomationWorkflowOperationType.type,
            workspace=workflow.automation.workspace,
            context=workflow,
        )

        # A second toggle cancels the test run the first one started.
        starts_test_run = (
            workflow.simulate_until_node_id is None
            and not workflow.allow_test_run_until
        )

        self.handler.toggle_test_run(
            workflow, simulate_until_node=simulate_until_node, triggered_by=user
        )

        if starts_test_run:
            automation_workflow_test_run_started.send_robust(
                self,
                user=user,
                workflow=workflow,
                simulate_until_node=simulate_until_node,
            )
