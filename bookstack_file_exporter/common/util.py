import logging
import os
from datetime import datetime
from http.cookiejar import DefaultCookiePolicy
from typing import TypeVar
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse
import urllib3
from urllib3.exceptions import InsecureRequestWarning
# pylint: disable=import-error
import requests
# pylint: disable=import-error
from requests.adapters import HTTPAdapter, Retry, DEFAULT_POOLSIZE
from croniter import croniter
from pydantic import TypeAdapter, ValidationError

from bookstack_file_exporter.config_helper.models import HttpConfig

T = TypeVar("T")

log = logging.getLogger(__name__)

# Base name for everything the tool creates: the local export directory and .tgz
# archive stem (config_helper), and — with a trailing '_' — the anchored
# managed-object filter for remote retention (s3_archiver). Single definition so
# local naming and remote retention can never drift apart: retention only deletes
# objects whose name it recognizes as tool-created.
EXPORT_BASENAME = "bookstack_export"

# Non-default export levels. `pages` is the default and carries NO level token in
# its archive name (`bookstack_export_<ts>.tgz`), so it is matched by exclusion.
# MUST stay in sync with the export_level Literal in config_helper.models.UserInput
# (a level added there but omitted here would leak into pages pruning); the
# test_level_tokens_track_export_level_literal drift test enforces this.
_LEVEL_TOKENS = frozenset({"books", "chapters"})


def same_export_level(basename: str, level: str) -> bool:
    """True when a managed archive basename belongs to `level`.

    books/chapters carry a `_<level>_` infix right after EXPORT_BASENAME; pages has
    none, so it is 'a managed name without any known level token'. Names are
    machine-generated (EXPORT_BASENAME_[level_]timestamp[_partial].tgz), so the
    timestamp can never spell a level token -- the predicate is collision-free.

    Backward-compat note: legacy (pre-v3) pages archives are also tokenless, so the
    exclusion branch classifies them as pages and keeps pruning them. An
    always-emit-a-pages-token scheme would orphan those legacy files instead.
    """
    if level in _LEVEL_TOKENS:
        return basename.startswith(f"{EXPORT_BASENAME}_{level}_")
    return (basename.startswith(f"{EXPORT_BASENAME}_")
            and not any(basename.startswith(f"{EXPORT_BASENAME}_{token}_")
                        for token in _LEVEL_TOKENS))

def _prepared_url(url: str) -> str:
    """The url requests will really connect to. Compare this, not the raw text:
    requests rewrites some urls, and urlparse can read a different host from them."""
    return requests.Request("GET", url).prepare().url


class _BookStackSession(requests.Session):
    """Session that only sends the BookStack headers to the BookStack host.

    Image urls can point to other hosts (S3, a CDN), which must never receive the
    API token or additional_headers. "Same host" is requests' own redirect rule:
    scheme, hostname and port must match, except a default-port http -> https upgrade.
    """
    def __init__(self, base_url: str, bookstack_headers: dict[str, str]):
        super().__init__()
        self._base_url = _prepared_url(base_url)
        self._bookstack_headers = bookstack_headers

    def headers_for(self, url: str) -> dict[str, str]:
        """headers to send with a request to url"""
        if self.should_strip_auth(self._base_url, _prepared_url(url)):
            return {}
        return self._bookstack_headers

    def rebuild_auth(self, prepared_request, response):
        """Called for every redirect. requests only removes Authorization when the
        host changes, so remove the rest of the BookStack headers too."""
        if self.should_strip_auth(self._base_url, prepared_request.url):
            for key in self._bookstack_headers:
                prepared_request.headers.pop(key, None)
        super().rebuild_auth(prepared_request, response)


