import json
from unittest.mock import patch

import pytest
from requests.exceptions import Timeout

from baserow.contrib.integrations.google.docs_service_types import DOCS_API
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteRefusedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.handler import ServiceHandler
from baserow.core.services.registries import service_type_registry
from baserow.test_utils.pytest_conftest import FakeDispatchContext

from .test_google import API_REQUEST, response

pytestmark = pytest.mark.django_db


@pytest.fixture
def dispatch(google):
    """Use real stored formulas, scope checks and the shared token transport."""
    _, _, integration = google

    def execute(operation, grant=True, **values):
        kind = service_type_registry.get("google_docs_" + operation)
        if grant:
            integration.scopes += kind.get_required_scopes()
            integration.save()
        service = ServiceHandler().create_service(
            kind, integration=integration, **{k:{"mode":"raw","formula":v} for k,v in values.items()}
        )
        result = kind.dispatch(service, FakeDispatchContext()).data
        assert set(result) == set(kind.generate_schema(service)["properties"])
        return result

    return execute


META = {"documentId":"abc","title":"Invoice"}


def test_create_document(dispatch):
    with patch(API_REQUEST,return_value=response(META)) as request:
        data = dispatch("create_document",title="Invoice")
    assert request.call_args.kwargs["json"] == {"title":"Invoice"}
    assert data == {"document_id":"abc","file_id":"abc","title":"Invoice","url":"https://docs.google.com/document/d/abc/edit"}


def test_read_tabs(dispatch):
    """Preserve nested tab order and bound combined paragraph and table text."""
    def paragraph(text):
        return {"paragraph":{"elements":[{"textRun":{"content":text}}]}}
    def tab(name,block):
        return {"title":name,"tabId":name,"documentTab":{"body":{"content":[block]}}}
    first = tab("a",paragraph("Hello"))
    first["childTabs"] = [tab("b",{"table":{"tableRows":[{"tableCells":[{"content":[paragraph("World")]}]}]}})]
    with patch(API_REQUEST,return_value=response({**META,"tabs":[first,tab("c",paragraph("!"*100000))]})) as req:
        data = dispatch("read_document",document_id="https://docs.google.com/document/d/abc/edit?tab=t.0")
    assert req.call_args.kwargs["params"]["includeTabsContent"] == "true"
    assert req.call_args.kwargs["url"] == DOCS_API+"/abc"
    assert data["text"] == "HelloWorld"+"!"*99990
    assert data["truncated"]
    assert [t["tab_id"] for t in data["tabs"]] == ["a","b","c"]


@pytest.mark.parametrize("operation,fields,expected",[
    ("append_text",{"text":"\nNew","tab_id":"t.2"},{"insertText":{"text":"\nNew","endOfSegmentLocation":{"tabId":"t.2"}}}),
    ("replace_text",{"search_text":"find","replacement":""},{"replaceAllText":{"containsText":{"text":"find","matchCase":True},"replaceText":""}}),
])
def test_edit(dispatch, operation, fields, expected):
    with patch(API_REQUEST,return_value=response(META)) as req:
        dispatch(operation,document_id="abc",**fields)
    assert req.call_args.kwargs["url"] == DOCS_API+"/abc:batchUpdate"
    assert req.call_args.kwargs["json"] == {"requests":[expected]}


def test_no_write_retries(dispatch):
    with patch(API_REQUEST,side_effect=Timeout) as req, pytest.raises(RemoteRefusedDispatchException,match="Check Drive"):
        dispatch("create_document",title="Invoice")
    assert req.call_count == 1


def test_no_access(dispatch):
    with patch(API_REQUEST) as req:
        with pytest.raises(ServiceImproperlyConfiguredDispatchException,match="allowed"):
            dispatch("read_document",grant=False,document_id="abc")
        with pytest.raises(InvalidContextContentDispatchException):
            dispatch("read_document",document_id="../other")
        req.assert_not_called()


