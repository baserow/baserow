import operator
import secrets
import uuid
from datetime import datetime, timezone
from functools import lru_cache, reduce
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.contrib.postgres.fields import ArrayField
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
from django.db.models import (
    Case,
    Exists,
    ExpressionWrapper,
    F,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    UniqueConstraint,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.db.models.manager import BaseManager
from django.utils.crypto import get_random_string

from django_cte import CTEManager

from baserow.core.context import PRIVATE_LINK_TOKEN_PATTERN
from baserow.core.fields import EncryptedJSONField, EncryptedTextField
from baserow.core.jobs.mixins import (
    JobWithUndoRedoIds,
    JobWithUserIpAddress,
    JobWithWebsocketId,
)
from baserow.core.jobs.models import Job
from baserow.core.managers import make_trash_manager
from baserow.core.user.managers import human_memberships
from baserow.core.user_files.models import UserFile

from .abuse_reports.models import AbuseReport
from .action.models import Action
from .ai_provider.constants import AI_PROVIDER_PLAIN_SETTINGS
from .ai_provider.models import (
    AIProviderConfig,
    AIProviderFeatureSetting,
    AIProviderModel,
)
from .chat_runs.models import ChatRun
from .identities.models import IdentityUsagePermissions
from .integrations.models import Integration, IntegrationUsagePermissions
from .last_viewed.models import UserLastViewedItem
from .managers import NoTrashManager
from .mixins import (
    CreatedAndUpdatedOnMixin,
    HierarchicalModelMixin,
    OrderableMixin,
    ParentWorkspaceTrashableModelMixin,
    PolymorphicContentTypeMixin,
    TrashableModelMixin,
    WithRegistry,
)
from .notifications.models import Notification
from .services.models import Service

__all__ = [
    "ChatRun",
    "Settings",
    "UserLastViewedItem",
    "Workspace",
    "WorkspaceUser",
    "WorkspaceInvitation",
    "WorkspaceInvitationLink",
    "Application",
    "SharedApplication",
    "TemplateCategory",
    "Template",
    "UserLogEntry",
    "TrashEntry",
    "UserFile",
    "Action",
    "Snapshot",
    "DuplicateApplicationJob",
    "InstallTemplateJob",
    "Integration",
    "IdentityUsagePermissions",
    "IntegrationUsagePermissions",
    "Service",
    "Notification",
    "BlacklistedToken",
    "AIProviderConfig",
    "AIProviderFeatureSetting",
    "AIProviderModel",
    "ExportApplicationsJob",
    "ImportApplicationsJob",
    "ImportExportResource",
    "ImportExportTrustedSource",
    "AbuseReport",
]

from baserow.core.trash.registries import (
    DefaultTrashOperationType,
    TrashOperationType,
    trash_operation_type_registry,
)

User = get_user_model()


# The difference between an admin and member right now is that an admin has
# permissions to update, delete and manage the members of a workspace.
WORKSPACE_USER_PERMISSION_ADMIN = "ADMIN"
WORKSPACE_USER_PERMISSION_MEMBER = "MEMBER"


def get_default_application_content_type():
    return ContentType.objects.get_for_model(Application)


def get_default_invitation_link_slug():
    return get_random_string(settings.BASEROW_WORKSPACE_INVITATION_LINK_LENGTH)


class Operation(models.Model):
    """
    An operation
    """

    name = models.CharField(max_length=255, unique=True)


class Settings(models.Model):
    """
    The settings model represents the application wide settings that only admins can
    change. This table can only contain a single row.
    """

    # Keep these in sync with the web-frontend options in
    # web-frontend/modules/core/enums.js
    class EmailVerificationOptions(models.TextChoices):
        NO_VERIFICATION = "no_verification", "no_verification"
        RECOMMENDED = "recommended", "recommended"
        ENFORCED = "enforced", "enforced"

    instance_id = models.SlugField(default=secrets.token_urlsafe)
    allow_new_signups = models.BooleanField(
        default=True,
        help_text="Indicates whether new users can create a new account when signing "
        "up.",
    )
    allow_signups_via_workspace_invitations = models.BooleanField(
        default=True,
        help_text="Indicates whether invited users can create an account when signing "
        "up, even if allow_new_signups is disabled.",
    )
    allow_reset_password = models.BooleanField(
        default=True,
        help_text="Indicates whether users can request a password reset link.",
    )
    allow_global_workspace_creation = models.BooleanField(
        default=True,
        help_text="Indicates whether all users can create workspaces, or just staff.",
    )
    account_deletion_grace_delay = models.PositiveSmallIntegerField(
        default=30,
        help_text=(
            "Number of days after the last login for an account pending deletion "
            "to be deleted"
        ),
    )
    show_admin_signup_page = models.BooleanField(
        default=True,
        help_text="Indicates that there are no admin users in the database yet, "
        "so in the frontend the signup form will be shown instead of the login page.",
    )
    track_workspace_usage = models.BooleanField(
        default=False,
        help_text="Runs a job once per day which calculates per workspace row counts "
        "and file storage usage, displayed on the admin workspace page.",
    )
    show_baserow_help_request = models.BooleanField(
        default=True,
        help_text=(
            "Indicates whether the `We need your help!` message will be shown on the "
            "dashboard"
        ),
    )
    co_branding_logo = models.ForeignKey(
        UserFile,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="Co-branding logo that's placed next to the Baserow logo (176x29).",
    )
    # TODO Remove null=True in a future release.
    email_verification = models.TextField(
        max_length=16,
        null=True,
        choices=EmailVerificationOptions.choices,
        default=EmailVerificationOptions.NO_VERIFICATION,
        help_text="Controls whether user email addresses have to be verified.",
    )
    verify_import_signature = models.BooleanField(
        default=True,
        db_default=True,
        help_text="Indicates whether the signature of imported files should be verified.",
    )
    allow_reporting_abuse = models.BooleanField(
        default=True,
        db_default=True,
        help_text="Indicates whether anonymous visitors can report publicly shared "
        "resources, like views and forms, for abuse.",
    )
    user_templates_require_approval = models.BooleanField(
        default=True,
        db_default=True,
        help_text="Indicates whether a user template must be approved by an admin "
        "before it's publicly listed.",
    )
    allow_user_templates = models.BooleanField(
        default=True,
        db_default=True,
        help_text="Indicates whether user templates can be created, shared, opened "
        "and installed. While off, only instance admins can open, install and "
        "download them.",
    )


class UserProfile(TrashableModelMixin, models.Model):
    """
    User profile to store user specific information that can't be stored in
    default user model.
    """

    class UserType(models.TextChoices):
        HUMAN = "human", "Human"
        IDENTITY = "identity", "Identity"

    user_type = models.CharField(
        max_length=8,
        choices=UserType.choices,
        default=UserType.HUMAN,
        db_default=UserType.HUMAN,
    )
    trashed = models.BooleanField(default=False, db_default=False)
    last_active = models.DateTimeField(null=True, blank=True, db_default=None)

    class Meta:
        indexes = [
            models.Index(
                fields=["user"],
                condition=Q(trashed=True),
                name="core_profile_trashed_idx",
            )
        ]

    # Keep these in sync with the web-frontend options in
    # web-frontend/modules/core/enums.js
    class EmailNotificationFrequencyOptions(models.TextChoices):
        INSTANT = "instant", "instant"
        DAILY = "daily", "daily"
        WEEKLY = "weekly", "weekly"
        NEVER = "never", "never"

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    language = models.TextField(
        max_length=10,
        choices=settings.LANGUAGES,
        default=settings.LANGUAGE_CODE,
        help_text="An ISO 639 language code (with optional variant) "
        "selected by the user. Ex: en-GB.",
    )
    to_be_deleted = models.BooleanField(
        default=False,
        help_text="True if the user is pending deletion. "
        "An automatic task will delete the user after a grace delay.",
    )
    concurrency_limit = models.SmallIntegerField(
        null=True,
        default=None,
        blank=True,
        help_text="An optional per user concurrency limit.",
    )
    timezone = models.CharField(
        max_length=255,
        null=True,
        help_text="The user timezone to use for dates and times.",
    )
    email_notification_frequency = models.TextField(
        max_length=16,
        choices=EmailNotificationFrequencyOptions.choices,
        default=EmailNotificationFrequencyOptions.INSTANT,
    )
    last_notifications_email_sent_at = models.DateTimeField(
        null=True,
        default=None,
        help_text="The last time an email notification was sent to the user.",
    )
    # This property is used to invalidate authentication tokens that were generated
    # before this date.
    last_password_change = models.DateTimeField(
        null=True,
        default=None,
        help_text="Timestamp when the user changed their password.",
    )
    # TODO Remove null=True in a future release.
    email_verified = models.BooleanField(null=True, default=False)
    # TODO Remove null=True in a future release.
    completed_onboarding = models.BooleanField(null=True, default=False)
    completed_guided_tours = ArrayField(
        base_field=models.TextField(),
        default=list,
        blank=True,
        null=True,
    )
    preferences = models.JSONField(
        default=dict,
        db_default={},
        blank=True,
        help_text="Values of the registered user preference types, keyed by type. "
        "Only explicitly changed preferences are stored here.",
    )

    def iat_before_last_password_change(self, iat: int) -> bool:
        """
        Returns whether the iat value of a token was generated before the last
        password. This can be needed to invalidate the token if so.

        :param iat: The unix in unit timestamp format to compare with the
            `last_password_change`.
        :return: Whether the iat was before the last password change.
        """

        if not self.last_password_change:
            return False

        iat = datetime.utcfromtimestamp(iat).replace(tzinfo=timezone.utc)
        # We have to remove the milliseconds because the `iat` doesn't have
        # milliseconds in the timestamp, so that can result in the
        # `last_password_change` being higher, while it was actually done before the
        # `iat` was generated.
        last_password_change = self.last_password_change.replace(microsecond=0)
        return last_password_change > iat

    def is_jwt_token_valid(self, token):
        return not self.iat_before_last_password_change(token["iat"])


class BlacklistedToken(CreatedAndUpdatedOnMixin, models.Model):
    hashed_token = models.CharField(max_length=64, db_index=True, unique=True)
    expires_at = models.DateTimeField()


class _WorkspaceTemplatesCacheKey:
    """
    Caches the template types of a workspace by its id and `updated_on`, and holds
    the instance, so that its prefetched `template_set` is used on a miss. The
    cache keeps the key of a miss, so the instance is dropped after it.
    """

    __slots__ = ("key", "workspace")

    def __init__(self, workspace: "Workspace"):
        self.workspace = workspace
        self.key = (workspace.id, workspace.updated_on)

    def __hash__(self):
        return hash(self.key)

    def __eq__(self, other):
        return isinstance(other, _WorkspaceTemplatesCacheKey) and self.key == other.key


@lru_cache
def _get_workspace_template_types(key: _WorkspaceTemplatesCacheKey) -> frozenset[str]:
    # Iterates `all()`, so that a prefetched `template_set` is used. A null `type`
    # means official.
    template_types = frozenset(
        template.type or Template.Type.OFFICIAL
        for template in key.workspace.template_set.all()
    )
    key.workspace = None
    return template_types


class Workspace(HierarchicalModelMixin, TrashableModelMixin, CreatedAndUpdatedOnMixin):
    name = models.CharField(max_length=165)
    users = models.ManyToManyField(User, through="WorkspaceUser")
    storage_usage = models.IntegerField(null=True)
    storage_usage_updated_at = models.DateTimeField(null=True)
    seats_taken = models.IntegerField(null=True)
    seats_taken_updated_at = models.DateTimeField(null=True)
    now = models.DateTimeField(null=True)
    generative_ai_models_settings = EncryptedJSONField(
        context="core.workspace.generative_ai_models_settings",
        was_plain_text=True,
        plain_keys=AI_PROVIDER_PLAIN_SETTINGS,
        default=dict,
        null=True,
    )
    default_max_snapshots = models.PositiveIntegerField(
        default=0,
        db_default=0,
        help_text="How many snapshots each application of the workspace keeps when "
        "it doesn't have a max of its own. Every max reserves that many snapshots "
        "of the workspace's snapshot allowance.",
    )

    def get_parent(self):
        return None

    def refresh_now(self):
        self.now = datetime.now(tz=timezone.utc)
        self.save(update_fields=["now"])

    def get_now_or_set_if_null(self):
        if self.now is None:
            self.refresh_now()
        return self.now

    def application_set_including_trash(self):
        """
        :return: The applications for this workspace including any trashed applications.
        """

        return self.application_set(manager="objects_and_trash")

    def application_set_without_shared(
        self, include_trash: bool = False
    ) -> QuerySet["Application"]:
        """
        :param include_trash: Whether trashed applications are included too.
        :return: The applications of this workspace without its shared application,
            see `Application.objects_without_shared`.
        """

        if include_trash:
            return self.application_set_including_trash().filter(
                sharedapplication__isnull=True
            )
        return self.application_set(manager="objects_without_shared").all()

    def has_template(self):
        return len(self.get_template_types()) > 0

    def get_template_types(self) -> frozenset[str]:
        """
        The types of the templates in this workspace. Cached in the process, because
        the type of a template never changes. A workspace can get its first template
        after it was checked, so creating a user template updates `updated_on`, which
        is part of the cache key.
        """

        return _get_workspace_template_types(_WorkspaceTemplatesCacheKey(self))

    def has_openable_template(
        self,
        actor,
        *,
        private_link_token: str | None = None,
        allow_instance_admin: bool = False,
    ) -> bool:
        """
        Whether the actor can open this workspace as a template: official, own,
        public, with the token of its private link or, for an instance admin, in the
        review queue. While user templates are turned off, only the official ones and,
        for an instance admin, the user templates of `allow_instance_admin` and the
        review queue. Prefetch `template_set__root` and cache the settings to check
        many workspaces without a query each, except the review queue and the private
        link queries.

        :param actor: The user or anonymous user who opens the template.
        :param private_link_token: The token of the private link the actor opened
            the template through, if any.
        :param allow_instance_admin: Whether an instance admin opens every user
            template, see `TemplateQuerySet.openable`.
        :return: Whether the actor can open the workspace as a template.
        """

        template_types = self.get_template_types()
        if Template.Type.OFFICIAL in template_types:
            return True
        if Template.Type.USER not in template_types:
            return False
        # Not cached, because the state of a user template changes. The roots of the
        # revisions are selected along when the templates aren't prefetched.
        templates = self.template_set.all()
        if "template_set" not in getattr(self, "_prefetched_objects_cache", {}):
            templates = templates.select_related("root")
        if (
            any(template.is_openable_outside_review_by(actor) for template in templates)
            and _user_templates_allowed()
        ):
            return True
        if is_instance_admin(actor):
            if allow_instance_admin:
                return any(
                    template.get_root().marked_for_deletion_at is None
                    for template in templates
                )
            if Template.objects.review_queue().filter(workspace=self).exists():
                return True
        return (
            private_link_token is not None
            and Template.objects.filter(workspace=self)
            .openable(actor, private_link_token=private_link_token)
            .exists()
        )

    def get_workspace_user(
        self, user: User, include_trash: bool = False
    ) -> "WorkspaceUser":
        """
        Return the WorkspaceUser object for this workspace for the specified user.

        :param user: The user we want the workspace user for.
        :param include_trash: Do we want to check trashed workspace user also ?
        :return: The related workspace user instance.
        """

        memberships = (
            WorkspaceUser.objects_and_identities_and_trash
            if include_trash
            else WorkspaceUser.objects_and_identities
        )
        return memberships.get(user=user, workspace=self)

    def __str__(self):
        return f"<Workspace id={self.id}, name={self.name}>"

    def __repr__(self):
        return f"<Workspace id={self.id}, name={self.name}>"


class WorkspaceUser(
    HierarchicalModelMixin,
    ParentWorkspaceTrashableModelMixin,
    CreatedAndUpdatedOnMixin,
    OrderableMixin,
    models.Model,
):
    objects = human_memberships(make_trash_manager(False, parent="workspace"))()
    trash = human_memberships(make_trash_manager(True, parent="workspace"))()
    objects_and_trash = human_memberships(CTEManager)()
    # These also return the memberships of identities, which the others leave out.
    objects_and_identities = make_trash_manager(False, parent="workspace")()
    objects_and_identities_and_trash = CTEManager()

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        help_text="The user that has access to the workspace.",
    )
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        help_text="The workspace that the user has access to.",
    )
    order = models.PositiveIntegerField(
        help_text="Unique order that the workspace has for the user."
    )
    permissions = models.CharField(
        default=WORKSPACE_USER_PERMISSION_MEMBER,
        max_length=32,
        help_text="The permissions that the user has within the workspace.",
    )

    def get_parent(self):
        return self.workspace

    class Meta:
        unique_together = [["user", "workspace"]]
        ordering = ("order",)

    @classmethod
    def get_last_order(cls, user):
        queryset = cls.objects.filter(user=user)
        return cls.get_highest_order_of_queryset(queryset) + 1


