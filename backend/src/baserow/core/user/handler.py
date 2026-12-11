import hashlib
import hmac as hmac_module
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser, update_last_login
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.db.utils import IntegrityError
from django.utils import translation
from django.utils.translation import gettext as _

import requests
from itsdangerous import BadSignature, URLSafeSerializer, URLSafeTimedSerializer
from loguru import logger
from opentelemetry import trace
from requests.exceptions import RequestException
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import datetime_from_epoch

from baserow.core.auth_provider.exceptions import AuthProviderDisabled
from baserow.core.auth_provider.handler import PasswordProviderHandler
from baserow.core.auth_provider.models import AuthProviderModel
from baserow.core.emails import EmailPendingVerificationEmail
from baserow.core.exceptions import (
    WorkspaceInvitationEmailMismatch,
    WorkspaceInvitationLinkPasswordRequired,
)
from baserow.core.handler import CoreHandler
from baserow.core.models import (
    BlacklistedToken,
    Settings,
    Template,
    UserLogEntry,
    UserProfile,
    Workspace,
    WorkspaceUser,
)
from baserow.core.registries import plugin_registry
from baserow.core.signals import (
    before_user_deleted,
    user_deleted,
    user_permanently_deleted,
    user_restored,
    user_updated,
)
from baserow.core.trash.handler import TrashHandler
from baserow.core.utils import (
    generate_hash,
    get_baserow_saas_base_url,
    get_embedded_share_url,
)
from baserow.throttling.handler import consume_rate_limit
from baserow.ws.tasks import broadcast_to_users

from ..telemetry.utils import baserow_trace, baserow_trace_handler
from .cache import mark_session_revoked
from .emails import (
    AccountDeleted,
    AccountDeletionCanceled,
    AccountDeletionScheduled,
    ChangeEmailConfirmationEmail,
    PasswordChangedEmail,
    ResetPasswordEmail,
)
from .exceptions import (
    ChangeEmailNotAllowed,
    DeactivatedUserException,
    DisabledSignupError,
    EmailAlreadyChanged,
    EmailAlreadyVerified,
    InvalidPassword,
    InvalidVerificationToken,
    PasswordDoesNotMatchValidation,
    RefreshTokenAlreadyBlacklisted,
    ResetPasswordDisabledError,
    ResetPasswordTokenAlreadyUsed,
    UserAlreadyExist,
    UserIsLastAdmin,
    UserNotFound,
)
from .identity import is_human
from .registries import user_preference_type_registry
from .signals import user_password_changed
from .tasks import share_onboarding_details_with_baserow
from .utils import (
    SESSION_ID_CLAIM,
    get_refresh_token_session_hash,
    get_refresh_token_session_id,
    normalize_email_address,
)

User = get_user_model()

tracer = trace.get_tracer(__name__)

LAST_LOGIN_UPDATE_DELAY = timedelta(minutes=1)


