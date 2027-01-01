from __future__ import annotations

import logging
import re
import base64
import binascii
from os.path import splitext
from urllib.parse import quote, urlparse

# pylint: disable=import-error
from requests import Response
from bs4 import BeautifulSoup, SoupStrainer

from bookstack_file_exporter.common.util import HttpHelper

log = logging.getLogger(__name__)

_IMAGE_DIR_NAME = "images"
_ATTACHMENT_DIR_NAME = "attachments"

# The HTML tags that can show or link to an asset, and the attribute holding its URL.
# Besides links and images, these are the media tags that BookStack's editor supports.
_URL_ATTRIBUTES = {
    "a": "href",
    "img": "src",
    "video": "src",
    "audio": "src",
    "source": "src",
    "iframe": "src",
    "embed": "src",
    "object": "data",
}

# Matches BookStack's scaled-thumbnail path segment, e.g. /scaled-1680-/ or /scaled-300-/.
# HTML rewriting strips it to look up the full-size URL; markdown rewriting uses it to
# find the scaled copies of an image.
_SCALED_RE = re.compile(r'/scaled-\d+-/')

# Slashes, the other characters Windows forbids in file names, and control characters.
_UNSAFE_CHARS_RE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f-\x9f]')

# Most file systems can't extract a file whose name is longer than this.
_MAX_FILE_NAME_BYTES = 255


def _get_file_name(id_: int, name: str, extension: str) -> str:
    """Name an asset's file `{id}-{name}`, such as `60-report.pdf`.

    Names can repeat on a page, so the ID keeps files apart. `extension` includes its
    dot. It is added when the name lacks it, and survives when a long name is cut.
    """
    if not name.lower().endswith(extension.lower()):
        name += extension
    file_name = _UNSAFE_CHARS_RE.sub("-", f"{id_}-{name}")
    if len(file_name.encode()) <= _MAX_FILE_NAME_BYTES:
        return file_name
    stem_length = len(file_name) - len(extension)
    stem, extension = file_name[:stem_length], file_name[stem_length:]
    stem_bytes = stem.encode()[:_MAX_FILE_NAME_BYTES - len(extension.encode())]
    # "ignore" drops a character that was cut in half
    return stem_bytes.decode(errors="ignore") + extension


class AssetDecodeError(Exception):
    """Attachment payload did not match the documented base64-JSON shape.

    Raised instead of letting KeyError/JSONDecodeError/binascii.Error escape:
    those builtins are ambiguous (they could equally be our own bug), while
    this type means specifically "the server sent something we cannot decode",
    so callers can treat it exactly like a failed download (skip the asset ->
    PARTIAL) without a broad except masking real defects. Also covers an image
    fetch that returned login-page/HTML instead of image bytes (issue #145).
    """


class AssetNode:  # pylint: disable=too-few-public-methods  # holds data
    """
    Base class for other asset nodes. This class should not be used directly.

    Args:
        :meta_data: <dict[str, Union[int, str, bool]]> = asset meta data

    Returns:
        AssetNode instance for use in other classes
    """
    def __init__(self, meta_data: dict[str, int | str | bool]):
        self.id_: int = meta_data['id']
        self.page_id: int = meta_data['uploaded_to']
        self.download_url: str = ""
        self.page_url: str = ""
        self.name: str = ""
        self._relative_path_prefix: str = ""

    def get_relative_path(self, page_name: str) -> str:
        """image path local to page directory"""
        return f"{self._relative_path_prefix}/{page_name}/{self.name}"


class ImageNode(AssetNode):  # pylint: disable=too-few-public-methods  # holds data
    """
    ImageNode handles image meta data and markdown url replacement.

    Args:
        :meta_data: <dict[str, Union[int, str]]> = image meta data

    Returns:
        ImageNode instance for use in archiving images for a page
    """
    def __init__(self, meta_data: dict[str, int | str]):
        super().__init__(meta_data)
        self.download_url: str = meta_data['url']
        self.page_url: str = meta_data['url']
        url_name = self.download_url.split('/')[-1]
        self.name: str = _get_file_name(self.id_, url_name, splitext(url_name)[1])
        log.debug("Image node has generated url: %s", self.download_url)
        self._relative_path_prefix = f"{_IMAGE_DIR_NAME}"