class WorkspaceInvitation(
    HierarchicalModelMixin,
    ParentWorkspaceTrashableModelMixin,
    CreatedAndUpdatedOnMixin,
    models.Model,
):
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        help_text="The workspace that the user will get access to once the invitation "
        "is accepted.",
    )
    invited_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        help_text="The user that created the invitation.",
    )
    email = models.EmailField(
        db_index=True,
        help_text="The email address of the user that the invitation is meant for. "
        "Only a user with that email address can accept it.",
    )
    permissions = models.CharField(
        default=WORKSPACE_USER_PERMISSION_MEMBER,
        max_length=32,
        help_text="The permissions that the user is going to get within the workspace "
        "after accepting the invitation.",
    )
    # TODO ZDM: Remove this field in a future migration (no longer used)
    message = models.TextField(
        default="",
        max_length=250,
        help_text="Deprecated legacy field retained for compatibility. This message is not exposed to invitation recipients.",
    )

    def get_parent(self):
        return self.workspace

    class Meta:
        ordering = ("id",)
        unique_together = [["workspace", "email"]]


class WorkspaceInvitationLink(
    HierarchicalModelMixin,
    CreatedAndUpdatedOnMixin,
    models.Model,
):
    """
    A permanent link that anyone can use to join the workspace with the role of the
    link. It can be used any number of times and stops working once it's deleted.
    A link can also target one object of the workspace, like a table, in which case
    the role of the link is given on that object instead of on the workspace.
    """

    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        related_name="invitation_links",
        help_text="The workspace that people join through the link.",
    )
    created_by = models.ForeignKey(
        User,
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text="The user that created the link.",
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="A name that reminds the admins what the link is for.",
    )
    slug = models.SlugField(
        # BASEROW_WORKSPACE_INVITATION_LINK_LENGTH is capped at this length.
        max_length=50,
        default=get_default_invitation_link_slug,
        unique=True,
        help_text="The unique slug of the public link URL.",
    )
    permissions = models.CharField(
        default=WORKSPACE_USER_PERMISSION_MEMBER,
        max_length=32,
        help_text="The permissions that people get within the workspace when they "
        "join through the link, or on the scope of the link if it has one.",
    )
    scope = GenericForeignKey("scope_type", "scope_id")
    scope_type = models.ForeignKey(
        ContentType,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="+",
        help_text="The type of the object the link gives a role on, if it targets "
        "an object of the workspace instead of the workspace itself.",
    )
    scope_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="The id of the object the link gives a role on.",
    )
    password = models.CharField(
        # Sized for the salted hash that Django generates, not for the password the
        # admin types. The request serializer validates the raw password length.
        max_length=128,
        blank=True,
        default="",
        db_default="",
        help_text="The hashed password that people must enter before they can see "
        "or use the link. Empty when the link isn't password protected.",
    )

    def get_parent(self):
        return self.workspace

    @property
    def has_password(self) -> bool:
        return self.password != ""  # nosec b105

    def set_password(self, raw_password: str):
        """
        Protects the link with the given password, or removes the protection when
        the password is empty.
        """

        self.password = make_password(raw_password) if raw_password else ""

    def check_password(self, raw_password: str) -> bool:
        if not self.has_password:
            return True
        return check_password(raw_password, self.password)

    class Meta:
        ordering = ("id",)