@baserow_trace_handler
class UserHandler:
    def get_active_user(
        self,
        user_id: Optional[int] = None,
        email: Optional[str] = None,
        exclude_users_scheduled_to_be_deleted: bool = False,
    ) -> AbstractUser:
        """
        Finds and returns a single active user instance based on the provided
        parameters.

        :param user_id: The user id of the user.
        :param email: The username, which is their email address, of the user.
        :param exclude_users_scheduled_to_be_deleted: If set to True, the user will
            not be returned if it is scheduled to be deleted.
        :raises ValueError: When neither a `user_id` or `email` has been
            provided.
        :raises UserNotFound: When the user with the provided parameters has not
            been found.
        :return: The requested user.
        """

        if not user_id and not email:
            raise ValueError("Either a user id or email must be provided.")

        query = User.objects.filter(is_active=True).select_related("profile")
        if exclude_users_scheduled_to_be_deleted:
            query = query.filter(profile__to_be_deleted=False)

        if user_id:
            query = query.filter(id=user_id)

        if email:
            email = normalize_email_address(email)
            query = query.filter(username=email)

        try:
            return query.get()
        except User.DoesNotExist:
            raise UserNotFound("The user with the provided parameters is not found.")

    @transaction.atomic
    def force_create_user(self, email, name, password, **kwargs):
        """
        Creates a new user and their profile.

        :param email: The username/email of the new user.
        :param name: The full name of the new user.
        :param password: The password of the new user.
        :param kwargs: Additional kwargs that must be added when creating the User
            object.
        :raises UserAlreadyExist: When the user with the provided email already exists.
        :raises PasswordDoesNotMatchValidation: When a provided password does not match
            password validation.
        :raises DeactivatedUserException: When a user with the provided email exists but
            has been deactivated.
        :return: The newly created user object.
        """

        language = settings.LANGUAGE_CODE
        if "language" in kwargs:
            language = kwargs.pop("language") or settings.LANGUAGE_CODE

        email = normalize_email_address(email)
        user_query = User.objects_and_identities.filter(
            Q(email=email) | Q(username=email)
        )
        if user_query.exists():
            user = user_query.first()
            if user.is_active:
                raise UserAlreadyExist(f"A user with email {email} already exists.")
            else:
                raise DeactivatedUserException(
                    f"User with email {email} has been deactivated."
                )

        user = User(first_name=name, email=email, username=email, **kwargs)

        if password is not None:
            try:
                validate_password(password, user)
            except ValidationError as e:
                raise PasswordDoesNotMatchValidation(e.messages)
            user.set_password(password)

        user.save()

        # Immediately create the one-to-one relationship with the user profile
        # so we can safely use it everywhere else in the code.
        UserProfile.objects.create(user=user, language=language)

        return user

    def create_user(
        self,
        name: str,
        email: str,
        password: str,
        language: Optional[str] = None,
        workspace_invitation_token: Optional[str] = None,
        template: Template = None,
        auth_provider: Optional[AuthProviderModel] = None,
        email_verified: bool = False,
        workspace_invitation_link_slug: Optional[str] = None,
        join_invitation_link_workspace: bool = True,
        workspace_invitation_link_token: Optional[str] = None,
    ) -> AbstractUser:
        """
        Creates a new user with the provided information and creates a new workspace and
        application for him. If the optional workspace invitation is provided then the
        user joins that workspace without creating a new one.

        :param name: The name of the new user.
        :param email: The e-mail address of the user, this is also the username.
        :param password: The password of the user.
        :param language: The language selected by the user.
        :param workspace_invitation_token: If provided and valid, the invitation will be
            accepted and initial workspace will not be created.
        :param template: If provided, that template will be installed into the newly
            created workspace.
        :param auth_provider: If provided, a reference to the authentication
            provider will be stored in order to be able to provide different options
            for the user to login.
        :param email_verified: Whether the auth provider confirmed the email as
            verified. When True, the profile is marked verified at creation time.
        :param workspace_invitation_link_slug: If provided and valid, the user joins
            the workspace of the invitation link and initial workspace will not be
            created. Unlike an email invitation, the link doesn't verify the email.
        :param join_invitation_link_workspace: Whether the user joins the workspace
            of the invitation link right away. When False, the link only allows the
            signup, and the user confirms joining on the page of the link.
        :param workspace_invitation_link_token: The access token handed out for
            the password of a password protected invitation link.
        :raises: UserAlreadyExist: When a user with the provided username (email)
            already exists.
        :raises WorkspaceInvitationEmailMismatch: If the workspace invitation email
            does not match the one of the user.
        :raises SignupDisabledError: If signing up is disabled.
        :raises WorkspaceInvitationLinkDoesNotExist: If the invitation link does not
            exist.
        :raises WorkspaceInvitationLinkPasswordRequired: If the user joins a
            password protected invitation link right away without its token.
        :return: The user object.
        """

        core_handler = CoreHandler()

        workspace_invitation = None
        workspace_invitation_link = None
        workspace_user = None

        if workspace_invitation_token:
            workspace_invitation = core_handler.get_workspace_invitation_by_token(
                workspace_invitation_token
            )

            if email != workspace_invitation.email:
                raise WorkspaceInvitationEmailMismatch(
                    "The email address of the invitation does not match the one of the "
                    "user."
                )

        locked_invitation_link = False
        if workspace_invitation_link_slug:
            try:
                workspace_invitation_link = (
                    core_handler.get_workspace_invitation_link_by_slug(
                        workspace_invitation_link_slug,
                        access_token=workspace_invitation_link_token,
                    )
                )
            except WorkspaceInvitationLinkPasswordRequired:
                if join_invitation_link_workspace:
                    raise
                # Signing up through an identity provider can't carry the token
                # of a password protected link. The user still signs up as
                # someone joining through the link, and the page of the link
                # asks for the password before they can join. Without the
                # password, the link doesn't let them sign up on its own, so
                # this only works while anyone can sign up.
                locked_invitation_link = True

        invited_to_workspace = (
            workspace_invitation is not None
            or workspace_invitation_link is not None
            or locked_invitation_link
        )

        instance_settings = core_handler.get_settings()
        allow_new_signups = instance_settings.allow_new_signups
        allow_signup_for_invited_user = (
            instance_settings.allow_signups_via_workspace_invitations
            and (
                workspace_invitation is not None
                or workspace_invitation_link is not None
            )
        )
        if not (allow_new_signups or allow_signup_for_invited_user):
            raise DisabledSignupError("Sign up is disabled.")

        user = self.force_create_user(
            email=email,
            name=name,
            password=password,
            # This is the first ever user created in this baserow instance and
            # therefore the administrator user, lets give them staff rights so they
            # can set baserow wide settings.
            is_staff=not User.objects.exists(),
            language=language,
        )

        if instance_settings.show_admin_signup_page:
            instance_settings.show_admin_signup_page = False
            instance_settings.save()

        if email_verified:
            profile = user.profile
            profile.email_verified = True
            profile.save(update_fields=["email_verified"])

        # If we have an invitation to a workspace, then accept it.
        if workspace_invitation_token:
            workspace_user = core_handler.accept_workspace_invitation(
                user, workspace_invitation, token=workspace_invitation_token
            )
        elif workspace_invitation_link is not None and join_invitation_link_workspace:
            workspace_user = core_handler.join_workspace_via_invitation_link(
                user, workspace_invitation_link
            )

        if (
            # If the user signs up and installs a template, then we must create a
            # workspace because the template must be installed in one.
            template
            # If we still don't have a `WorkspaceUser`, which will be because we weren't
            # invited to a workspace, and `allow_global_workspace_creation` is enabled,
            # we'll create a workspace for this new user.
            and not workspace_user
            and instance_settings.allow_global_workspace_creation
        ):
            with translation.override(language):
                workspace_user = core_handler.create_workspace(
                    user=user, name=_("%(name)s's workspace") % {"name": name}
                )

        # If we've created a `WorkspaceUser` at some point, pluck out the `Workspace`.
        workspace = getattr(workspace_user, "workspace", None)
        user.default_workspace = workspace

        if not invited_to_workspace and template and workspace:
            core_handler.install_template(user, workspace, template)

        if (
            # If the user accepted an invitation, then a workspace already exists
            # making the onboarding redundant.
            invited_to_workspace
            # If the user signups up with a template, then we must create a workspace
            # because making the onboarding redundant.
            or template
            # If the user can't create a new workspace then the onboarding is
            # redundant because it can't create a workspace anyway.
            or not instance_settings.allow_global_workspace_creation
        ):
            profile = user.profile
            profile.completed_onboarding = True
            profile.save()

        # Call the user_created method for each plugin that is in the registry.
        for plugin in plugin_registry.registry.values():
            plugin.user_created(user, workspace, workspace_invitation, template)

        # register the authentication provider used to create the user
        if auth_provider is None:
            auth_provider = PasswordProviderHandler.get()
        auth_provider.user_signed_in(user)

        settings = CoreHandler().get_settings()
        email_verification_send_email_if = [
            Settings.EmailVerificationOptions.RECOMMENDED,
            Settings.EmailVerificationOptions.ENFORCED,
        ]
        if (
            settings.email_verification in email_verification_send_email_if
            and user.profile.email_verified is False
        ):
            UserHandler().send_email_pending_verification(user)

        return user

    def update_user(
        self,
        user: AbstractUser,
        first_name: Optional[str] = None,
        language: Optional[str] = None,
        email_notification_frequency: Optional[str] = None,
        completed_onboarding: Optional[bool] = None,
        completed_guided_tours: Optional[str] = None,
    ) -> AbstractUser:
        """
        Updates the user's account editable properties. Handles the scenario
        when a user edits his own account.

        :param user: The user instance to update.
        :param first_name: The new user first name.
        :param language: The language selected by the user.
        :param email_notification_frequency: The frequency chosen by the user to
            receive email notifications.
        :param completed_onboarding: Whether the onboarding was completed.
        :param completed_guided_tours: List containing the guided tour types that
            have been completed.
        :return: The updated user object.
        """

        if first_name is not None and first_name != user.first_name:
            user.first_name = first_name
            user.save()

        profile_fields_to_update = []

        if language is not None:
            user.profile.language = language
            profile_fields_to_update.append("language")

        if email_notification_frequency is not None:
            user.profile.email_notification_frequency = email_notification_frequency
            profile_fields_to_update.append("email_notification_frequency")

        if completed_onboarding is not None:
            user.profile.completed_onboarding = completed_onboarding
            profile_fields_to_update.append("completed_onboarding")

        if completed_guided_tours is not None:
            existing = set(user.profile.completed_guided_tours or [])
            new = set(completed_guided_tours)
            additions = new - existing

            if additions:
                user.profile.completed_guided_tours = list(existing.union(additions))
                profile_fields_to_update.append("completed_guided_tours")

        if profile_fields_to_update:
            user.profile.save(update_fields=profile_fields_to_update)

        user_updated.send(self, performed_by=user, user=user)

        return user

    def get_user_preferences(self, user: AbstractUser) -> Dict[str, Any]:
        """
        :param user: The user to get the preferences of.
        :return: A value for every registered preference type: the stored one when
            the user changed it and it is still valid, the type's default
            otherwise. Stored keys whose type is no longer registered are left
            out.
        """

        try:
            stored = user.profile.preferences
        except UserProfile.DoesNotExist:
            # Users created outside `create_user`, like with `createsuperuser`.
            stored = {}
        return {
            preference_type.type: preference_type.get_value(stored)
            for preference_type in user_preference_type_registry.get_all()
        }

    def update_user_preferences(
        self, user: AbstractUser, preferences: Dict[str, Any]
    ) -> Dict[str, Any]:
        """
        Stores the provided preferences, keeping the ones that are not provided.
        The values are expected to be validated against the registered types
        already, which the API serializer does.

        :param user: The user to update the preferences of.
        :param preferences: The changed values keyed by preference type.
        :return: All preferences of the user, see `get_user_preferences`.
        """

        profile, _ = UserProfile.objects.select_for_update().get_or_create(user=user)
        profile.preferences = {
            **profile.preferences,
            **{
                key: user_preference_type_registry.get(key).get_value_to_store(
                    profile.preferences, value
                )
                for key, value in preferences.items()
            },
        }
        profile.save(update_fields=["preferences"])
        user.profile = profile
        return self.get_user_preferences(user)

    @staticmethod
    def _get_password_state_hash(user: AbstractUser) -> str:
        """
        Generates a hash based on a piece of the user's password hash and last
        password change timestamp. It also uses the SECRET_KEY and the user's
        email to make sure the hash is unique for each user and each password
        change. This avoids the possibility of a password reset token being used
        multiple times, or from different email addresses for the same user.

        :param user: The user for which to generate the hash.
        :return: The generated hash to include in the password reset token
            payload.
        """

        last_change = user.profile.last_password_change
        last_change_str = last_change.isoformat() if last_change else ""
        message = f"{user.password[-30:]}{last_change_str}"
        return hmac_module.new(
            f"{user.email}-{settings.SECRET_KEY}".encode(),
            message.encode(),
            hashlib.sha256,
        ).hexdigest()

    def get_reset_password_signer(self) -> URLSafeTimedSerializer:
        """
        Instantiates the password reset serializer that can dump and load values.

        :return: The itsdangerous serializer.
        :rtype: URLSafeTimedSerializer
        """

        return URLSafeTimedSerializer(settings.SECRET_KEY, "user-reset-password")

    def get_change_email_signer(self) -> URLSafeTimedSerializer:
        """
        Instantiates the email change serializer that can dump and load values.

        :return: The itsdangerous serializer.
        :rtype: URLSafeTimedSerializer
        """

        return URLSafeTimedSerializer(settings.SECRET_KEY, "user-change-email")

    def send_reset_password_email(self, user: AbstractUser) -> bool:
        """
        Sends an email containing a password reset url to the user, unless too many
        were sent to the user recently.

        :param user: The user instance.
        :raises: ResetPasswordDisabledError: If the reset password is disabled.
        :return: Whether the email was sent.
        """

        if not is_human(user):
            return False
        if not CoreHandler().get_settings().allow_reset_password:
            raise ResetPasswordDisabledError("Reset password is disabled")

        if not consume_rate_limit(
            settings.BASEROW_SEND_RESET_PASSWORD_EMAIL_RATE_LIMIT,
            "send_reset_password_email",
            user.username,
        ):
            logger.warning(
                "Not sending a password reset email to user {user_id}, too many "
                "were requested recently.",
                user_id=user.id,
            )
            return False

        signer = self.get_reset_password_signer()
        signed_token = signer.dumps([user.id, self._get_password_state_hash(user)])
        reset_url = get_embedded_share_url(f"reset-password/{signed_token}")

        with translation.override(user.profile.language):
            email = ResetPasswordEmail(user, reset_url, to=[user.email])
            email.send()

        return True

    def reset_password(self, token: str, password: str) -> AbstractUser:
        """
        Changes the password of a user if the provided token is valid.

        :param token: The signed token that was send to the user.
        :param password: The new password of the user.
        :raises SignatureExpired: When the provided token's signature has expired.
        :raises UserNotFound: When a user related to the provided token has not been
            found.
        :raises PasswordDoesNotMatchValidation: When a provided password does not match
            password validation.
        :return: The updated user instance.
        """

        if not CoreHandler().get_settings().allow_reset_password:
            raise ResetPasswordDisabledError("Reset password is disabled.")

        signer = self.get_reset_password_signer()
        payload = signer.loads(token, max_age=settings.RESET_PASSWORD_TOKEN_MAX_AGE)

        if not isinstance(payload, list) or len(payload) != 2:
            raise BadSignature("Invalid token format")

        user_id, password_state_hash = payload

        with transaction.atomic():
            user = (
                User.objects.select_for_update()
                .filter(is_active=True, id=user_id)
                .first()
            )

            if user is None:
                raise UserNotFound(
                    "The user with the provided parameters is not found."
                )

            if not hmac_module.compare_digest(
                password_state_hash, self._get_password_state_hash(user)
            ):
                raise ResetPasswordTokenAlreadyUsed(
                    "The password reset link has already been used."
                )

            try:
                validate_password(password, user)
            except ValidationError as e:
                raise PasswordDoesNotMatchValidation(e.messages)

            user.set_password(password)
            user.save()

            user.profile.email_verified = True
            self.password_changed(
                user, ignore_web_socket_id=getattr(user, "web_socket_id", None)
            )

        return user

    def change_password(
        self, user: AbstractUser, old_password: str, new_password: str
    ) -> AbstractUser:
        """
        Changes the password of the provided user if the old password matches the
        existing one.

        :param user: The user for which the password needs to be changed.
        :param old_password: The old password of the user. This must match with the
            existing password else the InvalidPassword exception is raised.
        :param new_password: The new password of the user. After changing the user
            can only authenticate with this password.
        :raises InvalidPassword: When the provided old password is incorrect.
        :raises PasswordDoesNotMatchValidation: When a provided password does not match
            password validation.
        :return: The changed user instance.
        """

        if not is_human(user) or not user.check_password(old_password):
            raise InvalidPassword("The provided old password is incorrect.")

        try:
            validate_password(new_password, user)
        except ValidationError as e:
            raise PasswordDoesNotMatchValidation(e.messages)

        user.set_password(new_password)
        user.save()

        self.password_changed(
            user, ignore_web_socket_id=getattr(user, "web_socket_id", None)
        )

        return user

    def password_changed(
        self, user: AbstractUser, ignore_web_socket_id: Optional[str] = None
    ) -> None:
        """
        Ends the existing sessions of a user whose new password has just been set
        and saved, and tells them by email. Every path that changes a password must
        call this, otherwise someone holding an old token keeps access.

        JWT access and refresh tokens issued before now stop working, open
        real-time connections are closed and OAuth apps are signed out.

        :param user: The user whose password was changed.
        :param ignore_web_socket_id: The real-time connection to keep open, if the
            user changed their own password from that browser tab.
        """

        # last_password_change is used to invalidate old JWT tokens.
        user.profile.last_password_change = datetime.now(tz=timezone.utc)
        user.profile.save()

        user_password_changed.send(
            self, user=user, ignore_web_socket_id=ignore_web_socket_id
        )

        with translation.override(user.profile.language):
            PasswordChangedEmail(user, to=[user.email]).send()

    def send_change_email_confirmation(
        self, user: AbstractUser, new_email: str, password: str
    ):
        """
        Sends an email containing an email change confirmation url to the new email
        address.

        :param user: The user where to change the email for.
        :param new_email: The new email address to change to.
        :param password: The current password of the user for verification.
        :raises InvalidPassword: When the provided password is incorrect.
        :raises UserAlreadyExist: When a user with the new email already exists.
        :raises AuthProviderDisabled: When the password provider is disabled and the
            user is not staff.
        :raises ChangeEmailNotAllowed: When the user does not have a password set.
        """

        if not is_human(user):
            raise ChangeEmailNotAllowed()

        # Email changes are only for password-based accounts. Accounts that don't
        # have password set are accounts created via SSO.
        if user.password == "":  # nosec
            raise ChangeEmailNotAllowed()

        if not PasswordProviderHandler.get().enabled:
            raise AuthProviderDisabled()

        if not user.check_password(password):
            raise InvalidPassword("The provided password is incorrect.")

        new_email = normalize_email_address(new_email)

        # Check if a user with the new email already exists
        if User.objects_and_identities.filter(
            Q(email=new_email) | Q(username=new_email)
        ).exists():
            raise UserAlreadyExist(f"A user with email {new_email} already exists.")

        signer = self.get_change_email_signer()
        signed_payload = signer.dumps({"user_id": user.id, "new_email": new_email})
        confirmation_url = get_embedded_share_url(f"change-email/{signed_payload}")

        with translation.override(user.profile.language):
            email = ChangeEmailConfirmationEmail(
                user, new_email, confirmation_url, to=[new_email]
            )
            email.send()

    def change_email(self, token: str) -> Tuple[AbstractUser, str]:
        """
        Changes the email address of a user if the provided token is valid.

        :param token: The signed token that was sent to the new email address.
        :raises SignatureExpired: When the provided token's signature has expired.
        :raises UserNotFound: When a user related to the provided token has not been
            found.
        :raises UserAlreadyExist: When a user with the new email already exists.
        :raises EmailAlreadyChanged: When the email has already been changed to the
            requested address.
        :return: A tuple containing the updated user instance and the old email address.
        """

        signer = self.get_change_email_signer()
        payload = signer.loads(token, max_age=settings.CHANGE_EMAIL_TOKEN_MAX_AGE)

        user_id = payload["user_id"]
        new_email = normalize_email_address(payload["new_email"])

        user = self.get_active_user(user_id=user_id)
        old_email = normalize_email_address(user.email)

        # Check if the new email is the same as the current email
        if old_email == new_email:
            raise EmailAlreadyChanged(
                f"The email address has already been changed to the requested address."
            )

        # Check again if a user with the new email already exists because it could be
        # that a new user was created in the meantime.
        if (
            User.objects_and_identities.filter(
                Q(email=new_email) | Q(username=new_email)
            )
            .exclude(id=user.id)
            .exists()
        ):
            raise UserAlreadyExist(f"A user with email {new_email} already exists.")

        user.email = new_email
        user.username = new_email
        user.save()

        user_updated.send(self, performed_by=user, user=user)

        return user, old_email

    def user_signed_in_via_provider(
        self, user: AbstractUser, authentication_provider: AuthProviderModel
    ):
        """
        Registers the authentication provider used to authenticate the user.

        :param user: The user instance.
        :param authentication_provider: The authentication provider instance.
        """

        authentication_provider.user_signed_in(user)
        self.user_signed_in(user)

    def update_last_login(self, user: AbstractUser):
        """
        Update the user last_login date only if the previous last_login is old enough.

        :param user: The user that has just signed in.
        """

        now = datetime.now(tz=timezone.utc)
        if user.last_login is None or (now - user.last_login) > LAST_LOGIN_UPDATE_DELAY:
            update_last_login(None, user)

    def user_signed_in(self, user: AbstractUser):
        """
        Executes tasks and informs plugins when a user signs in.

        :param user: The user that has just signed in.
        """

        if user.profile.to_be_deleted:
            self.cancel_user_deletion(user)

        self.update_last_login(user)
        UserLogEntry.objects.create(actor=user, action="SIGNED_IN")

        # Call the user_signed_in method for each plugin that is in the registry to
        # notify all plugins that a user has signed in.
        from baserow.core.registries import plugin_registry

        for plugin in plugin_registry.registry.values():
            plugin.user_signed_in(user)

    @baserow_trace(tracer)
    def delete_user_log_entries_older_than(self, cutoff: datetime):
        """
        Deletes all UserLogEntry entries that are older than the given cutoff date.

        :param cutoff: The date and time before which all entries will be deleted.
        """

        delete_qs = UserLogEntry.objects.filter(timestamp__lt=cutoff)
        delete_qs._raw_delete(using=router.db_for_write(delete_qs.model))

    def lock_user(self, user: AbstractUser) -> bool:
        """
        Locks the row of the user until the end of the transaction. It's a
        `FOR NO KEY UPDATE`, so rows that reference the user can still be saved
        meanwhile.

        :param user: The user to lock.
        :return: Whether the user still exists.
        """

        return User.objects.select_for_update(no_key=True).filter(id=user.id).exists()

    def schedule_user_deletion(self, user: AbstractUser):
        """
        Schedules the user account deletion. The user is flagged as `to_be_deleted` and
        will be deleted after a predefined grace delay unless the user
        cancel his account deletion by log in again.
        This action sends an email to the user to explain the process.

        :param user: The user to flag as `to_be_deleted`.
        :raises UserIsLastAdmin: When the user cannot be deleted as they are the last
            admin.
        """

        if (
            user.is_staff
            and not User.objects.filter(is_staff=True).exclude(pk=user.pk).exists()
        ):
            raise UserIsLastAdmin("You are the last admin of the instance.")

        before_user_deleted.send(self, user=user)

        user.profile.to_be_deleted = True
        user.profile.save()

        # update last login to be more accurate
        self.update_last_login(user)

        core_settings = CoreHandler().get_settings()

        days_left = getattr(
            settings,
            "FORCE_ACCOUNT_DELETION_GRACE_DELAY",
            timedelta(days=core_settings.account_deletion_grace_delay),
        ).days

        with translation.override(user.profile.language):
            email = AccountDeletionScheduled(user, days_left, to=[user.email])
            email.send()

        user_deleted.send(self, performed_by=user, user=user)

    def cancel_user_deletion(self, user: AbstractUser):
        """
        Cancels a previously scheduled user account deletion. This action send an email
        to the user to confirm the cancelation.

        :param user: The user currently in pending deletion.
        """

        user.profile.to_be_deleted = False
        user.profile.save()

        with translation.override(user.profile.language):
            email = AccountDeletionCanceled(user, to=[user.email])
            email.send()

        user_restored.send(self, performed_by=user, user=user)

    @baserow_trace(tracer)
    def delete_expired_users_and_related_workspaces_if_last_admin(
        self, grace_delay: Optional[timedelta] = None
    ):
        """
        Executes all previously scheduled user account deletions for which
        the `last_login` date is earlier than the defined grace delay. If the users
        are the last admin of some workspaces, these workspaces are also deleted. An
        email is sent to confirm the user account deletion. This task is periodically
        executed.

        :param grace_delay: A timedelta that indicate the delay before permanently
          delete a user account. If this parameter is not given, the delay is defined
          in the core Baserow settings.
        """

        if not isinstance(grace_delay, timedelta):
            core_settings = CoreHandler().get_settings()
            grace_delay = getattr(
                settings,
                "FORCE_ACCOUNT_DELETION_GRACE_DELAY",
                timedelta(days=core_settings.account_deletion_grace_delay),
            )

        limit_date = datetime.now(tz=timezone.utc) - grace_delay

        users_to_delete = User.objects.filter(
            profile__to_be_deleted=True, last_login__lt=limit_date
        )

        workspace_users = WorkspaceUser.objects.filter(user__in=users_to_delete)

        deleted_user_info = []
        for u in users_to_delete.all():
            workspace_ids = [
                gu.workspace_id for gu in workspace_users if gu.user_id == u.id
            ]
            deleted_user_info.append(
                (u.id, u.username, u.email, u.profile.language, workspace_ids)
            )

        # A workspace needs to be deleted if one of the deleted users was an admin
        # and there is no *active* admin left after the deletion. Workspaces where
        # none of the deleted users were admins are left untouched, even if they
        # already had no admin.
        had_deleted_admin = WorkspaceUser.objects.filter(
            workspace=OuterRef("pk"),
            permissions="ADMIN",
            user__in=users_to_delete,
        )
        workspaces_to_be_deleted = (
            Workspace.objects.filter(template=None)
            .annotate(
                had_deleted_admin=Exists(had_deleted_admin),
                admin_count_after=Count(
                    "workspaceuser",
                    filter=(
                        Q(workspaceuser__permissions="ADMIN")
                        & Q(workspaceuser__user__profile__user_type="human")
                        & ~Q(workspaceuser__user__in=users_to_delete)
                    ),
                ),
            )
            .filter(had_deleted_admin=True, admin_count_after=0)
        )

        with transaction.atomic():
            for workspace in workspaces_to_be_deleted:
                # Here we use the trash handler to be sure that we delete every thing
                # related the workspaces like
                TrashHandler.permanently_delete(workspace)
            users_to_delete.delete()

        for id, username, email, language, workspace_ids in deleted_user_info:
            with translation.override(language):
                email = AccountDeleted(username, to=[email])
                email.send()
            user_permanently_deleted.send(self, user_id=id, workspace_ids=workspace_ids)

    def get_all_active_users_qs(self) -> QuerySet:
        """
        Returns a queryset of all users which are considered active and usable in a
        Baserow instance. Will filter out users who have be "banned/deactivated" by an
        admin or users who have scheduled their account for a deletion.
        """

        return User.objects.filter(
            profile__to_be_deleted=False,
            is_active=True,
        )

    def blacklist_refresh_token(self, refresh_token: str, expires_at: datetime):
        """
        Blacklists the provided refresh token. This results in not being able to
        generate access tokens anymore. The access tokens already generated keep
        working until they expire, unless the session is revoked as well with
        `revoke_refresh_token_session` or `revoke_session_access_tokens`.

        :param user: The user that owns the refresh token.
        :param refresh_token: The raw refresh token that must be blacklisted.
        :param expires_at: Date when the token expires, this will be used when
            cleaning up.
        """

        hashed_token = generate_hash(refresh_token)

        try:
            with transaction.atomic():
                BlacklistedToken.objects.create(
                    hashed_token=hashed_token,
                    expires_at=expires_at,
                )
        except IntegrityError:
            raise RefreshTokenAlreadyBlacklisted

    def refresh_token_hash_is_blacklisted(self, hashed_token: str) -> bool:
        """
        Checks if the provided refresh token hash is blacklisted.

        :param hashed_token: The refresh token hash that must be checked.
        :return: Whether the token is blacklisted.
        """

        return BlacklistedToken.objects.filter(hashed_token=hashed_token).exists()

    def refresh_token_is_blacklisted(self, refresh_token: str) -> bool:
        """
        Hash the provided refresh token and check if it is blacklisted.

        :param refresh_token: The refresh token that must be hashed and checked.
        :return: Whether the token is blacklisted.
        """

        hashed_token = generate_hash(refresh_token)
        return self.refresh_token_hash_is_blacklisted(hashed_token)

    def revoke_session_access_tokens(self, refresh_token: RefreshToken):
        """
        Makes every access token issued for the same login as the provided refresh
        token stop working.

        :param refresh_token: A refresh token of the session whose access tokens
            must be revoked.
        """

        mark_session_revoked(get_refresh_token_session_hash(refresh_token))

    def revoke_refresh_token_session(self, refresh_token: RefreshToken):
        """
        Revokes every refresh token rotated from the same login as the provided
        refresh token, and every access token issued for that login.

        :param refresh_token: A refresh token of the session that must be revoked.
        """

        BlacklistedToken.objects.get_or_create(
            hashed_token=get_refresh_token_session_hash(refresh_token),
            defaults={"expires_at": datetime_from_epoch(refresh_token["exp"])},
        )
        self.revoke_session_access_tokens(refresh_token)

    def refresh_token_session_is_revoked(self, refresh_token: RefreshToken) -> bool:
        """
        :param refresh_token: The refresh token that must be checked.
        :return: Whether the session of the refresh token has been revoked.
        """

        return self.refresh_token_hash_is_blacklisted(
            get_refresh_token_session_hash(refresh_token)
        )

    def rotate_refresh_token(self, refresh_token: str) -> RefreshToken:
        """
        Blacklists the provided refresh token and returns a new one with the same
        claims and expiry. A token that was blacklisted less than
        `REFRESH_TOKEN_REUSE_GRACE_PERIOD` ago can be rotated again, so that
        clients refreshing at the same time don't log each other out. Reusing it
        after that revokes the whole session, because the token was likely stolen.

        :param refresh_token: The raw refresh token that must be rotated.
        :raises RefreshTokenAlreadyBlacklisted: When the token or its session has
            been revoked.
        :return: The new refresh token.
        """

        token = RefreshToken(refresh_token)
        if self.refresh_token_session_is_revoked(token):
            raise RefreshTokenAlreadyBlacklisted

        blacklisted, created = BlacklistedToken.objects.get_or_create(
            hashed_token=generate_hash(refresh_token),
            defaults={"expires_at": datetime_from_epoch(token["exp"])},
        )
        if (
            not created
            and blacklisted.created_on
            < datetime.now(tz=timezone.utc) - settings.REFRESH_TOKEN_REUSE_GRACE_PERIOD
        ):
            self.revoke_refresh_token_session(token)
            raise RefreshTokenAlreadyBlacklisted

        token[SESSION_ID_CLAIM] = get_refresh_token_session_id(token)
        token.set_jti()
        return token

    def _get_email_verification_signer(self) -> URLSafeSerializer:
        return URLSafeSerializer(settings.SECRET_KEY, "verify-email")

    def create_email_verification_token(self, user: User) -> str:
        """
        Creates email verification token for the provided user
        based on the current user's email address.

        :param user: The user for which the token should be generated.
        """

        signer = self._get_email_verification_signer()
        expires_at = datetime.now(timezone.utc) + timedelta(days=1)
        return signer.dumps(
            {
                "user_id": user.id,
                "email": user.email,
                "expires_at": expires_at.isoformat(),
            }
        )

    def verify_email_address(self, token: str) -> User:
        """
        Marks the user's email address as verified if the
        provided token is a valid token that confirms the user's
        email address.

        :param token: The verification token.
        :raises InvalidVerificationToken: Raised when the token is
            expired, the user doesn't exist, or the user's email
            address doesn't match the one the token was issued for.
        :raises EmailAlreadyVerified: Raised when the user's
            email is verified already.
        """

        signer = self._get_email_verification_signer()
        try:
            token_data = signer.loads(token)
        except BadSignature as ex:
            raise InvalidVerificationToken() from ex

        if datetime.fromisoformat(token_data["expires_at"]) < datetime.now(
            tz=timezone.utc
        ):
            raise InvalidVerificationToken()

        try:
            user = self.get_active_user(user_id=token_data["user_id"])
        except UserNotFound as ex:
            raise InvalidVerificationToken() from ex

        if user.profile.email_verified:
            raise EmailAlreadyVerified()

        if user.email != token_data["email"]:
            raise InvalidVerificationToken()

        user_profile = user.profile
        user_profile.email_verified = True
        user_profile.save()

        # The link is often opened in another tab, so the tabs that are already open
        # are told as well, to offer what requires a verified email address.
        transaction.on_commit(
            lambda: broadcast_to_users.delay(
                [user.id],
                {
                    "type": "user_data_updated",
                    "user_data": {"user": {"email_verified": True}},
                },
            )
        )
        return user

    def send_email_pending_verification(self, user: User) -> bool:
        """
        Sends out a pending verification email to the user.

        :user: User that should receive the verification email.
        :raises EmailAlreadyVerified: Raised when the user's
            email is verified already.
        :return: Whether the email was sent, which isn't the case when too many
            were sent to the user recently.
        """

        if not is_human(user):
            return False
        if user.profile.email_verified:
            raise EmailAlreadyVerified()

        if not consume_rate_limit(
            settings.BASEROW_SEND_VERIFY_EMAIL_RATE_LIMIT,
            "send_verify_email",
            user.username,
        ):
            logger.warning(
                "Not sending a verification email to user {user_id}, too many were "
                "requested recently.",
                user_id=user.id,
            )
            return False

        token = self.create_email_verification_token(user)
        confirm_url = get_embedded_share_url(f"verify-email-address/{token}")

        with translation.override(user.profile.language):
            email = EmailPendingVerificationEmail(
                to=[user.email],
                confirm_url=confirm_url,
            )
            email.send(fail_silently=False)

        return True

    def start_share_onboarding_details_with_baserow(
        self,
        user,
        team: str,
        role: str,
        size: str,
        country: str,
        how: str,
    ):
        """
        Starts a celery task that shares some user information with baserow.io. Note
        that this is only triggered if the user given permission during the onboarding
        in the web-frontend.

        :param user: The user on whose behalf the information is shared.
        :param team: The team type that the user shared.
        :param role: The role that the user shared.
        :param size: The company size that the user shared.
        :param country: The country name that the user shared.
        """

        email = user.email

        share_onboarding_details_with_baserow.delay(
            email=email,
            team=team,
            role=role,
            size=size,
            country=country,
            how=how,
        )

    @baserow_trace(tracer)
    def share_onboarding_details_with_baserow(
        self, email, team, role, size, country, how
    ):
        """
        Makes an API request to baserow.io that shares the additional information. Note
        that this is only triggered if the user given permission during the onboarding
        in the web-frontend.

        :param team: The team type that the user shared.
        :param role: The role that the user shared.
        :param size: The company size that the user shared.
        :param country: The country name that the user shared.
        :param how: How the user found Baserow.
        """

        settings_object = CoreHandler().get_settings()
        base_url, headers = get_baserow_saas_base_url()
        authority_url = f"{base_url}/api/saas/onboarding/additional-details/"

        try:
            response = requests.post(
                authority_url,
                json={
                    "team": team,
                    "role": role,
                    "size": size,
                    "country": country,
                    "email": email,
                    "how": how,
                    "instance_id": settings_object.instance_id,
                },
                timeout=settings.ADDITIONAL_INFORMATION_TIMEOUT_SECONDS,
                headers=headers,
            )
            response.raise_for_status()
        except RequestException:
            logger.warning(
                "The onboarding details could not be shared with the Baserow team "
                "because the SaaS environment could not be reached."
            )