def test_template_export_and_redaction(google):
    from baserow.core.registries import ImportExportConfig

    kind = service_type_registry.get("google_docs_create_from_template")
    service = ServiceHandler().create_service(kind,integration=google[2],template_id="'abc'",title="'invoice'", variables="'secret'")
    assert kind.export_serialized(service)["variables"] == service.variables
    redacted = kind.export_serialized(service, ImportExportConfig(include_permission_data=False, exclude_sensitive_data=True))
    assert "secret" not in json.dumps(redacted)


def test_quota_delay_is_actionable(dispatch):
    error = response({},429)
    error.headers = {"Retry-After":"120"}
    with patch(API_REQUEST,return_value=error) as req, pytest.raises(RemoteRefusedDispatchException,match="120 seconds"):
        dispatch("create_document",title="Invoice")
    assert req.call_count == 1


MIME = "application/vnd.google-apps.document"
COPY = {"id":"copy","name":"Invoice","mimeType":MIME}


@pytest.mark.parametrize("variables", ['["name"]', '{"name":{}}', '{"":1}', 'broken'])
def test_invalid_variables_do_not_create_copy(dispatch,variables):
    with patch(API_REQUEST) as req, pytest.raises(InvalidContextContentDispatchException):
        dispatch("create_from_template",template_id="abc",title="Invoice",variables=variables)
    req.assert_not_called()


def test_template_then_drive_export(google, dispatch):
    """Check that the generated file, never its template, is edited and exported."""
    with patch(API_REQUEST,side_effect=[response(META),response(COPY),response({"documentId":"copy"})]) as req:
        result = dispatch("create_from_template",template_id="abc",title="Invoice",variables=json.dumps({"customer":"{{amount}}","amount":42,"empty":None}))
    read,copy,edit = [call.kwargs for call in req.call_args_list]
    assert read["url"] == DOCS_API + "/abc"
    assert copy["url"].endswith("/files/abc/copy")
    assert copy["json"] == {"name":"Invoice","parents":["root"]}
    assert edit["url"] == DOCS_API + "/copy:batchUpdate"
    edits = [r["replaceAllText"] for r in edit["json"]["requests"]]
    assert [r["containsText"]["text"] for r in edits[:3]] == ["{{customer}}","{{amount}}","{{empty}}"]
    assert [r["replaceText"] for r in edits[3:]] == ["{{amount}}","42",""]
    assert [r["containsText"]["text"] for r in edits[3:]] == [r["replaceText"] for r in edits[:3]]
    assert all("tabsCriteria" not in edit for edit in edits)

    account = google[2]
    export = service_type_registry.get("google_drive_export_file")
    account.scopes += export.get_required_scopes()
    account.save()
    service = ServiceHandler().create_service(export,integration=account,file_id={"mode":"raw","formula":result["file_id"]})
    media = response({})
    media.content = b"pdf"
    with patch(API_REQUEST,side_effect=[response(COPY),media]) as req:
        pdf = export.dispatch(service,FakeDispatchContext()).data
    assert req.call_args.kwargs["url"].endswith("/files/copy/export")
    assert pdf["contentType"] == "application/pdf"
    assert pdf["content"] == "cGRm"


def test_failed_merge_names_the_copy_and_is_final(dispatch):
    from baserow.core.services.exceptions import RuntimeDispatchException

    with patch(API_REQUEST,side_effect=[response(META),response(COPY),Timeout]) as req:
        with pytest.raises(RemoteRefusedDispatchException,match="/copy/edit") as error:
            dispatch("create_from_template",template_id="abc",title="Invoice",variables='{"name":"Sam"}')
    assert not isinstance(error.value,RuntimeDispatchException)
    assert req.call_count == 3


def test_empty_template_mapping(dispatch):
    with patch(API_REQUEST,side_effect=[response(META),response(COPY)]) as req:
        result = dispatch("create_from_template",template_id="abc",title="Invoice")
    assert result["file_id"] == "copy"
    assert req.call_count == 2
