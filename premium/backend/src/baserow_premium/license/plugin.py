from typing import Dict, Generator, Iterable, List, Optional, Set, Tuple

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.db.models import Q, QuerySet

from baserow.core.cache import local_cache
from baserow.core.models import Workspace
from baserow_premium.application_user_usage.constants import (
    DEFAULT_APPLICATION_USERS_LIMIT,
)
from baserow_premium.application_user_usage.utils import (
    get_instance_wide_application_user_count,
)
from baserow_premium.license.cache import (
    get_cached_instance_wide_licenses,
    set_cached_instance_wide_licenses,
)
from baserow_premium.license.exceptions import InvalidLicenseError
from baserow_premium.license.models import License
from baserow_premium.license.registries import LicenseType, SeatUsageSummary

User = get_user_model()
LICENSE_CACHE_KEY_PREFIX = "license"


class LicensePlugin:
    """
    A collection of methods used to query for what licenses a user has access to and
    hence which features they can use.
    """

    def __init__(self, cache_queries: bool = False):
        self.cache_queries = cache_queries
        self.queried_licenses_per_user = {}

    def user_has_feature(
        self,
        feature: str,
        user: AbstractUser,
        workspace: Workspace,
    ) -> bool:
        """
        Returns if the provided user has a feature enabled for a specific workspace from
        an active license or if they have that feature enabled instance wide and hence
        also for this workspace.

        :param feature: A string identifying a particular feature or set of features
            a license can grant a user.
        :param user: The user to check to see if they have a license active granting
            them the feature.
        :param workspace: The workspace to check to see if the user has the feature for.
        """

        return self.user_has_feature_instance_wide(feature, user) or (
            self._has_license_feature_only_for_specific_workspace(
                feature, user, workspace
            )
        )

    def instance_has_feature(
        self,
        feature: str,
    ) -> bool:
        """
        Checks if the Baserow instance has a particular feature granted by an active
        instance wide license.

        :param feature: The feature to check to see if active. Look for features.py
            files for these constant strings to use.
        :return: True if the feature is enabled globally for all users.
        """

        return any(
            feature in license_type.features
            for license_type in self.get_active_instance_wide_license_types(user=None)
        )

    def workspace_has_feature(self, feature: str, workspace: Workspace) -> bool:
        """
        Checks if the Baserow instance has a particular feature granted by an active
        instance wide license.

        :param feature: The feature to check to see if active. Look for features.py
            files for these constant strings to use.
        :param workspace: The workspace to get workspace wide features for.
        :return: True if the feature is enabled globally for all users.
        """

        return self.instance_has_feature(feature) or any(
            feature in license_type.features
            for license_type in self.get_active_workspace_licenses(workspace)
        )

    def get_workspace_ids_with_feature(
        self, feature: str, workspaces: Iterable[Workspace]
    ) -> Set[int]:
        """
        Bulk variant of `workspace_has_feature` for callers that check many
        workspaces at once, like the listing of a user's workspaces.

        :param feature: The feature to check to see if active. Look for features.py
            files for these constant strings to use.
        :param workspaces: The workspaces to check the feature for.
        :return: The ids of the given workspaces that have the feature.
        """

        workspaces = list(workspaces)
        if self.instance_has_feature(feature):
            return {workspace.id for workspace in workspaces}

        licenses = self.get_active_licenses_for_workspaces(workspaces)
        return {
            workspace.id
            for workspace in workspaces
            if any(
                feature in license_type.features
                for license_type in licenses.get(workspace.id, [])
            )
        }

    def user_has_feature_instance_wide(self, feature: str, user: AbstractUser) -> bool:
        """
        Returns if the provided user has a feature enabled for the entire site,
        and not only for one specific workspace from an active license.

        :param feature: A string identifying a particular feature or set of features
            a license can grant a user.
        :param user: The user to check to see if they have a license active granting
            them the feature.
        """

        return any(
            feature in license_type.features
            for license_type in self.get_active_instance_wide_license_types(user)
        )

    def _has_license_feature_only_for_specific_workspace(
        self, feature: str, user: AbstractUser, workspace: Workspace
    ) -> bool:
        """
        Returns if the provided user has a feature enabled for a specific workspace from
        an active license, but ignoring any instance-wide licenses they might have.

        :param feature: A string identifying a particular feature or set of features
            a license can grant a user.
        :param user: The user to check to see if they have a workspace level license
            active granting them the feature.
        :param workspace: The workspace to check to see if the user has the feature for.
        """

        def _available_features():
            active_licenses = self.get_active_specific_licenses_only_for_workspace(
                user, workspace
            )
            return set().union(*[license.features for license in active_licenses])

        available_features = local_cache.get(
            f"{LICENSE_CACHE_KEY_PREFIX}_features_{workspace.id}_{user.id}",
            _available_features,
        )
        return feature in available_features

    def get_active_instance_wide_license_types(
        self, user: Optional[AbstractUser]
    ) -> Generator[LicenseType, None, None]:
        for available_license in self.get_active_instance_wide_licenses(user):
            yield available_license.license_type

    def get_active_instance_wide_licenses(
        self, user: Optional[User]
    ) -> Generator[License, None, None]:
        """
        For the provided user returns the active licenses they have instance wide.
        If no user is provided then returns any licenses that are globally active for
        every single user in the instance.

        :param user: The user to lookup active instance wide licenses for.
        """

        yield from self._get_active_instance_wide_licenses(
            user.id if user is not None else None
        )

    def _get_active_instance_wide_licenses(
        self, user_id: Optional[int]
    ) -> Generator[License, None, None]:
        # When no specific user is requested, the result is shared across
        # requests and cached in Redis to skip the DB query and RSA verify.
        use_shared_cache = user_id is None and not self.cache_queries
        if use_shared_cache:
            cached = get_cached_instance_wide_licenses()
            if cached is not None:
                yield from cached
                return

        if self.cache_queries and user_id in self.queried_licenses_per_user:
            available_licenses = self.queried_licenses_per_user[user_id]
        else:
            available_license_q = Q(cached_untrusted_instance_wide=True)
            if user_id is not None:
                available_license_q |= Q(users__user_id__in=[user_id])

            def _get_available_licenses():
                return License.objects.filter(available_license_q).distinct()

            available_licenses = local_cache.get(
                f"{LICENSE_CACHE_KEY_PREFIX}_{user_id}_instance_wide_licenses",
                _get_available_licenses,
            )

        active_licenses = []
        for available_license in available_licenses:
            try:
                if available_license.is_active:
                    active_licenses.append(available_license)
            except InvalidLicenseError:
                pass

        if use_shared_cache:
            # Prime ``payload`` so consumers of the cached list don't re-run
            # RSA signature verification after an unpickle.
            for lic in active_licenses:
                _ = lic.payload
            set_cached_instance_wide_licenses(active_licenses)

        yield from active_licenses

        if self.cache_queries:
            self.queried_licenses_per_user[user_id] = available_licenses

    def get_active_specific_licenses_only_for_workspace(
        self, user: AbstractUser, workspace: Workspace
    ) -> Generator[LicenseType, None, None]:
        """
        Generates all the licenses for a specific workspace that a user has. Should not
        return any instance-wide licenses the user has.

        Provided as an overridable hook incase querying for only one specific workspace
        can be optimized. By default just defers to the `get_per_workspace_licenses`
        function.

        :param user: The user to get active licenses in the workspace for.
        :param workspace: The workspace to check to see any specific active licenses are
            enabled for.
        :return: A generator which produces the license types that the user has enabled
            for the workspace.
        """

        per_workspace_licenses = self.get_active_per_workspace_licenses(user)
        for active_license in per_workspace_licenses.get(workspace.id, set()):
            yield active_license

    def get_active_per_workspace_licenses(
        self, user: AbstractUser
    ) -> Dict[int, Set[LicenseType]]:
        """
        For the provided user returns the active licenses they have active per
        workspace. Does not take into account any instance wide licenses the user
        might have and only active licenses for specific workspaces.

        :param user: The user to lookup active per workspace licenses for.
        """

        return {}

    def get_active_workspace_licenses(
        self,
        workspace: Workspace,
    ) -> Generator[LicenseType, None, None]:
        """
        For the provided workspace returns which licenses are active.
        """

        return
        yield

    def get_active_licenses_for_workspaces(
        self, workspaces: Iterable[Workspace]
    ) -> Dict[int, Iterable[LicenseType]]:
        """
        Bulk variant of `get_active_workspace_licenses`.

        This implementation resolves the workspaces one by one. A license plugin that
        stores licenses per workspace should override this and load them in bulk
        instead, because its per workspace queries add up over the workspaces.

        :param workspaces: The workspaces to get the active licenses for.
        :return: The active license types per workspace id, which can be iterated only
            once. A workspace without any may be left out.
        """

        return {
            workspace.id: self.get_active_workspace_licenses(workspace)
            for workspace in workspaces
        }

    def get_workspaces_to_periodically_update_seats_taken_for(self) -> QuerySet:
        """
        Should return a queryset of all the workspaces that should have their
        seats_taken attribute periodically updated by the nightly usage job when
        enabled.
        """

        return Workspace.objects.filter(template__isnull=True)

    def get_seat_usage_for_workspace(
        self, workspace: Workspace
    ) -> Optional[SeatUsageSummary]:
        """
        Returns for the most important (the license type with the highest order) active
        license type on a workspace the seat usage summary for that workspace.

        If it doesn't make sense for that license type to have usage at the workspace
        level None will be returned.
        """

        sorted_licenses = sorted(
            self.get_active_instance_wide_license_types(user=None),
            key=lambda t: t.order,
            reverse=True,
        )
        if sorted_licenses:
            most_relevant_license_type = sorted_licenses[0]
            return most_relevant_license_type.get_seat_usage_summary_for_workspace(
                workspace
            )
        else:
            return None

    def get_application_user_usage_and_limit_for_workspace(
        self, workspace: Workspace
    ) -> Tuple[int, Optional[int]]:
        """
        Returns the application user usage and limit for the given workspace as a
        `(usage, limit)` tuple by asking the most important (the license type with
        the highest order) license type with an active license.

        This implementation always resolves a numeric limit: an unlicensed install
        gets the default one.

        :param workspace: The workspace to resolve the usage and limit for.
        :return: A `(usage, limit)` tuple.
        """

        # Unlike seats, application user capacity can be granted by licenses that
        # aren't instance wide (e.g. premium), so resolve the most relevant license
        # type from all active license rows instead of only the instance wide ones.
        active_license_types = [
            license_object.license_type
            for license_object in License.objects.all()
            if license_object.valid_payload and license_object.is_active
        ]
        if not active_license_types:
            # There is no license type to ask, so resolve the default here. Usage is
            # the instance wide count, matching how the licensed path counts it.
            return (
                get_instance_wide_application_user_count(),
                DEFAULT_APPLICATION_USERS_LIMIT,
            )

        most_relevant_license_type = max(
            active_license_types, key=lambda license_type: license_type.order
        )
        return most_relevant_license_type.get_application_user_usage_and_limit(
            workspace
        )

    def is_application_user_limit_instance_wide(self) -> bool:
        """
        Whether the application user limit applies to the instance as a whole, like
        the license based limit of a self-hosted install, rather than to each
        workspace separately, like a per workspace subscription quota.

        This drives which workspaces the periodic application user limit check
        notifies, and how the notification is worded. With an instance wide limit,
        every workspace with a user source is told when the instance reaches a
        threshold, even when it isn't the one using the application users, because
        its own logins are affected by it. A license plugin with per workspace limits
        should override this and return `False`, so that only the workspaces that
        have application users of their own, i.e. a user source in a published
        application, are checked, and so that the notification talks about the
        workspace instead of the instance.
        """

        return True

    def get_application_user_usage_and_limit_for_workspaces(
        self, workspaces: Iterable[Workspace]
    ) -> Dict[int, Tuple[int, Optional[int]]]:
        """
        Bulk variant of `get_application_user_usage_and_limit_for_workspace` for
        callers that check many workspaces at once, like the periodic application
        user limit check.

        This implementation resolves the workspaces one by one, which is cheap here
        because neither the usage (instance wide and cached) nor the limit depends on
        the workspace. A license plugin that resolves the usage or the limit per
        workspace, e.g. from a per workspace subscription, should override this and
        resolve them in bulk instead, because its per workspace queries add up over
        the workspaces of a large instance.
        `ApplicationUserUsageHandler.aggregate_user_source_counts_per_workspace`
        resolves the usage of many workspaces in a single pass for that purpose.

        :param workspaces: The workspaces to resolve the usage and limit for.
        :return: A `{workspace_id: (usage, limit)}` dict with an entry for every
            given workspace.
        """

        return {
            workspace.id: self.get_application_user_usage_and_limit_for_workspace(
                workspace
            )
            for workspace in workspaces
        }

    def get_seat_usage_for_specific_users(
        self, user_ids: List[int]
    ) -> Optional[SeatUsageSummary]:
        """
        Returns for the most important (the license type with the highest order) active
        license type for specific users the seat usage.

        If it doesn't make sense for that license type to have usage at the user level
        None will be returned.
        """

        sorted_licenses = sorted(
            self.get_active_instance_wide_license_types(user=None),
            key=lambda t: t.order,
            reverse=True,
        )
        if sorted_licenses:
            most_relevant_license_type = sorted_licenses[0]
            return most_relevant_license_type.get_seat_usage_summary_for_specific_users(
                user_ids
            )
        else:
            return None
