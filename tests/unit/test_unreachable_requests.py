# pylint: disable=missing-class-docstring,missing-function-docstring
"""A request that never gets an HTTP response loses only what it was fetching.

The HTTP client is the only fake here: the archives are real and read back.
"""
import tarfile
from unittest.mock import MagicMock

import pytest
from requests.exceptions import ConnectionError as RequestsConnectionError
from requests.exceptions import ConnectTimeout, InvalidURL, MissingSchema, ReadTimeout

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
