import json
from typing import Any, Dict, List, Optional

from baserow.core.services.models import Service


class NestedResultServiceTypeMixin:
    """Expose only the nested JSON paths used by public formulas."""

    def extract_properties(
        self, service: Service, path: List[str], **kwargs
    ) -> List[str]:
        """Keep the entire path, including any dots inside a single key."""
        return [json.dumps([str(part) for part in path])]

    def extract_collection_properties(
        self, service: Service, schema_property: str
    ) -> List[str]:
        # The formulas of the collection's elements say which values of its
        # items they show. Of the items themselves, only what identifies them is
        # needed, not the whole list.
        return self.extract_properties(service, [schema_property, "*", "id"])

    def _to_used_path(self, property_name: str) -> List[str]:
        """
        Returns the path of a property a page uses. Elements also add property
        names of their own, such as the property a repeat iterates over, which
        are the path of a single key.
        """

        try:
            path = json.loads(property_name)
        except (TypeError, ValueError):
            path = None
        if isinstance(path, list) and all(isinstance(part, str) for part in path):
            return path
        return [str(property_name)]

    def _keep_used(self, value: Any, paths: List[List[str]]) -> Any:
        """
        Returns the parts of the value the paths lead to. An item of a list
        which no path leads to becomes None, so that the others keep their
        index.

        In a list, `*` leads to every item, an index to one, and any other key
        to that key in every item: the way the records of a repeat over the
        list are read.
        """

        if any(not path for path in paths):
            return value

        if isinstance(value, dict):
            kept = {}
            for key, item in value.items():
                rests = [path[1:] for path in paths if path[0] == key]
                if rests:
                    kept[key] = self._keep_used(item, rests)
            return kept

        if isinstance(value, list):
            kept = []
            for index, item in enumerate(value):
                rests = [
                    path[1:] if path[0] in ("*", str(index)) else path
                    for path in paths
                    if path[0] in ("*", str(index)) or not path[0].isdigit()
                ]
                kept.append(self._keep_used(item, rests) if rests else None)
            return kept

        # A single value has none of the properties the paths lead to.
        return None

    def _filter_properties(
        self, schema: Dict[str, Any], allowed_fields: Optional[List[str]]
    ) -> Dict[str, Any]:
        """Limit the schema to top-level properties referenced by public paths."""
        if allowed_fields is None or "properties" not in schema:
            return schema

        paths = [self._to_used_path(name) for name in allowed_fields]
        if any(not path for path in paths):
            # The whole value is used.
            return schema

        allowed = {path[0] for path in paths}
        return {
            **schema,
            "properties": {
                key: value
                for key, value in schema["properties"].items()
                if key in allowed
            },
        }

    def sanitize_result(self, service, result, allowed_field_names):
        paths = [self._to_used_path(name) for name in allowed_field_names]
        return self._keep_used(result, paths)