class ApplicationWithoutSharedManager(NoTrashManager):
    """
    Excludes trashed applications and the shared applications, which own the
    workspace integrations. Used where they must not travel or be counted, like
    exports, templates and statistics.
    """

    def get_queryset(self):
        return super().get_queryset().filter(sharedapplication__isnull=True)


class Application(
    HierarchicalModelMixin,
    TrashableModelMixin,
    CreatedAndUpdatedOnMixin,
    OrderableMixin,
    PolymorphicContentTypeMixin,
    WithRegistry,
    models.Model,
):
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, null=True)
    name = models.CharField(max_length=160)
    order = models.PositiveIntegerField()
    content_type = models.ForeignKey(
        ContentType,
        verbose_name="content type",
        related_name="applications",
        on_delete=models.SET(get_default_application_content_type),
    )
    installed_from_template = models.ForeignKey(
        "Template",
        on_delete=models.SET_NULL,
        null=True,
        related_name="installed_applications",
    )
    max_snapshots = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="How many snapshots the application keeps. Empty to follow the "
        "workspace default max snapshots.",
    )

    # Declared again, before the other manager, so that it stays the default one:
    # Django picks the first manager declared on the model before the inherited ones.
    objects = NoTrashManager()
    objects_without_shared = ApplicationWithoutSharedManager()

    class Meta:
        ordering = ("order",)

    @staticmethod
    def get_type_registry():
        from .registries import application_type_registry

        return application_type_registry

    @classmethod
    def get_last_order(cls, workspace):
        queryset = Application.objects.filter(workspace=workspace)
        return cls.get_highest_order_of_queryset(queryset) + 1

    def get_parent(self):
        if not self.workspace_id:
            raise ValueError(
                "Cannot call get_parent if workspace is None. Please check your hierarchy."
            )
        return self.workspace

    def get_workspace(self) -> Workspace | None:
        """
        Returns the workspace the application belongs to. A type with published
        copies, which have no workspace of their own, returns the workspace of the
        application it's published from.

        :return: The workspace, if any.
        """

        return self.workspace


