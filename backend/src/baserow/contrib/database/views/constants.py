"""Shared constants for the database views layer."""

# Default number of group-by groups per page. Lives in the views layer so the handler
# and the API serializers can share it without the handler importing from the API layer.
GROUP_BY_DATA_DEFAULT_LIMIT = 40

# Scalar comparisons that accept one calendar day as their operand.
SINGLE_DATE_FILTER_TYPES = frozenset(
    {
        "date_is",
        "date_is_not",
        "date_is_before",
        "date_is_on_or_before",
        "date_is_after",
        "date_is_on_or_after",
    }
)