class AttachmentNode(AssetNode):
    """
    AttachmentNode handles attachment meta data and markdown url replacement.

    Args:
        :meta_data: <dict[str, Union[int, str, bool]]> = attachment meta data
        :base_url: <str> = base url for attachment download

    Returns:
        AttachmentNode instance for use in archiving attachments for a page
    """
    def __init__(self, meta_data: dict[str, int | str | bool],
                 base_url: str):
        super().__init__(meta_data)
        self.download_url: str = f"{base_url}/{self.id_}"
        self.page_url: str = ""  # known after the download, see set_page_url
        # The name is a title that users can change. BookStack keeps the extension of
        # the uploaded file separately, without a dot. It is empty if there was none.
        extension = f".{meta_data['extension']}" if meta_data['extension'] else ""
        self.name = _get_file_name(self.id_, meta_data['name'], extension)
        log.debug("Attachment node has generated url: %s", self.download_url)
        self._relative_path_prefix = f"{_ATTACHMENT_DIR_NAME}"

    def set_page_url(self, asset_data: dict) -> None:
        """Take the link that pages use from a download response's links.html.

        The listing doesn't include it. Don't build it from base_url: BookStack uses
        its own APP_URL, which can differ from the configured host.
        """
        html_str = (asset_data.get('links') or {}).get('html') or ""
        link = BeautifulSoup(html_str, "html.parser").find("a", href=True)
        self.page_url = link["href"] if link else ""


