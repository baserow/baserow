import logging
from typing import Dict, Union

from baserow.contrib.dashboard.data_providers import (
    dashboard_data_provider_type_registry,
)
from baserow.core.exceptions import InstanceTypeDoesNotExist
from baserow.core.formula import (
    BaserowFormulaException,
    BaserowFormulaObject,
    get_parse_tree_for_formula,
)
from baserow.core.formula.types import BASEROW_FORMULA_MODE_RAW
from baserow.core.services.formula_importer import BaserowFormulaImporter

logger = logging.getLogger(__name__)


class DashboardFormulaImporter(BaserowFormulaImporter):
    """
    This visitor is used to import formulas in the dashboard services. It updates the
    paths of the `get()` function calls to reflect the new IDs of the tables,
    fields, widgets, and other objects referenced in the formula.
    """

    def get_data_provider_type_registry(self):
        return self.extra_context.get(
            "data_provider_type_registry", dashboard_data_provider_type_registry
        )


def import_formula(
    formula: Union[str, BaserowFormulaObject], id_mapping: Dict[str, str], **kwargs
) -> BaserowFormulaObject:
    """
    When a formula is used in a service, it must be migrated when we import it because
    it could contain IDs referencing other objects. For example, the formula
    `get('table_context.2.field_25')` references the table with ID `2`
    and the field with Id `25`.
    In order to update the Id a special process must be applied:

    ```
    from baserow.contrib.dashboard.formula_importer import import_formula
    ...

    # Later in your code
    serialized_values["property_with_formula"] = import_formula(
                    serialized_values["property_with_formula"], id_mapping
                )
    ```

    :param formula: The formula to import (can be a string or BaserowFormulaObject dict)
    :param id_mapping: The Id map between old and new instances used during import.
    :param kwargs: Sometimes more parameters are needed by the import formula process.
      Extra kwargs are then passed to the underlying migration process.
    :return: The updated formula (same type as input - string or object).
    """

    formula = BaserowFormulaObject.to_formula(formula)

    from baserow.contrib.dashboard.option_paths import get_raw_options_path

    # Only option fields opt into treating raw values as provider paths.
    if kwargs.pop("raw_options_path", False) and (
        path := get_raw_options_path(formula)
    ):
        try:
            registry = kwargs["data_provider_type_registry"]
            imported = registry.get(path[0]).import_path(path[1:], id_mapping, **kwargs)
            return {**formula, "formula": ".".join([path[0], *imported])}
        except (BaserowFormulaException, InstanceTypeDoesNotExist, ValueError):
            return formula

    if formula["mode"] == BASEROW_FORMULA_MODE_RAW or not formula["formula"]:
        return formula

    try:
        tree = get_parse_tree_for_formula(formula["formula"])
        new_formula = DashboardFormulaImporter(id_mapping, **kwargs).visit(tree)
    except (
        BaserowFormulaException,
        RecursionError,
        InstanceTypeDoesNotExist,
        ValueError,
    ) as exc:
        # The formula can't be parsed, references an unknown data provider, or
        # contains a bogus path, so there is nothing to migrate. It was already
        # invalid before the import, and failing here would make the whole
        # application impossible to duplicate, export or import.
        logger.warning(
            "Skipping the import of an invalid formula %r: %s",
            formula["formula"],
            exc,
        )
        return formula

    if new_formula != formula["formula"]:
        # We create a new instance to show it's a different formula
        formula = dict(formula)
        formula["formula"] = new_formula

    return formula