SHARED_APPLICATION_NAME = "__shared__"


class SharedApplication(Application):
    """
    The hidden application of a workspace that owns its workspace integrations, so
    that they keep the ownership chain of any integration: integration, application,
    workspace. A workspace has at most one. `CoreHandler.create_workspace` creates
    it with the workspace; a workspace from before it existed gets one from the
    transitional lazy creation or backfill (#6758). Template workspaces, which have
    no members, are created without one and don't need it. The lazy creation and
    the backfill still give them one, which does no harm.
    """


class TemplateCategory(models.Model):
    name = models.CharField(max_length=32)

    class Meta:
        ordering = ("name",)


def template_archive_upload_to(instance, filename):
    """
    Stores the archive of a template revision in its own directory, separate from
    the temporary export files that are cleaned up.
    """

    return f"template-revisions/{uuid.uuid4().hex}.zip"


def _official_template_q() -> Q:
    # TODO ZDM: `type` is null for rows inserted by the previous version during
    # the deploy. Drop the null check once `type` is not nullable.
    return Q(type__isnull=True) | Q(type=Template.Type.OFFICIAL)


def _get_user_id(actor) -> int | None:
    return actor.id if isinstance(actor, User) else None


def _user_templates_allowed() -> bool:
    # Local import: baserow.core.handler imports this module.
    from baserow.core.handler import CoreHandler

    return CoreHandler().get_settings().allow_user_templates


class UserTemplateState(models.TextChoices):
    PRIVATE = "private", "Private"
    IN_REVIEW = "in_review", "In review"
    REJECTED = "rejected", "Rejected"
    BLOCKED = "blocked", "Blocked"
    PUBLIC = "public", "Public"


def is_instance_admin(actor: Any) -> bool:
    """
    Whether the actor is an instance admin: an active staff user.

    :param actor: A user, an anonymous user or another actor.
    :return: True for an instance admin.
    """

    return isinstance(actor, User) and actor.is_active and actor.is_staff


def template_root_q(**lookups) -> Q:
    """
    Matches the rows whose root matches the lookups: the root itself, which also
    holds revision 1, and every later revision pointing at it.
    """

    return Q(root__isnull=True, **lookups) | Q(
        root__isnull=False,
        **{f"root__{lookup}": value for lookup, value in lookups.items()},
    )


def template_state_expression() -> Case:
    """
    The `UserTemplateState` of every row, see `with_template_state`.

    :return: The expression.
    """

    return Case(
        When(
            template_root_q(blocked_at__isnull=False),
            then=Value(UserTemplateState.BLOCKED),
        ),
        When(
            last_submitted_state=Template.ReviewState.PENDING,
            then=Value(UserTemplateState.IN_REVIEW),
        ),
        When(
            last_submitted_state=Template.ReviewState.REJECTED,
            then=Value(UserTemplateState.REJECTED),
        ),
        When(
            template_root_q(public_revision__isnull=False),
            then=Value(UserTemplateState.PUBLIC),
        ),
        default=Value(UserTemplateState.PRIVATE),
    )


def _later_revisions() -> QuerySet:
    """
    The revisions after the outer row in its template, by `family_id`.

    :return: The later revisions.
    """

    return Template.objects.filter(
        root_id=OuterRef("family_id"), version__gt=OuterRef("version")
    )


