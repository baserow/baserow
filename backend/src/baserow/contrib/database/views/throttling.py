from django.conf import settings

from baserow.contrib.database.views.models import View
from baserow.core.utils import get_user_remote_ip_address_from_request
from baserow.throttling.handler import RateLimitThrottle


class PublicViewRowEditLinkRateThrottle(RateLimitThrottle):
    """
    Limits how often the visitors of a publicly shared view can ask for a link to
    edit one of its rows, using the rate limits configured in
    ``BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_RATE_LIMITS``. Every call counts, also the
    ones that are refused.

    The calls are counted per client IP when ``BASEROW_THROTTLE_IP_ENABLED`` is
    set. The client IP is only reliable when the proxies in front of Baserow pass
    it on correctly, so otherwise all the visitors of a view share its limits.
    Calls for a view that doesn't exist or isn't public aren't counted, because
    they're refused anyway and would each leave a counter behind.
    """

    scope = "public_view_row_edit_link"

    def get_rate_limits(self, request):
        return settings.BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_RATE_LIMITS

    def get_ident(self, request) -> str | None:
        if settings.BASEROW_THROTTLE_IP_ENABLED:
            return f"ip:{get_user_remote_ip_address_from_request(request)}"
        slug = request.parser_context["kwargs"]["slug"]
        if not View.objects.filter(slug=slug, public=True).exists():
            return None
        return f"view:{slug}"
