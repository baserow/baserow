from django.conf import settings

from baserow.core.utils import get_user_remote_ip_address_from_request
from baserow.throttling.handler import RateLimitThrottle


class PublicViewRowEditLinkRateThrottle(RateLimitThrottle):
    """
    Limits per client IP how often the visitors of publicly shared views can ask for
    a link to edit a row. Every call counts, also the ones that are refused.

    It only applies when ``BASEROW_THROTTLE_IP_ENABLED`` is set, because the
    client IP is only reliable when the proxies in front of Baserow pass it on
    correctly. Otherwise one visitor could use up the limit of all the others.
    """

    scope = "public_view_row_edit_link"

    def get_rate_limits(self, request):
        if not settings.BASEROW_THROTTLE_IP_ENABLED:
            return ()
        return settings.BASEROW_PUBLIC_VIEW_ROW_EDIT_LINK_RATE_LIMITS

    def get_ident(self, request) -> str | None:
        return get_user_remote_ip_address_from_request(request)