class AssetArchiver:
    """
    AssetArchiver handles image and attachment exports for a page.

    Args:
        :urls: <dict[str, str]> = api urls for images and attachments
        :http_client: <HttpHelper> = http helper functions with config from user inputs

    Returns:
        AssetArchiver instance for use in archiving images and attachments for a page
    """
    def __init__(self, urls: dict[str, str], http_client: HttpHelper):
        self.api_urls = urls
        self._asset_map = {
            'images': self._create_image_map,
            'attachments': self._create_attachment_map
        }
        self.http_client = http_client

    def get_asset_nodes(self, asset_type: str) -> dict[int, list[ImageNode | AttachmentNode]]:
        """Get image or attachment helpers for a page (paginated to cover all assets)."""
        asset_json = self.http_client.http_get_all(self.api_urls[asset_type])
        return self._asset_map[asset_type](asset_json)

    def get_asset_bytes(self, asset_type: str,
            node: ImageNode | AttachmentNode) -> bytes:
        """Get raw asset bytes for one node.

        Images are fetched via their public /uploads/... URL first, falling back
        to the authenticated image-data API only on a login/HTML response (see
        _get_image_bytes); attachments use their base64-JSON API route, which also
        gives the node its page_url.
        """
        match asset_type:
            case "images":
                return self._get_image_bytes(node)
            case "attachments":
                return self._get_attachment_bytes(node)
            case _:
                raise ValueError(f"unsupported asset type: {asset_type}")

    def _get_image_bytes(self, node: ImageNode) -> bytes:
        """Fetch image bytes: public web URL first, authenticated API as recovery.

        The public /uploads/... URL is served directly by the web tier for public
        images (STORAGE_IMAGE_TYPE local or s3) — fast, and the only route that
        reaches an image stranded in the non-current storage dir on a migrated
        instance. A SECURE image (local_secure / local_secure_restricted) instead
        302-redirects that URL to /login and returns login HTML;
        _validate_image_response catches that (AssetDecodeError) and we recover the
        real bytes from the authenticated image-data API (GET .../{id}/data,
        BookStack v25.11+).

        The API fallback fires ONLY on that login/HTML signal, never on a public-URL
        HTTPError/RetryError: a missing image (404) or a transient public-URL 5xx must
        fail cleanly to a skipped asset (-> PARTIAL), not detour into /data and its
        retry ladder. Secure images always surface as login HTML, so narrowing the
        trigger loses no coverage. On a pre-v25.11 instance the /data recovery 404s
        -> propagates -> PARTIAL (secure images are unfetchable there by any route).
        """
        try:
            return self._validate_image_response(
                self.http_client.http_get_request(node.download_url))
        except AssetDecodeError:
            api_url = f"{self.api_urls['images']}/{node.id_}/data"
            return self._validate_image_response(
                self.http_client.http_get_request(api_url))

    @staticmethod
    def _validate_image_response(response: Response) -> bytes:
        """Return image bytes, or raise AssetDecodeError on login/HTML corruption.

        Deny-list, NOT an image-magic allowlist: BookStack's accepted gallery
        formats (jpeg/png/gif/webp/avif) change over time, so an allowlist would
        flag healthy new formats. Reject only the specific #145 corruption — a
        login page / HTML served instead of image bytes:
          (a) body starts with <!doctype or <html (no image format starts '<');
          (b) the request was redirected (response.history) to a URL whose path
              ends /login — parsed via urlparse because BookStack redirects to
              /login?intended=... and a naive endswith('/login') would miss it.
        Content-Type is deliberately NOT a trigger: a proxy/CDN can mislabel
        correct image bytes as text/html. Runs on both API and public-URL paths.
        """
        content = response.content
        # Strip a leading UTF-8 BOM before the marker check: bytes.lstrip() removes
        # ASCII whitespace but not the BOM (\xef\xbb\xbf), and this HTML-body rule is
        # now the primary signal that a secure image redirected to a login page.
        head = content.removeprefix(b"\xef\xbb\xbf").lstrip()
        if head[:9].lower().startswith((b"<!doctype", b"<html")):
            raise AssetDecodeError(
                "image response body is HTML (login page/error), not image bytes")
        if response.history and urlparse(response.url).path.endswith("/login"):
            raise AssetDecodeError(
                "image request was redirected to a login page, not image bytes")
        return content

    def _get_attachment_bytes(self, node: AttachmentNode) -> bytes:
        """Download an attachment. The response holds the whole file, so keep its link
        here instead of requesting it again when links are rewritten."""
        payload, content = self._decode_attachment_response(
            self.http_client.http_get_request(node.download_url))
        node.set_page_url(payload)
        return content

    @staticmethod
    def _decode_attachment_response(response: Response) -> tuple[dict, bytes]:
        """Validate-then-decode the attachment payload ({'content': <base64 str>}).

        requests raises a ValueError subclass on a non-JSON body; b64decode
        raises binascii.Error on bad padding. Both, plus a missing/mistyped
        'content' field, become AssetDecodeError so one malformed attachment is
        skipped (-> failed_assets -> PARTIAL) instead of aborting the export.
        """
        try:
            payload = response.json()
        except ValueError as exc:
            raise AssetDecodeError(f"attachment response is not JSON: {exc}") from exc
        content = payload.get('content') if isinstance(payload, dict) else None
        if not isinstance(content, str):
            raise AssetDecodeError(
                "attachment response has no base64 string 'content' field")
        try:
            return payload, base64.b64decode(content.encode())
        except binascii.Error as exc:
            raise AssetDecodeError(
                f"attachment 'content' is not valid base64: {exc}") from exc

    def update_asset_links(self, page_name: str, page_data: bytes,
            asset_nodes: list[ImageNode | AttachmentNode]) -> bytes:
        """Update markdown links in page data using literal URL replacement."""
        url_map = self._build_url_map(page_name, asset_nodes)
        # Pages usually show a scaled copy of an image, so map those URLs as well.
        for url, local_path in list(url_map.items()):
            directory, _, file_name = url.rpartition("/")
            scaled = f"{re.escape(directory)}{_SCALED_RE.pattern}{re.escape(file_name)}"
            for match in re.findall(scaled.encode(), page_data):
                url_map[match.decode()] = local_path
        return self._apply_url_substitutions(page_data, url_map)

    def update_asset_links_html(self, page_name: str, page_data: bytes,
            asset_nodes: list[ImageNode | AttachmentNode]) -> bytes:
        """Update HTML links in page data using bs4 URL discovery + literal replacement.

        Caller must guard on modify_links before invoking this method.
        """
        if not asset_nodes:
            return page_data
        url_map = self._build_url_map(page_name, asset_nodes)
        # Parse to find which URLs the page links to or embeds. Do NOT remove this filter:
        # without it, a URL that only appears as text, such as in <code>, would be replaced
        # too. A URL found here is still replaced everywhere on the page, including in text.
        soup = BeautifulSoup(page_data, "html.parser",
                             parse_only=SoupStrainer(list(_URL_ATTRIBUTES)))
        matched_urls: dict[str, str] = {}

        # Anchor-wrapped images: three-branch src resolution + parent href.
        for img in soup.find_all("img", src=True):
            src = img["src"]
            # Compute parent anchor once; shared by branch 1 (base64 reuse) and
            # the href-localization pass below.
            parent = img.parent
            href = parent.get("href", "") if parent and parent.name == "a" else ""
            if src.startswith("data:"):
                # Branch 1: base64 inline. If the wrapping anchor's href is a downloaded
                # asset, slim the blob by reusing that file (BookStack click-to-zoom:
                # the inline img IS the anchor's image). Bare base64 left inline.
                if href in url_map:
                    matched_urls[src] = url_map[href]
            elif src in url_map:
                # Branch 2: src is already the canonical URL — direct hit.
                matched_urls[src] = url_map[src]
            else:
                # Branch 3: src carries a scaled segment (e.g. /scaled-1680-/).
                # Strip it to recover the canonical URL and retry the lookup.
                # We never construct a scaled URL — constructing a key could
                # silently mis-match; stripping can only fail to match, never corrupt.
                canonical = _SCALED_RE.sub('/', src)
                if canonical in url_map:
                    matched_urls[src] = url_map[canonical]
            if href in url_map:
                matched_urls[href] = url_map[href]
        # Catch-all for attachments and any anchor-wrapped image hrefs not captured above.
        # Dict assignment is idempotent for URLs already seen in the image loop.
        for tag in soup.find_all(list(_URL_ATTRIBUTES)):
            # Leave out a fragment such as #page=3, so that it stays on the rewritten link.
            url = tag.get(_URL_ATTRIBUTES[tag.name], "").partition("#")[0]
            if url in url_map:
                matched_urls[url] = url_map[url]
        return self._apply_url_substitutions(page_data, matched_urls)

    @staticmethod
    def _build_url_map(page_name: str,
            asset_nodes: list[ImageNode | AttachmentNode]) -> dict[str, str]:
        """Build a {remote_url: local_relative_path} map for all asset nodes.

        Paths are percent-encoded, because a link can't contain characters such as
        spaces. Leaves out nodes without a page_url: an empty key would match between
        every byte of the page."""
        url_map = {}
        for node in asset_nodes:
            if not node.page_url:
                continue
            local_path = quote(node.get_relative_path(page_name))
            url_map[node.page_url] = local_path
            if isinstance(node, AttachmentNode):
                # BookStack adds this to embed a file or open it in the browser.
                url_map[f"{node.page_url}?open=true"] = local_path
        return url_map

    @staticmethod
    def _apply_url_substitutions(page_data: bytes, url_map: dict[str, str]) -> bytes:
        """Apply literal substitutions for each URL in url_map.

        Replace longest URLs first to avoid prefix-corruption. Attachment URLs
        use sequential IDs (`.../attachments/6`, `.../attachments/60`), so a
        shorter URL CAN be a prefix of a longer one when both attachments
        appear on the same page. Without sort:

          page:    "[a](.../attachments/6) [b](.../attachments/60)"
          replace .../attachments/6  first -> "[a](local/a.dat) [b](local/a.dat0)"
                                                                            ^^^
                                                  orphaned "0" from ID 60 — corruption

        With longest-first sort:

          replace .../attachments/60 first -> "[a](.../attachments/6) [b](local/b.dat)"
          replace .../attachments/6  next  -> "[a](local/a.dat) [b](local/b.dat)"  ✓

        Same risk applies to image filenames that share prefixes
        (`foo.png` vs `foo.png.thumb`), though BookStack's standard image
        URLs don't exhibit this. `sorted(dict, key=len, reverse=True)`
        iterates the dict's keys in descending length order.

        Sorting can't help when the longer URL isn't in the map, because its asset
        was skipped. So a URL followed by another digit is never replaced: it is a
        different asset's URL.

        Logs debug when a URL has zero matches in page_data (silent-miss surface).
        """
        for url in sorted(url_map, key=len, reverse=True):
            if not url:
                # bytes.replace(b"", local_path) inserts the replacement between
                # every byte of the page, silently destroying the whole document.
                # Redundant while every url_map producer filters empties (it does),
                # but kept as cheap defense against a future key that bypasses them.
                continue
            url_bytes = url.encode()
            local_path_bytes = url_map[url].encode()
            # isEnabledFor short-circuits the `not in` scan when debug is off,
            # avoiding a redundant O(n) pass before replace() runs.
            if log.isEnabledFor(logging.DEBUG) and url_bytes not in page_data:
                log.debug("URL has zero matches in page data (no substitution made): %s", url)
            head, *rest = page_data.split(url_bytes)
            page_data = head + b"".join(
                (url_bytes if part[:1].isdigit() else local_path_bytes) + part
                for part in rest)
        return page_data

    @staticmethod
    def _group_by_page(nodes: list[ImageNode | AttachmentNode]
                       ) -> dict[int, list[ImageNode | AttachmentNode]]:
        grouped: dict[int, list] = {}
        for node in nodes:
            grouped.setdefault(node.page_id, []).append(node)
        return grouped

    @classmethod
    def _create_image_map(cls, json_data) -> dict[int, list[ImageNode]]:
        return cls._group_by_page([ImageNode(meta) for meta in json_data])

    def _create_attachment_map(self, json_data) -> dict[int, list[AttachmentNode]]:
        nodes = [AttachmentNode(meta, self.api_urls['attachments'])
                 for meta in json_data if not meta['external']]
        return self._group_by_page(nodes)
