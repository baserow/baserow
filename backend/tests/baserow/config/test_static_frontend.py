import json
from unittest.mock import patch

from django.test import RequestFactory

import pytest

from baserow.config import static_frontend


@pytest.fixture
def shell(tmp_path, settings, monkeypatch):
    settings.PUBLIC_WEB_FRONTEND_URL = "https://workspace.example"
    settings.EXTRA_PUBLIC_WEB_FRONTEND_HOSTNAMES = ["alias.example"]
    settings.BUILDER_PREVIEW_URL = "https://preview.example"
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "defaults": {
                    "builderDangerousRelaxPreviewSecurity": False,
                    "featureFlags": "",
                },
                "env": {"FEATURE_FLAGS": "NUXT_PUBLIC_FEATURE_FLAGS"},
            }
        )
    )
    (tmp_path / "index.html").write_text(
        '<html><head></head><body><div class="startup-loader"></div></body></html>'
    )
    monkeypatch.setattr(static_frontend, "CONFIG_FILE", config_path)
    monkeypatch.setattr(static_frontend, "FRONTEND_DIR", tmp_path)
    static_frontend.frontend_shell.cache_clear()
    yield
    static_frontend.frontend_shell.cache_clear()


def document(host, path, query=None, cookies=None):
    request = RequestFactory().get(
        "/" + path,
        query,
        HTTP_X_BASEROW_FRONTEND_HOST=host,
        HTTP_X_FORWARDED_PROTO="https",
    )
    request.COOKIES.update(cookies or {})
    return static_frontend.frontend(request, path)


def test_runtime_overrides_only_reach_declared_public_settings(shell, monkeypatch):
    monkeypatch.setenv("FEATURE_FLAGS", "legacy")
    monkeypatch.setenv("NUXT_PUBLIC_FEATURE_FLAGS", "</script>")
    monkeypatch.setenv("DATABASE_PASSWORD", "private-password")
    response = document("workspace.example", "mcp-authorize")
    assert b"private-password" not in response.content
    assert b"legacy" not in response.content
    assert b"\\u003c/script>" in response.content
    assert response["X-Frame-Options"] == "DENY"
    assert "no-store" in response["Cache-Control"]


@pytest.mark.parametrize(
    "host,path,branded",
    [
        ("workspace.example", "login", True),
        ("alias.example", "builder/1/page/2", True),
        ("workspace.example", "builder/published/1/path", False),
        ("preview.example", "builder/preview/1/path", False),
        ("workspace.example", "builder/preview/1/path", False),
        ("site.example", "login", False),
        ("workspace.example", "public/grid/share", False),
        ("workspace.example", "form/share", False),
    ],
)
def test_loading_mark_is_only_shown_on_workspace_pages(shell, host, path, branded):
    with patch.object(static_frontend, "builder_head", return_value=""):
        response = document(host, path)
    assert (
        b'class="startup-loader startup-loader--branded"' in response.content
    ) is branded


@pytest.mark.parametrize(
    "host", ["workspace.example", "alias.example", "workspace.example:8443"]
)
def test_author_html_is_restricted_on_workspace_hostnames(host, shell):
    with patch.object(static_frontend, "builder_head") as head:
        response = document(host, "builder/published/123")
    assert response.status_code == 200
    head.assert_not_called()


def test_preview_handoff_is_scoped_to_its_origin_and_builder(shell):
    path = "builder/preview/7/test"
    query = {"preview_handoff": "handoff", "q": "search"}
    handler = static_frontend.BuilderPreviewGrantHandler
    with patch.object(
        handler, "exchange_handoff", return_value=("session", 60, 7)
    ) as exchange:
        wrong_origin = document("preview.example:8443", path, query)
        assert not wrong_origin.cookies
        exchange.assert_not_called()
        response = document("preview.example", path, query)
        exchange.assert_called_once_with("handoff")
        assert response["Location"] == f"https://preview.example/{path}?q=search"
        cookie = response.cookies[
            static_frontend.get_builder_preview_cookie_name() + "_ssr"
        ]
        assert cookie["httponly"] and cookie["secure"]
        assert cookie["path"] == "/builder/preview/7"
        mismatch = document("preview.example", "builder/preview/8/", query)
        assert mismatch.status_code == 401
        assert not mismatch.cookies