class TemplateQuerySet(QuerySet):
    def official(self):
        return self.filter(_official_template_q())

    def user(self):
        return self.filter(type=Template.Type.USER)

    def latest_revisions(self):
        """
        The latest revision of every template in this queryset: the row with the
        highest `version` among the rows of the template in this queryset. A
        revision filtered out, like one the actor can't open, is skipped. The root is
        selected too, because it holds the fields of the template as a whole.
        """

        newer_revision = self.filter(
            root_id=OuterRef("family_id"), version__gt=OuterRef("version")
        )
        return (
            self.alias(family_id=Coalesce("root_id", "id"))
            .filter(~Exists(newer_revision))
            .select_related("root")
        )

    def public_revisions(self):
        """
        The public revision of every template in this queryset that isn't blocked.
        The root is selected too, like in `latest_revisions`.
        """

        return self.filter(
            template_root_q(public_revision=F("id"), blocked_at__isnull=True)
        ).select_related("root")

    def listed(self):
        """
        The listed rows: every official template, and the public revision of every
        user template that isn't blocked, see `official` and `public_revisions`.
        Only what everybody can open after `openable`, which leaves out the
        templates marked for deletion, and the user templates while their feature
        flag is off. The root is selected too, like in `latest_revisions`.
        """

        return (self.official() | self.public_revisions()).select_related("root")

    def filter_by_root(self, **lookups):
        """
        The rows of the templates whose root matches the lookups: the root itself
        and every later revision pointing at it.
        """

        return self.filter(template_root_q(**lookups))

    def with_template_state(self) -> "TemplateQuerySet":
        """
        Annotates every row with the state of its template, from the reviews of
        all its revisions.

        :return: The rows, annotated.
        """

        revisions = Template.objects.filter(
            Q(id=OuterRef("family_id")) | Q(root_id=OuterRef("family_id"))
        ).order_by("-version")
        submitted = revisions.exclude(review_state=Template.ReviewState.NOT_SUBMITTED)
        # A rejection stays open until an approval, also when resubmitted or withdrawn.
        last_decision_is_rejection = (
            revisions.filter(
                Q(review_state=Template.ReviewState.APPROVED) | ~Q(reject_reason="")
            )
            .annotate(
                is_rejection=ExpressionWrapper(
                    ~Q(review_state=Template.ReviewState.APPROVED),
                    output_field=models.BooleanField(),
                )
            )
            .values("is_rejection")[:1]
        )
        return (
            self.alias(family_id=Coalesce("root_id", "id"))
            .annotate(
                last_submitted_state=Subquery(submitted.values("review_state")[:1]),
                last_submitted_reason=Subquery(submitted.values("reject_reason")[:1]),
                has_open_rejection=Coalesce(
                    Subquery(last_decision_is_rejection), Value(False)
                ),
            )
            .annotate(template_state=template_state_expression())
        )

    def open_reviews(self) -> "TemplateQuerySet":
        """
        The latest submitted revision of every template, if pending or rejected.

        :return: Those revisions.
        """

        return (
            self.user()
            .filter(
                review_state__in=[
                    Template.ReviewState.PENDING,
                    Template.ReviewState.REJECTED,
                ]
            )
            .alias(family_id=Coalesce("root_id", "id"))
            .filter(
                ~Exists(
                    _later_revisions().exclude(
                        review_state=Template.ReviewState.NOT_SUBMITTED
                    )
                )
            )
        )

    def old_revision_workspace_ids(self) -> "TemplateQuerySet":
        """
        The ids of the workspaces holding only old user template revisions. A
        revision isn't old while people can still open it in normal use: the latest
        revision, the public one (also while blocked, since unblocking lists it
        again) and the open review. Every revision of a template marked for deletion
        is old.

        :return: The workspace ids, as a subquery.
        """

        user_templates = self.user()
        kept = user_templates.filter(
            Q(id__in=user_templates.latest_revisions().values("id"))
            | template_root_q(public_revision=F("id"))
            | Q(id__in=user_templates.open_reviews().values("id"))
        ).filter_by_root(marked_for_deletion_at__isnull=True)
        # NOT IN matches no row once the list holds a null.
        kept_workspace_ids = kept.filter(workspace__isnull=False).values("workspace_id")
        return (
            user_templates.filter(workspace__isnull=False)
            .exclude(workspace_id__in=kept_workspace_ids)
            .order_by()
            .values_list("workspace_id", flat=True)
        )

    def review_queue(self) -> "TemplateQuerySet":
        """
        The open reviews of templates not blocked nor marked for deletion.

        :return: Those revisions.
        """

        return self.open_reviews().filter_by_root(
            blocked_at__isnull=True, marked_for_deletion_at__isnull=True
        )

    def with_can_approve(self) -> "TemplateQuerySet":
        """
        Annotates the rows with `edited_since_submitted` and `can_approve`.

        :return: The rows, annotated.
        """

        return (
            self.alias(family_id=Coalesce("root_id", "id"))
            .annotate(edited_since_submitted=Exists(_later_revisions()))
            .annotate(
                can_approve=ExpressionWrapper(
                    Q(
                        workspace__isnull=False,
                        pruned_at__isnull=True,
                        edited_since_submitted=False,
                    ),
                    output_field=models.BooleanField(),
                )
            )
        )

    def approvable(self) -> "TemplateQuerySet":
        """
        The rows of the review queue that an admin can approve.

        :return: Those rows.
        """

        return self.with_can_approve().filter(can_approve=True)

    def approvable_without_review(self) -> "TemplateQuerySet":
        """
        The pending rows an admin can approve, of templates without an open
        rejection: what is approved when approval isn't required.

        :return: Those rows, annotated like `with_template_state`.
        """

        return (
            self.approvable()
            .filter(review_state=Template.ReviewState.PENDING)
            .with_template_state()
            .filter(has_open_rejection=False)
        )

    def with_updated_since_blocked(self) -> "TemplateQuerySet":
        """
        Annotates the rows with `updated_since_blocked`: whether the revision was
        made after its template was last blocked. Null when it isn't blocked.

        :return: The rows, annotated.
        """

        return self.annotate(
            updated_since_blocked=ExpressionWrapper(
                Q(created_on__gt=Coalesce("root__blocked_at", "blocked_at")),
                output_field=models.BooleanField(),
            )
        )

    def official_owned_or_linked(
        self, actor: Any, private_link_token: str | None = None
    ):
        """
        The official templates and every revision of the user templates owned by
        the actor or of the one whose private link has the token.

        :param actor: The user or anonymous user.
        :param private_link_token: The token of the private link of the request.
        :return: Those templates.
        """

        q = _official_template_q()
        if (user_id := _get_user_id(actor)) is not None:
            q |= Q(type=Template.Type.USER) & template_root_q(owner_id=user_id)
        if private_link_token is not None:
            q |= Q(type=Template.Type.USER) & template_root_q(
                private_link_token=private_link_token
            )
        return self.filter(q)

    def openable(
        self,
        actor: Any,
        *,
        private_link_token: str | None = None,
        allow_instance_admin: bool = False,
        include_own: bool = False,
    ) -> "TemplateQuerySet":
        """
        The templates the actor can open. With the token of a private link, any
        actor, also a signed out one, opens the latest revision of the private
        template whose link has the token, unless it's blocked or marked for
        deletion. With `allow_instance_admin`, an instance admin opens every
        revision of every user template not marked for deletion; without it, the
        admin review queue is left out. Lists pass neither, so that these templates
        aren't listed. While user templates are turned off, only the official
        templates and the ones of `allow_instance_admin` and `include_own`.

        :param actor: The user or anonymous user.
        :param private_link_token: The token of the private link of the request.
        :param allow_instance_admin: Whether an instance admin opens every user
            template, only for the checks of a single template.
        :param include_own: Whether the actor keeps their own user templates while
            user templates are turned off, only for the list of their own.
        :return: Those templates.
        """

        user_id = _get_user_id(actor)
        own = (
            [template_root_q(owner_id=user_id, marked_for_deletion_at__isnull=True)]
            if user_id is not None
            else []
        )
        visible = []
        queryset = self
        if _user_templates_allowed():
            visible = own + [
                template_root_q(
                    public_revision=F("id"),
                    blocked_at__isnull=True,
                    marked_for_deletion_at__isnull=True,
                )
            ]
            if private_link_token is not None:
                queryset = queryset.alias(family_id=Coalesce("root_id", "id"))
                visible.append(
                    template_root_q(
                        private_link_token=private_link_token,
                        public_revision__isnull=True,
                        blocked_at__isnull=True,
                        marked_for_deletion_at__isnull=True,
                    )
                    & ~Q(Exists(_later_revisions()))
                )
        elif include_own:
            visible = own
        if allow_instance_admin and is_instance_admin(actor):
            visible.append(template_root_q(marked_for_deletion_at__isnull=True))
        q = _official_template_q()
        if visible:
            q |= Q(type=Template.Type.USER) & reduce(operator.or_, visible)
        return queryset.filter(q)