# pylint: disable=too-many-instance-attributes
class HttpHelper:
    """
    HttpHelper provides an http request helper with config stored and retries built in

    Args:
        :headers: <Dict[str, str]> = headers to send to BookStack, including the API token
        :config: <HttpConfig> = Configuration with user inputs for http requests
        :base_url: <str> = BookStack url with scheme; no other host receives `headers`

    Returns:
        :HttpHelper: instance with methods to help with http requests.
    """
    def __init__(self, headers: dict[str, str],
                 config: HttpConfig, base_url: str, export_workers: int = 1):
        self.backoff_factor = config.backoff_factor
        self.retry_codes = config.retry_codes
        self.retry_count = config.retry_count
        self.http_timeout = config.timeout
        self.verify_ssl = config.verify_ssl
        # ca_bundle (a CA path) wins over the bool: pass it as requests' `verify`.
        # Empty ca_bundle + verify_ssl True -> pass True, which lets requests honor
        # REQUESTS_CA_BUNDLE/CURL_CA_BUNDLE env. ca_bundle with verify_ssl False is
        # rejected at config load, so `ca_bundle or verify_ssl` is unambiguous.
        self._verify = config.ca_bundle or config.verify_ssl
        # Size the urllib3 connection pool so export_workers concurrent GETs do
        # not exhaust it. Floor at requests' own default (DEFAULT_POOLSIZE) so a low
        # worker count never shrinks the pool below stock behavior; we track that
        # default rather than hardcode it. Single host, so only pool_maxsize matters;
        # pool_connections default is fine.
        # Thread-safety note: when export_workers > 1 this one Session is shared by
        # every worker thread (see archiver._export_nodes_parallel). requests.Session
        # is not contractually thread-safe, but it is safe HERE: the underlying
        # urllib3 connection pool is thread-safe, we never mutate the Session per
        # request (headers are passed per-call), and cookies are blocked in
        # _build_session — so there is no shared mutable per-request state to race.
        self._pool_maxsize = max(DEFAULT_POOLSIZE, export_workers)
        if not self.verify_ssl:
            # requests emits a urllib3 InsecureRequestWarning on every request when
            # verification is off; silence only that category (still global across
            # the process by design of urllib3's warnings API), matching
            # S3CompatibleArchiver's behavior for verify: false on object storage.
            urllib3.disable_warnings(InsecureRequestWarning)
        self._session = self._build_session(base_url, headers)

    def _build_session(self, base_url: str, headers: dict[str, str]) -> _BookStackSession:
        """build a requests Session with retry adapters mounted for http and https"""
        session = _BookStackSession(base_url, headers)
        # API token auth is stateless: block all cookies so the reused Session never
        # stores and echoes BookStack's `bookstack_session` cookie back on later requests.
        # Sending the server its own session cookie alongside the token makes BookStack
        # return intermittent 403s ("owner of the used API token does not have permission")
        # mid-export. A fresh requests call (pre-Session) never persisted the cookie, so
        # this regressed when the shared Session was introduced.
        session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        # {backoff factor} * (2 ** ({number of previous retries}))
        # {raise_on_status} if status falls in status_forcelist range
        #  and retries have been exhausted.
        # {status_force_list} 413, 429, 503 defaults are overwritten with additional ones
        retries = Retry(total=self.retry_count,
                        backoff_factor=self.backoff_factor,
                        raise_on_status=True,
                        status_forcelist=self.retry_codes)
        adapter = HTTPAdapter(max_retries=retries, pool_maxsize=self._pool_maxsize)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        return session

    # more details on options: https://urllib3.readthedocs.io/en/stable/reference/urllib3.util.html
    def http_get_request(self, url: str) -> requests.Response:
        """make http requests and return response object"""
        # verify is passed per-call because requests gives env vars precedence over
        # session.verify: with no call-level value, REQUESTS_CA_BUNDLE/CURL_CA_BUNDLE
        # would override an explicit verify_ssl: false. self._verify is the resolved
        # value (ca_bundle path if set, else the verify_ssl bool).
        try:
            response = self._session.get(url, headers=self._session.headers_for(url),
                                         verify=self._verify, timeout=self.http_timeout)
        except ValueError as e:
            if isinstance(e, requests.exceptions.RequestException):
                raise
            # requests lets some bad urls and redirect targets through as a plain
            # ValueError (e.g. host "a..b", port 99999). Callers skip one failed
            # request by catching RequestException, so make these one too.
            raise requests.exceptions.InvalidURL(f"Invalid URL {url!r}: {e}") from e
        try:
            #raise_for_status() throws an exception on codes 400-599
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            # this means it either exceeded 50X retries in `http_get_request` handler
            # or it returned a 40X which is not expected
            log.error("Bookstack request failed with status code: %d on url: %s",
                      response.status_code, url)
            raise e
        return response

    def http_get_all(self, url: str, count: int = 500) -> list[dict]:
        """fetch all items from a paginated bookstack list endpoint.

        A full paginated listing is one atomic fetch: there is no per-page
        cancellation checkpoint, so a shutdown signal is honored only after the
        whole list is retrieved (consistent with the per-fetch cancellation
        granularity documented for the export loop)."""
        parsed = urlparse(url)
        base_query = [(k, v) for k, v in parse_qsl(parsed.query)
                      if k not in ('count', 'offset')]
        all_data: list[dict] = []
        offset = 0
        while True:
            query = urlencode(base_query + [('count', count), ('offset', offset)])
            paginated_url = urlunparse(parsed._replace(query=query))
            body = self.http_get_request(paginated_url).json()
            batch = body.get('data', [])
            if not batch:
                break
            all_data.extend(batch)
            if len(all_data) >= body.get('total', 0):
                break
            offset += count
        return all_data

