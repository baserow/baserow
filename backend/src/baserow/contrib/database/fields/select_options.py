from django.db import DEFAULT_DB_ALIAS

from baserow.contrib.database.fields.models import SelectOption
from baserow.contrib.database.views.models import (
    FormViewFieldOptionsAllowedSelectOptions,
)


def delete_select_options(**filters):
    """
    Deletes the select options matching the filters, also those of trashed fields,
    and the form view restrictions to them. Skips Django's delete collector:
    SelectOption's cached reverse relations can hold table models of tables or
    columns dropped earlier in the process. Cells pointing at the options are
    therefore not emptied; callers whose column still exists call the field type's
    `before_field_options_update` first.
    """

    options = SelectOption.objects_and_trash.filter(**filters)
    FormViewFieldOptionsAllowedSelectOptions.objects.filter(
        select_option__in=options
    ).delete()
    options._raw_delete(using=DEFAULT_DB_ALIAS)
