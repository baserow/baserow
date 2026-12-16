import typing
from collections import defaultdict
from typing import Callable, Dict, List, Set, Tuple

if typing.TYPE_CHECKING:
    from baserow.contrib.database.fields.models import Field
    from baserow.contrib.database.table.models import Table


class DeferredFieldImporter:
    """
    This class is used to import fields in the correct order based on their dependencies
    after all the fields without dependencies have been imported. This is useful when
    importing or duplicating a table with formulas or other fields that have
    dependencies.
    """

    def __init__(self):
        self.deferred_field_imports = {}
        self.field_import_callback_mapping = {}

    def _unique_field_name(self, table_id: int | str, field_name: str) -> str:
        return f"{table_id}:{field_name}"

    def add_deferred_field_import(
        self,
        table: "Table",
        field_name: str,
        field_dependencies: Set[Tuple[str, str]],
        import_field_callback: Callable,
    ) -> None:
        """
        Adds a field and its dependencies to the list of deferred field to import. The
        field will be imported in the right order once `run_deferred_field_imports` is
        called.

        :param table: The table the field belongs to.
        :param field_name: The name of the field.
        :param field_dependencies: A set of tuples where the first element is the name
            of the field that the field depends on and the second element is the name of
            the link row field to reach the target field. If the second element is None
            the target field is in the same table.
        :param import_field_callback: The callback that will import the field.
        """

        unique_field_name = self._unique_field_name(table.id, field_name)
        self.deferred_field_imports[unique_field_name] = (table, field_dependencies)
        self.field_import_callback_mapping[unique_field_name] = import_field_callback

    def _linked_table_primary_field(
        self,
        table_id: int | str,
        field_name: str,
        field_name_fields_mapping: Dict[int, Dict[str, "Field"]],
        primary_field_names: Dict[int, str],
    ) -> str | None:
        """
        A link row field renders the primary field of the table it links to, so a
        field depending on it also depends on that primary field. This is the
        import-time counterpart of the link row field's `get_field_dependencies`.
        """

        field = field_name_fields_mapping.get(table_id, {}).get(field_name)
        linked_table_id = getattr(field, "link_row_table_id", None)
        if linked_table_id not in primary_field_names:
            return None
        return self._unique_field_name(
            linked_table_id, primary_field_names[linked_table_id]
        )

    def get_all_fields_dependencies(
        self,
        field_name_fields_mapping: Dict[int, Dict[str, "Field"]],
        primary_field_names: Dict[int, str],
    ) -> Dict[str, Set[str]]:
        """
        Merges all the field dependencies into a single dictionary. Dependencies use the
        table id and the field name to identify the field. The returned dictionary will
        have the field name as the key and a set of field names that it depends on as
        the value.

        :param field_name_fields_mapping: A mapping from table id to field name to field
        :param primary_field_names: A mapping from table id to the name of its primary
            field, for the tables being imported.
        :return: A dictionary with the field name as the key and a set of field names
            representing the dependencies.
        """

        dependencies = defaultdict(set)

        for field_temp_id, (table, field_deps) in self.deferred_field_imports.items():
            for dep_field_name, via_field_name in field_deps:
                if via_field_name is not None:
                    try:
                        # The target field is in the linked table
                        link_row_field = field_name_fields_mapping[table.id][
                            via_field_name
                        ]
                        dep_table_id = link_row_field.link_row_table_id
                    except KeyError:
                        # If the `via_field_name` does not exist, then there is a
                        # broken dependency. Point it to a node that can't match a real
                        # field, otherwise a same-table field with the target name
                        # could create a false cycle.
                        dep_table_id = f"broken:{table.id}:{via_field_name}"
                else:
                    # The target field is in the same table
                    dep_table_id = table.id

                dep_field_temp_id = self._unique_field_name(
                    dep_table_id, dep_field_name
                )
                dependencies[field_temp_id].add(dep_field_temp_id)

                linked_primary_temp_id = self._linked_table_primary_field(
                    dep_table_id,
                    dep_field_name,
                    field_name_fields_mapping,
                    primary_field_names,
                )
                if linked_primary_temp_id is not None:
                    dependencies[field_temp_id].add(linked_primary_temp_id)

        return dependencies

    def run_deferred_field_imports(
        self,
        field_name_fields_mapping: Dict[int, Dict[str, "Field"]],
        primary_field_names: Dict[int, str],
    ) -> List["Field"]:
        """
        Performs the deferred field imports in the correct order. The fields will be
        imported in the correct order based on the dependencies. The dependencies are
        based on the table and field name. Because this happens at import time, we don't
        have the field instances yet, so we need to re-create the dependendency tree
        based on the field names and the table where they belong.

        :param field_name_fields_mapping: A mapping from table id to field name to field
        :param primary_field_names: A mapping from table id to the name of its primary
            field, for the tables being imported.
        :return: The imported fields.
        """

        from baserow.contrib.database.fields.dependencies.handler import (
            FieldDependencyHandler,
        )

        dependencies = self.get_all_fields_dependencies(
            field_name_fields_mapping, primary_field_names
        )

        # Now we can import the fields in the correct order
        imported_fields: List[Field] = []
        dependency_levels = FieldDependencyHandler.group_dependencies_by_level(
            dependencies
        )

        # The first level are the fields without dependencies, but we don't need to
        # import them because they have already been imported.
        for level in dependency_levels[1:]:
            for unique_field_name in level:
                import_field_callback = self.field_import_callback_mapping[
                    unique_field_name
                ]
                imported_field = import_field_callback()
                imported_fields.append(imported_field)

        return imported_fields
