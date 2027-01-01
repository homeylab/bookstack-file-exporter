# pylint: disable=missing-class-docstring,missing-function-docstring
"""How exported images and attachments are named, and that links to them work."""
import base64
import re
import tarfile
from unittest.mock import MagicMock
from urllib.parse import unquote

import pytest
from bs4 import BeautifulSoup

from bookstack_file_exporter.archiver.asset_archiver import AttachmentNode, ImageNode
from bookstack_file_exporter.archiver.node_archiver import PageArchiver
from tests.fixtures.mock_config import make_mock_config

_WIKI = "https://wiki.test.example"


def _attachment_name(name, extension, id_=60):
    return AttachmentNode({"id": id_, "uploaded_to": 7, "name": name, "extension": extension},
                          f"{_WIKI}/api/attachments").name


def _image_name(url_path, id_=12):
    return ImageNode({"id": id_, "uploaded_to": 7, "url": f"{_WIKI}{url_path}"}).name


class TestAttachmentName:
    @pytest.mark.parametrize("name, extension, expected", [
        ("report.pdf", "pdf", "60-report.pdf"),
        ("backup.tar.gz", "gz", "60-backup.tar.gz"),
        ("README", "", "60-README"),
        (".env", "env", "60-.env"),
        ("C++ guide (final).pdf", "pdf", "60-C++ guide (final).pdf"),
        ("报告.pdf", "pdf", "60-报告.pdf"),
    ])
    def test_id_goes_before_the_name(self, name, extension, expected):
        assert _attachment_name(name, extension) == expected

    @pytest.mark.parametrize("name, extension, expected", [
        ("Quarterly report", "pdf", "60-Quarterly report.pdf"),
        ("v1.2 notes", "pdf", "60-v1.2 notes.pdf"),
        ("notes.docx", "pdf", "60-notes.docx.pdf"),
        ("Scan.PDF", "pdf", "60-Scan.PDF"),
        ("scan.pdf", "PDF", "60-scan.pdf"),
    ])
    def test_extension_is_added_only_when_missing(self, name, extension, expected):
        assert _attachment_name(name, extension) == expected

    @pytest.mark.parametrize("name, expected", [
        ("../../up.txt", "60-..-..-up.txt"),
        ("..\\up.txt", "60-..-up.txt"),
        ('a:b*c?d"e<f>g|h.txt', "60-a-b-c-d-e-f-g-h.txt"),
        ("line\nbreak\x00\x7f\x85.txt", "60-line-break---.txt"),
    ])
    def test_characters_not_allowed_in_file_names_are_replaced(self, name, expected):
        assert _attachment_name(name, "txt") == expected

    @pytest.mark.parametrize("name, extension, expected", [
        # 3 bytes for "60-" and 4 for ".pdf" leave 248
        ("a" * 251 + ".pdf", "pdf", "60-" + "a" * 248 + ".pdf"),
        # 3 bytes each: 82 characters are 246 bytes, and another would not fit
        ("报" * 200, "pdf", "60-" + "报" * 82 + ".pdf"),
        ("a" * 248 + ".pdf", "pdf", "60-" + "a" * 248 + ".pdf"),
        ("v1. " + "a" * 251, "", "60-v1. " + "a" * 248),
    ])
    def test_long_name_is_cut_before_the_extension(self, name, extension, expected):
        assert _attachment_name(name, extension) == expected


class TestImageName:
    def test_id_goes_before_the_last_part_of_the_url(self):
        assert _image_name("/uploads/images/gallery/2026-01/photo.png") == "12-photo.png"

    def test_long_name_is_cut_before_the_extension(self):
        assert _image_name(f"/uploads/{'a' * 251}.png") == "12-" + "a" * 248 + ".png"


_IMAGES = {
    1: "/uploads/images/gallery/2026-01/a.png",
    2: "/uploads/images/gallery/2026-02/a.png",
    3: "/uploads/images/drawio/2026-02/a.png",
}
_ATTACHMENTS = {
    6: ("report.pdf", "pdf"),
    60: ("report.pdf", "pdf"),
    61: ("REPORT.pdf", "pdf"),
    62: ("../../up.txt", "txt"),
    63: ("50% of #1? (my notes) 'x' & y.txt", "txt"),
    64: ("报" * 200, "pdf"),
}


def _wiki_client():
    """A page that shows a scaled image and links to every asset. The content of each
    asset names it."""
    image_urls = {id_: _WIKI + path for id_, path in _IMAGES.items()}
    links = {id_: f"{_WIKI}/attachments/{id_}" for id_ in _ATTACHMENTS}
    scaled = image_urls[1].replace("/a.png", "/scaled-1680-/a.png")
    targets = [*image_urls.values(), *links.values()]
    content = {url: f"image {id_}" for id_, url in image_urls.items()}
    content |= {
        f"{_WIKI}/api/pages/7/export/markdown":
            f"![x]({scaled})" + "".join(f"[x]({url})" for url in targets),
        f"{_WIKI}/api/pages/7/export/html":
            f'<img src="{scaled}">' + "".join(f'<a href="{url}">x</a>' for url in targets),
    }
    downloads = {f"{_WIKI}/api/attachments/{id_}": {
        "content": base64.b64encode(f"attachment {id_}".encode()).decode(),
        "links": {"html": f'<a href="{link}">x</a>'}} for id_, link in links.items()}
    listings = {
        f"{_WIKI}/api/image-gallery": [
            {"id": id_, "uploaded_to": 7, "url": url} for id_, url in image_urls.items()],
        f"{_WIKI}/api/attachments": [
            {"id": id_, "uploaded_to": 7, "name": name, "extension": extension, "external": False}
            for id_, (name, extension) in _ATTACHMENTS.items()],
    }

    def _get(url):
        response = MagicMock(content=content.get(url, "").encode(), history=[], url=url)
        response.json.return_value = downloads.get(url)
        return response

    return MagicMock(http_get_request=_get, http_get_all=listings.__getitem__)


def test_every_asset_is_extracted_and_every_link_opens_it(tmp_path, build_node):
    archiver = PageArchiver(
        str(tmp_path / "bkp"),
        make_mock_config(export_images=True, export_attachments=True, modify_links=True,
                         formats=["markdown", "html"]),
        _wiki_client())
    book = build_node(id=1, name="book", slug="book")
    archiver.archive({7: build_node(id=7, name="page", slug="page", parent=book)})
    archiver.finalize_archive()
    with tarfile.open(archiver.archive_file) as tar:
        tar.extractall(tmp_path / "out", filter="data")

    [page] = (tmp_path / "out").rglob("page.md")
    folder = page.parent
    # a markdown link can't contain spaces or, unless they are balanced, brackets
    markdown_links = re.findall(r"\[x\]\(([^\s()]+)\)", page.read_text())
    html = BeautifulSoup((folder / "page.html").read_bytes(), "html.parser")
    html_links = [html.img["src"], *(a["href"] for a in html.find_all("a"))]
    expected = ["image 1", "image 1", "image 2", "image 3"]
    expected += [f"attachment {id_}" for id_ in _ATTACHMENTS]
    for links in (markdown_links, html_links):
        # a browser cuts the path at "?" or "#" before decoding it
        paths = [folder / unquote(re.split("[?#]", link)[0]) for link in links]
        assert [path.read_text() for path in paths] == expected
    assert len(list((folder / "images" / "page").iterdir())) == len(_IMAGES)
    assert len(list((folder / "attachments" / "page").iterdir())) == len(_ATTACHMENTS)
