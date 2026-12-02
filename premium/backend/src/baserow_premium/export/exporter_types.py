import json
import re
import shutil
import tempfile
from collections import OrderedDict
from typing import List, Optional, Type

import zipstream
from loguru import logger

from baserow.config.settings.base import BASEROW_DEFAULT_ZIP_COMPRESS_LEVEL
from baserow.contrib.database.api.export.serializers import (
    BaseExporterOptionsSerializer,
)
from baserow.contrib.database.export.file_writer import FileWriter, QuerysetSerializer
from baserow.contrib.database.export.registries import TableExporter
from baserow.contrib.database.export.utils import view_is_publicly_exportable
from baserow.contrib.database.fields.field_helpers import prepare_files_for_export
from baserow.contrib.database.fields.field_types import FileFieldType
from baserow.contrib.database.views.view_types import GridViewType
from baserow.core.storage import ExportZipFile, get_default_storage
from baserow_premium.license.features import PREMIUM
from baserow_premium.license.handler import LicenseHandler

from .serializers import ExcelExporterOptionsSerializer, FileExporterOptionsSerializer
from .utils import get_unique_name, safe_xml_tag_name, to_xml

# Excel holds at most this many UTF-16 code units in one cell.
EXCEL_MAX_CELL_UTF16_UNITS = 32767

# Above this many cells a sheet's XML can pass 4 GiB, so the Rust writer stores
# the file as ZIP64. Smaller files stay plain ZIP, which every reader opens. A
# sheet of long texts that passes 4 GiB below it is written again as ZIP64.
ZIP64_CELL_THRESHOLD = 10_000_000

# Part of the error the Rust writer raises when a sheet needs ZIP64.
ZIP64_NEEDED_ERROR = "Large file option has not been set"

# Excel reads text matching this as an escaped character.
EXCEL_ESCAPE_RE = re.compile(r"_x[0-9A-Fa-f]{4}_")


def excel_cell_text(value: str) -> str:
    """
    Prepares a value for one Excel cell the way `baserow_xlsx.cell_text` does,
    so that the openpyxl fallback writes the same file without the extension:
    removes XML-illegal characters, turns "\\r\\n" and "\\r" into "\\n", and cuts
    the text to what fits in one cell without splitting a character.
    """

    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    value = ILLEGAL_CHARACTERS_RE.sub("", value)
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    # A string never has more UTF-16 units than twice its length.
    if len(value) * 2 > EXCEL_MAX_CELL_UTF16_UNITS:
        encoded = value.encode("utf-16-le")[: EXCEL_MAX_CELL_UTF16_UNITS * 2]
        value = encoded.decode("utf-16-le", "ignore")
    return value


class PremiumTableExporter(TableExporter):
    def before_job_create(self, user, table, view, export_options):
        """
        Checks if the related user access to a valid license before the job is created.
        """

        if view_is_publicly_exportable(user, view):
            # No need to check if the workspace has the license if the view is
            # publicly exportable because then we should always allow it, regardless
            # of the license.
            pass
        else:
            LicenseHandler.raise_if_user_doesnt_have_feature(
                PREMIUM, user, table.database.workspace
            )
        super().before_job_create(user, table, view, export_options)


class JSONQuerysetSerializer(QuerysetSerializer):
    can_handle_rich_value = True

    def write_to_file(self, file_writer: FileWriter, export_charset="utf-8", **kwargs):
        """
        Writes the queryset to the provided file in json format. Will generate
        semi-structured json based on the fields in the queryset.
        The root element is a json list and will look like:
        [
            {...},
            {...}
        ]
        Where each row in the queryset is a dict of key-values in the returned json
        array.

        :param file_writer: The file writer to use to do the writing.
        :param export_charset: The charset to write to the file using.
        """

        file_writer.write("[\n", encoding=export_charset)

        def write_row(row, last_row):
            data = {}
            for field_serializer in self.field_serializers:
                _, field_name, field_csv_value = field_serializer(row)
                field_name = get_unique_name(data, field_name, separator=" ")
                data[field_name] = field_csv_value

            file_writer.write(json.dumps(data, indent=4), encoding=export_charset)
            if not last_row:
                file_writer.write(",\n", encoding=export_charset)

        file_writer.write_rows(self.queryset, write_row)
        file_writer.write("\n]\n", encoding=export_charset)


class JSONTableExporter(PremiumTableExporter):
    type = "json"

    @property
    def queryset_serializer_class(self):
        return JSONQuerysetSerializer

    @property
    def option_serializer_class(self) -> Type[BaseExporterOptionsSerializer]:
        return BaseExporterOptionsSerializer

    @property
    def can_export_table(self) -> bool:
        return True

    @property
    def supported_views(self) -> List[str]:
        return [GridViewType.type]

    @property
    def file_extension(self) -> str:
        return ".json"


