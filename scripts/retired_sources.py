"""Keep upstream aliases of the two retired extensions out of NRO feeds."""
from urllib.parse import urlparse

_RETIRED = {"nerdsmcgee/kaihen-ftpd-plugin", "overkilllabs3/webmanager-nx2"}


def retired(url):
    address = urlparse(str(url or "").strip().lower())
    if address.hostname not in {"github.com", "www.github.com"}:
        return False
    project = "/".join(address.path.strip("/").split("/")[:2])
    return project.removesuffix(".git") in _RETIRED
