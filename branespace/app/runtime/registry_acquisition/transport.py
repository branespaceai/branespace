"""One bounded same-origin read operation, with no ambient proxy or retry."""

import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from tuf.api.exceptions import DownloadError, DownloadHTTPError
from tuf.ngclient.fetcher import FetcherInterface

from .profile import MAX_PACKAGE, MAX_RELEASE, METADATA_LIMITS, AcquisitionRejected


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RegistryFetcher(FetcherInterface):
    def __init__(self, origin: str, *, allow_test_loopback=False):
        parsed = urlsplit(origin)
        if (
            parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username
            or parsed.password
            or not parsed.hostname
            or origin != f"{parsed.scheme}://{parsed.netloc}"
            or (
                parsed.scheme != "https"
                and not (
                    allow_test_loopback
                    and parsed.scheme == "http"
                    and parsed.hostname in {"127.0.0.1", "::1", "localhost"}
                )
            )
        ):
            raise AcquisitionRejected("Acquisition requires a pinned HTTPS registry origin.")
        self.origin = origin
        self.metadata_url = origin + "/api/registry/v1/tuf/metadata/"
        self.targets_url = origin + "/api/registry/v1/tuf/targets/"
        self._deadline = time.monotonic() + 120
        self._requests = 0
        self._opener = build_opener(ProxyHandler({}), _NoRedirect())

    def _limit(self, url):
        if url.startswith(self.metadata_url):
            name = url.removeprefix(self.metadata_url)
            match = re.fullmatch(
                r"(?:[1-9][0-9]{0,19}\.)?(root|timestamp|snapshot|targets)\.json", name
            )
            if match:
                return METADATA_LIMITS[match[1]]
        if url.startswith(self.targets_url):
            name = url.removeprefix(self.targets_url)
            if re.fullmatch(r"packages/[0-9a-f]{64}\.[0-9a-f]{64}\.bspkg", name):
                return MAX_PACKAGE
            if re.fullmatch(
                r"releases/[a-zA-Z0-9._-]{1,128}/[0-9a-f]{64}\.[a-zA-Z0-9._-]{1,128}\.json", name
            ):
                return MAX_RELEASE
        raise DownloadError("Registry read escaped the admitted repository paths.")

    def _remaining(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise DownloadError("Registry read exceeded its operation budget.")
        return min(10, remaining)

    def _fetch(self, url):
        maximum = self._limit(url)
        self._requests += 1
        if self._requests > 64:
            raise DownloadError("Registry read exceeded its request budget.")
        request = Request(
            url,
            headers={
                "Accept-Encoding": "identity",
                "Accept": "application/octet-stream",
                "User-Agent": "branespace-registry-acquisition/1.0",
            },
        )
        try:
            with self._opener.open(request, timeout=self._remaining()) as response:
                self._remaining()
                if response.status != 200 or response.url != url:
                    raise DownloadError("Registry returned an unexpected response.")
                if response.headers.get("Content-Encoding", "identity") != "identity":
                    raise DownloadError("Registry content encoding is not admitted.")
                length = response.headers.get("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) > maximum):
                    raise DownloadError("Registry response exceeds the admitted bound.")
                count = 0
                while block := response.read(min(65536, maximum + 1 - count)):
                    self._remaining()
                    count += len(block)
                    if count > maximum:
                        raise DownloadError("Registry response exceeds the admitted bound.")
                    yield block
                if length is not None and count != int(length):
                    raise DownloadError("Registry response was incomplete.")
        except HTTPError as exc:
            exc.close()
            raise DownloadHTTPError("Registry read returned an HTTP error.", exc.code) from None
        except OSError, ValueError:
            raise DownloadError("Registry read failed.") from None