class XMLQuerysetSerializer(QuerysetSerializer):
    can_handle_rich_value = True

    def write_to_file(self, file_writer: FileWriter, export_charset="utf-8", **kwargs):
        """
        Writes the queryset to the provided file in xml format. Will generate
        semi-structured xml based on the fields in the queryset. Each separate row in
        the queryset will have an xml element like so:
        <rows>
            <row>...</row>
            <row>...</row>
        </rows>

        :param file_writer: The file writer to use to do the writing.
        :param export_charset: The charset to write to the file using.
        """

        file_writer.write(
            f'<?xml version="1.0" encoding="{export_charset}" ?>\n<rows>\n',
            encoding=export_charset,
        )

        def write_row(row, _):
            data = OrderedDict()
            for field_serializer in self.field_serializers:
                _, field_name, field_xml_value = field_serializer(row)
                field_name = safe_xml_tag_name(
                    field_name, "field-", _.replace("_", "-")
                )
                field_name = get_unique_name(data, field_name, separator="-")
                data[field_name] = field_xml_value

            row_xml = to_xml(
                {"row": data},
            )
            file_writer.write(row_xml + "\n", encoding=export_charset)

        file_writer.write_rows(self.queryset, write_row)
        file_writer.write("</rows>\n", encoding=export_charset)


class XMLTableExporter(PremiumTableExporter):
    type = "xml"

    @property
    def queryset_serializer_class(self):
        return XMLQuerysetSerializer

    @property
    def option_serializer_class(self) -> Type[BaseExporterOptionsSerializer]:
        return BaseExporterOptionsSerializer

    @property
    def can_export_table(self) -> bool:
        return True

    @property
    def supported_views(self) -> List[str]:
        return [GridViewType.type]

    @property
    def file_extension(self) -> str:
        return ".xml"


class ExcelQuerysetSerializer(QuerysetSerializer):
    def __init__(self, queryset, ordered_field_objects, **kwargs):
        super().__init__(queryset, ordered_field_objects, **kwargs)

        self.headers = OrderedDict()
        if self.include_row_id:
            self.headers["id"] = "id"

        for field_object in self.ordered_field_objects:
            field_database_name = field_object["name"]
            field_display_name = field_object["field"].name
            self.headers[field_database_name] = field_display_name

    def write_to_file(
        self,
        file_writer: FileWriter,
        export_charset: Optional[str] = None,
        excel_include_header: bool = False,
        **kwargs,
    ):
        """
        :param file_writer: The FileWriter instance to write to.
        :param export_charset:
        :param excel_include_header: Whether or not to include a header in the resulting
        Excel file.
        """

        headers = [str(value) for value in self.headers.values()]
        row_count, rows = file_writer.iter_rows(self.queryset)

        # Our Rust writer is several times faster than openpyxl. It refuses rows
        # past Excel's last row, where openpyxl writes a file that Excel opens
        # with a warning, so those exports keep using openpyxl.
        if row_count < 1048576:
            header = headers if excel_include_header else None
            large_file = row_count * len(self.field_serializers) > ZIP64_CELL_THRESHOLD
            while True:
                values = (
                    [
                        str(field_serializer(row)[2])
                        for field_serializer in self.field_serializers
                    ]
                    for row, _ in rows
                )
                error = self._write_with_rust_writer(
                    file_writer, values, header, large_file
                )
                if error is None:
                    return
                # The rows were consumed, so read them again.
                _, rows = file_writer.iter_rows(self.queryset)
                # A sheet of long texts can pass 4 GiB below the threshold, so
                # write it again as ZIP64 rather than with the slower openpyxl.
                if large_file or ZIP64_NEEDED_ERROR not in str(error):
                    break
                large_file = True

        from openpyxl import Workbook
        from openpyxl.cell.cell import ERROR_CODES, WriteOnlyCell

        workbook = Workbook(write_only=True)
        worksheet = workbook.create_sheet()

        def text_cell(value):
            # Prepare the value as the Rust writer does, so both write the same.
            value = excel_cell_text(str(value))
            # Excel reads "_xHHHH_" as an escaped character, and openpyxl
            # doesn't escape it, so escape the underscore as the Rust writer
            # does.
            value = EXCEL_ESCAPE_RE.sub(r"_x005F\g<0>", value)
            # openpyxl types a string that starts with "=" as a live formula
            # cell, so a user defined field name or cell value could carry a
            # formula injection (CWE-1236), and a string such as "#N/A" as an
            # error cell. Force those to an explicit string cell; everything
            # else takes openpyxl's fast path unchanged.
            if value.startswith("=") or value in ERROR_CODES:
                cell = WriteOnlyCell(worksheet, value=value)
                cell.data_type = "s"
                return cell
            return value

        if excel_include_header:
            worksheet.append([text_cell(value) for value in headers])

        for row, _ in rows:
            worksheet.append(
                [
                    text_cell(field_serializer(row)[2])
                    for field_serializer in self.field_serializers
                ]
            )

        workbook.save(file_writer._file)

    def _write_with_rust_writer(
        self,
        file_writer: FileWriter,
        rows,
        header: Optional[List[str]],
        large_file: bool,
    ) -> Optional[BaseException]:
        """
        Writes the rows with `baserow_xlsx`, our Rust xlsx writer. Returns None
        if it did, or the error, having written nothing, if the writer can't be
        loaded or fails, so that the caller can use openpyxl instead. Errors
        raised while reading the rows, such as a cancelled job or a task time
        limit, are raised as they are.
        """

        try:
            from baserow_xlsx import write_sheet
        except ImportError as exc:
            # The extension is part of the backend, so this means a broken
            # install. Log it as an error so that it gets noticed.
            logger.error(
                "The Rust Excel writer can't be loaded, using openpyxl instead: {}",
                exc,
            )
            return exc

        reading_failed = False

        def checked_rows():
            nonlocal reading_failed
            try:
                yield from rows
            except GeneratorExit:
                # Raised when the writer fails and drops this generator. That
                # is the writer's error, not a reading one.
                raise
            except BaseException:
                reading_failed = True
                raise

        # The writer streams the file to disk, so it needs a path rather than
        # the export's file object. It writes every value as a text cell, so a
        # "="-leading value never becomes a formula.
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as tmp:
            try:
                write_sheet(
                    tmp.name,
                    checked_rows(),
                    header=header,
                    sheet_name="Sheet",
                    large_file=large_file,
                )
            except BaseException as exc:
                # Only the writer's own errors fall back. Anything else, such
                # as Celery's SoftTimeLimitExceeded arriving while the writer
                # saves, must stop the export. A Rust panic surfaces as pyo3's
                # PanicException, which derives from BaseException.
                if reading_failed or not (
                    isinstance(exc, (ValueError, TypeError, OSError))
                    or type(exc).__name__ == "PanicException"
                ):
                    raise
                logger.warning("The Rust Excel writer failed: {}", exc)
                return exc
            shutil.copyfileobj(tmp, file_writer._file)
        return None


