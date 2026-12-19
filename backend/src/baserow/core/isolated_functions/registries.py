import logging

from django.conf import settings

from celery.exceptions import SoftTimeLimitExceeded

from baserow.core.registry import Registry
from baserow_isolated_runner.ephemeral import EphemeralFunction
from baserow_isolated_runner.errors import (
    RemoteExecutionError,
    RunnerInfrastructureError,
)
from baserow_isolated_runner.functions import IsolatedFunction
from baserow_isolated_runner.protocol import RunnerError
from baserow_isolated_runner.transports import transport_for

logger = logging.getLogger(__name__)


class IsolatedFunctionRegistry(Registry[IsolatedFunction]):
    name = "isolated_function"

    def register(self, instance: IsolatedFunction):
        """Validate exception declarations before publishing the function."""
        if not isinstance(instance, IsolatedFunction) or not instance.group:
            raise ValueError("An isolated function must declare a process group.")
        for cls in instance.exceptions:
            if not isinstance(cls, type) or not issubclass(cls, Exception):
                raise ValueError("Only exception classes can be declared.")
        for message in instance.safe_error_messages:
            if (
                not isinstance(message, str)
                or not message.isprintable()
                or len(message) > 256
            ):
                raise ValueError("Expected a short, printable public message.")
        super().register(instance)

    def get_functions(self) -> dict[str, type[IsolatedFunction]]:
        """Give the runner classes so each execution gets a fresh instance."""
        return {function.type: type(function) for function in self.get_all()}

    @staticmethod
    def url_for(function):
        """Prefer the dedicated execution endpoint, then the shared transport."""
        if issubclass(function, EphemeralFunction):
            if settings.ISOLATED_RUNNER_EPHEMERAL_URL:
                return settings.ISOLATED_RUNNER_EPHEMERAL_URL
            if settings.ISOLATED_RUNNER_EPHEMERAL_SOCKET:
                return "unix://" + settings.ISOLATED_RUNNER_EPHEMERAL_SOCKET
        if settings.ISOLATED_RUNNER_URL:
            return settings.ISOLATED_RUNNER_URL
        if settings.ISOLATED_RUNNER_MODE == "socket":
            return "unix://" + settings.ISOLATED_RUNNER_SOCKET
        return "inline://"

    def run(self, function: type[IsolatedFunction], params: dict) -> dict:
        """Require the registered class even when another class has the same name."""
        if type(self.registry.get(function.type)) is not function:
            raise RunnerError("Unregistered isolated function")
        try:
            transport = transport_for(
                self.url_for(function), settings.ISOLATED_RUNNER_TLS
            )
            return transport.call(
                self.registry[function.type], params, propagate=(SoftTimeLimitExceeded,)
            )
        except RemoteExecutionError as error:
            declared = error.declared_exception(function)
            if declared is not None:
                raise declared from error
            logger.warning(
                "Isolated function %s failed (%s.%s) %s",
                function.type,
                error.diagnostic["module"],
                error.diagnostic["type"],
                error.diagnostic["traceback"],
                extra={"isolated_error": error.diagnostic},
            )
            raise
        except RunnerInfrastructureError as error:
            logger.warning(
                "Isolated function %s failed (%s)",
                function.type,
                error.code,
                extra={
                    "isolated_failure": error.code,
                    "isolated_function": function.type,
                },
            )
            raise
        except SoftTimeLimitExceeded:
            raise
        except Exception:
            # Adapter exceptions may contain private input or provider data.
            raise RunnerError("Isolated function failed") from None


isolated_function_registry = IsolatedFunctionRegistry()
