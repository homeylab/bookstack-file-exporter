# pylint: disable=missing-class-docstring,missing-function-docstring
"""A request that never gets an HTTP response loses only what it was fetching.

The HTTP client is the only fake here: the archives are real and read back.
"""
import tarfile
from unittest.mock import MagicMock

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ConnectTimeout, HTTPError, InvalidURL, MissingSchema, ReadTimeout

from bookstack_file_exporter.archiver.node_archiver import BookArchiver, PageArchiver
from tests.fixtures.mock_config import make_mock_config

_IMAGE_LIST = "https://wiki.test.example/api/image-gallery"
_ATTACHMENT_LIST = "https://wiki.test.example/api/attachments"
_GOOD_IMAGE = "https://wiki.test.example/uploads/good.png"
_BAD_IMAGE = "https://cdn.test.example/uploads/bad.png"
_ATTACHMENT = f"{_ATTACHMENT_LIST}/30"
_MARKDOWN = "https://wiki.test.example/api/pages/7/export/markdown"
_HTML = "https://wiki.test.example/api/pages/7/export/html"
_BOOK_MARKDOWN = "https://wiki.test.example/api/books/1/export/markdown"

_LISTINGS = {
    _IMAGE_LIST: [
        {"id": 10, "uploaded_to": 7, "url": _BAD_IMAGE},
        {"id": 11, "uploaded_to": 7, "url": _GOOD_IMAGE},
    ],
    _ATTACHMENT_LIST: [
        {"id": 30, "uploaded_to": 7, "name": "notes.txt", "external": False},
    ],
}

_ERRORS = [
    pytest.param(RequestsConnectionError("connection refused"), id="connection-error"),
    pytest.param(ConnectTimeout("connect timed out"), id="connect-timeout"),
    pytest.param(ReadTimeout("read timed out"), id="read-timeout"),
    pytest.param(InvalidURL("no host supplied"), id="invalid-url"),
    pytest.param(MissingSchema("no scheme supplied"), id="missing-scheme"),
]


def _http_client(failing_url, error):
    """Client that serves the wiki above, except that failing_url raises error."""
    def _get(url):
        if url == failing_url:
            raise error
        response = MagicMock(content=b"content of " + url.encode(), history=[], url=url)
        response.json.return_value = {"content": "bm90ZXM="}  # base64 of b"notes"
        return response

    def _get_all(url):
        if url == failing_url:
            raise error
        return _LISTINGS[url]

    client = MagicMock()
    client.http_get_request.side_effect = _get
    client.http_get_all.side_effect = _get_all
    return client


def _archive(archiver, nodes):
    """Run the export and return {path inside the archive: bytes}."""
    archiver.archive(nodes)
    archiver.finalize_archive()
    with tarfile.open(archiver.archive_file) as tar:
        return {m.name.removeprefix("bkp/"): tar.extractfile(m).read()
                for m in tar.getmembers()}


@pytest.fixture(name="export_page")
def _export_page(tmp_path, build_node):
    """Export one page, with images and attachments, while failing_url is unreachable."""
    def _export(failing_url, error, **config):
        archiver = PageArchiver(
            str(tmp_path / "bkp"),
            make_mock_config(export_images=True, export_attachments=True, **config),
            _http_client(failing_url, error))
        book = build_node(id=1, name="book", slug="book")
        page = build_node(id=7, name="page", slug="page", parent=book)
        return archiver, _archive(archiver, {7: page})
    return _export