class ExcelTableExporter(PremiumTableExporter):
    type = "excel"

    @property
    def option_serializer_class(self) -> Type[BaseExporterOptionsSerializer]:
        return ExcelExporterOptionsSerializer

    @property
    def can_export_table(self) -> bool:
        return True

    @property
    def supported_views(self) -> List[str]:
        return [GridViewType.type]

    @property
    def file_extension(self) -> str:
        return ".xlsx"

    @property
    def queryset_serializer_class(self):
        return ExcelQuerysetSerializer


class FileQuerysetSerializer(QuerysetSerializer):
    can_handle_rich_value = True

    def write_to_file(
        self,
        file_writer: FileWriter,
        export_charset: str = "utf-8",
        organize_files: bool = True,
        **kwargs,
    ):
        """
        Writes files from the queryset to a zip archive. Will create a directory
        structure based on field names and include all files found in the rows.

        :param file_writer: The FileWriter instance to write to.
        :param export_charset: The charset to use for writing metadata.
        :param organize_files: Whether or not to group files by row id in the export
        """

        file_writer.update_check()

        storage = get_default_storage()
        field_serializers = []

        zip_file = ExportZipFile(
            compress_level=BASEROW_DEFAULT_ZIP_COMPRESS_LEVEL,
            compress_type=zipstream.ZIP_DEFLATED,
        )

        file_fields = []
        # Get list of file-type fields
        for field_object in self.ordered_field_objects:
            if isinstance(field_object["type"], FileFieldType):
                file_fields.append(field_object)
                field_serializers.append(self._get_field_serializer(field_object))

        progress = 0

        def write_row(row, is_last):
            file_data = {}
            row_folder = f"row_{row.id}/" if organize_files else ""

            for file_field_data in file_fields:
                file_field = file_field_data["type"]

                records = file_field.get_internal_value_from_db(
                    row, file_field_data["name"]
                )
                file_serialized_data = prepare_files_for_export(
                    records,
                    {},
                    zip_file,
                    storage,
                    row_folder,
                )
                for file in file_serialized_data:
                    file_data[file["name"]] = file["size"]
            return file_data

        # processing rows is 15% of total progress
        processed_files = file_writer.write_rows(
            self.queryset, write_row, progress_weight=15
        )
        unique_files = {key: value for d in processed_files for key, value in d.items()}
        total_size = sum(unique_files.values()) or 1

        # 85% for writing chunks
        for chunk in zip_file:
            size = len(chunk)
            progress += size / total_size * 85
            file_writer._file.write(chunk)
            file_writer._check_and_update_job(15 + progress, 100)


class FileTableExporter(PremiumTableExporter):
    type = "file"

    @property
    def option_serializer_class(self) -> Type[BaseExporterOptionsSerializer]:
        return FileExporterOptionsSerializer

    @property
    def can_export_table(self) -> bool:
        return True

    @property
    def supported_views(self) -> List[str]:
        return [GridViewType.type]

    @property
    def file_extension(self) -> str:
        return ".zip"

    @property
    def queryset_serializer_class(self):
        return FileQuerysetSerializer
