from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Iterable, Iterator
from unittest.mock import patch


@dataclass
class CapturedPosthogEvent:
    """One event that would have been sent to PostHog."""

    distinct_id: Any
    event: str
    properties: dict[str, Any]

    @property
    def has_person(self) -> bool:
        """Whether PostHog would attach the event to a person profile."""

        return self.properties.get("$process_person_profile", True) is not False

    def assert_property_keys(self, keys: Iterable[str]) -> None:
        """
        Asserts the event has exactly these properties, so a new one can't be sent
        without a test naming it.

        :param keys: Every property the event must have, those that
            `baserow.core.posthog` adds included.
        """

        assert set(self.properties) == set(keys), (
            f"{self.event} sends {sorted(self.properties)}, expected {sorted(keys)}"
        )


class CapturedPosthogEvents(list[CapturedPosthogEvent]):
    """The events captured inside a `collect_posthog_events` block, in order."""

    def named(self, event: str) -> list[CapturedPosthogEvent]:
        """
        :param event: An event type name.
        :return: The captured events with that name.
        """

        return [captured for captured in self if captured.event == event]

    def one(self, event: str) -> CapturedPosthogEvent:
        """
        Asserts exactly one event with that name was captured.

        :param event: An event type name.
        :return: That event.
        """

        events = self.named(event)
        assert len(events) == 1, f"{len(events)} {event} events captured, expected 1"
        return events[0]


@contextmanager
def collect_posthog_events() -> Iterator[CapturedPosthogEvents]:
    """
    Collects the PostHog events captured inside the block instead of sending them,
    whichever `baserow.core.posthog` helper captured them. Receivers that check
    `settings.POSTHOG_ENABLED` need it set too, which the `posthog_events` fixture
    does.
    """

    events = CapturedPosthogEvents()

    def capture(distinct_id, event, properties):
        events.append(CapturedPosthogEvent(distinct_id, event, deepcopy(properties)))

    with patch("baserow.core.posthog.capture_event", side_effect=capture):
        yield events
