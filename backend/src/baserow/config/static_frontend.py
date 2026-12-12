"""Serve the Nuxt application shell behind the all-in-one Caddy frontend."""

import json
import os
import re
from functools import cache
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from django.apps import apps
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import Http404, HttpResponse, HttpResponseRedirect
from django.http.request import split_domain_port
from django.utils.html import format_html
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_safe

from baserow.contrib.builder.domains.service import DomainService
from baserow.contrib.builder.exceptions import BuilderDoesNotExist
from baserow.contrib.builder.preview import (
    BUILDER_PREVIEW_PATH_PREFIX,
    BuilderPreviewGrantHandler,
    BuilderPreviewGrantInvalid,
    get_builder_preview_cookie_name,
)
from baserow.contrib.builder.service import BuilderService
from baserow.core.exceptions import ApplicationDoesNotExist, PermissionException

FRONTEND_DIR = Path("/baserow/frontend")
CONFIG_FILE = Path("/baserow/frontend-config.json")


def env_value(value):
    try:
        return json.loads(value)
    except ValueError:
        return value


@cache
def frontend_shell():
    manifest = json.loads(CONFIG_FILE.read_text())
    config = manifest["defaults"]
    overrides = {
        "publicBackendUrl": settings.PUBLIC_BACKEND_URL,
        "publicWebFrontendUrl": settings.PUBLIC_WEB_FRONTEND_URL,
        "builderPreviewUrl": settings.BUILDER_PREVIEW_URL,
        "baserowEmbeddedShareUrl": settings.BASEROW_EMBEDDED_SHARE_URL,
        "extraPublicWebFrontendHostnames": settings.EXTRA_PUBLIC_WEB_FRONTEND_HOSTNAMES,
        "baserowBuilderDomains": settings.BASEROW_BUILDER_DOMAINS,
        "mediaUrl": settings.MEDIA_URL,
    }
    legacy = {key: name for name, key in manifest["env"].items()}
    for key in config:
        suffix = re.sub(r"(?<!^)([A-Z])", r"_\1", key).upper()
        name = f"NUXT_PUBLIC_{suffix}"
        alias = legacy.get(name)
        raw = os.environ.get(name)
        if raw is None and alias:
            raw = os.environ.get(alias)
        if raw is None and key in {
            "baserowMaxFieldTextLength",
            "baserowEnterpriseAssistantLlmModel",
        }:
            raw = os.environ.get(suffix)
        if raw is not None:
            if key == "baserowMaxFieldTextLength" and not (
                raw.isdigit() and int(raw) > 0
            ):
                continue
            overrides[key] = env_value(raw)
    if "baserowEnterpriseAssistantLlmModel" not in overrides:
        overrides["baserowEnterpriseAssistantLlmModel"] = os.getenv(
            "UDSPY_LM_MODEL", ""
        )
    config.update(overrides)
    serialized = json.dumps(config, separators=(",", ":")).replace("<", "\\u003c")
    html = (FRONTEND_DIR / "index.html").read_text()
    html = html.replace(
        "</body>", f"<script>window.__NUXT__.config.public={serialized}</script></body>"
    )
    bootstrap = (
        f"<script>window.__baserow={{config:{serialized},_queuedHooks:[],"
        "hook(name,fn){window.__baserow._queuedHooks.push([name,fn])}};</script>"
    )
    scripts = "".join(
        format_html(
            '<script src="{}" data-baserow-extra-client-script="true"></script>',
            url.strip(),
        )
        for url in str(config.get("baserowExtraClientScriptUrls", "")).split(",")
        if url.strip()
    )
    return html, config, (bootstrap + scripts if scripts else "")


def preview_redirect(request, path, builder_id):
    params = request.GET.copy()
    token = params.pop("preview_token", [None])[0]
    handoff = params.pop("preview_handoff", [None])[0]
    clean_url = settings.BUILDER_PREVIEW_URL.rstrip("/") + path
    if params:
        clean_url += "?" + params.urlencode()
    cookie_path = f"{BUILDER_PREVIEW_PATH_PREFIX}/{builder_id}"
    if token:
        exchange = f"{settings.PUBLIC_BACKEND_URL}/api/builder/preview/exchange/{quote(token, safe='')}/"
        response = HttpResponseRedirect(
            exchange + "?" + urlencode({"redirect": clean_url})
        )
    else:
        try:
            session, expires, received_id = (
                BuilderPreviewGrantHandler().exchange_handoff(handoff or "")
            )
        except BuilderPreviewGrantInvalid:
            return HttpResponse(status=401)
        if received_id != builder_id:
            return HttpResponse(status=401)
        response = HttpResponseRedirect(clean_url)
        response.set_cookie(
            get_builder_preview_cookie_name() + "_ssr",
            session,
            max_age=expires,
            path=cookie_path,
            httponly=True,
            samesite="Lax",
            secure=urlsplit(settings.BUILDER_PREVIEW_URL).scheme == "https",
        )
    response.delete_cookie(
        settings.FRONTEND_COOKIE_PREFIX + "baserow_builder_preview_user_source",
        path=cookie_path,
    )
    return response


