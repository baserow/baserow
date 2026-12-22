import abc
import dataclasses
import json
from collections import defaultdict
from functools import cached_property, partial
from typing import (
    IO,
    TYPE_CHECKING,
    Any,
    Dict,
    Iterable,
    List,
    Optional,
    Set,
    TypeVar,
    Union,
)
from zipfile import ZipFile

from django.core.files.storage import Storage
from django.db.models import Q, QuerySet
from django.db.transaction import Atomic

from rest_framework.serializers import Serializer

from baserow.contrib.database.constants import IMPORT_SERIALIZED_IMPORTING
from baserow.core.auth_provider.registries import AuthenticationProviderTypeRegistry
from baserow.core.cache import local_cache
from baserow.core.exceptions import SubjectTypeNotExist
from baserow.core.storage import ExportZipFile
from baserow.core.utils import ChildProgressBuilder

from .exceptions import (
    ApplicationTypeAlreadyRegistered,
    ApplicationTypeDoesNotExist,
    ObjectScopeTypeAlreadyRegistered,
    ObjectScopeTypeDoesNotExist,
    OperationTypeAlreadyRegistered,
    OperationTypeDoesNotExist,
    PermissionException,
    PermissionManagerTypeAlreadyRegistered,
    PermissionManagerTypeDoesNotExist,
)
from .export_serialized import CoreExportSerializedStructure
from .registry import (
    APIUrlsInstanceMixin,
    APIUrlsRegistryMixin,
    CustomFieldsInstanceMixin,
    CustomFieldsRegistryMixin,
    Instance,
    ModelInstanceMixin,
    ModelRegistryMixin,
    PublicCustomFieldsInstanceMixin,
    Registry,
)
from .types import (
    Actor,
    ContextObject,
    PermissionCheck,
    ScopeObject,
    SerializationProcessorScope,
    Subject,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser
    from django.contrib.contenttypes.models import ContentType

    from baserow.core.identities.import_export import IdentityExport
    from baserow.core.models import (
        Application,
        Template,
        Workspace,
        WorkspaceInvitation,
        WorkspaceInvitationLink,
        WorkspaceUser,
    )


@dataclasses.dataclass
class ImportExportConfig:
    """
    When true the export/import will also transfer any permission data.

    For example when exporting to JSON we don't want to include RBAC data as we would
    also need to export all the subjects, so setting this to False will exclude
    RBAC roles from the export.
    """

    include_permission_data: bool

    reduce_disk_space_usage: bool = False
    """
    Whether or not the import/export should attempt to save disk space by excluding
    certain pieces of optional data or processes that could instead be done later or
    not used at all.

    For example, this configures the database when True to not create/populate
    tsvector full text search columns as they can also be lazy loaded after the import
    when the user opens a view.
    """

    workspace_for_user_references: "Workspace" = None
    """
    Determines an alternative workspace to search for user references
    during imports.
    """

    is_duplicate: bool = False
    """
    Indicates whether the import export operation is duplicating an existing object.
    The data then doesn't leave the instance.
    """

    is_template: bool = False
    """
    Indicates that the import is installing a template. A template is imported
    as a duplicate, but the file was written on another installation, so ids in
    it that were not remapped are collisions rather than references.
    """

    is_user_template: bool = False
    """
    Indicates that a user is creating a template from applications of their
    workspace. References to applications outside of the selection are cleared
    instead of kept, because the template is installed without them.
    """

    user_files_belong_to_workspace: bool = False

    is_publishing: bool = False
    """
    Indicates whether or not we are currently publishing. This class is used
    to pass context to actions like publishing, duplicating, etc. In some cases,
    it is necessary to know whether the action is specifically publishing.
    """

    only_structure: bool = False
    """
    Whether or not the export should include the user data
    """

    rows_in_temporary_file: bool = False
    """
    When True, an export keeps the rows of a table in a temporary file instead of
    in a list, so that they're not all in memory. What a field type caches for the
    whole table, like the relations of a link row field, still is. The rows can
    then only be iterated and counted, which is why the caller has to ask for it.
    """

    exclude_sensitive_data: bool = True
    """
    When True, during an export any sensitive fields defined in the
    `sensitive_fields` list will have their serialized values set to None. This
    ensures that sensitive data are excluded from the exported workspace file.
    """

    copied_by: Optional["AbstractUser"] = None
    """
    Who asked for this copy, on the paths where a person did: duplicating a
    table or an application. An import from a file has nobody, and so does
    installing a template. What is copied can carry a credential the asker may
    not read, and the serialized import path has no other way to know who to
    check that against.
    """

    @property
    def keeps_unmapped_references(self) -> bool:
        """
        Whether a reference to something that isn't part of the import, like a
        table of a database that isn't copied, keeps its id. Only a duplicate
        keeps it: it stays on this instance, where the id is still the right
        one. A template is imported as a duplicate, but its ids come from the
        installation it was written on, so they're cleared like any import's.
        """

        return self.is_duplicate and not self.is_template

    exported_by: Optional["AbstractUser"] = None
    """
    The authenticated person exporting an archive, when there is one. Application
    types can protect private configuration independently of application.read.
    System and CLI exports leave this unset; copying retains its existing context.
    """

    imported_by: Optional["AbstractUser"] = None
    """
    Who imports a file or installs a template, on the paths where a person does.
    The identities the applications refer to are created on their behalf, and an
    application that acts as one is bound as them. Without one, the applications
    wait for their identities. Only the import of identities and the application
    types that refer to one read it.
    """

    restored_by: Optional["AbstractUser"] = None
    """
    Who restores a snapshot. Kept apart from `copied_by` so a restore carries
    every credential the snapshot holds.
    """

    is_template_storage: bool = False
    """
    The import stores content for a template (a template workspace or a user
    template copy), not for use. Settings that depend on the destination, like
    an AI model, are resolved when the template is installed instead.
    """

    identity_export: Optional["IdentityExport"] = None
    """
    Collects the identities the exported applications refer to, when the export
    carries them beside its applications. An application type gets the key it
    refers to an identity by from it, see `IdentityExport.key_for`.
    """


class Plugin(APIUrlsInstanceMixin, Instance):
    """
    This abstract class represents a custom plugin that can be added to the plugin
    registry. It must be extended so customisation can be done. Each plugin can register
    urls to the root and to the api.

    The added API urls will be available under the namespace 'api'. So if a url
    with name 'example' is returned by the method it will available under
    reverse('api:example').

    Example:
        from django.http import HttpResponse
        from baserow.core.registries import Plugin, plugin_registry

        def page_1(request):
            return HttpResponse('Page 2')

        class ExamplePlugin(Plugin):
            type = 'a-unique-type-name'

            # Will be added to the root.
            def get_urls(self):
                return [
                    url(r'^page-1$', page_1, name='page_1')
                ]

            # Will be added to the API.
            def get_api_urls(self):
                return [
                    path('application-type/', include(api_urls, namespace=self.type)),
                ]

        plugin_registry.register(ExamplePlugin())
    """

    def get_urls(self):
        """
        If needed root urls related to the plugin can be added here.

        Example:

            def get_urls(self):
                from . import api_urls

                return [
                    path('some-url/', include(api_urls, namespace=self.type)),
                ]

            # api_urls.py
            from django.urls import re_path

            urlpatterns = [
                url(r'some-view^$', SomeView.as_view(), name='some_view'),
            ]

        :return: A list containing the urls.
        :rtype: list
        """

        return []

    def user_created(
        self,
        user: "AbstractUser",
        workspace: "Workspace" = None,
        workspace_invitation: "WorkspaceInvitation" = None,
        template: "Template" = None,
    ):
        """
        A hook that is called after a new user has been created. This is the place to
        create some data the user can start with. A workspace will most often be
        created, but won't be if the account has `allow_global_workspace_creation`
        set to `False`.

        :param user: The newly created user.
        :type user: User
        :param workspace: The newly created workspace for the user.
        :type workspace: Workspace or None
        :param workspace_invitation: Is provided if the user has signed up using a valid
            workspace invitation token.
        :type workspace_invitation: WorkspaceInvitation or None
        :param template: The template that is installed right after creating the
            account. Is `None` if the template was not created.
        :type template: Template or None
        """

    def create_initial_workspace(
        self,
        user: "AbstractUser",
        workspace: "Workspace" = None,
    ):
        """
        A hook that is called after a new initial workspace is created. This is the
        place to create some data the user can start with.

        :param user: The user that requested the new workspace.
        :param workspace: The newly created workspace where the additional data must
            be added to.
        """

    def user_signed_in(self, user):
        """
        A hook that is called after an existing user has signed in.

        :param user: The user that just signed in.
        :type user: User
        """

    def get_user_feature_flags(self, user: "AbstractUser") -> set[str]:
        """
        The feature flags granted to the signed in user. It's called for many checks
        per request, so it must answer from data already on the user instance or
        cached with it.

        :param user: The signed in user.
        :return: The names of the granted feature flags.
        """

        return set()

    def enhance_workspace_queryset(
        self, queryset: QuerySet["Workspace"]
    ) -> QuerySet["Workspace"]:
        """
        Optimizes the queryset by adding select and prefetch related statements.
        This reduces queries and improves performance when accessing workspace-related
        models in plugin views or methods.

        :param queryset: The queryset to optimize.
        :return: The optimized queryset.
        """

        return queryset

    def get_automation_workflow_history_plugin_data(
        self, user: "AbstractUser", workflow_id: int, workflow_histories: List[Any]
    ) -> Dict[int, Any]:
        """
        Provides plugin-specific data for serialized automation workflow history
        entries. The returned dict must be keyed by workflow history id.
        """

        return {}

    def get_snapshot_allowance(self, workspace: "Workspace") -> Optional[int]:
        """
        Returns the snapshot allowance of the provided workspace: how many snapshots
        its applications can keep together. A negative value means there is no
        limit and 0 disables snapshots. `None` leaves it to the other plugins, and
        then to `BASEROW_MAX_SNAPSHOTS_PER_WORKSPACE`.

        :param workspace: The workspace.
        :return: The allowance, or `None`.
        """

        return None

    def allows_max_snapshots_over_allowance(self, workspace: "Workspace") -> bool:
        """
        Whether raising a max can take the provided workspace over its snapshot
        allowance, for example when the plugin gives a grace period before new
        snapshots are refused. Otherwise a max can only be raised within it.

        :param workspace: The workspace.
        :return: Whether a max can go over the allowance.
        """

        return False

    def is_snapshot_creation_blocked(self, workspace: "Workspace") -> bool:
        """
        Whether this plugin refuses new snapshots in the provided workspace, for
        example because it's been over its snapshot allowance for too long. It lets
        the frontend say so before anyone tries. The plugin still has to refuse them
        through the `before_snapshot_created` signal.

        :param workspace: The workspace.
        :return: Whether new snapshots are refused.
        """

        return False

    def get_ai_usage_plugin_data(
        self, reference_type: str, reference_ids: list[str]
    ) -> dict[str, Any]:
        """
        Provides plugin-specific data about the AI usage reported with the
        reference type and ids, like what an agent reply or a job that generated
        AI field values cost. Called once for all the objects that are serialized
        together.

        :param reference_type: The reference type of the `AIUsageScope`, like
            `agent_message`.
        :param reference_ids: The reference ids of the `AIUsageScope`.
        :return: The data, keyed by reference id. Ids without data can be left out.
        """

        return {}


class PluginRegistry(APIUrlsRegistryMixin, Registry[Plugin]):
    """
    With the plugin registry it is possible to register new plugins. A plugin is an
    abstraction made specifically for Baserow. It allows a plugin developer to
    register extra api and root urls.
    """

    name = "plugin"

    @property
    def urls(self):
        """
        Returns a list of all the urls that are in the registered instances. They
        are going to be added to the root url config.

        :return: The urls of the registered instances.
        :rtype: list
        """

        urls = []
        for types in self.registry.values():
            urls += types.get_urls()
        return urls


class ApplicationType(
    APIUrlsInstanceMixin,
    ModelInstanceMixin["Application"],
    PublicCustomFieldsInstanceMixin,
    CustomFieldsInstanceMixin,
    Instance,
):
    """
    This abstract class represents a custom application that can be added to the
    application registry. It must be extended so customisation can be done. Each
    application will have his own model that must extend the Application model, this is
    needed so that the user can set custom settings per application instance they have
    created.

    The added API urls will be available under the namespace 'api'. So if a url
    with name 'example' is returned by the method it will available under
    reverse('api:example').

    Example:
        from baserow.core.models import Application
        from baserow.core.registries import ApplicationType, application_type_registry

        class ExampleApplicationModel(Application):
            pass

        class ExampleApplication(ApplicationType):
            type = 'a-unique-type-name'
            model_class = ExampleApplicationModel

            def get_api_urls(self):
                return [
                    path('application-type/', include(api_urls, namespace=self.type)),
                ]

        application_type_registry.register(ExampleApplication())

    """

    def get_formula_examples(self, user, target):
        """Return formula example context for an application-owned target, if supported.

        The target is interpreted by the application type. Applications without
        formula examples return None; this hook does not invoke a language model.
        """
        return None

    instance_serializer_class = None
    """This serializer that is used to serialize the instance model."""

    supports_snapshots = True

    supports_integrations = False

    supports_user_sources = False

    # False for an application Baserow keeps for its workspace, like the shared
    # application that owns the workspace integrations: nobody renames, duplicates
    # or deletes it.
    is_user_managed = True

    # False for an application whose services can't choose their integration
    # because they always use one of its own, like a dashboard, where every new
    # data source takes the dashboard's integration. Its integrations never move
    # to the workspace, since that would leave its new services without one.
    lets_services_choose_integrations = True

    # The order in which this application type is imported in
    # `import_applications_to_workspace`. By default, the priority is `0`, the lowest
    # value. If this property is not overridden, then the instance is imported last.
    import_application_priority = 0

    # The data provider type registry applicable to this type. Must be set
    # by subclasses for runtime formula validation to work correctly.
    data_provider_type_registry = None

    def get_imported_identity_keys(
        self,
        serialized_values: Dict[str, Any],
        import_export_config: ImportExportConfig,
    ) -> Set[str]:
        """
        The keys of the identities an exported application of this type refers
        to, see `IdentityExport.key_for`. An import creates those identities
        before the application, which resolves them with `imported_identity`, or
        else waits for what `imported_identity_definition` returns. An identity
        gets no role on an application that refers to one.

        :param serialized_values: The exported application. Untrusted.
        :param import_export_config: How the application is imported.
        :return: The keys, or an empty set to have no identity created.
        """

        return set()

    def supports_integration_type(self, integration_type) -> bool:
        """
        Whether this application accepts an integration of the given type.
        An application that holds integrations at all accepts every type by
        default; one that can only use some says so here, so an integration
        it could never use cannot be created on it.

        :param integration_type: The type in question.
        :return: True when it may be created on this application.
        """

        return (
            self.supports_integrations
            and integration_type.supports_application_type(self)
        )

    def can_use_workspace_integration_type(self, integration_type) -> bool:
        """
        Whether this application offers its services the workspace integrations
        of the given type. It does when its services choose their integration and
        it accepts the type, so a database, which accepts only what its button
        actions carry, isn't offered a Local Baserow integration, and a dashboard,
        whose data sources always use its own, isn't offered any. The workspace
        integrations listed through an application and the realtime events about
        them follow this, so nobody sees through an application what it can't use.

        :param integration_type: The type in question.
        :return: True when the application can use workspace integrations of it.
        """

        return (
            self.lets_services_choose_integrations
            and self.supports_integration_type(integration_type)
        )

    def prepare_value_for_db(self, values: dict, instance: "Application | None" = None):
        """
        This function allows you to hook into the moment an application is created or
        updated. If the application is updated, `instance` of the current application
        will be defined.

        :param values: The values that are being updated
        :param instance: (optional) The existing instance that is being updated
        """

        return values

    def after_create(self, instance: "Application", values: Dict):
        """
        This hook is called right after the application has been created.

        :param instance: The created application instance.
        :param values: The values that were passed when creating the field
            instance.
        """

    def after_update(
        self,
        instance: "Application",
        values: Dict,
    ):
        """
        This hook is called right after the application has been updated.

        :param instance: The updated application instance.
        :param values: The values that were passed when updating the instance.
        """

    def pre_delete(self, application):
        """
        A hook that is called before the application instance is deleted.

        :param application: The application model instance that needs to be deleted.
        :type application: Application
        """

    def export_safe_transaction_context(self, application: "Application") -> Atomic:
        """
        Should return an Atomic context (such as transaction.atomic or
        baserow.contrib.database.db.atomic.read_repeatable_single_database_atomic_transaction)
        which can be used to safely run a database transaction to export an application
        of this type.

        :param application: The application that we are about to export.
        :return: An Atomic context object that will be used to open a transaction safely
            to export an application of this type.
        """

        raise NotImplementedError(
            "Must be implemented by the specific application type"
        )

    def create_application(
        self, user, workspace: "Workspace", init_with_data: bool = False, **kwargs
    ) -> "Application":
        """
        Creates a new application instance of this type and returns it.

        :param user: The user that is creating the application.
        :param workspace: The workspace that the application will be created in.
        :param init_with_data: Whether the application should be created with some
            initial data. Defaults to False.
        :param kwargs: Additional parameters to pass to the application creation,
            these values have already been validated by the view and are allowed.
        :return: The newly created application instance.
        """

        model = self.model_class
        last_order = model.get_last_order(workspace)

        instance = model.objects.create(workspace=workspace, order=last_order, **kwargs)
        if init_with_data:
            self.init_application(user, instance)
        return instance

    def init_application(self, user, application: "Application") -> None:
        """
        This method can be called when the application is created to
        initialize it with some default data.

        :param user: The user that is creating the application.
        :param application: The application to initialize with data.
        """

    def export_serialized_structure_with_registry(
        self,
        workspace: "Workspace",
        scope,
        exported_structure: dict,
        import_export_config: ImportExportConfig,
    ) -> dict:
        """
        Given a serialized dictionary generated by `export_serialized`, this method
        will iterate over `serialization_processor_registry` and include any new data
        that needs to be added to the serialized structure.
        """

        for serialized_structure in serialization_processor_registry.get_all():
            data = serialized_structure.export_serialized(
                workspace, scope, import_export_config
            )
            if data is not None:
                exported_structure.update(**data)
        return exported_structure

    def import_serialized_structure_with_registry(
        self,
        id_mapping: Dict[str, Any],
        scope,
        serialized_scope: dict,
        import_export_config: ImportExportConfig,
        workspace: Optional["Workspace"] = None,
    ) -> None:
        """
        Given a serialized dictionary passed into `imported_serialized`, this method
        will iterate over `serialization_processor_registry` and import any data that
        `serialization_processor_registry` wants to include.
        """

        source_workspace = workspace
        from baserow.core.models import Workspace

        if not source_workspace:
            source_workspace = Workspace.objects.get(
                pk=id_mapping["import_workspace_id"]
            )

        for serialized_structure in serialization_processor_registry.get_all():
            serialized_structure.import_serialized(
                source_workspace, scope, serialized_scope, import_export_config
            )

    def export_serialized(
        self,
        application: "Application",
        import_export_config: ImportExportConfig,
        files_zip: Optional[ExportZipFile] = None,
        storage: Optional[Storage] = None,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ):
        """
        Exports the application to a serialized dict that can be imported by the
        `import_serialized` method. The dict is JSON serializable.

        :param application: The application that must be exported.
        :type application: Application
        :param files_zip: A zip file buffer where the files related to the template
            must be copied into.
        :type files_zip: ZipFile
        :param storage: The storage where the files can be loaded from.
        :type storage: Storage or None
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :param progress_builder: If provided will be used to build a child progress bar
            and report on this methods progress to the parent of the progress_builder.
        :return: The exported and serialized application.
        :rtype: dict
        """

        progress = ChildProgressBuilder.build(progress_builder, child_total=1)

        structure = CoreExportSerializedStructure.application(
            id=application.id,
            name=application.name,
            order=application.order,
            type=self.type,
        )
        # Annotate any `SerializationProcessorType` we have.
        structure = self.export_serialized_structure_with_registry(
            application.get_root(), application, structure, import_export_config
        )
        progress.increment()
        return structure

    def load_serialized(self, file: IO[bytes]) -> Dict[str, Any]:
        """
        Loads an exported application from the JSON file it was written to. Can be
        overridden by a type whose exports can be too large to have in memory.

        :param file: The JSON file, opened in binary mode.
        :return: The exported application, to be passed to `import_serialized`.
        """

        return json.load(file)

    def import_serialized(
        self,
        workspace: "Workspace",
        serialized_values: Dict[str, Any],
        import_export_config: ImportExportConfig,
        id_mapping: Dict[str, Any],
        files_zip: Optional[ZipFile] = None,
        storage: Optional[Storage] = None,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> "Application":
        """
        Imports the exported serialized application by the `export_serialized` as a new
        application to a workspace.

        :param workspace: The workspace that the application must be added to.
        :param serialized_values: The exported serialized values by the
            `export_serialized` method.
        :param id_mapping: The map of exported ids to newly created ids that must be
            updated when a new instance has been created.
        :param files_zip: A zip file buffer where files related to the template can
            be extracted from.
        :param storage: The storage where the files can be copied to.
        :param progress_builder: If provided will be used to build a child progress bar
            and report on this methods progress to the parent of the progress_builder.
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :return: The newly created application.
        """

        if "import_workspace_id" not in id_mapping and workspace is not None:
            id_mapping["import_workspace_id"] = workspace.id

        from baserow.core.integrations.handler import IntegrationHandler

        IntegrationHandler().prepare_integration_id_mapping(
            id_mapping, id_mapping.get("import_workspace_id"), import_export_config
        )

        if "applications" not in id_mapping:
            id_mapping["applications"] = {}

        # Narrow `serialized_values` down to just values relevant to
        # `Application` creation.
        serialized_application_values = (
            CoreExportSerializedStructure.filter_application_fields(serialized_values)
        )

        serialized_copy = serialized_application_values.copy()
        application_id = serialized_copy.pop("id")
        serialized_copy.pop("type")

        # If the Application originates from a Snapshot, pop it
        # off, we'll use it after the Application has been created.
        snapshot_from = serialized_copy.pop("snapshot_from", None)

        application = self.model_class.objects.create(
            workspace=workspace, **serialized_copy
        )

        # The Application comes from a Snapshot, set its
        # `snapshot_from` related manager. This ensures that
        # an Application with workspace=None can have a parent.
        if snapshot_from:
            application.snapshot_from.set([snapshot_from])

        id_mapping["applications"][application_id] = application.id

        progress = ChildProgressBuilder.build(progress_builder, child_total=1)
        progress.increment(state=IMPORT_SERIALIZED_IMPORTING)

        # Finally, now that everything has been created, loop over the
        # `serialization_processor_registry` registry and ensure extra
        # metadata is imported too.
        self.import_serialized_structure_with_registry(
            id_mapping,
            application,
            serialized_values,
            import_export_config,
            workspace,
        )

        return application

    def enhance_queryset(
        self, queryset: QuerySet["Application"]
    ) -> QuerySet["Application"]:
        """
        Enhances the queryset by adding additional select related and prefetch related
        statements to improve the performance of the queryset and to reduce the amount
        of queries that are executed when the queryset is evaluated and the objects are
        accessed or serialized.

        :param queryset: The queryset to enhance.
        :return: The enhanced queryset.
        """

        return queryset

    def enhance_and_filter_queryset_for_workspaces(
        self,
        queryset: QuerySet["Application"],
        user: "AbstractUser",
        workspaces: List["Workspace"],
    ) -> QuerySet["Application"]:
        """
        Same as `enhance_queryset` but also filters the queryset based on the user's
        permissions. The queryset can hold the applications of several workspaces so
        the nested permission filtering can be batched across all of them at once.

        :param queryset: The queryset to enhance and filter, containing applications of
            all the given workspaces.
        :param user: The user that is trying to access the queryset.
        :param workspaces: The workspaces the queryset is related to.
        :return: The enhanced and filtered queryset.
        """

        return queryset

    def get_published_applications(
        self, workspace: "Workspace"
    ) -> QuerySet["Application"]:
        """
        Return published copies originating from this workspace, including trash.

        Published copies may have no workspace of their own. Each application type
        owns the relationships linking them to their source workspace. Types without
        publication return an empty queryset. This hook does not filter permissions.

        :param workspace: The workspace the source applications belong to.
        :return: Published applications, including copies in the trash.
        """

        return self.model_class.objects_and_trash.none()

    def get_draft_application(self, application: "Application") -> "Application":
        """
        Return the application a published copy was published from, so analytics
        attribute it to the application its workspace members edit. Types without
        publication, and an application that isn't a published copy, return the
        application itself.

        :param application: An application of this type, possibly a published copy.
        :return: The application it was published from, or itself.
        """

        return application

    def get_pending_counts(
        self, users: list["AbstractUser"], applications: list["Application"]
    ) -> dict[int, dict[int, int]]:
        """
        Counts the things in each application waiting for each user to act, like
        tool calls to approve. The count shows next to the application.

        :param users: The signed in users to count for.
        :param applications: The applications to count in, all of this type.
        :return: The count per application id, per user id. Users and applications
            with nothing waiting may be left out.
        """

        return {}

    def get_application_urls(self, application: "Application") -> list[str]:
        """
        Returns the frontend urls of the application if any.
        """

        return []

    @classmethod
    def get_application_id_for_url(cls, url: str) -> int | None:
        """
        Given a URL, returns the application id related to this URL
        or None if None matches.

        :param url: the url to search the application_id for.
        """

        return None

    def serialize_for_regression_testing(
        self, application: "Application"
    ) -> dict | None:
        """
        Optionally serialize the application state for regression snapshot testing.

        Override in subclasses to capture a human-readable, ID-free representation of
        the application structure. Return None to opt this application type out.

        :param application: The specific application instance.
        :return: A serializable dict, or None to skip this application type.
        """

        return None


ApplicationSubClassInstance = TypeVar(
    "ApplicationSubClassInstance", bound="Application"
)


class ApplicationTypeRegistry(
    APIUrlsRegistryMixin,
    ModelRegistryMixin[ApplicationSubClassInstance, ApplicationType],
    Registry[ApplicationType],
    CustomFieldsRegistryMixin,
):
    """
    With the application registry it is possible to register new applications. An
    application is an abstraction made specifically for Baserow. If added to the
    registry a user can create new instances of that application via the app and
    register api related urls.
    """

    name = "application"
    does_not_exist_exception_class = ApplicationTypeDoesNotExist
    already_registered_exception_class = ApplicationTypeAlreadyRegistered


@dataclasses.dataclass(frozen=True)
class WorkspaceFilterDecision:
    """
    The decision of a permission manager for one workspace when filtering a
    queryset across multiple workspaces at once. See
    `PermissionManagerType.filter_queryset_for_workspaces`.
    """

    q: Optional[Q] = None
    """
    An extra filter to apply to the rows belonging to this workspace. `None` means the
    manager doesn't restrict the rows of this workspace.

    All decisions are combined into a single `filter` call, so the Q must be self
    contained, like a filter on the row ids or a subquery. A condition spanning a multi
    valued relation can behave differently than it would with a sequential `filter`
    call and must be expressed as a subquery instead.
    """

    deny: bool = False
    """
    If True, none of this workspace's rows are visible. A denied workspace is final: no
    later permission manager is consulted for it.
    """

    stop: bool = False
    """
    If True, no later permission manager is consulted for this workspace, like the
    `(queryset, True)` return value of `filter_queryset`.
    """


WORKSPACE_FILTER_ALLOW_ALL = WorkspaceFilterDecision(stop=True)
WORKSPACE_FILTER_DENY_ALL = WorkspaceFilterDecision(deny=True)


class PermissionManagerType(abc.ABC, Instance):
    """
    A permission manager is responsible to permit or disallow a specific operation
    according to the given context.

    A permission manager is also responsible to generate the data sent to the
    frontend to make it check the permission.

    And finally, a permission manager can filter the list querysets
    to remove disallowed objects from this list.

    See each PermissionManager method and `CoreHandler` methods for more details.
    """

    # A list of subject types that are supported by this permission manager.
    supported_actor_types = []

    def actor_is_supported(self, actor: Actor):
        """
        Returns whether the actor given in parameter is handled by this manager type or
        not.
        """

        actor_type = subject_type_registry.get_by_model(actor)
        return actor_type.type in self.supported_actor_types

    def check_permissions(
        self,
        actor: Actor,
        operation_name: str,
        workspace: Optional["Workspace"] = None,
        context: Optional[Any] = None,
        include_trash: bool = False,
    ) -> Optional[bool]:
        """
        This method is a helper to check permission with this permission manager when
        you need to do only one check. It calls `.check_multiple_permissions` behind
        the scene.

        It:
            - returns `True` if the operation is permitted given the other parameters
            - raise a `PermissionException` exception if the operation is disallowed
            - return `None` if the pre-condition required by the permission manager
              are not met.

        :param actor: The actor who wants to execute the operation. Generally a `User`,
            but can be a `Token`.
        :param operation_name: The operation name the actor wants to execute.
        :param workspace: The optional workspace in which  the operation takes place.
        :param context: The optional object affected by the operation. For instance
            if you are updating a `Table` object, the context is this `Table` object.
        :param include_trash: If true then also checks if the given workspace has been
            trashed instead of raising a DoesNotExist exception.
        :raise PermissionException: If the operation is disallowed.
        :return: `True` if the operation is permitted, None if the permission manager
            can't decide.
        """

        check = PermissionCheck(actor, operation_name, context)
        result = self.check_multiple_permissions(
            [check],
            workspace,
            include_trash=include_trash,
        ).get(check, None)

        if isinstance(result, PermissionException):
            raise result

        return result

    @abc.abstractmethod
    def check_multiple_permissions(
        self,
        checks: List[PermissionCheck],
        workspace: "Workspace" = None,
        include_trash: bool = False,
    ) -> Dict[PermissionCheck, Union[bool, PermissionException]]:
        """
        This method is called each time multiple permissions are checked at once
        by the `CoreHandler().check_multiple_permissions()` method if the current
        permission manager is listed in the `settings.PERMISSION_MANAGERS` list.

        It should return a map (dict) with for each check as key, if the related
        triplet (actor, permission_name, scope) is allowed (True) or disallowed
        (A permission exception).
        If a check is omitted in the result, it means that the check is not supported
        by this permission manager.

        This method MUST be implemented by each permission manager type.

        :param checks: The list of check to do. Each check is a triplet of
            (actor, permission_name, scope).
        :param workspace: The optional workspace in which the operations take place.
        :param include_trash: If true then also checks if the given workspace has been
            trashed instead of raising a DoesNotExist exception.
        :return: A dictionary with one entry for each check of the parameter as key and
            whether the operation is allowed or not as value. Check entries can be
            omitted in the response dict if the check allowance can't be decided by this
            permission manager.
        """

        raise NotImplementedError(
            "Must be implemented by the specific application type"
        )

    def get_permissions_object(
        self, actor: Actor, workspace: Optional["Workspace"] = None
    ) -> Any:
        """
        This method should return the data necessary to easily check a permission from
        a client. This object can be used for instance from the frontend to hide or
        show UI element accordingly to the user permissions.
        The data set returned must contain all the necessary information to prevent and
        the client shouldn't have to get more data to decide.

        This method is called when the `CoreHandler().get_permissions()` is called,
        if the permission manager is listed in the `settings.PERMISSION_MANAGERS`.
        It can return `None` if this permission manager is not relevant for the given
        actor/workspace for some reason.

        By default this method returns None.

        :param actor: The actor whom we want to compute the permission object for.
        :param workspace: The optional workspace into which we want to compute the
            permission object.
        :return: The permission object or None.
        """

        return None

    def filter_queryset(
        self,
        actor: Actor,
        operation_name: str,
        queryset: QuerySet,
        workspace: Optional["Workspace"] = None,
    ) -> QuerySet:
        """
        This method allows a permission manager to filter a given queryset accordingly
        to the actor permissions in the specified context. The
        `CoreHandler().filter_queryset()` method calls each permission manager listed in
        `settings.PERMISSION_MANAGERS` to successively filter the given queryset.

        :param actor: The actor whom we want to filter the queryset for.
            Generally a `User` but can be a Token.
        :param operation_name: The operation name for which we want to filter the
            queryset for.
        :param queryset: The base queryset where the permission filter must be
            applied to.
        :param workspace: An optional workspace into which the operation takes place.
        :return: The queryset potentially filtered.
        """

    def filter_queryset_for_workspaces(
        self,
        actor: Actor,
        operation_name: str,
        queryset: QuerySet,
        workspaces: List["Workspace"],
    ) -> Optional[Dict[int, WorkspaceFilterDecision]]:
        """
        Multi workspace version of `filter_queryset` used by
        `CoreHandler().filter_queryset_for_workspaces()` when a queryset spanning
        multiple workspaces must be filtered in one pass. Instead of returning a
        queryset, it returns a `WorkspaceFilterDecision` per workspace id. Workspaces
        omitted from the result are not restricted by this manager. Returning `None`
        means the manager has no opinion at all.

        Like `filter_queryset`, a permission manager can only ever restrict the rows,
        never add any. A denied workspace is therefore final and later managers aren't
        consulted for it anymore.

        The default implementation delegates to the single workspace `filter_queryset`
        per workspace so existing permission managers keep working unchanged, only
        without the performance benefit of batching. A `filter_queryset` returning the
        exact queryset object it received is interpreted as "no restriction"; returning
        an equal but cloned queryset is interpreted as a restriction and translated into
        a subquery.

        :param actor: The actor whom we want to filter the queryset for.
        :param operation_name: The operation name for which we want to filter the
            queryset for.
        :param queryset: The base queryset, containing rows of all the given workspaces,
            the decisions apply to.
        :param workspaces: The workspaces to decide for.
        :return: A dict mapping workspace ids to decisions, or None.
        """

        # `filter_queryset` can also be assigned on the instance, tests do this for
        # example, so the implementation can't be detected on the class alone.
        filter_queryset = self.filter_queryset
        if (
            getattr(filter_queryset, "__func__", filter_queryset)
            is PermissionManagerType.filter_queryset
        ):
            # The manager doesn't implement `filter_queryset`, so there is
            # nothing to fall back to.
            return None

        object_scope = operation_type_registry.get(operation_name).object_scope

        decisions = {}
        for workspace in workspaces:
            if len(workspaces) == 1:
                # A single workspace queryset only contains that workspace's rows, so it
                # can be passed as is, exactly like `filter_queryset` always received
                # it.
                workspace_queryset = queryset
            else:
                # Restrict the queryset to the workspace so the translated condition
                # below stays bounded to that workspace's rows.
                workspace_queryset = queryset.filter(
                    object_scope.get_filter_for_scopes([workspace])
                )
            result = self.filter_queryset(
                actor, operation_name, workspace_queryset, workspace=workspace
            )

            if result is None:
                continue

            if isinstance(result, tuple):
                filtered_queryset, stop = result
            else:
                filtered_queryset, stop = result, False

            if filtered_queryset is workspace_queryset:
                if stop:
                    decisions[workspace.id] = WORKSPACE_FILTER_ALLOW_ALL
                continue

            if filtered_queryset.query.is_empty():
                decisions[workspace.id] = WorkspaceFilterDecision(deny=True, stop=stop)
            else:
                # The permission managers only ever restrict the queryset, so the
                # filtered result can safely be translated into an extra condition on
                # this workspace's rows.
                decisions[workspace.id] = WorkspaceFilterDecision(
                    q=Q(pk__in=filtered_queryset.values("pk")), stop=stop
                )

        return decisions or None

    def get_workspace_user_role_uid(
        self, workspace_user: "WorkspaceUser"
    ) -> Optional[str]:
        """Resolve a workspace user's role UID, or defer to another manager."""

        return self.get_workspace_role_uid(
            workspace_user.permissions, workspace_user.workspace
        )

    def get_workspace_role_uid(
        self, role_uid: str, workspace: "Workspace"
    ) -> Optional[str]:
        """Resolve a role UID for the workspace, or defer to another manager."""

        return None

    def get_roles(self) -> List:
        """
        Get all the roles available for your permissions system
        """

        return []

    def is_workspace_role_uid_valid(
        self, role_uid: str, workspace: "Workspace"
    ) -> Optional[bool]:
        """
        Return whether the role uid can be given to a workspace member, or None to
        defer to the next permission manager.

        :param role_uid: The role uid stored in the `permissions` value.
        :param workspace: The workspace the role is given in.
        """

        return None

    def is_workspace_role_upgrade(
        self, current_role_uid: str, new_role_uid: str, workspace: "Workspace"
    ) -> Optional[bool]:
        """
        Return whether the new role gives a workspace member everything their
        current role does and more, or None to defer to the next permission manager.

        :param current_role_uid: The role uid the member currently has.
        :param new_role_uid: The role uid the member would get instead.
        :param workspace: The workspace the roles are given in.
        """

        return None


class PermissionManagerTypeRegistry(Registry[PermissionManagerType]):
    """
    This registry contains all the permission manager used to handle permissions in
    Baserow. A permission manager must then be listed in the
    `settings.PERMISSION_MANAGERS` variable to be used by the `CoreHandler` methods.
    """

    name = "permission_manager"

    does_not_exist_exception_class = PermissionManagerTypeDoesNotExist
    already_registered_exception_class = PermissionManagerTypeAlreadyRegistered


class InvitationLinkScopeType(Instance, abc.ABC):
    """
    Lets a permanent invitation link target one object of the workspace, like a
    table, instead of the workspace itself. The type is the name of the object scope
    type of the objects it handles. A link to an object whose scope type isn't
    registered here can't be used.
    """

    @abc.abstractmethod
    def is_usable(self, invitation_link: "WorkspaceInvitationLink") -> bool:
        """
        Whether people can join through the link, which they can't anymore once
        its object is trashed for example.

        :param invitation_link: The link that targets an object of this type.
        """

    def get_usable_invitation_links(
        self, invitation_links: List["WorkspaceInvitationLink"]
    ) -> List["WorkspaceInvitationLink"]:
        """
        Returns the links among the given ones that people can join through, like
        `is_usable` does for one link. Types can override it to check all the links
        of a workspace at once.

        :param invitation_links: Links of one workspace that target an object of
            this type, with their `scope` loaded.
        :return: The usable links, in the same order.
        """

        return [link for link in invitation_links if self.is_usable(link)]

    @abc.abstractmethod
    def get_newcomer_permissions(
        self, invitation_link: "WorkspaceInvitationLink"
    ) -> str:
        """
        Returns the workspace permissions of someone who joins the workspace through
        the link. They only get the role of the link on its object.

        :param invitation_link: The link that targets an object of this type.
        """

    @abc.abstractmethod
    def get_raised_role(
        self, user: "AbstractUser", invitation_link: "WorkspaceInvitationLink"
    ) -> Optional[str]:
        """
        Returns the role uid a member of the workspace currently has on the object
        of the link, if the role of the link would raise it.

        :param user: The member who opened the link.
        :param invitation_link: The link that targets an object of this type.
        :return: The current role uid on the object, or None if the role of the link
            doesn't give the member more than they already have there.
        """

    def adds_member(
        self, user: "AbstractUser", invitation_link: "WorkspaceInvitationLink"
    ) -> bool:
        """
        Whether joining through the link adds a member of the workspace to the
        object of the link itself, like a team, instead of giving them a role on
        it. Such a join can't be compared with the role the member has, so they
        confirm it without a role upgrade.

        :param user: A member of the workspace of the link.
        :param invitation_link: The link that targets an object of this type.
        :return: True if joining would add the member to the object.
        """

        return False

    @abc.abstractmethod
    def give_role(
        self, user: "AbstractUser", invitation_link: "WorkspaceInvitationLink"
    ):
        """
        Gives the member what the link grants on its object: the role of the link
        on it, or a place in it when the link adds members to the object.

        :param user: The member who joins through the link.
        :param invitation_link: The link that targets an object of this type.
        """

    @abc.abstractmethod
    def get_manage_permission_checks(
        self, user: "AbstractUser", invitation_link: "WorkspaceInvitationLink"
    ) -> List[PermissionCheck]:
        """
        Returns the permission checks that the user must all pass to manage the
        link, the same ones that guard changing and deleting it. They let the links
        of a workspace that the user can manage be listed with one batched check.

        :param user: The user who wants to manage the link.
        :param invitation_link: The link that targets an object of this type.
        :return: The checks that must all be allowed.
        """

    def get_scope_data(
        self, invitation_links: List["WorkspaceInvitationLink"]
    ) -> Dict[int, Dict[str, Any]]:
        """
        Returns what the frontend needs to show the object of each link, like its
        name, by link id. The links all target an object of this type and have
        their `scope` loaded.

        :param invitation_links: The links that target an object of this type.
        :return: A dict with the data of the object of each link, by link id.
        """

        return {
            invitation_link.id: {
                "id": invitation_link.scope_id,
                "name": invitation_link.scope.name,
            }
            for invitation_link in invitation_links
        }


class InvitationLinkScopeTypeRegistry(Registry[InvitationLinkScopeType]):
    """
    Contains the types of objects inside a workspace that permanent invitation links
    can target.
    """

    name = "invitation_link_scope"


class ObjectScopeType(Instance, ModelInstanceMixin):
    """
    This type describe an object scope in Baserow. This is useful if you need to know
    the object hierarchy. This hierarchy is used by the permission system, for example,
    to determine if a context object is included by a given scope.
    It can also be used to list all context object of a scope included by another scope.

    An `ObjectScopeType` must be registered for each object that can be a scope or a
    context.
    """

    def get_parent_scope(self) -> Optional["ObjectScopeType"]:
        """
        Returns the parent scope of the current scope.

        :return: the parent `ObjectScopeType` or `None` if it's a root scope.
        """

        return None

    def get_parent_scopes(self) -> List["ObjectScopeType"]:
        """
        Returns the parent scope of the current scope.

        :return: the parent `ObjectScopeType` or `None` if it's a root scope.
        """

        parent_scope = self.get_parent_scope()
        if not parent_scope:
            return []

        return [parent_scope] + parent_scope.get_parent_scopes()

    def get_parents(self, context: ContextObject) -> List[ContextObject]:
        """
        Returns all ancestors of the given context which belongs to the current
        scope.

        :param context: The context object which we want the ancestors for. This object
            must belong to the current scope.
        :return: the list of parent objects if it's a root object.
        """

        parent = context.get_parent()

        if parent is None:
            return []

        parents = self.get_parent_scope().get_parents(parent)
        parents.append(parent)

        return parents

    def get_all_context_objects_in_scope(self, scope: ScopeObject) -> Iterable:
        """
        Returns the list of context object belonging to the current scope that are
        included in the scope object given in parameter.

        :param scope: The scope into which we want the context objects for.
        :return: An iterable containing the context objects for the given scope.
        """

        return self.get_objects_in_scopes([scope])[scope]

    def get_filter_for_scope_type(
        self, scope_type: "ObjectScopeType", scopes: List[Any]
    ) -> Q:
        """
        Returns the filter to apply to the queryset that selects all the context
        objects included in the given scopes.
        All the scopes must be members of the given scope type.

        :param scope_type: The scope type the scopes belongs to.
        :param scopes: The scopes objects we want the context object for.
        :return: A Q object that can be used in a filter operation.
        """

        raise NotImplementedError(
            f"Must be implemented by the specific type <{self.type}>"
        )

    def get_base_queryset(self, include_trash: bool = False) -> QuerySet:
        """
        :params include_trash: If true then also includes trashed objects in the
            queryset. Needed to verify if a user needs to be included in the recipient
            list of a deleted_* signal.
        Returns the base queryset for the objects of this scope
        """

        model_manager = self.model_class.objects
        if include_trash and hasattr(self.model_class, "objects_and_trash"):
            model_manager = self.model_class.objects_and_trash
        return model_manager.order_by().all()

    def get_enhanced_queryset(self, include_trash: bool = False) -> QuerySet:
        """
        :params include_trash: If true then also includes trashed objects in the
            queryset. Needed to verify if a user needs to be included in the recipient
            list of a deleted_* signal.
        Returns the enhanced queryset for the objects of this scope enhanced for better
        performances.
        """

        return self.get_base_queryset(include_trash=include_trash)

    def are_objects_child_of(
        self, child_objects: List[Any], parent_object: ScopeObject
    ) -> List[bool]:
        """
        Checks whether the given list of objects are all children of the given
        parent object.

        :param child_objects: The list of objects we want to check the scope belonging.
        :param parent_object: The parent object. The parent object must be an instance
            of the current model_class.
        :return: A boolean list that represents whether the object is child of the given
            parent for each object from parameter.
        """

        if not all([self.contains(child) for child in child_objects]):
            raise TypeError(
                f"The given child objects must be instance of {self.model_class}"
            )

        ids_in_scope = (
            self.get_base_queryset()
            .filter(self.get_filter_for_scopes(scopes=[parent_object]))
            .values_list("id", flat=True)
        )

        return [o.id in ids_in_scope for o in child_objects]

    def get_filter_for_scopes(self, scopes: List[Any]) -> Dict[Any, Any]:
        """
        Computes the filter to apply get all the objects instance of `self.model_class`
        included in the given scopes.

        :param scopes: A list of scopes we want the object for.
        :return: A Q object filter.
        """

        # Workspace scope by types to use `.get_filter_for_scope_type` later
        scope_by_types = defaultdict(set)
        for s in scopes:
            scope_by_types[object_scope_type_registry.get_by_model(s)].add(s)

        union_query = Q(id__in=[])

        for scope_type, scopes in scope_by_types.items():
            if scope_type.type == self.type:
                # Simple case: the scope type is the same as this one
                # Just filter by id
                union_query |= Q(id__in=[s.id for s in scopes])
            else:
                # Otherwise it's a parent scope. We add a part to the query_parts
                union_query |= self.get_filter_for_scope_type(scope_type, scopes)

        return union_query

    def get_objects_in_scopes(self, scopes: List[Any]) -> Dict[Any, Any]:
        """
        Computes the list of all objects, instance of the model_class property
        included in the given scopes.

        :param scopes: A list of scopes we want the object for.
        :return: A dict where the keys are the given scopes and the value is a list
          of the child objects of each scope.
        """

        objects_per_scope = {}
        parent_scope_types = set()

        parent_scopes = []
        for scope in scopes:
            object_scope_type = object_scope_type_registry.get_by_model(scope)
            if object_scope_type.type == self.type:
                # Scope of the same type doesn't need to be queried
                objects_per_scope[scope] = set([scope])
            else:
                parent_scopes.append(scope)
                objects_per_scope[scope] = set()
                parent_scope_types.add(object_scope_type)

        if parent_scopes:
            scopes_by_type = defaultdict(list)
            for scope in parent_scopes:
                scopes_by_type[object_scope_type_registry.get_by_model(scope)].append(
                    scope
                )

            enhanced_queryset = self.get_enhanced_queryset()
            ordering = (
                enhanced_queryset.query.order_by
                or enhanced_queryset.model._meta.ordering
            )

            branches = [
                enhanced_queryset.filter(
                    self.get_filter_for_scope_type(scope_type, typed_scopes)
                ).order_by()
                for scope_type, typed_scopes in scopes_by_type.items()
            ]
            combined = (
                branches[0] if len(branches) == 1 else branches[0].union(*branches[1:])
            )
            combined = combined.order_by(*ordering)
            query_result = list(combined)

            # We have all the objects in the queryset, but now we want to sort them
            # into buckets per original scope they are a child of.
            for obj in query_result:
                for scope_type in parent_scope_types:
                    parent_scope = object_scope_type_registry.get_parent(
                        obj, at_scope_type=scope_type
                    )
                    if parent_scope in objects_per_scope:
                        objects_per_scope[parent_scope].add(obj)

        return objects_per_scope

    def contains(self, context: ContextObject):
        """
        Returns True if the context is one object of this context.

        :param context: The context to test
        :return: True if the ObjectScopeType of the context is the same as this one.
        """

        context_scope_type = object_scope_type_registry.get_by_model(context)
        return context_scope_type.type == self.type

    @cached_property
    def level(self) -> int:
        """
        Returns the level of this scope in the full object hierarchy. The level is the
        number of ancestor to get to the root object.

        :return: The level of the scope.
        """

        parent = self.get_parent_scope()
        if parent is None:
            return 0
        else:
            return parent.level + 1


class ObjectScopeTypeRegistry(
    Registry[ObjectScopeType], ModelRegistryMixin[Any, ObjectScopeType]
):
    """
    This registry contains all `ObjectScopeType`. It also proposes a set of methods
    useful to go through the full object/scope hierarchy.
    """

    name = "object_scope"

    def get_parent(self, context, at_scope_type=None):
        """
        Returns the parent object of the given context.

        :param context: The context object we want the parent for.
        :param at_scope_type: A parent scope at which you want the parent.
        :return: if the `at_scope_type` is not set: the parent object or `None` if it's
            a root object. If at_scope_type is set, the ancestor for which scope_type
            matches at_scope_type or None if no parents match.
        """

        context_scope_type = self.get_by_model(context)
        if at_scope_type:
            if at_scope_type.type == context_scope_type.type:
                return context
            else:
                parent_scope = context.get_parent()
                if parent_scope is None:
                    return None
                else:
                    return self.get_parent(parent_scope, at_scope_type=at_scope_type)
        else:
            return context.get_parent()

    def scope_includes_context(
        self,
        scope: ScopeObject,
        context: ContextObject,
        scope_type: Optional[ObjectScopeType] = None,
    ) -> bool:
        """
        Checks whether a scope object includes the given context.

        :param scope: The scope object.
        :param context: A context object.
        :scope_type: An optional `ObjectScopeType` that is used mainly for performance
            reason.
        :return: True if the context is included in the given scope object.
        """

        if context is None:
            return False

        scope_type = scope_type or self.get_by_model(scope)

        context_scope_type = self.get_by_model(context)

        if scope_type == context_scope_type:
            return scope.id == context.id
        else:
            return self.scope_includes_context(
                scope, context.get_parent(), scope_type=scope_type
            )

    def scope_type_includes_scope_type(
        self,
        parent_scope_type: ObjectScopeType,
        child_scope_type: ObjectScopeType,
    ) -> bool:
        """
        Checks whether the parent_scope includes the child_scope.

        :param parent_scope: The scope object or type that should includes the other
            scope.
        :param child_scope: The scope object or type that should be included by the
            other scope.
        :return: True if the parent_scope includes the children scope. False otherwise.
        """

        if child_scope_type is None:
            return False

        if parent_scope_type.type == child_scope_type.type:
            return True
        else:
            return self.scope_type_includes_scope_type(
                parent_scope_type,
                child_scope_type.get_parent_scope(),
            )

    does_not_exist_exception_class = ObjectScopeTypeDoesNotExist
    already_registered_exception_class = ObjectScopeTypeAlreadyRegistered


class SubjectType(abc.ABC, Instance, ModelInstanceMixin):
    """
    This type describes a subject that exists in Baserow. A subject is anything that
    can execute an operation.
    """

    # Interactive users persist undoable actions and get a product analytics person.
    is_interactive_user: bool = False
    # Subjects of this type can be selected in identity and integration usage
    # policies. Each type still validates individual subjects through
    # `are_valid_usage_delegates`.
    can_be_usage_delegate: bool = False

    display_name_field: Optional[str] = None
    lookup_fields = ("id", "pk")
    options_list_operation_type: Optional[str] = None

    def supports_lookup_field(self, field_name: str) -> bool:
        """Return whether this subject type supports lookup by the given field."""

        return field_name in self.lookup_fields

    # Types opting in own workspace role persistence outside RoleAssignment and
    # must implement get_workspace_subjects, get_workspace_role_uids, and
    # set_workspace_role_uid. Other types keep using RoleAssignment records.
    has_direct_workspace_roles: bool = False

    def track_usage(self, subject: Subject) -> None:
        """Record usage when a subject dispatches a service through an integration."""

        pass

    def get_specific_type(self, subject: Subject) -> "SubjectType":
        """
        Returns the subject type that holds the behaviour of the given subject. Only
        subject types whose stored subjects differ in behaviour override this.

        :param subject: A subject stored under this subject type.
        :return: The subject type to ask about the subject.
        """

        return self

    def get_human_subject_type(self) -> "SubjectType":
        """Return the type used for human-only option selection."""
        return self

    def get_usage_delegate_name(self, subject: Subject) -> str:
        """
        Return the name shown for a delegate stored in a usage policy. It must
        match the `subject_name` returned for the subject by its options queryset.

        :param subject: A subject stored in a usage policy.
        :return: The name to display for the delegate.
        """

        return self.get_display_name(subject)

    def get_workspace_subjects(self, workspace: "Workspace", include_trash=False):
        """Return the subjects whose direct roles belong to a workspace.

        :param workspace: The workspace that the returned subjects must belong to.
        :param include_trash: Whether trashed subjects or memberships can be returned.
        :return: The workspace subjects to include in direct-role listings.
        """
        raise NotImplementedError()

    def set_workspace_role_uid(
        self,
        subject: Subject,
        workspace: "Workspace",
        role_uid: str,
        send_signals: bool = True,
    ):
        """Persist a subject's direct role in a workspace.

        :param subject: The subject whose direct role must be changed.
        :param workspace: The workspace in which to change the role.
        :param role_uid: The UID of the direct role to persist.
        :param send_signals: Whether to emit the subject and permission update signals.
        :return: The implementation-specific result of persisting the role.
        """
        raise NotImplementedError()

    def get_display_name(self, subject: Subject) -> str:
        """Return the snapshot-friendly name used to identify a subject."""

        return str(subject)

    def get_type_display_name(self) -> str:
        """Return the human-readable name of this subject type."""

        return self.type

    def get_queryset(self, include_trash: bool = False) -> Optional[QuerySet]:
        """
        Returns the stored subjects of this type, so callers never pick a manager.

        :param include_trash: Whether trashed subjects are returned as well, for
            subject types that can be trashed.
        :return: The subjects, or None when this type is not stored in the database.
        """

        return None

    def get_trashed_subjects_queryset(self) -> Optional[QuerySet]:
        """
        Returns the trashed subjects of this type.

        :return: The trashed subjects, or None when this type cannot be trashed.
        """

        return None

    def get_options_queryset(
        self,
        workspace: Optional["Workspace"] = None,
        search: str = "",
        exclude_ids: Optional[List[int]] = None,
    ) -> Optional[QuerySet]:
        """Return a standardized queryset of selectable subject options."""

        return None

    def get_historical_options_queryset(
        self,
        workspace: Optional["Workspace"] = None,
        search: str = "",
        exclude_ids: Optional[List[int]] = None,
    ) -> Optional[QuerySet]:
        """Return options including subjects retained for historical records."""

        return self.get_options_queryset(
            workspace=workspace, search=search, exclude_ids=exclude_ids
        )

    def get_label(self, subject: Subject) -> str:
        """Return the label shown when this subject is presented as an option."""

        return self.get_display_name(subject)

    def get_workspace_role_uids(
        self,
        subjects: List[Subject],
        workspace: "Workspace",
        include_trash: bool = False,
    ) -> Optional[Dict[int, str]]:
        """Return direct workspace role UIDs for a batch of subjects.

        Only roles belonging to ``workspace`` may be returned. The mapping must be
        keyed by subject ID and can omit subjects that have no matching direct role.

        :param subjects: The subjects whose direct roles should be fetched together.
        :param workspace: The workspace to restrict the role lookup to.
        :param include_trash: Whether trashed subjects or memberships can be used.
        :return: A subject-ID-to-role-UID mapping, or ``None`` when direct workspace
            roles are unsupported by this subject type.
        """

        return None

    def is_workspace_role_fallback(self, role_uid: str) -> bool:
        """Return whether a direct role should defer to inherited roles.

        :param role_uid: The direct workspace role UID to inspect.
        :return: Whether permission managers should use inherited roles instead.
        """

        return False

    def are_workspace_roles_available(
        self, subjects: List[Subject], workspace: "Workspace"
    ) -> List[bool]:
        """Return whether each subject's direct workspace role is available.

        :param subjects: The subjects whose roles should be checked together.
        :param workspace: The workspace in which role availability must be checked.
        :return: Availability flags in the same order as ``subjects``.
        """

        return [True] * len(subjects)

    def are_valid_usage_delegates(
        self, subjects: List[Subject], workspace: "Workspace"
    ) -> List[bool]:
        """Return which subjects may be selected as delegates in this workspace."""
        return self.are_in_workspace(subjects, workspace)

    def is_in_workspace(
        self,
        subject: Subject,
        workspace: "Workspace",
        include_trash: bool = False,
    ) -> bool:
        """
        This function checks if a subject belongs to a workspace
        :param include_trash: Whether trashed workspace memberships should count.
        :return: If the subject belongs to the workspace
        """

        return self.are_in_workspace([subject], workspace, include_trash=include_trash)[
            0
        ]

    @abc.abstractmethod
    def are_in_workspace(
        self,
        subjects: List[Subject],
        workspace: "Workspace",
        include_trash: bool = False,
    ) -> List[bool]:
        """
        This function checks if the subjects belongs to a workspace
        :param include_trash: Whether trashed workspace memberships should count.
        :return: a list of bool. For each index whether the user at the same index
            belongs to the workspace or not
        """

        pass

    @abc.abstractmethod
    def get_serializer(self, model_instance, **kwargs) -> Serializer:
        """
        This function can be used to generate different serializers based on the type
        of subject that is being serialized
        :param model_instance: instance of a subject
        :param kwargs: additional kwargs that are parsed to serializer
        :return: the correct serializer for the subject
        """

        pass

    def get_usage_delegate_members(
        self, subject_ids: set[int], workspace: "Workspace", actors: set[Subject]
    ) -> dict[int, set[int]]:
        """Resolve users represented by grants of this type in the given workspace.

        Direct grants can use the actors being checked instead of loading every
        delegate in a policy. Other types resolve their subjects in bulk.
        """
        from baserow.core.handler import CoreHandler

        resolved = CoreHandler.get_subjects(
            [(self.type, subject_id) for subject_id in subject_ids], with_cache=True
        )
        subjects = [subject for subject in resolved.values() if subject is not None]
        if not subjects:
            return {}
        valid = self.are_valid_usage_delegates(subjects, workspace)
        return self.get_user_ids_included_in_subjects(
            [
                subject
                for subject, allowed in zip(subjects, valid, strict=True)
                if allowed
            ]
        )

    def get_user_ids_included_in_subjects(
        self, subjects: List[Subject]
    ) -> dict[int, set[int]]:
        """Resolve included user IDs in bulk when the subject type supports it."""
        return {
            subject.id: {
                user.id for user in self.get_users_included_in_subject(subject)
            }
            for subject in subjects
        }

    @abc.abstractmethod
    def get_users_included_in_subject(self, subject) -> List["AbstractUser"]:
        """
        Returns a list of Users which are associated with this subject.
        And associated user is any user that receives permissions in Baserow based
        on their link to this subject.
        :param subject: The subject we are trying to find the associated users for
        :return: All the associated users
        """

        pass


class SubjectTypeRegistry(Registry[SubjectType], ModelRegistryMixin[Any, SubjectType]):
    """
    This registry holds all the different subject types used across Baserow.
    """

    name = "subject"
    does_not_exist_exception_class = SubjectTypeNotExist

    @staticmethod
    def role_cache_key(actor_type: str, actor_id: int, workspace_id: int) -> str:
        """Scope a cached workspace role to the actor type as well as its ID."""
        return f"workspace_role_{actor_type}_{actor_id}_{workspace_id}"

    def get_workspace_role_uids_by_actor(self, actors, workspace, include_trash=False):
        """Share live membership inputs between role checks and delegation checks."""
        if include_trash:
            return self._load_workspace_role_uids(actors, workspace, include_trash=True)
        roles = None

        def load(actor):
            """Resolve all actors together on the first role cache miss."""
            nonlocal roles
            if roles is None:
                roles = self._load_workspace_role_uids(actors, workspace)
            return roles.get(actor)

        return {
            actor: local_cache.get(
                self.role_cache_key(
                    self.get_by_model(actor).type, actor.id, workspace.id
                ),
                partial(load, actor),
            )
            for actor in actors
        }

    def _load_workspace_role_uids(
        self, actors, workspace: "Workspace", include_trash: bool = False
    ):
        """Return workspace role UIDs while batching actors by subject type."""

        actors_by_subject_type = defaultdict(list)
        for actor in actors:
            actors_by_subject_type[self.get_by_model(actor)].append(actor)

        role_uids_by_actor = {}
        for subject_type, subjects in actors_by_subject_type.items():
            role_uids_by_subject_id = subject_type.get_workspace_role_uids(
                subjects, workspace, include_trash=include_trash
            )
            if role_uids_by_subject_id is not None:
                role_uids_by_actor.update(
                    {
                        subject: role_uids_by_subject_id[subject.id]
                        for subject in subjects
                        if subject.id in role_uids_by_subject_id
                    }
                )
        return role_uids_by_actor

    def get_by_content_type(self, content_type: "ContentType") -> SubjectType:
        """
        Returns the subject type of the subjects stored under the given content type.

        :param content_type: The content type of a stored subject reference.
        :raises SubjectTypeNotExist: When no subject type is registered for it.
        :return: The subject type.
        """

        return self.get_for_class(content_type.model_class())

    def get_specific_type(self, subject: Subject) -> SubjectType:
        """
        Returns the subject type that holds the behaviour of the given subject, for
        code that needs what differs between the subjects stored under one type.

        :param subject: The subject.
        :raises SubjectTypeNotExist: When no subject type is registered for it.
        :return: The specific subject type.
        """

        return self.get_by_model(subject).get_specific_type(subject)

    def get_serializer(self, model_instance, **kwargs) -> Serializer:
        """
        This function is used to get the correct serializer for a given subject model
        instance. A SubjectType has to implement the `get_serializer` method in order
        to be serialized.
        :param model_instance: Instance of a subject
        :param kwargs: Additional kwargs passed to the serializer
        :return: The correct subject serializer
        """

        instance_type = self.get_by_model(model_instance)
        return instance_type.get_serializer(model_instance, **kwargs)

    def get_subject(
        self, type_name: str, subject_id: int, include_trash: bool = False
    ) -> Optional[Subject]:
        """
        Returns the subject stored as a type and id pair.

        :param type_name: The subject type, for example `auth.User`.
        :param subject_id: The id of the subject.
        :param include_trash: Whether a trashed subject is returned as well, for
            subject types that can be trashed.
        :return: The subject, or None when it no longer exists or its type is not
            stored in the database.
        """

        queryset = self.get(type_name).get_queryset(include_trash=include_trash)
        return None if queryset is None else queryset.filter(id=subject_id).first()

    def get_trashed_subjects_q(self) -> Q:
        """
        Matches rows whose `subject_type` and `subject_id` point at a trashed subject.

        :return: The condition, pairing both fields because IDs overlap across types.
        """

        trashed_subjects = Q()
        for subject_type in self.get_all():
            queryset = subject_type.get_trashed_subjects_queryset()
            if queryset is not None:
                trashed_subjects |= Q(
                    subject_type=subject_type.get_content_type(),
                    subject_id__in=queryset.values("id"),
                )
        return trashed_subjects


class OperationType(abc.ABC, Instance):
    """
    An `OperationType` represent an `Operation` an actor can do on a `ContextObject`.

    An OperationType must define a context_scope_name which is the name of the
    `ObjectScopeType` matching the context scope type related to the `ContextObject`

    Optionally an object_scope_name can be define to for list operations to express
    the scope of listed objects sometimes necessary for queryset filtering by the
    permission manager.
    """

    @classmethod
    @property
    @abc.abstractmethod
    def type(cls) -> str:
        """
        Should be a unique lowercase string used to identify this type.
        """

        pass

    @classmethod
    @property
    @abc.abstractmethod
    def context_scope_name(cls) -> str:
        """
        An operation is executed on a context in Baserow. For example the list_fields
        operation is executed on a table as it's context. Provide the context_scope_name
        here which matches a ObjectScopeType in the object_scope_type_registry.
        """

        pass

    object_scope_name: Optional[str] = None

    @cached_property
    def context_scope(self) -> ObjectScopeType:
        """
        Returns the `ObjectScopeType` related to the context_scope_name.
        """

        return object_scope_type_registry.get(self.context_scope_name)

    @cached_property
    def object_scope(self):
        """
        Returns the `ObjectScopeType` related to the object_scope_name. If the
        object_scope_name is not defined, then the object_scope is the same as the
        context_scope.
        """

        if self.object_scope_name:
            return object_scope_type_registry.get(self.object_scope_name)
        else:
            return self.context_scope


class OperationTypeRegistry(Registry[OperationType]):
    """
    Contains all the registered operation. For each registered operation, an Operation
    object is created in the database.
    """

    name = "operation"

    does_not_exist_exception_class = OperationTypeDoesNotExist
    already_registered_exception_class = OperationTypeAlreadyRegistered


class SerializationProcessorType(abc.ABC, Instance):
    """
    A registry instance that allows records to be annotated to the
    `import_serialized` and `export_serialized` methods.
    """

    @classmethod
    def import_serialized(
        cls,
        workspace: "Workspace",
        scope: SerializationProcessorScope,
        serialized_scope: dict,
        import_export_config: ImportExportConfig,
    ):
        """
        A hook which is called after an application subclass or table has been
        imported, allowing us to import additional data in `serialized_scope`.
        """

        pass

    @classmethod
    def export_serialized(
        cls,
        workspace: "Workspace",
        scope: SerializationProcessorScope,
        import_export_config: ImportExportConfig,
    ) -> Optional[Dict[str, Any]]:
        """
        A hook which is called after an application subclass or table has been
        exported, allowing us to export additional data.
        """

        return None


class SerializationProcessorRegistry(Registry[SerializationProcessorType]):
    """
    A registry which offers the ability to hook into application subclass
    and table post-`export_serialized` and post-`import_serialized` calls to
    perform serialization processing.
    """

    name = "serialization_processors"


class EmailContextType(abc.ABC, Instance):
    """
    An `EmailContextType` represents a context in which an email can be sent.
    """

    def get_context(self):
        raise NotImplementedError(
            "Must be implemented by the specific email context type"
        )


class EmailContextRegistry(Registry[EmailContextType]):
    name = "email_context"

    def get_context(self):
        """
        Return the context used to render the email template.
        Be aware that the order used to register the email context is important,
        because contexts are merged in the order they are registered.
        """

        context = {}
        for email_context in self.registry.values():
            context.update(**email_context.get_context())
        return context


class LastViewedItemType(CustomFieldsInstanceMixin, ModelInstanceMixin, Instance):
    """
    A leaf item whose "last viewed" moments are tracked per user, like a view or a
    builder page. Only leaves are registered: applications and workspaces derive
    their value from their children.
    """

    list_operation_type: str = None
    """
    The list operation whose object scope is `model_class`. Used to filter the items
    a user may see when listing what was recently viewed, so RBAC and the other
    permission managers apply exactly like in the regular list endpoints.
    """

    serializer_field_names = ["id", "name"]
    """
    The fields of `model_class` exposed by the recently viewed listing. Types add
    what the frontend needs to navigate to the item, like the table of a view.
    """

    def get_visible_queryset(self) -> QuerySet:
        """
        Items that exist and are not trashed, also not through a trashed parent.
        Membership and permissions are deliberately not part of it: the listing
        applies them once for all types, and the write path adds the membership
        check in `get_queryset_for_user`.

        :return: The items that can be shown to anyone with access.
        """

        raise NotImplementedError

    def get_queryset_for_user(self, user_id: int) -> QuerySet:
        """
        Resolves an item that is about to be recorded as viewed. It must leave out
        trashed items, items under a trashed parent and items in workspaces the
        user is not a member of, because the "loaded" endpoints also serve template
        previews. Use `select_related` for what the getters below need.

        :param user_id: The id of the user that opened the item.
        :return: The items the user can have viewed.
        """

        raise NotImplementedError

    def get_application_id(self, instance) -> int:
        """
        :param instance: An item fetched with `get_queryset_for_user`.
        :return: The id of the application the item belongs to.
        """

        raise NotImplementedError

    def get_workspace_id(self, instance) -> int:
        """
        :param instance: An item fetched with `get_queryset_for_user`.
        :return: The id of the workspace the item belongs to.
        """

        raise NotImplementedError

    def get_sub_types(self) -> List[str]:
        """
        A type whose items are polymorphic, like a view, exposes the sub types here
        so they can be filtered on individually. The sub type is never stored with
        the last viewed row because the item already knows its own type.

        :return: The sub type names, empty when the items are homogeneous.
        """

        return []

    def filter_queryset_by_sub_types(
        self, queryset: QuerySet, sub_types: Iterable[str]
    ) -> QuerySet:
        """
        Only called for types with sub types.

        :param queryset: A queryset of `model_class`.
        :param sub_types: A subset of `get_sub_types()`.
        :return: The queryset limited to items of those sub types.
        """

        raise NotImplementedError

    def get_sub_type(self, instance) -> Optional[str]:
        """
        :param instance: An item fetched with `enhance_list_queryset`.
        :return: The sub type of the item, `None` for homogeneous types.
        """

        return None

    def enhance_list_queryset(self, queryset: QuerySet) -> QuerySet:
        """
        Adds the `select_related` the serializer needs, so listing a page of items
        costs one query per type.

        :param queryset: The visible queryset limited to the items of a page.
        :return: The enhanced queryset.
        """

        return queryset

    def get_existing_item_ids_queryset(self) -> QuerySet:
        """
        Items that still exist in any state. Trashed items are intentionally
        included because they can be restored; the rows disappear once an item is
        permanently deleted, see `get_item_ids_of_permanently_deleted`.

        :return: The queryset used to detect stale last viewed rows.
        """

        manager = getattr(self.model_class, "objects_and_trash", None)
        if manager is None:
            manager = self.model_class.objects
        return manager.all()

    def get_item_ids_of_permanently_deleted(
        self, trash_item_type: str, trash_item
    ) -> Iterable[int]:
        """
        Called right before any trash item is permanently deleted, so the rows of
        the items of this type that disappear with it can be removed. Parents
        cascade at the database level without a signal per child, which is why a
        type may have to answer for its parents too.

        :param trash_item_type: The type of the `TrashableItemType` being deleted.
        :param trash_item: The instance being deleted.
        :return: The ids of the items of this type that are gone, empty when the
            deletion is unrelated.
        """

        return []


class LastViewedItemTypeRegistry(
    Registry[LastViewedItemType], ModelRegistryMixin[Any, LastViewedItemType]
):
    name = "last_viewed_item"


# A default plugin and application registry is created here, this is the one that is
# used throughout the whole Baserow application. To add a new plugin or application use
# these registries.
plugin_registry = PluginRegistry()
application_type_registry = ApplicationTypeRegistry()
auth_provider_type_registry = AuthenticationProviderTypeRegistry()

permission_manager_type_registry: PermissionManagerTypeRegistry = (
    PermissionManagerTypeRegistry()
)
invitation_link_scope_type_registry: InvitationLinkScopeTypeRegistry = (
    InvitationLinkScopeTypeRegistry()
)
object_scope_type_registry: ObjectScopeTypeRegistry = ObjectScopeTypeRegistry()
last_viewed_item_type_registry: LastViewedItemTypeRegistry = (
    LastViewedItemTypeRegistry()
)
subject_type_registry: SubjectTypeRegistry = SubjectTypeRegistry()
operation_type_registry: OperationTypeRegistry = OperationTypeRegistry()
serialization_processor_registry: SerializationProcessorRegistry = (
    SerializationProcessorRegistry()
)
email_context_registry: EmailContextRegistry = EmailContextRegistry()
