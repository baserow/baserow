"""Drive v3 operations shared by Google services and event observers."""

import json
import re
import uuid

from baserow.core.models import UserFile
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteRefusedDispatchException,
)
from baserow.core.storage import get_default_storage
from baserow.core.user_files.handler import UserFileHandler

DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_METADATA_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"
API = "https://www.googleapis.com/drive/v3"
MAX_BYTES = 5_000_000
FILE_FIELDS = "id,name,mimeType,webViewLink,createdTime,modifiedTime,version,parents,driveId,trashed"
FOLDER = "application/vnd.google-apps.folder"


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,255}", value):
        raise InvalidContextContentDispatchException("Enter a valid Google Drive ID.")
    return value


def request_json(service_type, service, path, *, method="GET", **kwargs):
    """Send exactly one logical request through the connected account."""
    response = service_type.request_as_account(
        service, method, f"{API}/{path}", response_limit=2_000_000, **kwargs
    )
    return parse_response(response)


def parse_response(response):
    try:
        data = response.json()
        if isinstance(data, dict):
            return data
    except ValueError:
        pass
    raise RemoteRefusedDispatchException("Invalid Google Drive response.")


def file_metadata(data):
    if not isinstance(data, dict) or not all(
        isinstance(data.get(k), str) and data[k] for k in ("id", "name", "mimeType")
    ):
        raise RemoteRefusedDispatchException("Drive returned incomplete file metadata.")
    return {key: data[key] for key in FILE_FIELDS.split(",") if key in data}


def get_file(service_type, service, file_id):
    return file_metadata(
        request_json(
            service_type,
            service,
            f"files/{identifier(file_id)}",
            params={"supportsAllDrives": "true", "fields": FILE_FIELDS},
        )
    )


def literal(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def list_files(
    service_type,
    service,
    *,
    folder_id="",
    drive_id="",
    mime_type="",
    search="",
    page_token="",
    limit=100,
):
    """Use a single explicit corpus and escape every literal in the Drive query."""
    clauses = ["trashed = false"]
    if folder_id:
        clauses.append(f"{literal(identifier(folder_id))} in parents")
    if mime_type:
        clauses.append(f"mimeType = {literal(mime_type)}")
    if search:
        clauses.append(f"name contains {literal(search)}")
    params = {
        "q": " and ".join(clauses),
        "spaces": "drive",
        "corpora": "drive" if drive_id else "user",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true" if drive_id else "false",
        "pageSize": limit,
        "orderBy": "modifiedTime desc,name",
        "fields": f"nextPageToken,incompleteSearch,files({FILE_FIELDS})",
    }
    if drive_id:
        params["driveId"] = identifier(drive_id)
    if page_token:
        params["pageToken"] = page_token
    page = request_json(service_type, service, "files", params=params)
    if page.get("incompleteSearch") or not isinstance(page.get("files"), list):
        raise RemoteRefusedDispatchException("Drive could not complete this search.")
    return [file_metadata(row) for row in page["files"]], page.get("nextPageToken", "")


def export_file(service_type, service, file_id, mime_type="application/pdf"):
    return service_type.request_as_account(
        service,
        "GET",
        f"{API}/files/{identifier(file_id)}/export",
        params={"mimeType": mime_type},
        response_limit=MAX_BYTES,
    ).content


def destination(name, folder_id):
    body = {}
    if name:
        body["name"] = name
    if folder_id:
        body["parents"] = [identifier(folder_id)]
    return body


def copy_file(service_type, service, file_id, name="", folder_id=""):
    return file_metadata(
        request_json(
            service_type,
            service,
            f"files/{identifier(file_id)}/copy",
            method="POST",
            params={"supportsAllDrives": "true", "fields": FILE_FIELDS},
            json=destination(name, folder_id),
        )
    )


def read_upload(file):
    """Read only an uploaded stream or a stored user file, never a supplied URL."""
    try:
        if hasattr(file.file, "read"):
            file.file.seek(0)
            content = file.file.read(MAX_BYTES + 1)
        else:
            handler = UserFileHandler()
            if not isinstance(file.name, str) or not handler.is_user_file_name(
                file.name
            ):
                raise ValueError()
            stored = handler.get_user_file_by_name(file.name)
            with get_default_storage().open(
                handler.user_file_path(stored.name), "rb"
            ) as stream:
                content = stream.read(MAX_BYTES + 1)
    except (ValueError, OSError, UserFile.DoesNotExist):
        raise InvalidContextContentDispatchException(
            "Select a Baserow file to upload."
        ) from None
    if len(content) > MAX_BYTES:
        raise InvalidContextContentDispatchException(
            "Drive uploads are limited to 5 MB."
        )
    return content


def upload_file(service_type, service, file, name="", folder_id=""):
    """Drive requires multipart/related with JSON first and the raw bytes second."""
    content = read_upload(file)
    name = name or file.visible_name or file.name
    if not isinstance(name, str) or not name.strip():
        raise InvalidContextContentDispatchException("Enter a file name.")
    metadata = destination(name, folder_id)
    boundary = uuid.uuid4().hex
    mime = (
        file.mime_type
        if isinstance(file.mime_type, str)
        and re.fullmatch(r"[\w.+-]+/[\w.+-]+", file.mime_type)
        else "application/octet-stream"
    )
    body = (
        (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata)}\r\n--{boundary}\r\nContent-Type: {mime}\r\n\r\n"
        ).encode()
        + content
        + f"\r\n--{boundary}--\r\n".encode()
    )
    response = service_type.request_as_account(
        service,
        "POST",
        "https://www.googleapis.com/upload/drive/v3/files",
        params={
            "uploadType": "multipart",
            "supportsAllDrives": "true",
            "fields": FILE_FIELDS,
        },
        headers={"Content-Type": f"multipart/related; boundary={boundary}"},
        data=body,
        response_limit=2_000_000,
    )
    return file_metadata(parse_response(response))