class Template(models.Model):
    """
    An official or user template revision. A root row (`root` is null) is the
    template itself and also holds revision 1. Every later revision is a new row
    pointing directly at the root. The fields describing the template as a whole
    are only set on the root.
    """

    class Type(models.TextChoices):
        OFFICIAL = "official", "Official"
        USER = "user", "User"

    class ReviewState(models.TextChoices):
        NOT_SUBMITTED = "not_submitted", "Not submitted"
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        WITHDRAWN = "withdrawn", "Withdrawn"

    # TODO ZDM: make this field not nullable in the next version, after re-running
    # both steps of migration 0129 for rows inserted by the previous version during
    # the deploy: set `type` to official, then mark official roots approved and
    # their own public revision.
    type = models.CharField(
        max_length=16,
        null=True,
        choices=Type.choices,
        help_text="Whether this is an official or a user template. Null means "
        "official. Revisions have the same type as their root.",
    )
    root = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="revisions",
        help_text="The template this revision belongs to. Null for the template "
        "itself, which also holds revision 1.",
    )
    version = models.PositiveIntegerField(
        default=1,
        db_default=1,
        help_text="The revision number. 1 for the root, 2 or higher for later "
        "revisions.",
    )
    name = models.CharField(max_length=64)
    slug = models.SlugField(
        blank=True,
        help_text="The permanent address of the template, unique among roots. For "
        "official templates it also matches the JSON file name. Empty for "
        "revisions.",
    )
    description = models.TextField(
        default="",
        db_default="",
        blank=True,
        help_text="The description of this revision.",
    )
    icon = models.CharField(
        max_length=32,
        help_text="The icon class name that can be used for displaying purposes.",
    )
    categories = models.ManyToManyField(TemplateCategory, related_name="templates")
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.SET_NULL,
        null=True,
        help_text="The group containing the applications related to the template. The "
        "read endpoints related to that group are publicly accessible for "
        "preview purposes. Revisions of the same template that only differ in "
        "their details share it.",
    )
    archive = models.FileField(
        upload_to=template_archive_upload_to,
        max_length=255,
        null=True,
        blank=True,
        help_text="The downloadable file of this revision, shared like `workspace`.",
    )
    export_hash = models.CharField(
        max_length=64,
        blank=True,
        help_text="The export hash that is used to compare if the exported group "
        "applications have changed when syncing the templates.",
    )
    keywords = models.TextField(
        default="",
        blank=True,
        help_text="Keywords related to the template that can be used for search.",
    )
    open_application = models.IntegerField(
        null=True,
        help_text="The application ID that must be opened when the template is "
        "previewed. If null, then the first will automatically be chosen.",
    )
    owner = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="owned_template_roots",
        help_text="The user who controls a user template. Only set on user roots.",
    )
    author = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="authored_template_roots",
        help_text="The user who created a user template. Only set on user roots.",
    )
    public_revision = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="published_by_roots",
        help_text="The approved revision that is publicly listed. Null means not "
        "listed. Only set on roots, pointing at the root or one of its revisions.",
    )
    private_link_token = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        unique=True,
        validators=[RegexValidator(PRIVATE_LINK_TOKEN_PATTERN)],
        help_text="The secret token of the private link. Null disables the link. "
        "Only set on user roots and never returned in ordinary responses.",
    )
    blocked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When an admin blocked the template. Only set on user roots.",
    )
    blocked_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="blocked_template_roots",
        help_text="The admin who blocked the template.",
    )
    blocked_reason = models.TextField(
        default="",
        db_default="",
        blank=True,
        help_text="Why the template was blocked, shown to its author.",
    )
    marked_for_deletion_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the template was deleted. It's unavailable from then on and "
        "removed permanently later.",
    )
    install_count = models.PositiveBigIntegerField(
        default=0,
        db_default=0,
        help_text="How many times any revision of the template was installed. Only "
        "counted on roots.",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        db_default={},
        help_text="Private, owner-only revision metadata.",
    )
    review_state = models.CharField(
        max_length=16,
        choices=ReviewState.choices,
        default=ReviewState.NOT_SUBMITTED,
        db_default=ReviewState.NOT_SUBMITTED,
        help_text="The review state of this revision. Approval alone doesn't list "
        "it, the root's `public_revision` does.",
    )
    submitted_on = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this revision was last submitted for review.",
    )
    reviewed_on = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this revision was last approved or rejected.",
    )
    reviewed_by = models.ForeignKey(
        User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_template_revisions",
        help_text="The admin who last approved or rejected this revision.",
    )
    reject_reason = models.TextField(
        default="",
        db_default="",
        blank=True,
        help_text="Why an admin rejected this revision, shown to the template "
        "author. Kept when it's resubmitted or withdrawn: the rejection stays open "
        "until a revision is approved.",
    )
    pruned_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the workspace and archive of this revision were removed to "
        "save space. The row itself is kept.",
    )
    created_on = models.DateTimeField(
        auto_now_add=True,
        null=True,
        help_text="Null for templates created before this field existed.",
    )
    updated_on = models.DateTimeField(
        auto_now=True,
        null=True,
        help_text="Null for templates not saved since this field existed.",
    )

    objects = TemplateQuerySet.as_manager()

    class Meta:
        ordering = ("name",)
        indexes = [
            models.Index(fields=["type"], name="core_template_type_idx"),
            models.Index(
                fields=["review_state", "submitted_on"],
                name="core_template_review_idx",
            ),
        ]
        constraints = [
            # The root holds the fields of the template as a whole, revisions keep
            # them empty.
            models.CheckConstraint(
                name="core_template_row_role",
                condition=(
                    Q(root__isnull=True, version=1)
                    | Q(
                        root__isnull=False,
                        version__gte=2,
                        slug="",
                        owner__isnull=True,
                        author__isnull=True,
                        public_revision__isnull=True,
                        private_link_token__isnull=True,
                        blocked_at__isnull=True,
                        blocked_by__isnull=True,
                        blocked_reason="",
                        marked_for_deletion_at__isnull=True,
                        install_count=0,
                    )
                ),
            ),
            models.CheckConstraint(
                name="core_template_root_slug",
                condition=Q(root__isnull=False) | ~Q(slug=""),
            ),
            models.CheckConstraint(
                name="core_template_valid_type",
                condition=Q(type__in=["official", "user"]),
            ),
            # Null `type` means official, so it must be checked explicitly. A
            # `type = 'user'` comparison is null for it, which passes a check.
            models.CheckConstraint(
                name="core_template_official_no_owner",
                condition=(
                    (Q(type__isnull=False) & Q(type="user"))
                    | Q(owner__isnull=True, author__isnull=True)
                ),
            ),
            models.CheckConstraint(
                name="core_template_user_owner",
                condition=(
                    Q(root__isnull=False)
                    | Q(type__isnull=True)
                    | Q(type="official")
                    | Q(owner__isnull=False)
                    | Q(marked_for_deletion_at__isnull=False)
                ),
            ),
            models.CheckConstraint(
                name="core_template_nonempty_token",
                condition=Q(private_link_token__isnull=True)
                | ~Q(private_link_token=""),
            ),
            models.UniqueConstraint(
                fields=["root", "version"],
                name="core_template_root_version",
            ),
            models.UniqueConstraint(
                fields=["slug"],
                condition=Q(root__isnull=True),
                name="core_template_unique_root_slug",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def family_id(self):
        return self.root_id if self.root_id is not None else self.pk

    def get_root(self):
        return self.root if self.root_id is not None else self

    @property
    def has_content(self) -> bool:
        """
        Whether this revision still has the workspace holding its content, which
        is removed when the revision is pruned. Doesn't query the database.
        """

        return self.workspace_id is not None and not self.pruned_at

    def is_openable_outside_review_by(self, actor: Any) -> bool:
        """
        Whether the actor can open this template, official, own or public,
        without a query.

        :param actor: The user or anonymous user.
        :return: True if the actor can open it without the review queue.
        """

        if self.type in (None, Template.Type.OFFICIAL):
            return True
        root = self.get_root()
        if root.marked_for_deletion_at is not None:
            return False
        if root.public_revision_id == self.id and root.blocked_at is None:
            return True
        user_id = _get_user_id(actor)
        return user_id is not None and root.owner_id == user_id

    def clean(self):
        """
        Validates the rules that span multiple rows. `save()` doesn't call this, so
        handlers changing these fields must check them too.
        """

        super().clean()
        errors = {}
        templates = Template.objects.using(self._state.db)

        if self.root_id is not None:
            root = templates.filter(pk=self.root_id).first()
            if root is None or root.root_id is not None:
                errors["root"] = "A revision must point directly at a root."
            elif self.type != root.type:
                errors["type"] = "A revision must have the same type as its root."

        # Only the revisions of one template share their content.
        if self.workspace_id is not None:
            others = templates.filter(workspace_id=self.workspace_id)
            if self.family_id is not None:
                others = others.exclude(
                    Q(pk=self.family_id) | Q(root_id=self.family_id)
                )
            if others.exists():
                errors["workspace"] = "The workspace belongs to another template."

        public_revision_error = self._public_revision_error(templates)
        if public_revision_error:
            errors["public_revision"] = public_revision_error

        if errors:
            raise ValidationError(errors)

    def _public_revision_error(self, templates) -> str | None:
        revision_id = self.public_revision_id
        if revision_id is None:
            return None
        if self.root_id is not None or self.pk is None:
            return "Only a saved root can select a revision."

        revision = (
            self if revision_id == self.pk else templates.filter(pk=revision_id).first()
        )
        if revision is None or self.pk not in (revision.pk, revision.root_id):
            return "The selected revision must belong to this root."
        if revision.type != self.type:
            return "The selected revision must have the root's type."
        if not revision.has_content:
            return "The selected revision must have content."
        if revision.review_state != self.ReviewState.APPROVED:
            return "A public revision must be approved."
        return None


class UserLogEntry(models.Model):
    actor = models.ForeignKey(User, on_delete=models.CASCADE)
    action = models.CharField(max_length=20, choices=(("SIGNED_IN", "Signed in"),))
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        get_latest_by = "timestamp"
        ordering = ["-timestamp"]


class TrashEntry(models.Model):
    """
    A TrashEntry is a record indicating that another model in Baserow has a trashed
    row. When a user deletes certain things in Baserow they are not actually deleted
    from the database, but instead marked as trashed. Trashed rows can be restored
    or permanently deleted.

    The other model must mixin the TrashableModelMixin and also have a corresponding
    TrashableItemType registered specifying exactly how to delete and restore that
    model.
    """

    # The TrashableItemType.type of the item that is trashed.
    trash_item_type = models.TextField()
    # We need to also store the parent id as for some trashable items the
    # trash_item_type and the trash_item_id is not unique as the items of that type
    # could be spread over multiple tables with the same id.
    parent_trash_item_id = models.PositiveIntegerField(null=True, blank=True)
    # The actual id of the item that is trashed
    trash_item_id = models.PositiveIntegerField()

    trash_item_owner = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name="private_trash_entries",
    )

    # If the user who trashed something gets deleted we still wish to preserve this
    # trash record as it is independent of if the user exists or not.
    user_who_trashed = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True
    )

    # The workspace and application fields are used to workspace trash into
    # separate "bins" which can be viewed and emptied independently of each other.

    # The workspace the item that is trashed is found in, if the trashed item is the
    # workspace itself then this should also be set to that trashed workspace.
    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE)
    # The application the item that is trashed is found in, if the trashed item is the
    # application itself then this should also be set to that trashed application.
    application = models.ForeignKey(
        Application, on_delete=models.CASCADE, null=True, blank=True
    )

    # When set to true this trash entry will be picked up by a periodic job and the
    # underlying item will be actually permanently deleted along with the entry.
    should_be_permanently_deleted = models.BooleanField(default=False)
    trashed_at = models.DateTimeField(auto_now_add=True)

    # The name, name of the parent and any extra description are cached so lookups
    # of trashed items are simple and do not require joining to many different tables
    # to simply get these details.
    name = models.TextField()
    # If multiple items have been deleted via one trash entry, for example with a
    # batch update, the names can be provided here. The client can then visualize
    # this differently.
    names = ArrayField(base_field=models.TextField(), null=True)
    parent_name = models.TextField(null=True, blank=True)
    extra_description = models.TextField(null=True, blank=True)

    # this permits to trash items together with a single entry
    related_items = models.JSONField(default=dict, null=True)

    # A field to store additional restoration data that can be used by the
    # TrashableItemType.restore method to restore the item in a specific way.
    # For example, if the item was trashed with and related data needs to be
    # restored with a specific state.
    additional_restoration_data = models.JSONField(default=dict, null=True)

    # Optionally store the trash operation type that was used to trash this item.
    trash_operation_type = models.CharField(
        max_length=125,
        null=True,
        blank=True,
        help_text="Optionally provide the trash operation type associated with this "
        "trash entry. The trash operation type gives additional context about how this "
        "trash entry was created, and if it has specific restoration requirements.",
    )

    class Meta:
        constraints = [
            UniqueConstraint(
                fields=["trash_item_type", "parent_trash_item_id", "trash_item_id"],
                name="unique_with_parent_trash_item_id",
            ),
            UniqueConstraint(
                fields=["trash_item_type", "trash_item_id"],
                condition=Q(parent_trash_item_id=None),
                name="unique_without_parent_trash_item_id",
            ),
        ]
        indexes = [
            models.Index(
                fields=["-trashed_at", "trash_item_type", "workspace", "application"]
            )
        ]

    @property
    def managed(self) -> bool:
        """
        Returns whether this trash entry is managed internally and
        cannot be restored manually.

        :return: True if the trash entry is managed, false otherwise.
        """

        return self.get_operation_type().managed

    def get_operation_type(self) -> TrashOperationType:
        return trash_operation_type_registry.get(
            self.trash_operation_type or DefaultTrashOperationType.type
        )


