from __future__ import annotations

import os
from collections import Counter
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cached_property
from inspect import Parameter, signature
from typing import TYPE_CHECKING, Any, Literal, Optional, get_args, get_origin

from django.conf import settings

from celery.exceptions import SoftTimeLimitExceeded, TimeLimitExceeded
from loguru import logger

from baserow.core.ai_provider.constants import (
    AI_PROVIDER_TYPES,
    PROVIDER_ENVIRONMENT_SETTINGS,
)
from baserow.core.ai_provider.exceptions import InvalidAIProviderSettings
from baserow.core.ai_provider.resolution import (
    ScopedAIProviderState,
    get_ai_provider_state,
)
from baserow.core.fields import is_unreadable_secret
from baserow.core.models import Workspace
from baserow.core.registry import Instance, Registry
from baserow.core.task_limits import task_checkpoint

from .constants import REASONING_EFFORTS, ProviderFailure, ReasoningEffort
from .exceptions import (
    GenerativeAITypeDoesNotExist,
    UnreadableAIProviderSecret,
    find_provider_error,
    get_provider_status_code,
    get_user_friendly_error_message,
    is_out_of_credits,
    is_transport_failure,
)
from .lifecycle import run_agent_sync_with_model
from .usage import AIUsageScope, UsageReportingModel

if TYPE_CHECKING:
    from pydantic_ai import Agent, WebSearchTool
    from pydantic_ai.messages import UserContent
    from pydantic_ai.models import Model
    from pydantic_ai.settings import ModelSettings, ThinkingLevel

    from baserow_premium.fields.ai_file import AIFile

    from .output_validation import ModelOutputValidator


@dataclass(frozen=True)
class GenerativeAIModelConfiguration:
    """Provider-owned request behavior for one model, without credentials."""

    model_class: type[Model] | None = None
    settings_overrides: dict[str, ModelSettings] = field(default_factory=dict)
    output_validator: ModelOutputValidator | None = None
    settings_sanitizer: Callable[[dict[str, Any]], dict[str, Any]] | None = None


_DEFAULT_MODEL_CONFIGURATION = GenerativeAIModelConfiguration()


def call_with_supported_kwargs(method: Any, **kwargs) -> Any:
    """
    Call an overridable registry method with only the arguments it declares.

    Provider types are an extension point, so an out-of-tree type may still
    define an older signature. It then resolves whatever the caller could not
    hand it, which costs queries but stays correct.
    """

    parameters = signature(method).parameters
    if any(
        parameter.kind is Parameter.VAR_KEYWORD for parameter in parameters.values()
    ):
        return method(**kwargs)
    return method(
        **{name: value for name, value in kwargs.items() if name in parameters}
    )


def get_known_model_names(model_name_type: Any, *additional_types: Any) -> list[str]:
    """Collect model IDs from ordered type hints, keeping the first occurrence."""

    names: list[str] = []

    def collect(type_value: Any) -> None:
        type_value = getattr(type_value, "__value__", type_value)
        if get_origin(type_value) is Literal:
            names.extend(
                value for value in get_args(type_value) if isinstance(value, str)
            )
            return
        for type_arg in get_args(type_value):
            collect(type_arg)

    collect(model_name_type)
    for additional_type in additional_types:
        collect(additional_type)
    return list(dict.fromkeys(names))


@dataclass(frozen=True)
class EmbedKindLimit:
    """A provider cap on one kind of embedded file, such as images or documents."""

    extensions: frozenset[str]
    max_file_bytes: int
    max_files: int


