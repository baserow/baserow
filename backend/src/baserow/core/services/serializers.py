import json
from typing import Any

from rest_framework import serializers


class SampleEventSerializer(serializers.Serializer):
    """The values a trigger type builds a sample event from, none by default."""

    @property
    def max_bytes(self) -> int:
        """The most bytes a sample may take as JSON."""

        return 1024 * 1024

    def validate(self, values: dict[str, Any]) -> dict[str, Any]:
        """
        :param values: The validated values.
        :raises ValidationError: When a value has no field, naming the ones there
            are, or the sample is too large.
        :return: The values.
        """

        unknown = [name for name in self.initial_data if name not in self.fields]
        if unknown:
            names = ", ".join(self.fields)
            known = f"The fields are: {names}." if names else "There are none."
            raise serializers.ValidationError(
                {name: f"A sample event has no such field. {known}" for name in unknown}
            )
        size = len(json.dumps(self.initial_data, ensure_ascii=False).encode())
        if size > self.max_bytes:
            raise serializers.ValidationError(
                {"event": f"A sample event can take at most {self.max_bytes} bytes."}
            )
        return values
