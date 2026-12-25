import re

from llm_gateway.config import OPENCODE_GO
from llm_gateway.formats.protocols import google_route

OPENCODE_GO_GOOGLE = "https://opencode.ai/inference/go/google/v1beta"
_VERSION = "/v1"
_REPEATED_VERSION = re.compile(rf"(?:{_VERSION}(?=[/?]|$))+")


def provider_address(upstream: str, route: str) -> str:
    if upstream == OPENCODE_GO and (google := google_route(route)) is not None:
        _, separator, query = route.partition("?")
        return OPENCODE_GO_GOOGLE + google + separator + query
    if upstream.endswith(_VERSION):
        return upstream + _REPEATED_VERSION.sub("", route, count=1)
    return upstream + route