class FileHandler:
    """Handles file processing for an AI provider.

    The cascade tries each strategy in order for every file:
    inline (text) -> embed (binary) -> upload (API) -> skip.

    Subclasses configure behavior via extension sets and by overriding
    ``_upload``, ``_can_upload_file``, and ``delete_file`` as needed.
    """

    _EMBEDDABLE_EXTENSIONS: set[str] = set()
    _INLINEABLE_EXTENSIONS: set[str] = set()
    _UPLOADABLE_EXTENSIONS: set[str] = set()

    _MAX_EMBED_PAYLOAD_BYTES = 45 * 1024 * 1024  # 50 MB minus headroom
    _MAX_EMBEDS_PER_REQUEST = 500
    _INLINE_UPLOAD_THRESHOLD_BYTES = 10 * 1024  # 10 KB
    _EMBED_KIND_LIMITS: tuple[EmbedKindLimit, ...] = ()

    def _has_embed_budget(
        self, file_size: int, embed_count: int, embed_payload_size: int
    ) -> bool:
        """
        Check whether adding a file of the given size would stay within the
        per-request embed limits.

        :param file_size: Size of the file in bytes.
        :param embed_count: Number of files already embedded in this request.
        :param embed_payload_size: Total bytes already embedded in this request.
        :return: True if the file fits within both count and payload limits.
        """

        return (
            embed_count < self._MAX_EMBEDS_PER_REQUEST
            and embed_payload_size + file_size <= self._MAX_EMBED_PAYLOAD_BYTES
        )

    def _can_inline_file(
        self, ext: str, size: int, embed_count: int, embed_payload_size: int
    ) -> bool:
        """
        Check whether a file can be inlined as text content.

        :param ext: Lowercase file extension including the dot.
        :param size: File size in bytes.
        :param embed_count: Number of files already embedded in this request.
        :param embed_payload_size: Total bytes already embedded in this request.
        :return: True if the file extension is inlineable, the file is small
            enough, and the embed budget has room.
        """

        return (
            ext in self._INLINEABLE_EXTENSIONS
            and size <= self._INLINE_UPLOAD_THRESHOLD_BYTES
            and self._has_embed_budget(size, embed_count, embed_payload_size)
        )

    def _can_embed_file(
        self, ext: str, size: int, embed_count: int, embed_payload_size: int
    ) -> bool:
        """
        Check whether a file can be embedded as binary content.

        :param ext: Lowercase file extension including the dot.
        :param size: File size in bytes.
        :param embed_count: Number of files already embedded in this request.
        :param embed_payload_size: Total bytes already embedded in this request.
        :return: True if the file extension is embeddable and the embed budget
            has room.
        """

        return ext in self._EMBEDDABLE_EXTENSIONS and self._has_embed_budget(
            size, embed_count, embed_payload_size
        )

    def _fits_embed_kind_limits(
        self, ext: str, size: int, embedded_extensions: Counter[str]
    ) -> bool:
        """
        Check the provider's per-kind caps before embedding a file.

        :param ext: Lowercase file extension including the dot.
        :param size: File size in bytes.
        :param embedded_extensions: Files already embedded in this request, per
            extension.
        :return: False if a limit for this file's kind would be exceeded.
        """

        for limit in self._EMBED_KIND_LIMITS:
            if ext not in limit.extensions:
                continue
            embedded = sum(
                embedded_extensions[extension] for extension in limit.extensions
            )
            if size > limit.max_file_bytes or embedded >= limit.max_files:
                return False
        return True

    def _can_upload_file(self, ext: str, size: int) -> bool:
        """
        Check whether a file can be uploaded via the provider API.

        :param ext: Lowercase file extension including the dot.
        :param size: File size in bytes.
        :return: True if the file extension is uploadable.
        """

        return ext in self._UPLOADABLE_EXTENSIONS

    def _embed(self, ai_file: "AIFile") -> None:
        """
        Embed a file as binary content by reading its bytes and setting
        ``ai_file.content`` to a ``BinaryContent`` instance.

        :param ai_file: The file to embed.
        """

        from pydantic_ai import BinaryContent

        ai_file.content = BinaryContent(
            data=ai_file.read_content(),
            media_type=ai_file.mime_type,
            identifier=ai_file.original_name,
        )

    def _inline_text(self, ai_file: "AIFile") -> bool:
        """
        Try to inline file content as a ``TextContent`` instance. Sets
        ``ai_file.content`` on success.

        :param ai_file: The file to inline.
        :return: True if the file was valid UTF-8 and was inlined, False
            otherwise.
        """

        from pydantic_ai import TextContent

        try:
            text = ai_file.read_content().decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            return False
        ai_file.content = TextContent(
            content=(
                f"[Content of file '{ai_file.original_name}']\n{text}\n[End of file]"
            ),
            metadata={"source": ai_file.original_name},
        )
        return True

    def _upload(
        self,
        ai_file: "AIFile",
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> None:
        """
        Upload a file via the provider API. Must be overridden by subclasses
        that declare ``_UPLOADABLE_EXTENSIONS``. Sets ``ai_file.content`` and
        ``ai_file.provider_file_id`` on success.

        :param ai_file: The file to upload.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        raise NotImplementedError(
            f"{type(self).__name__} declares _UPLOADABLE_EXTENSIONS but does "
            f"not implement _upload()"
        )

    def prepare_files(
        self,
        files: list["AIFile"],
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> list["AIFile"]:
        """
        Process files into prompt content using the cascade:
        inline -> embed -> upload -> skip. Only files that were
        successfully processed (with ``content`` set) are returned.

        :param files: List of AIFile instances to process.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        :return: The subset of files that were successfully processed.
        """

        embed_payload_size = 0
        embed_count = 0
        embedded_extensions: Counter[str] = Counter()

        for ai_file in files:
            task_checkpoint()
            _, ext = os.path.splitext(ai_file.name)
            ext = ext.lower()

            try:
                if self._can_inline_file(
                    ext, ai_file.size, embed_count, embed_payload_size
                ):
                    if self._inline_text(ai_file):
                        embed_payload_size += ai_file.size
                        embed_count += 1
                        continue

                if self._can_embed_file(
                    ext, ai_file.size, embed_count, embed_payload_size
                ) and self._fits_embed_kind_limits(
                    ext, ai_file.size, embedded_extensions
                ):
                    self._embed(ai_file)
                    embed_payload_size += ai_file.size
                    embed_count += 1
                    embedded_extensions[ext] += 1
                    continue

                if self._can_upload_file(ext, ai_file.size):
                    self._upload(ai_file, workspace, settings_override)
            except (SoftTimeLimitExceeded, TimeLimitExceeded):
                raise
            except Exception as exc:
                logger.warning(f"Skipping file {ai_file.name}: {exc}")

        return [f for f in files if f.content is not None]

    def delete_file(
        self,
        ai_file: "AIFile",
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> None:
        """
        Delete a single uploaded file from the provider. Must be overridden
        by subclasses that upload files (i.e. that set ``provider_file_id``
        during ``_upload``).

        :param ai_file: The file to delete.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        raise NotImplementedError(
            f"{type(self).__name__} does not implement delete_file()"
        )

    def cleanup_files(
        self,
        files: list["AIFile"],
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> None:
        """
        Delete all provider-uploaded files. Only files with a
        ``provider_file_id`` are processed. Safe to call with an empty list.

        :param files: List of AIFile instances returned by ``prepare_files``.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        for ai_file in files:
            if not ai_file.provider_file_id:
                continue
            try:
                self.delete_file(ai_file, workspace, settings_override)
            except Exception:
                logger.warning(
                    f"Failed to delete provider file {ai_file.provider_file_id}."
                )


class InstanceProviderSettings(dict):
    """
    Provider settings configured for the whole instance: by an instance admin, or
    with environment variables. Settings in a plain dict are taken as set by a
    workspace or an AI integration.
    """


@dataclass(frozen=True)
class ResolvedModelSettings:
    """The connection settings of a model, and whose credentials they are."""

    settings: Optional[dict[str, Any]]
    # Whether the credentials aren't owned by the workspace, but shared by the
    # instance: configured by an instance admin or with environment variables.
    uses_shared_key: bool


class GenerativeAIModelType(Instance):
    # Default to the legacy contract so out-of-tree providers remain compatible.
    supports_legacy_workspace_settings = True

    @cached_property
    def file_handler(self) -> FileHandler | None:
        """
        Return the file handler for this provider, or None if the provider
        does not support files. Override in subclasses to return a concrete
        ``FileHandler`` instance.
        """

        return None

    @property
    def supports_files(self) -> bool:
        """Return True if this provider supports file attachments."""

        return self.file_handler is not None

    def get_web_search_tool(
        self, model_name: str, with_function_tools: bool
    ) -> WebSearchTool | None:
        """
        Return the provider's own web search for a model, when it offers one.

        :param model_name: The model identifier.
        :param with_function_tools: Whether the model also gets function tools, which
            some models can't combine with web search.
        :return: The tool to give the model, or None when it can't search the web.
        """

        return None

    def get_known_models(self) -> list[str] | None:
        """
        Return model identifiers known by the installed Pydantic AI client.

        ``None`` means that Pydantic AI has no static catalog for this provider.
        Known identifiers are suggestions only and can still be unavailable to the
        configured provider account.
        """

        return None

    def prepare_files(
        self,
        files: list["AIFile"],
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> list["AIFile"]:
        """
        Prepare files for prompting by processing them through the file handler,
        if available. Returns the list of AIFile instances that were
        successfully prepared (i.e. have their `content` attribute set). Should
        be called before prompting, and the returned files should be passed to
        the prompt via the `content` parameter for multi-modal input.

        :param files: The list of AIFile instances to prepare.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        if self.file_handler is None:
            raise NotImplementedError(
                f"{type(self).__name__} does not support files. "
                f"Check supports_files before calling prepare_files()."
            )
        return self.file_handler.prepare_files(files, workspace, settings_override)

    def cleanup_files(
        self,
        files: list["AIFile"],
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> None:
        """
        Cleanup previously uploaded files via the file handler. Should be called
        in a finally block after prompting, to ensure cleanup happens even if
        prompting fails.

        :param files: The list of AIFile instances to clean up.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        if self.file_handler is None:
            raise NotImplementedError(
                f"{type(self).__name__} does not support files. "
                f"Check supports_files before calling cleanup_files()."
            )
        self.file_handler.cleanup_files(files, workspace, settings_override)

    def get_workspace_setting(
        self,
        workspace: Optional[Workspace],
        key: str,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> Any:
        """
        Get a setting for this AI model type.

        :param workspace: The workspace to get settings from.
        :param key: The setting key to retrieve.
        :param settings_override: Optional dict of settings to use instead of workspace
            settings. Format: {"api_key": "...", "models": [...]}
        :return: The setting value or None.
        """

        if settings_override is not None and key in settings_override:
            return settings_override[key]

        if not self.supports_legacy_workspace_settings or not isinstance(
            workspace, Workspace
        ):
            return None

        settings = workspace.generative_ai_models_settings or {}
        type_settings = settings.get(self.type, {})
        return type_settings.get(key, None)

    def get_configured_setting(
        self,
        workspace: Optional[Workspace],
        key: str,
        settings_override: Optional[dict[str, Any]] = None,
        feature_type: str | None = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> tuple[bool, Any]:
        """
        Resolve a non-environment setting and report whether it is authoritative.

        Explicit overrides come first. Workspace models override matching instance
        models while non-overridden instance models remain inherited. If no
        workspace provider exists, a complete legacy workspace JSON
        configuration is checked before an inherited instance provider and
        environment settings. Incomplete legacy settings are never combined with
        credentials from another scope.

        :param workspace: The workspace scope, or None for instance settings.
        :param key: The provider setting to resolve.
        :param settings_override: Explicit provider settings supplied by the caller.
        :param feature_type: Restrict model availability to this feature, if given.
        :param state: Pre-loaded state for this scope. Callers resolving many
            settings, or many workspaces, load it once and pass it here so the
            provider rows are read from the database a single time.
        :returns: Whether the resolved value is authoritative and the value itself.
            An authoritative empty value suppresses the environment fallback.
        :raises UnreadableAIProviderSecret: When the value is a stored secret that
            can't be decrypted.
        """

        configured, value, _ = self._resolve_configured_setting(
            workspace, key, settings_override, feature_type, state
        )
        if is_unreadable_secret(value):
            raise UnreadableAIProviderSecret()
        return configured, value

    def is_instance_setting(
        self,
        workspace: Optional[Workspace],
        key: str,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> bool:
        """
        Tell who configured a connection setting, like a provider URL.

        :param workspace: The workspace scope, or None for instance settings.
        :param key: The provider setting to resolve.
        :param settings_override: Explicit provider settings supplied by the caller.
        :returns: True when the value `get_configured_setting` resolves, or the
            environment setting used without one, was configured for the whole
            instance. False when a workspace or an AI integration set it.
        """

        return self._resolve_configured_setting(workspace, key, settings_override)[2]

    def _resolve_configured_setting(
        self,
        workspace: Optional[Workspace],
        key: str,
        settings_override: Optional[dict[str, Any]] = None,
        feature_type: str | None = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> tuple[bool, Any, bool]:
        # `get_configured_setting`, and whether the value belongs to the instance:
        # an instance provider, `InstanceProviderSettings`, or no value at all,
        # which leaves the environment setting. Models can mix both scopes, so
        # they're never reported as the instance's.
        model_settings_override = None
        if settings_override is not None and key in settings_override:
            is_instance_override = isinstance(
                settings_override, InstanceProviderSettings
            )
            if key != "models":
                return True, settings_override[key], is_instance_override
            complete_override = self._get_complete_provider_settings(settings_override)
            if complete_override is not None:
                return True, complete_override["models"], False
            model_settings_override = settings_override[key]

        if state is None:
            state = get_ai_provider_state(workspace)
        workspace_providers = state.owned_providers
        instance_providers = state.instance_providers
        unavailable_provider_ids = state.unavailable_instance_provider_ids

        workspace_provider = workspace_providers.get(self.type)
        if workspace_provider is None and model_settings_override is None:
            legacy_settings = self._get_complete_legacy_workspace_settings(workspace)
            if legacy_settings is not None:
                # Legacy settings that could not be imported still own their
                # connection and models independently of the instance provider.
                return True, legacy_settings.get(key), False
        instance_provider = instance_providers.get(self.type)
        if workspace_provider is None and instance_provider is None:
            if model_settings_override is not None:
                return True, model_settings_override, False
            return False, None, True

        if key == "models":
            workspace_models = []
            overridden_identifiers = set()
            if workspace_provider is not None and workspace_provider.is_active:
                workspace_model_rows = list(workspace_provider.models.all())
                overridden_identifiers = {
                    model.model_identifier for model in workspace_model_rows
                }
                workspace_models = [
                    model.model_identifier
                    for model in workspace_model_rows
                    if model.is_enabled
                    and (feature_type is None or feature_type in model.feature_types)
                ]

            instance_models = []
            if (
                instance_provider is not None
                and instance_provider.is_active
                and instance_provider.id not in unavailable_provider_ids
            ):
                instance_models = [
                    model.model_identifier
                    for model in instance_provider.models.all()
                    if model.is_enabled
                    and (feature_type is None or feature_type in model.feature_types)
                    and model.model_identifier not in overridden_identifiers
                ]
            effective_models = workspace_models + instance_models
            if model_settings_override is not None:
                effective_model_set = set(effective_models)
                effective_models = [
                    model
                    for model in model_settings_override
                    if model in effective_model_set
                ]
            return True, effective_models, False

        provider = None
        if workspace_provider is not None and workspace_provider.is_active:
            provider = workspace_provider
        elif (
            instance_provider is not None
            and instance_provider.is_active
            and instance_provider.id not in unavailable_provider_ids
        ):
            provider = instance_provider
        if provider is None:
            return True, None, False
        return (
            True,
            self._get_provider_setting(provider, key),
            provider.workspace_id is None,
        )

    @staticmethod
    def _get_provider_setting(provider: Any, key: str) -> Any:
        if key == "api_key":
            return provider.api_key
        return provider.extra_settings.get(key)

    def _get_provider_settings(self, provider: Any) -> dict[str, Any]:
        extra_setting_names = AI_PROVIDER_TYPES[self.type]["extra_settings"]
        provider_settings = {
            "api_key": provider.api_key,
            "models": [
                model.model_identifier
                for model in provider.models.all()
                if model.is_enabled
            ],
            **{name: provider.extra_settings.get(name) for name in extra_setting_names},
        }
        if provider.workspace_id is None:
            return InstanceProviderSettings(provider_settings)
        return provider_settings

    def _get_complete_legacy_workspace_settings(
        self, workspace: Optional[Workspace]
    ) -> Optional[dict[str, Any]]:
        """Return legacy settings only when they define their own connection."""

        if not self.supports_legacy_workspace_settings or not isinstance(
            workspace, Workspace
        ):
            return None

        legacy_settings = workspace.generative_ai_models_settings
        if not isinstance(legacy_settings, dict):
            return None
        values = legacy_settings.get(self.type)
        return self._get_complete_provider_settings(values)

    def _get_complete_provider_settings(self, values: Any) -> Optional[dict[str, Any]]:
        """
        Validate and normalize a built-in provider's complete connection.

        :param values: The provider settings to validate, possibly missing or
            incomplete legacy JSON.
        :returns: The provider's own credentials, normalized model list and every
            optional connection setting, with None for absent optional values.
            Returns None for incomplete settings or an unsupported provider type.
        """

        # The database-backed provider feature intentionally supports a closed
        # set of built-in provider types. GenerativeAIModelType remains an
        # extension point, though, and existing out-of-tree types still own
        # their legacy workspace settings. Leave those settings to the
        # extension instead of indexing the built-in provider metadata below.
        if self.type not in AI_PROVIDER_TYPES:
            return None

        from baserow.core.ai_provider.provider_types import (
            get_legacy_workspace_provider_values,
        )

        try:
            provider_values = get_legacy_workspace_provider_values(self.type, values)
        except InvalidAIProviderSettings:
            return None

        # Include every connection setting, even when its value is absent. The
        # returned dictionary is an atomic override: omitting an optional key
        # would let provider getters inherit that key from another scope.
        extra_settings = provider_values["extra_settings"]
        return {
            "api_key": provider_values["api_key"],
            "models": provider_values["models"],
            **{
                name: extra_settings.get(name)
                for name in AI_PROVIDER_TYPES[self.type]["extra_settings"]
            },
        }

    def get_atomic_settings_override(self, values: Any) -> dict[str, Any] | None:
        """Return a self-contained settings override, or ``None`` if incomplete.

        Built-in database-backed providers must supply their own complete
        connection so an override can never borrow credentials from another
        scope. Out-of-tree providers own their validation and settings contract,
        so their dictionaries retain the legacy authoritative behavior. Extensions
        with partial/inherited settings should override this hook and return
        ``None`` until their connection is complete.

        :param values: The explicit provider settings to consider as an override.
        :returns: A new dictionary containing the complete connection, or None
            when the values cannot supply one. For out-of-tree providers, the
            default implementation copies any dictionary without normalization.
        """

        if self.type not in AI_PROVIDER_TYPES:
            return dict(values) if isinstance(values, dict) else None
        return self._get_complete_provider_settings(values)

    def get_model_settings_override(
        self,
        model_name: str,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> Optional[dict[str, Any]]:
        """Resolve the complete provider configuration owning ``model_name``.

        :param model_name: The model whose connection settings are requested.
        :param workspace: The owning workspace, or None for instance resolution.
        :param settings_override: An explicit connection override, if supplied.
        :param state: Pre-loaded provider state for this scope, if available.
        :returns: The complete settings override, including environment fallbacks,
            or None when provider getters should resolve their own settings.
        """

        return self.resolve_model_settings(
            model_name, workspace, settings_override, state
        ).settings

    def resolve_model_settings(
        self,
        model_name: str,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> ResolvedModelSettings:
        """Like `get_model_settings_override`, but also tells whether the
        credentials are shared by the instance or owned by the workspace.

        :param model_name: The model whose connection settings are requested.
        :param workspace: The owning workspace, or None for instance resolution.
        :param settings_override: An explicit connection override, if supplied.
        :param state: Pre-loaded provider state for this scope, if available.
        :returns: The settings and whose credentials they are.
        """

        if settings_override is not None:
            # Passed in explicitly, so taken as owned by the workspace.
            return ResolvedModelSettings(settings_override, False)

        if not isinstance(workspace, Workspace):
            # The provider getters fall back to the instance or environment.
            return ResolvedModelSettings(None, True)

        if state is None:
            state = get_ai_provider_state(workspace)
        instance_providers = state.instance_providers
        unavailable_provider_ids = state.unavailable_instance_provider_ids

        workspace_provider = state.owned_providers.get(self.type)
        if workspace_provider is not None and workspace_provider.is_active:
            if any(
                model.model_identifier == model_name
                for model in workspace_provider.models.all()
            ):
                return ResolvedModelSettings(
                    self._get_provider_settings(workspace_provider),
                    False,
                )

        if workspace_provider is None:
            legacy_settings = self._get_complete_legacy_workspace_settings(workspace)
            if legacy_settings is not None:
                return ResolvedModelSettings(
                    legacy_settings
                    if model_name in legacy_settings["models"]
                    else None,
                    False,
                )

        instance_provider = instance_providers.get(self.type)
        if (
            instance_provider is not None
            and instance_provider.is_active
            and instance_provider.id not in unavailable_provider_ids
            and any(
                model.model_identifier == model_name and model.is_enabled
                for model in instance_provider.models.all()
            )
        ):
            return ResolvedModelSettings(
                self._get_provider_settings(instance_provider),
                True,
            )

        if workspace_provider is None and instance_provider is None:
            environment_settings = PROVIDER_ENVIRONMENT_SETTINGS.get(self.type)
            if environment_settings is not None:
                # Keep environment-backed prompts and file clients on the same
                # resolved connection without reopening provider state in workers.
                # Preserve raw values and absent optional settings just as the
                # provider getters do; import validation must not alter them here.
                api_key_setting = environment_settings["api_key"]
                return ResolvedModelSettings(
                    InstanceProviderSettings(
                        {
                            "api_key": getattr(settings, api_key_setting)
                            if api_key_setting
                            else None,
                            "models": getattr(settings, environment_settings["models"]),
                            **{
                                name: getattr(settings, setting_name)
                                for name, setting_name in environment_settings[
                                    "extra_settings"
                                ].items()
                            },
                        }
                    ),
                    True,
                )

        # The provider getters resolve their own credentials. Like
        # `get_configured_setting`, they only prefer an active workspace provider,
        # an inactive one falls back to the instance provider.
        return ResolvedModelSettings(
            None, workspace_provider is None or not workspace_provider.is_active
        )

    def get_api_key(
        self,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> Optional[str]:
        """
        Return the API key for this provider, or None if not configured.

        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        :param state: Pre-loaded state for this scope.
        :return: The API key string, or None.
        """

        return None

    def is_enabled(
        self,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> bool:
        """
        Return True if this provider has both an API key and at least one
        enabled model. Ollama overrides this to check the host instead.

        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        :param state: Pre-loaded state for this scope.
        :return: True if the provider is enabled.
        """

        try:
            has_api_key = bool(
                call_with_supported_kwargs(
                    self.get_api_key,
                    workspace=workspace,
                    settings_override=settings_override,
                    state=state,
                )
            )
        except UnreadableAIProviderSecret:
            # Still listed, so using it can say why it fails.
            has_api_key = True
        return has_api_key and bool(
            self.call_get_enabled_models(
                workspace=workspace, settings_override=settings_override, state=state
            )
        )

    def get_enabled_models(
        self,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        feature_type: str | None = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> list[str]:
        """
        Return the list of enabled model names for this provider.

        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        :param feature_type: Restrict to models available to this AI feature.
        :param state: Pre-loaded state for this scope.
        :return: List of model name strings, empty if none configured.
        """

        return []

    def call_get_enabled_models(
        self,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        feature_type: str | None = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> list[str]:
        """Call ``get_enabled_models`` with only the arguments it declares."""

        return call_with_supported_kwargs(
            self.get_enabled_models,
            workspace=workspace,
            settings_override=settings_override,
            feature_type=feature_type,
            state=state,
        )

    def get_enabled_models_for_feature(
        self,
        feature_type: str,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> list[str]:
        """Return the models this AI feature is allowed to select."""

        return self.call_get_enabled_models(
            workspace=workspace,
            settings_override=settings_override,
            feature_type=feature_type,
            state=state,
        )

    def get_ai_model(
        self,
        model_name: str,
        workspace: Optional[Workspace] = None,
        settings_override: Optional[dict[str, Any]] = None,
    ) -> Any:
        """
        Return a pydantic-ai Model instance configured with provider credentials.

        :param model_name: The name of the model to retrieve.
        :param workspace: The workspace for settings resolution.
        :param settings_override: Optional provider settings override.
        """

        raise NotImplementedError("The get_ai_model function must be implemented.")

    def get_model_configuration(
        self, model_name: str
    ) -> GenerativeAIModelConfiguration:
        """
        Return the provider's request behavior for a model.

        :param model_name: The provider's model identifier.
        :return: The model's configuration, preserving SDK defaults otherwise.
        """

        return _DEFAULT_MODEL_CONFIGURATION

    def get_model_class(self, model_name: str, default: type[Model]) -> type[Model]:
        """Select the configured adapter or the provider's usual SDK model."""

        return self.get_model_configuration(model_name).model_class or default

    def get_model_settings(self, model_name: str, role: str) -> ModelSettings:
        """
        Combine task defaults with the provider's overrides for this model.

        :param model_name: The provider's model identifier.
        :param role: The task performed by the model.
        :return: Independent settings, including independent nested values.
        """

        from .model_profiles import get_role_defaults

        result = get_role_defaults(role)
        overrides = self.get_model_configuration(model_name).settings_overrides
        result.update(deepcopy(overrides.get(role, {})))
        return result

    def get_output_validator(self, model_name: str) -> ModelOutputValidator | None:
        """
        Return the model's text-output correction, when one is needed.

        :param model_name: The provider's model identifier.
        :return: A validator that may raise ModelRetry, or None.
        """

        return self.get_model_configuration(model_name).output_validator

    def get_provider_failure(self, error: BaseException) -> ProviderFailure | None:
        """
        Name why the provider failed a request, when a user can act on it. Override
        for a provider that reports such a failure in its own way.

        :param error: What the model raised.
        :return: The failure, or None when it is none of the named ones.
        """

        provider_error = find_provider_error(error)
        if provider_error is None:
            return None
        if is_out_of_credits(provider_error):
            return ProviderFailure.OUT_OF_CREDITS
        status_code = get_provider_status_code(provider_error)
        if status_code is None:
            if is_transport_failure(provider_error):
                return ProviderFailure.UNAVAILABLE
            return None
        if status_code == 401:
            return ProviderFailure.AUTH_FAILED
        if status_code == 429:
            return ProviderFailure.RATE_LIMITED
        if status_code in (408, 409) or status_code >= 500:
            return ProviderFailure.UNAVAILABLE
        return None

    def _prepare_model_settings(
        self, temperature: Optional[float] = None
    ) -> dict[str, Any]:
        """
        Build model settings dict. Override in subclasses for provider quirks.

        :param temperature: Optional temperature override.
        :return: Dictionary of model settings.
        """

        settings: dict[str, Any] = {}
        if temperature is not None:
            settings["temperature"] = temperature
        return settings

    def prepare_model_settings(
        self, model: str, temperature: Optional[float] = None
    ) -> dict[str, Any]:
        """Build request settings, allowing model-aware provider overrides."""

        return self._prepare_model_settings(temperature)

    def sanitize_model_settings(
        self, model: str, model_settings: dict[str, Any]
    ) -> dict[str, Any]:
        """Remove settings a concrete provider/model cannot accept."""

        sanitizer = self.get_model_configuration(model).settings_sanitizer
        return sanitizer(model_settings) if sanitizer is not None else model_settings

    def get_reasoning_efforts(
        self, model_name: str, model: "Model"
    ) -> tuple[ReasoningEffort, ...]:
        """
        List the reasoning efforts the model accepts, from what Pydantic AI knows
        about it. Override for models whose provider documents a narrower range.

        :param model_name: The model's name.
        :param model: The built model, whose profile says how it reasons.
        :return: The accepted efforts, lowest first. Empty when the effort can't
            be chosen for this model.
        """

        profile = model.profile
        if profile.get("thinking_always_enabled", False):
            return REASONING_EFFORTS[1:]
        if profile.get("supports_thinking", False):
            return REASONING_EFFORTS
        return ()

    def get_reasoning_effort(
        self, model_name: str, model: "Model", effort: str | None
    ) -> ReasoningEffort | None:
        """
        Pick the reasoning effort a reply uses: the chosen one, or the next higher
        one the model accepts. Off becomes the lowest effort on models that can't
        stop reasoning.

        :param model_name: The model's name.
        :param model: The built model.
        :param effort: The chosen effort, or None for the model's default.
        :return: The effort to send, or None to keep the model's default, also
            when the model accepts no effort at or above the chosen one.
        """

        if effort not in REASONING_EFFORTS:
            return None
        rank = REASONING_EFFORTS.index(effort)
        return next(
            (
                accepted
                for accepted in self.get_reasoning_efforts(model_name, model)
                if REASONING_EFFORTS.index(accepted) >= rank
            ),
            None,
        )

    def get_thinking_level(
        self, model_name: str, model: "Model", effort: str | None
    ) -> "ThinkingLevel | None":
        """
        Turn the chosen reasoning effort into Pydantic AI's shared thinking
        setting, which it maps to each provider's own parameter.

        :param model_name: The model's name.
        :param model: The built model.
        :param effort: The chosen effort, or None for the model's default.
        :return: The thinking level, or None to leave the setting out.
        """

        applied = self.get_reasoning_effort(model_name, model, effort)
        if applied is None:
            return None
        return False if applied == ReasoningEffort.OFF else str(applied)

    def _is_choices(self, output_type: Any) -> bool:
        """
        Determine if the output_type represents a list of string choices.

        :param output_type: The output_type to check.
        :return: True if output_type is a list of strings, False otherwise.
        """

        return isinstance(output_type, list) and all(
            isinstance(c, str) for c in output_type
        )

    def _build_user_prompt(
        self,
        prompt: str,
        output_type: Any = None,
        content: Optional[list[UserContent]] = None,
    ) -> str | list[UserContent]:
        """
        Build the user prompt, optionally adding choice constraints and
        multi-modal content.

        :param prompt: The base text prompt.
        :param output_type: The output_type to determine if choices should be added.
        :param content: Optional list of UserContent for multi-modal input.
        :return: The final prompt, either as a string or list of UserContent.
        """

        import json

        if self._is_choices(output_type):
            choices_json = json.dumps(output_type)
            prompt = (
                f"{prompt}\n\n"
                f"Select exactly one option from: {choices_json}\n"
                f"Respond with only the option name, nothing else."
            )

        if content:
            prompt = (
                f"{prompt}\n\n"
                "The following file contents are provided for context. "
                "Use them to answer the prompt above."
            )
            return [prompt] + content

        return prompt

    def _build_agent(self, output_type: Any = None) -> "Agent":
        """
        Create a pydantic-ai Agent with the appropriate output type.

        :param output_type: The output_type to determine the Agent's output format.
        :return: A configured Agent instance.
        """

        from pydantic_ai import Agent, PromptedOutput

        if output_type is not None and not self._is_choices(output_type):
            return Agent(
                output_type=PromptedOutput(output_type),
                retries={"output": 3},
            )

        return Agent(output_type=str)

    def _resolve_choices(
        self, text: str, choices: list[str], cutoff: float = 0.6
    ) -> Optional[str]:
        """
        Fuzzy-match the model's text response against the valid choices. If the
        best match is above the cutoff threshold, return it; otherwise return
        None.

        :param text: The model's raw text response.
        :param choices: The list of valid choice strings.
        :param cutoff: The similarity threshold for matching (0.0 to 1.0).
        :return: The matched choice string, or None if no good match is found.
        """

        import re
        from difflib import get_close_matches

        # Normalize common LLM formatting: quotes, markdown bold, trailing
        # punctuation, etc. Case-insensitive matching to handle ALL CAPS or
        # lowercase responses.
        normalized = re.sub(r"^[\s\"'`*]+|[\s\"'`*.!,]+$", "", text).lower()

        lower_choices = [c.lower() for c in choices]
        closest = get_close_matches(normalized, lower_choices, n=1, cutoff=cutoff)
        if closest:
            return choices[lower_choices.index(closest[0])]
        return None

    def prompt(
        self,
        model: str,
        prompt: str,
        workspace: Optional[Workspace] = None,
        temperature: Optional[float] = None,
        settings_override: Optional[dict[str, Any]] = None,
        output_type: Any = None,
        content: Optional[list[UserContent]] = None,
        model_settings_override: Optional[dict[str, Any]] = None,
        timeout_seconds: float | None = None,
    ) -> Any:
        """
        Prompt the AI model and return the result. Handles model retrieval,
        prompt construction, agent execution, and choice resolution.

        If output_type is a list of strings, the model's response will be
        fuzzy-matched against those choices, and the matched choice will be
        returned (or None if no good match). If output_type is a Pydantic model,
        the response will be validated and returned as an instance of that model.

        If content is provided, it will be included as multi-modal input alongside
        the text prompt.

        :param model: The model name to use.
        :param prompt: The text prompt to send.
        :param workspace: The workspace for settings resolution.
        :param temperature: Optional temperature override.
        :param settings_override: Optional provider settings override.
        :param output_type: Controls the output format:
            - None (default): plain text response (str)
            - list[str]: choice selection — the model picks one, fuzzy-matched.
              Returns None if no match is found.
            - A Pydantic BaseModel or TypedDict: structured output via
              PromptedOutput. Returns a validated instance.
        :param content: A list of pydantic-ai content objects (BinaryContent, etc.)
            to include as multi-modal input alongside the text prompt.
        :param model_settings_override: Optional request settings merged over the
            provider defaults.
        :param timeout_seconds: Optional wall-clock budget for the model run,
            including provider retries.
        :return: The model's response — a string, a matched choice, or a
            validated output_type instance.
        """

        from .exceptions import (
            GenerativeAIPromptError,
            ignore_provider_faults_in_sentry,
        )

        try:
            resolved = self.resolve_model_settings(model, workspace, settings_override)
            settings_override = resolved.settings
            model_settings = {
                **self.prepare_model_settings(model, temperature),
                **(model_settings_override or {}),
            }
            model_settings = self.sanitize_model_settings(model, model_settings)
            user_prompt = self._build_user_prompt(prompt, output_type, content)
            agent = self._build_agent(output_type)
            task_checkpoint()
            # Construct the model last because provider-owned HTTP clients are
            # allocated immediately and must be scoped as soon as they exist.
            ai_model = UsageReportingModel(
                self.get_ai_model(model, workspace, settings_override),
                AIUsageScope(
                    provider_type=self.type,
                    model=model,
                    uses_shared_key=resolved.uses_shared_key,
                    workspace=workspace,
                ),
            )

            with ignore_provider_faults_in_sentry():
                result = run_agent_sync_with_model(
                    agent,
                    user_prompt,
                    model=ai_model,
                    model_settings=model_settings,
                    timeout_seconds=timeout_seconds,
                )

            if self._is_choices(output_type):
                return self._resolve_choices(result.output, output_type)

            return result.output
        except (GenerativeAIPromptError, SoftTimeLimitExceeded, TimeLimitExceeded):
            raise
        except Exception as e:
            task_checkpoint()
            raise GenerativeAIPromptError(get_user_friendly_error_message(e)) from e

    def get_settings_serializer(self) -> type:
        """
        Return the DRF serializer class for this provider's workspace-level
        settings (API key, models list, etc.).

        :return: A serializer class.
        """

        raise NotImplementedError(
            "The get_settings_serializer function must be implemented."
        )

    def get_serializer(self) -> type:
        """
        Return the DRF serializer class for the provider's public
        representation (type name, enabled models, etc.).

        :return: A serializer class.
        """

        from baserow.api.generative_ai.serializers import GenerativeAIModelsSerializer

        return GenerativeAIModelsSerializer


class GenerativeAIModelTypeRegistry(Registry):
    name = "generative_ai_model_type"
    does_not_exist_exception_class = GenerativeAITypeDoesNotExist

    def get_enabled_models_per_type(
        self,
        workspace: Optional[Workspace] = None,
        feature_type: str | None = None,
        state: Optional[ScopedAIProviderState] = None,
    ) -> dict[str, list[str]]:
        if state is None:
            state = get_ai_provider_state(workspace)

        result = {}
        for key, model_type in self.registry.items():
            models = (
                call_with_supported_kwargs(
                    model_type.get_enabled_models_for_feature,
                    feature_type=feature_type,
                    workspace=workspace,
                    state=state,
                )
                if feature_type is not None
                else model_type.call_get_enabled_models(
                    workspace=workspace, state=state
                )
            )
            enabled = call_with_supported_kwargs(
                model_type.is_enabled, workspace=workspace, state=state
            )
            # The generic workspace contract historically included enabled
            # providers even when they exposed no models. Feature-filtered
            # consumers only need providers with at least one eligible model.
            if enabled and (feature_type is None or models):
                result[key] = models
        return result


generative_ai_model_type_registry: GenerativeAIModelTypeRegistry = (
    GenerativeAIModelTypeRegistry()
)
