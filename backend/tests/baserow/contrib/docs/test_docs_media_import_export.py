from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.files.storage import FileSystemStorage

import pytest
import zipstream
from pycrdt import Doc, XmlElement, XmlFragment

from baserow.contrib.database.application_types import DatabaseApplicationType
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.contrib.database.fields.models import SelectOption
from baserow.contrib.docs.application_types import DocsApplicationType
from baserow.contrib.docs.handler import iter_elements
from baserow.contrib.docs.models import DocsPage
from baserow.core.handler import CoreHandler
from baserow.core.registries import ImportExportConfig
from baserow.core.storage import ExportZipFile
from baserow.core.user_files.handler import UserFileHandler
from baserow.core.user_files.models import UserFile


def add_element(doc: Doc, tag: str, **attributes) -> bytes:
    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    element = fragment.children.append(XmlElement(tag))
    for name, value in attributes.items():
        element.attributes[name] = value
    return doc.get_update(before)


def element_attributes(content: bytes, tag: str) -> list[dict]:
    doc = Doc()
    doc.apply_update(content)
    return [
        dict(element.attributes) for element in iter_elements(doc) if element.tag == tag
    ]


@pytest.mark.django_db
def test_export_and_import_keep_the_files_of_image_blocks(data_fixture, fake, tmpdir):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    storage = FileSystemStorage(location=str(tmpdir), base_url="http://localhost")
    user_file = UserFileHandler().upload_user_file(
        user, "photo.jpg", BytesIO(fake.image()), storage=storage
    )
    doc = Doc()
    add_element(
        doc,
        "docsImage",
        userFileName=user_file.name,
        src=f"http://localhost/user_files/{user_file.name}",
        caption="A photo",
    )
    DocsPage.objects.create(docs=docs, order=1, content=doc.get_update())
    config = ImportExportConfig(include_permission_data=False)
    zip_file = ExportZipFile(
        compress_level=settings.BASEROW_DEFAULT_ZIP_COMPRESS_LEVEL,
        compress_type=zipstream.ZIP_DEFLATED,
    )

    exported = DocsApplicationType().export_serialized(
        docs, config, files_zip=zip_file, storage=storage
    )
    zip_buffer = BytesIO()
    for chunk in zip_file:
        zip_buffer.write(chunk)
    # The import must read the file from the zip, not find the original.
    UserFileHandler().delete_user_file_from_storage(user_file, storage)
    user_file.delete()

    with ZipFile(zip_buffer, "r", ZIP_DEFLATED, False) as files_zip:
        imported = DocsApplicationType().import_serialized(
            docs.workspace, exported, config, {}, files_zip, storage
        )

    [image] = element_attributes(bytes(imported.pages.get().content), "docsImage")
    new_file = UserFile.objects.get(original_name="photo.jpg")
    assert image == {
        "userFileName": new_file.name,
        "src": f"http://localhost/user_files/{new_file.name}",
        "caption": "A photo",
    }
    assert storage.exists(UserFileHandler().user_file_path(new_file.name))


@pytest.mark.django_db
def test_import_and_duplicate_point_page_links_at_the_copied_pages(data_fixture):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    target = DocsPage.objects.create(docs=docs, title="Target", order=2)
    trashed = DocsPage.objects.create(docs=docs, title="Gone", order=3, trashed=True)
    doc = Doc()
    add_element(doc, "pageLink", pageId=float(target.id))
    add_element(doc, "pageLink", pageId=float(trashed.id))
    # The linking page comes first, before the page it links to is imported.
    DocsPage.objects.create(docs=docs, title="Links", order=1, content=doc.get_update())

    duplicate = CoreHandler().duplicate_application(user, docs).specific

    links, target_copy = duplicate.pages.all()
    assert target_copy.title == "Target"
    assert element_attributes(bytes(links.content), "pageLink") == [
        {"pageId": float(target_copy.id)},
        # Trashed pages aren't copied, so the link shows a deleted page.
        {"pageId": None},
    ]


@pytest.mark.django_db
def test_import_points_database_block_filters_and_sorts_at_the_copied_fields(
    data_fixture,
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    name = data_fixture.create_text_field(table=table, primary=True)
    category = data_fixture.create_single_select_field(table=table)
    dairy = data_fixture.create_select_option(field=category, value="Dairy")
    owners = data_fixture.create_multiple_collaborators_field(table=table)
    suppliers = data_fixture.create_database_table(database=database)
    data_fixture.create_text_field(table=suppliers, primary=True)
    region = data_fixture.create_single_select_field(table=suppliers)
    north = data_fixture.create_select_option(field=region, value="North")
    field_handler = FieldHandler()
    link = field_handler.create_field(
        user, table, "link_row", name="Supplier", link_row_table=suppliers
    )
    regions = field_handler.create_field(
        user,
        table,
        "lookup",
        name="Regions",
        through_field_id=link.id,
        target_field_id=region.id,
    )
    view = data_fixture.create_grid_view(table=table)
    unrelated_field = data_fixture.create_text_field()
    docs = data_fixture.create_docs_application(workspace=workspace)
    doc = Doc()
    add_element(
        doc,
        "databaseView",
        databaseId=float(database.id),
        tableId=float(table.id),
        viewId=float(view.id),
        filterType="AND",
        filters=[
            {
                "type": "single_select_equal",
                "field": float(category.id),
                "value": str(dairy.id),
            },
            {
                "type": "has_any_select_option_equal",
                "field": float(regions.id),
                "value": str(north.id),
            },
            {
                "type": "multiple_collaborators_has",
                "field": float(owners.id),
                "value": str(user.id),
            },
            # Not a field of the block's table, so it can't come along.
            {"type": "equal", "field": float(unrelated_field.id), "value": "x"},
        ],
        sorts=[{"field": float(name.id), "order": "DESC"}],
    )
    DocsPage.objects.create(docs=docs, order=1, content=doc.get_update())
    config = ImportExportConfig(include_permission_data=False)
    exported = [
        DatabaseApplicationType().export_serialized(database, config),
        DocsApplicationType().export_serialized(docs, config),
    ]

    applications, _ = CoreHandler().import_applications_to_workspace(
        data_fixture.create_workspace(user=user), exported, None, config
    )

    database_copy, docs_copy = (app.specific for app in applications)
    table_copy = database_copy.table_set.get(name=table.name)
    fields_copy = {field.name: field for field in table_copy.field_set.all()}
    dairy_copy = fields_copy[category.name].specific.select_options.get()
    north_copy = SelectOption.objects.get(
        field__table__database=database_copy, value="North"
    )
    [block] = element_attributes(bytes(docs_copy.pages.get().content), "databaseView")
    assert block["filters"] == [
        {
            "type": "single_select_equal",
            "field": float(fields_copy[category.name].id),
            "value": str(dairy_copy.id),
        },
        {
            "type": "has_any_select_option_equal",
            "field": float(fields_copy["Regions"].id),
            "value": str(north_copy.id),
        },
        {
            "type": "multiple_collaborators_has",
            "field": float(fields_copy[owners.name].id),
            "value": str(user.id),
        },
    ]
    assert block["sorts"] == [
        {"field": float(fields_copy[name.name].id), "order": "DESC"}
    ]

    # Duplicating only the docs keeps the block on the same table and users.
    duplicate = CoreHandler().duplicate_application(user, docs).specific
    [block] = element_attributes(bytes(duplicate.pages.get().content), "databaseView")
    assert [view_filter["value"] for view_filter in block["filters"]] == [
        str(dairy.id),
        str(north.id),
        str(user.id),
        "x",
    ]