def oldest_beyond_keep(items: list[T], key, keep_last: int) -> list[T]:
    """Return the oldest items exceeding keep_last (sorted ascending by key).
    Empty if none exceed."""
    ordered = sorted(items, key=key)
    to_delete = len(ordered) - keep_last
    if to_delete <= 0:
        return []
    return ordered[:to_delete]


def check_var(env_key: str, default_val: str, required: bool = True) -> str:
    """
    :param env_key: environment variable to check (takes precedence)
    :param default_val: fallback value if the env var is unset
    :param required: if True, raise when both env var and default are empty

    :return: env var value if set, else default_val
    :raises ValueError: if required and both env var and default_val are empty
    """
    env_value = os.environ.get(env_key, "")
    if env_value:
        log.debug("env key: %s specified; overrides configuration file value if set.", env_key)
        return env_value
    if required and not default_val:
        raise ValueError(
            f"{env_key} is not specified in env and is missing from configuration "
            "- at least one should be set"
        )
    return default_val


def seconds_until_next_cron(schedule: str, now: datetime) -> float:
    """Seconds from `now` until the next time `schedule` (cron expr) fires.

    Accepts standard 5-field cron; croniter also tolerates 6/7-field extended forms.

    `now` is naive/container-local; the result is always strictly positive
    (croniter returns the next future tick), so a cycle that overran its slot
    waits for the next clock match rather than firing immediately.

    The returned wall-clock delta is slept as real seconds (stop.wait), so a
    sleep spanning a DST transition drifts by the offset (~1h early/late for
    that one cycle); the schedule self-corrects at the next tick.
    """
    return (croniter(schedule, now).get_next(datetime) - now).total_seconds()


def resolve_env_json(env_key: str, target: type[T], default_val: T) -> T:
    """Env-over-file for a JSON env var, parsed AND validated into `target`.

    The env value is a JSON string; parse+validate it here so callers never
    re-read os.environ (that double-probe was the empty-env TypeError bug) and so
    env input gets the same type checking as the YAML-parsed config field. A
    plain json.loads left the env path unvalidated: the resolved value lands on a
    plain attribute that pydantic never re-checks, so APPRISE_URLS='"foo"' would
    hand a bare str to apprise. TypeAdapter rejects wrong shape/element types. A
    set-but-empty env var falls back to default_val.

    :param env_key: environment variable to check (takes precedence)
    :param target: type to validate into, e.g. list[str]
    :param default_val: fallback if the env var is unset/empty
    :return: validated env value if env var set, else default_val
    :raises pydantic.ValidationError: if the env var is set but not valid `target`
    """
    raw = os.environ.get(env_key, "")
    if raw:
        try:
            return TypeAdapter(target).validate_json(raw)
        except ValidationError:
            # pydantic's message names the target type, not the env var; log the
            # env-var name so operators know which value to fix.
            log.error("env var %s did not validate as %s", env_key, target)
            raise
    return default_val
