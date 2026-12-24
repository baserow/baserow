from typing import TYPE_CHECKING, Dict, Sequence

if TYPE_CHECKING:
    from baserow.contrib.database.fields.models import SelectOption


def map_select_options_by_name(
    select_options: Sequence["SelectOption"],
) -> Dict[str, "SelectOption"]:
    """
    Maps the name of each select option to its option. Several options can have the
    same name, the first one is used then.

    :param select_options: The select options in the order of the field.
    :return: The option to use per name.
    """

    return {option.value: option for option in reversed(select_options)}