@pytest.mark.parametrize("error", _ERRORS)
class TestUnreachableRequest:
    @pytest.mark.parametrize("export_workers", [1, 2])
    def test_image_skips_only_that_image(self, export_page, error, export_workers):
        archiver, files = export_page(_BAD_IMAGE, error, export_workers=export_workers)

        assert set(files) == {
            "book/page.md", "book/images/page/good.png", "book/attachments/page/notes.txt"}
        assert archiver.failed_asset_downloads == ["images/page/bad.png"]
        assert not archiver.failed_node_exports
        assert archiver.archive_file.endswith("_partial.tgz")

    def test_attachment_skips_only_that_attachment(self, export_page, error):
        archiver, files = export_page(_ATTACHMENT, error)

        assert set(files) == {
            "book/page.md", "book/images/page/good.png", "book/images/page/bad.png"}
        assert archiver.failed_asset_downloads == ["attachments/page/notes.txt"]
        assert not archiver.failed_node_exports

    def test_book_level_image_keeps_the_book(self, tmp_path, build_node, error):
        config = make_mock_config(export_images=True)
        archiver = BookArchiver(
            str(tmp_path / "bkp"), config.urls, ["markdown"],
            _http_client(_BAD_IMAGE, error), export_meta=False,
            asset_config=config.user_inputs.assets)
        book = build_node(id=1, name="book", slug="book",
                          contents=[{"id": 7, "type": "page", "name": "page", "slug": "page"}])

        files = _archive(archiver, {1: book})

        assert f"content of {_BOOK_MARKDOWN}".encode() in files.values()
        assert archiver.failed_asset_downloads == ["images/page/bad.png"]
        assert not archiver.failed_node_exports

    def test_image_listing_keeps_page_and_attachments(self, export_page, error):
        archiver, files = export_page(_IMAGE_LIST, error)

        assert set(files) == {"book/page.md", "book/attachments/page/notes.txt"}
        assert archiver.failed_asset_downloads == ["images (listing failed)"]

    def test_attachment_listing_keeps_page_and_images(self, export_page, error):
        archiver, files = export_page(_ATTACHMENT_LIST, error)

        assert set(files) == {
            "book/page.md", "book/images/page/good.png", "book/images/page/bad.png"}
        assert archiver.failed_asset_downloads == ["attachments (listing failed)"]

    def test_page_format_skips_only_that_format(self, export_page, error):
        archiver, files = export_page(_MARKDOWN, error, formats=["markdown", "html"])

        assert files["book/page.html"] == f"content of {_HTML}".encode()
        assert "book/page.md" not in files
        assert archiver.failed_node_exports == ["book/page.md"]
        assert not archiver.failed_asset_downloads


_IMAGE_DETAIL = f"{_IMAGE_LIST}/11"
_WIKI_ATTACHMENT = "https://wiki.test.example/attachments"


def _linked_client(failing_urls, error):
    """One image (11) and two attachments (6 and 60) that the page links to."""
    attachment = {"uploaded_to": 7, "external": False}
    listings = {
        _IMAGE_LIST: [{"id": 11, "uploaded_to": 7, "url": _GOOD_IMAGE}],
        _ATTACHMENT_LIST: [{"id": 6, "name": "six.txt", **attachment},
                           {"id": 60, "name": "sixty.txt", **attachment}],
    }
    details = {_IMAGE_DETAIL: {"content": {"markdown": f"![a]({_GOOD_IMAGE})"}}}
    for id_ in (6, 60):
        link = f"{_WIKI_ATTACHMENT}/{id_}"
        details[f"{_ATTACHMENT_LIST}/{id_}"] = {
            "content": "bm90ZXM=",
            "links": {"markdown": f"[a]({link})", "html": f'<a href="{link}">a</a>'}}
    pages = {
        _MARKDOWN: f"![i]({_GOOD_IMAGE}) [s]({_WIKI_ATTACHMENT}/6) [t]({_WIKI_ATTACHMENT}/60)",
        _HTML: f'<a href="{_WIKI_ATTACHMENT}/6">s</a> <a href="{_WIKI_ATTACHMENT}/60">t</a>',
    }
    requested = []

    def _get(url):
        # An attachment's download and its link lookup share one url: only the
        # second and later requests are lookups.
        requested.append(url)
        if url in failing_urls and (url == _IMAGE_DETAIL or requested.count(url) > 1):
            raise error
        response = MagicMock(content=pages.get(url, "bytes").encode(), history=[], url=url)
        response.json.return_value = details.get(url)
        return response

    client = MagicMock()
    client.http_get_request.side_effect = _get
    client.http_get_all.side_effect = listings.__getitem__
    return client


