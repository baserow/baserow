import itertools
import json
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

        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

        def clean_text(value):
            # Strip XML-illegal control chars that crash openpyxl's check_string.
            return ILLEGAL_CHARACTERS_RE.sub("", str(value))

        def excel_cell_text(value):
            # The Rust writer stores "\r" as "_x000D_", which Excel decodes but
            # other readers such as pandas show as is, so keep line breaks as
            # "\n" alone, as Excel itself does.
            value = clean_text(value).replace("\r\n", "\n").replace("\r", "\n")
            # Excel limits a cell to 32,767 UTF-16 code units, and the Rust
            # writer refuses longer strings, so cut them to fit. Characters
            # such as emoji take two units each.
            if len(value) > 32767 // 2:
                value = value.encode("utf-16-le")[: 32767 * 2].decode(
                    "utf-16-le", "ignore"
                )
            return value

        headers = [excel_cell_text(value) for value in self.headers.values()]
        rows = None

        # The Rust writer is several times faster, but it keys each row dict by
        # header and writes those keys as the header row. That needs a header,
        # headers that are still unique once cleaned, and at least one row, as
        # it takes the header from the first row. It also refuses rows past
        # Excel's last row, so those exports keep using openpyxl.
        if excel_include_header and len(set(headers)) == len(headers):
            row_count, rows = file_writer.iter_rows(self.queryset)
            # Rows can be deleted between the count and the read, so check
            # that a first row really comes.
            first_row = next(rows, None) if 0 < row_count < 1048576 else None
            if first_row is not None:
                records = (
                    {
                        header: excel_cell_text(field_serializer(row)[2])
                        for header, field_serializer in zip(
                            headers, self.field_serializers
                        )
                    }
                    for row, _ in itertools.chain([first_row], rows)
                )
                if self._write_with_rust_writer(file_writer, records):
                    return
                # The rows were consumed, so read them again.
                rows = None

        from openpyxl import Workbook
        from openpyxl.cell.cell import WriteOnlyCell

        workbook = Workbook(write_only=True)
        worksheet = workbook.create_sheet()

        def text_cell(value):
            value = excel_cell_text(value)
            # openpyxl types a string that starts with "=" as a live formula
            # cell, so a user defined field name or cell value could carry a
            # formula injection (CWE-1236). Force those to an explicit string
            # cell; everything else takes openpyxl's fast path unchanged.
            if value.startswith("="):
                cell = WriteOnlyCell(worksheet, value=value)
                cell.data_type = "s"
                return cell
            return value

        if excel_include_header:
            worksheet.append([text_cell(value) for value in headers])

        if rows is None:
            _, rows = file_writer.iter_rows(self.queryset)
        for row, _ in rows:
            worksheet.append(
                [
                    text_cell(field_serializer(row)[2])
                    for field_serializer in self.field_serializers
                ]
            )

        workbook.save(file_writer._file)

    def _write_with_rust_writer(self, file_writer: FileWriter, records) -> bool:
        """
        Writes the records with the Rust writer. Returns False, having written
        nothing, if the writer itself fails, so that the caller can use openpyxl
        instead. Errors raised while reading the records, such as a cancelled
        job, are raised as they are.
        """

        from rustpy_xlsxwriter import FastExcel

        reading_failed = False

        def checked_records():
            nonlocal reading_failed
            try:
                yield from records
            except BaseException:
                reading_failed = True
                raise

        # Given a file object, the writer builds the whole file in memory.
        # Given a path, it streams it to disk, so write to a temporary file and
        # copy that over. It writes every value as a text cell, so a
        # "="-leading value never becomes a formula.
        with tempfile.NamedTemporaryFile(suffix=".xlsx") as tmp:
            try:
                FastExcel(tmp.name).sheet("Sheet", checked_records()).save()
            except BaseException as exc:
                # A Rust panic surfaces as pyo3's PanicException, which derives
                # from BaseException, so it is caught here as well.
                if reading_failed or not (
                    isinstance(exc, Exception) or type(exc).__name__ == "PanicException"
                ):
                    raise
                logger.warning(
                    "The Rust Excel writer failed, using openpyxl instead: {}", exc
                )
                return False
            shutil.copyfileobj(tmp, file_writer._file)
        return True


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