def builder_head(request, hostname, preview_id, published_id):
    from baserow_enterprise.features import BUILDER_CUSTOM_CODE
    from baserow_premium.license.handler import LicenseHandler

    try:
        if preview_id is not None:
            token = request.COOKIES.get(get_builder_preview_cookie_name() + "_ssr", "")
            actor = BuilderPreviewGrantHandler().actor_from_token(token)
            if actor.builder_id != preview_id:
                return ""
            builder = BuilderService().get_builder(actor, preview_id)
        elif published_id is not None:
            builder = BuilderService().get_builder(AnonymousUser(), published_id)
        else:
            builder = DomainService().get_public_builder_by_domain_name(
                AnonymousUser(), hostname
            )
    except (
        BuilderPreviewGrantInvalid,
        BuilderDoesNotExist,
        ApplicationDoesNotExist,
        PermissionException,
    ):
        return ""
    if builder.is_published != (preview_id is None) or builder.untrusted_content:
        return ""
    if not LicenseHandler.workspace_has_feature(
        BUILDER_CUSTOM_CODE, builder.get_workspace()
    ):
        return ""
    return builder.custom_code.html


@never_cache
@require_safe
@xframe_options_exempt
def frontend(request, path):
    host = request.headers.get("X-Baserow-Frontend-Host", "").lower()
    hostname, _ = split_domain_port(host)
    if not hostname:
        raise Http404
    path = "/" + path
    html, config, scripts = frontend_shell()
    workspace_hosts = {
        urlsplit(config["publicWebFrontendUrl"]).hostname,
        *config["extraPublicWebFrontendHostnames"],
    }
    preview = urlsplit(settings.BUILDER_PREVIEW_URL)
    scheme = request.headers.get("X-Forwarded-Proto", request.scheme)
    preview_origin = (scheme, host) == (preview.scheme, preview.netloc.lower())
    match = re.match(r"^/builder/preview/([0-9]{1,18})(?:/|$)", path)
    preview_id = int(match[1]) if match and preview_origin else None
    if preview_id is not None and (
        "preview_token" in request.GET or "preview_handoff" in request.GET
    ):
        response = preview_redirect(request, path, preview_id)
        response["Referrer-Policy"] = "no-referrer"
        return response

    callback = any(
        key.startswith(("user_source_oidc_token__", "user_source_saml_token__"))
        for key in request.GET
    )
    shared_host = hostname in workspace_hosts
    if shared_host and not re.match(
        r"^/(?:builder/(?:preview|published)|public|form)(?:/|$)", path, re.I
    ):
        html = html.replace(
            'class="startup-loader"',
            'class="startup-loader startup-loader--branded"',
            1,
        )
    head = ""
    if apps.is_installed("baserow_enterprise") and not callback:
        from baserow_enterprise.features import ENTERPRISE_SETTINGS
        from baserow_premium.license.handler import LicenseHandler

        if scripts and LicenseHandler.instance_has_feature(ENTERPRISE_SETTINGS):
            head = scripts
        relaxed = str(config["builderDangerousRelaxPreviewSecurity"]).lower() in {
            "1",
            "true",
            "yes",
            "on",
            "y",
            "t",
            "o",
            "checked",
        }
        published = (
            re.match(r"^/builder/published/([0-9]{1,18})(?:/|$)", path)
            if shared_host
            else None
        )
        published_host = not shared_host and hostname != preview.hostname
        if (not shared_host or relaxed) and (
            preview_id is not None or published or published_host
        ):
            head += builder_head(
                request, hostname, preview_id, int(published[1]) if published else None
            )
    response = HttpResponse(html.replace("</head>", head + "</head>", 1))
    response["Referrer-Policy"] = (
        "no-referrer" if request.GET else "strict-origin-when-cross-origin"
    )
    if hostname in workspace_hosts and re.match(
        r"^/(?:invite|mcp-authorize)(?:/|$)", path, re.I
    ):
        response["Content-Security-Policy"] = "frame-ancestors 'none'"
        response["X-Frame-Options"] = "DENY"
    return response