@pytest.fixture(name="export_linked_page")
def _export_linked_page(tmp_path, build_node):
    def _export(failing_urls, error):
        archiver = PageArchiver(
            str(tmp_path / "bkp"),
            make_mock_config(export_images=True, export_attachments=True, modify_links=True,
                             formats=["markdown", "html"]),
            _linked_client(failing_urls, error))
        book = build_node(id=1, name="book", slug="book")
        page = build_node(id=7, name="page", slug="page", parent=book)
        return archiver, _archive(archiver, {7: page})
    return _export


class TestUnreachableLinkLookup:
    """modify_links asks BookStack for each asset's links after downloading it."""

    @pytest.mark.parametrize("error", [*_ERRORS, pytest.param(HTTPError("500"), id="http-error")])
    def test_image_lookup_keeps_page_and_original_link(self, export_linked_page, error):
        archiver, files = export_linked_page({_IMAGE_DETAIL}, error)

        assert files["book/page.md"].decode() == (
            f"![i]({_GOOD_IMAGE}) [s](attachments/page/six.txt) [t](attachments/page/sixty.txt)")
        assert "book/page.html" in files
        assert "book/images/page/good.png" in files
        assert archiver.failed_asset_downloads == ["images/page/good.png (link not rewritten)"]
        assert not archiver.failed_node_exports
        assert archiver.archive_file.endswith("_partial.tgz")

    def test_attachment_lookup_keeps_original_link_in_every_format(self, export_linked_page):
        """Link 60 starts with link 6, so rewriting 6 must not change it. The failure
        happens in both formats but is recorded once."""
        archiver, files = export_linked_page(
            {f"{_ATTACHMENT_LIST}/60"}, ReadTimeout("read timed out"))

        assert files["book/page.md"].decode() == (
            f"![i](images/page/good.png) [s](attachments/page/six.txt) "
            f"[t]({_WIKI_ATTACHMENT}/60)")
        assert files["book/page.html"].decode() == (
            f'<a href="attachments/page/six.txt">s</a> <a href="{_WIKI_ATTACHMENT}/60">t</a>')
        assert archiver.failed_asset_downloads == [
            "attachments/page/sixty.txt (link not rewritten)"]
        assert not archiver.failed_node_exports


def _export_failing_request(archive_dir, build_node, fail_at=None):
    """Export one page, failing request number fail_at.

    Returns the requested urls in order and the files in the archive."""
    client = _linked_client(set(), None)
    requested = []

    def _count(real_request):
        def _request(*args, **kwargs):
            requested.append(args[0] if args else kwargs["url"])
            if len(requested) - 1 == fail_at:
                raise RequestsConnectionError("connection refused")
            return real_request(*args, **kwargs)
        return _request

    for name in ("http_get_request", "http_get_all"):
        method = getattr(client, name)
        method.side_effect = _count(method.side_effect)
    archiver = PageArchiver(
        str(archive_dir / "bkp"),
        make_mock_config(export_images=True, export_attachments=True, modify_links=True,
                         formats=["markdown", "html"]),
        client)
    book = build_node(id=1, name="book", slug="book")
    page = build_node(id=7, name="page", slug="page", parent=book)
    files = _archive(archiver, {7: page})
    return requested, files


def test_page_survives_any_single_failed_request(tmp_path, build_node):
    """Fails each request of an export in turn, so a request added later without
    error handling is caught without having to name it here."""
    page_files = {_MARKDOWN: "book/page.md", _HTML: "book/page.html"}
    (tmp_path / "clean").mkdir()
    urls, files = _export_failing_request(tmp_path / "clean", build_node)
    assert set(page_files.values()) <= set(files)
    # both listings, a download per asset, a link lookup and both page formats
    assert {_IMAGE_LIST, _ATTACHMENT_LIST, _GOOD_IMAGE, _IMAGE_DETAIL,
            f"{_ATTACHMENT_LIST}/6", _MARKDOWN, _HTML} <= set(urls)

    lost = {}
    for index, url in enumerate(urls):
        (tmp_path / str(index)).mkdir()
        _, files = _export_failing_request(tmp_path / str(index), build_node, fail_at=index)
        # a failed page export may only lose its own format
        expected = {name for page, name in page_files.items() if page != url}
        if expected - set(files):
            lost[f"request {index}: {url}"] = expected - set(files)

    assert not lost