class DuplicateApplicationJob(
    JobWithUserIpAddress, JobWithWebsocketId, JobWithUndoRedoIds, Job
):
    original_application = models.ForeignKey(
        Application,
        null=True,
        related_name="duplicated_by_jobs",
        on_delete=models.SET_NULL,
        help_text="The Baserow application to duplicate.",
    )
    duplicated_application = models.OneToOneField(
        Application,
        null=True,
        related_name="duplicated_from_jobs",
        on_delete=models.SET_NULL,
        help_text="The duplicated Baserow application.",
    )


class SnapshotManager(BaseManager.from_queryset(QuerySet)):
    def restorable(self) -> QuerySet:
        """
        Returns a queryset with Snapshots that can be restored.

        :return: A queryset with Snapshots that can be restored.
        """

        return self.get_queryset().filter(
            snapshot_to_application__isnull=False, mark_for_deletion=False
        )

    def unusable(self) -> QuerySet:
        """
        Returns a queryset with Snapshots that cannot be restored.

        :returns: A queryset with Snapshots that cannot be restored because they are
            either not associated with an application or are marked for deletion.
        """

        return self.get_queryset().filter(
            Q(snapshot_to_application__isnull=True) | Q(mark_for_deletion=True)
        )


class Snapshot(HierarchicalModelMixin, models.Model):
    name = models.CharField(max_length=160)
    snapshot_from_application = models.ForeignKey(
        Application, on_delete=models.CASCADE, null=False, related_name="snapshot_to"
    )
    snapshot_to_application = models.ForeignKey(
        Application, on_delete=models.CASCADE, null=True, related_name="snapshot_from"
    )
    mark_for_deletion = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    created_automatically = models.BooleanField(
        default=False,
        db_default=False,
        help_text="Indicates that the snapshot was created by an automatic snapshot "
        "schedule instead of by a user.",
    )
    protected = models.BooleanField(
        default=True,
        db_default=True,
        help_text="A protected snapshot is never deleted automatically to make room "
        "for a new one or when a max is lowered. It still expires.",
    )

    def get_parent(self):
        return self.snapshot_from_application

    objects = SnapshotManager()


class InstallTemplateJob(
    JobWithUserIpAddress,
    JobWithWebsocketId,
    JobWithUndoRedoIds,
    Job,
):
    workspace = models.ForeignKey(
        Workspace,
        on_delete=models.CASCADE,
        help_text="The group where the template is installed.",
    )
    template = models.ForeignKey(
        Template,
        on_delete=models.CASCADE,
        help_text="The template that is installed.",
    )
    installed_applications = models.JSONField(default=list)


class IdentityDefinition(CreatedAndUpdatedOnMixin, models.Model):
    """
    An identity that came with a template or an import and doesn't exist in the
    workspace yet. The applications that act as it point at the definition, and
    wait until the identity is created from it.
    """

    workspace = models.ForeignKey(
        Workspace, on_delete=models.CASCADE, related_name="identity_definitions"
    )
    name = models.CharField(max_length=150)
    # The address of the exported identity. A key that the imported data refers to
    # the identity by, never an address of the new one.
    source_email = models.CharField(max_length=254, null=True)
    # The role the exported identity had on its workspace, as {"scope_type":
    # "workspace", "role"}, and those it had on single applications of this one,
    # as {"scope_type": "application", "scope_id", "role"}.
    roles = models.JSONField(null=True)


class DefaultImportExportResourceManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(marked_for_deletion=False)


class ImportExportResource(CreatedAndUpdatedOnMixin, models.Model):
    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        db_index=True,
        help_text=(
            "The UUID of the resource, used in the archive name and as the directory "
            "name for temporary storage before archiving or extraction. "
            "The folder must be checked and deleted before deleting the instance."
        ),
    )
    original_name = models.CharField(
        max_length=255,
        help_text=(
            "The original name of the file. "
            "This is only used in the frontend for uploaded files.",
        ),
    )
    size = models.PositiveBigIntegerField(
        default=0, help_text="The size of the resource in bytes."
    )
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        help_text="The owner of the resource.",
    )
    is_valid = models.BooleanField(
        default=False,
        help_text=(
            "Indicates whether the resource is valid and can be used for import "
            "or export. If it's not valid, the temporary files should be deleted before "
            "deleting the instance.",
        ),
    )
    marked_for_deletion = models.BooleanField(
        default=False,
        help_text=(
            "Indicates whether the resource is marked for deletion. "
            "The temporary files should be deleted before deleting the instance."
        ),
    )

    objects_and_trash = models.Manager()
    objects = DefaultImportExportResourceManager()

    def get_archive_name(self):
        return f"{self.uuid}.zip"

    def save(self, *args, **kwargs):
        if not self.uuid:
            self.uuid = uuid.uuid4()
        super().save(*args, **kwargs)


class ExportApplicationsJob(
    JobWithUserIpAddress, JobWithWebsocketId, JobWithUndoRedoIds, Job
):
    workspace = models.ForeignKey(
        Workspace,
        null=True,
        on_delete=models.SET_NULL,
        help_text="The workspace that the applications are going to be exported from.",
    )
    application_ids = models.JSONField(
        default=list,
        help_text="The list of application ids that are going to be exported.",
    )
    only_structure = models.BooleanField(
        default=False,
        help_text="Indicates if only the structure of the applications should be "
        "exported, without user data.",
    )
    resource = models.ForeignKey(
        ImportExportResource,
        on_delete=models.SET_NULL,
        null=True,
        help_text="The resource that contains the exported applications.",
    )


class ImportApplicationsJob(
    JobWithUserIpAddress, JobWithWebsocketId, JobWithUndoRedoIds, Job
):
    workspace = models.ForeignKey(
        Workspace,
        null=True,
        on_delete=models.SET_NULL,
        help_text="The workspace id that the applications are going to be imported to.",
    )
    application_ids = models.JSONField(
        default=list,
        help_text=(
            "The list of application IDs that are going to be imported. "
            "These IDs must be available in the resource."
        ),
    )
    only_structure = models.BooleanField(
        default=False,
        help_text="Indicates if only the structure of the applications should be "
        "exported, without user data.",
    )
    resource = models.ForeignKey(
        ImportExportResource,
        on_delete=models.SET_NULL,
        null=True,
        help_text="The resource that contains the applications to import.",
    )


class ImportExportTrustedSource(models.Model):
    name = models.CharField(max_length=255, blank=True)
    private_key = EncryptedTextField(
        context="core.importexporttrustedsource.private_key",
        was_plain_text=True,
        help_text="The private key used to sign the export.",
    )
    public_key = models.TextField(
        help_text="The public key used to verify the signature of the export."
    )
    created_at = models.DateTimeField(auto_now_add=True)


class SchemaOperation(CreatedAndUpdatedOnMixin, models.Model):
    """
    Keeps track of schema operations that have been applied to database tables.

    This is only useful for schema operations that cannot be handled by Django's
    built-in migration framework, that we want to do only once and are somehow dynamic
    or conditional.

    For example, we might want to add a table field or migrate some data only if a
    certain extension is installed in the database (i.e. vector).

    Even if this table is born to add and migrate pgvector fields, it can be used for
    other similar use cases in the future.
    """

    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        help_text="The content type of the model that the operation was applied to.",
    )
    operation = models.CharField(
        max_length=64,
        help_text="A unique identifier for the operation that was applied.",
    )

    class Meta:
        unique_together = [["content_type_id", "operation"]]
