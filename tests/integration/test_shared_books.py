"""A book on several shelves is saved in full under each of them.

Runs the whole exporter against a fake BookStack and reads the archive it writes.
"""
# pylint: disable=missing-function-docstring,redefined-outer-name
import base64
import re
import tarfile
from argparse import Namespace
from collections import Counter
from posixpath import dirname, join

import pytest
import responses

from bookstack_file_exporter import run
from bookstack_file_exporter.config_helper.config_helper import ConfigNode
from bookstack_file_exporter.notify.models import ExportStatus, NotifyResult

_HOST = "https://wiki.test.example"
_IMAGE_URL = f"{_HOST}/uploads/images/gallery/2027-01/pic.png"
_ATTACHMENT_URL = f"{_HOST}/attachments/6"

_MARKDOWN = f"![pic]({_IMAGE_URL}) [report]({_ATTACHMENT_URL})"
_HTML = f'<img src="{_IMAGE_URL}"><a href="{_ATTACHMENT_URL}">report</a>'
_REWRITTEN = {
    "md": "![pic](images/setup/5-pic.png) [report](attachments/setup/6-report.pdf)",
    "html": '<img src="images/setup/5-pic.png">'
            '<a href="attachments/setup/6-report.pdf">report</a>',
}

# Everything one copy of the shared book holds at each level, relative to the book
_SHARED_BOOK_FILES = {
    "pages": {
        "intro.md", "intro.html", "intro_meta.json",
        "guide/setup.md", "guide/setup.html", "guide/setup_meta.json",
        "guide/images/setup/5-pic.png", "guide/attachments/setup/6-report.pdf",
    },
    "chapters": {
        "guide/guide.md", "guide/guide.html", "guide/guide_meta.json",
        "guide/images/setup/5-pic.png", "guide/attachments/setup/6-report.pdf",
    },
    "books": {
        "shared.md", "shared.html", "shared_meta.json",
        "images/setup/5-pic.png", "attachments/setup/6-report.pdf",
    },
}


def _named(id_, name, **fields):
    return {"id": id_, "name": name, "slug": name, **fields}


def _add_list(path, items):
    responses.get(f"{_HOST}/api/{path}", json={"data": items, "total": len(items)})


def _add_node(path, node, body=None):
    responses.get(f"{_HOST}/api/{path}/{node['id']}", json=node)
    for export_format, text in (body or {}).items():
        responses.get(f"{_HOST}/api/{path}/{node['id']}/export/{export_format}", body=text)


def _small_book(id_, name):
    """A book with one page in one chapter, as (book, chapter, page)."""
    page = _named(id_ + 30, f"{name}-page")
    chapter = _named(id_ + 40, f"{name}-chapter", type="chapter", pages=[page])
    return _named(id_, name, contents=[chapter]), chapter, page


@pytest.fixture
def bookstack():
    """Book `shared` is on shelves `alpha` and `beta`, `single` only on `beta`, and
    `loose` on none."""
    linked = {"markdown": _MARKDOWN, "html": _HTML}
    plain = {"markdown": "text", "html": "<p>text</p>"}
    setup, intro = _named(21, "setup"), _named(20, "intro", type="page")
    guide = _named(30, "guide", type="chapter", pages=[setup])
    shared = _named(10, "shared", contents=[intro, guide])
    others = [_small_book(11, "single"), _small_book(12, "loose")]

    with responses.mock:
        shelves = [
            _named(1, "alpha", books=[_named(10, "shared")]),
            _named(2, "beta", books=[_named(10, "shared"), _named(11, "single")]),
        ]
        _add_list("shelves", shelves)
        _add_list("books", [shared, *(book for book, _, _ in others)])
        _add_list("image-gallery", [{"id": 5, "uploaded_to": 21, "url": _IMAGE_URL}])
        _add_list("attachments", [{"id": 6, "uploaded_to": 21, "name": "report",
                                   "extension": "pdf", "external": False}])
        for shelf in shelves:
            _add_node("shelves", shelf)
        _add_node("books", shared, linked)
        _add_node("chapters", guide, linked)
        _add_node("pages", setup, linked)
        _add_node("pages", intro, plain)
        for book, chapter, page in others:
            _add_node("books", book, plain)
            _add_node("chapters", chapter, plain)
            _add_node("pages", page, plain)
        responses.get(_IMAGE_URL, body=b"image bytes")
        responses.get(f"{_HOST}/api/attachments/6", json={
            "content": base64.b64encode(b"attachment bytes").decode(),
            "links": {"html": f'<a href="{_ATTACHMENT_URL}">report</a>'}})
        yield


def _run(tmp_path, level, extra_config="") -> NotifyResult:
    config_file = tmp_path / "config.yml"
    config_file.write_text(
        f"host: {_HOST}\n"
        "credentials: {token_id: x, token_secret: y}\n"
        "formats: [markdown, html]\n"
        f"export_level: {level}\n"
        f"output_path: {tmp_path / 'out'}\n"
        "assets: {export_images: true, export_attachments: true,"
        " modify_links: true, export_meta: true}\n" + extra_config, encoding="utf-8")
    return run.exporter(ConfigNode(Namespace(config_file=str(config_file), output_dir="")))


def _export(tmp_path, level, extra_config="") -> dict[str, bytes]:
    """Run an export and return {path inside the archive's root folder: content}."""
    result = _run(tmp_path, level, extra_config)
    assert result.status is ExportStatus.SUCCESS
    with tarfile.open(result.local) as tar:
        members = tar.getmembers()
        assert all(member.isreg() for member in members)
        files = {member.name.partition("/")[2]: tar.extractfile(member).read()
                 for member in members}
    assert len(files) == len(members), "two files were saved to the same path"
    return files


def _under(files, folder) -> dict[str, bytes]:
    return {path.removeprefix(folder): data
            for path, data in files.items() if path.startswith(folder)}


@pytest.mark.integration
@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize("level", ["pages", "chapters", "books"])
@pytest.mark.usefixtures("bookstack")
def test_shared_book_is_complete_under_every_shelf(tmp_path, level, workers):
    files = _export(tmp_path, level, f"export_workers: {workers}\n")

    alpha, beta = _under(files, "alpha/shared/"), _under(files, "beta/shared/")
    assert set(alpha) == _SHARED_BOOK_FILES[level]
    assert beta == alpha
    # Books on one shelf or none are saved once, in the same place as before
    assert {dirname(path).split("/")[0] for path in files if "single" in path} == {"beta"}
    assert {dirname(path).split("/")[0] for path in files if "loose" in path} == {"unassigned"}


@pytest.mark.integration
@pytest.mark.parametrize("level", ["pages", "chapters", "books"])
@pytest.mark.usefixtures("bookstack")
def test_links_open_the_right_file_in_every_copy(tmp_path, level):
    files = _export(tmp_path, level)

    linked = {path: data.decode() for path, data in files.items() if b"setup/5-pic.png" in data}
    assert Counter(path.split("/")[0] for path in linked) == {"alpha": 2, "beta": 2}
    for path, text in linked.items():
        assert text == _REWRITTEN[path.rpartition(".")[2]]
        image, attachment = re.findall(r"(?:images|attachments)/setup/[\w.-]+", text)
        assert files[join(dirname(path), image)] == b"image bytes"
        assert files[join(dirname(path), attachment)] == b"attachment bytes"


@pytest.mark.integration
@pytest.mark.parametrize("level", ["pages", "chapters", "books"])
@pytest.mark.usefixtures("bookstack")
def test_shared_book_needs_no_extra_requests(tmp_path, level):
    _export(tmp_path, level)

    requests = Counter(call.request.url for call in responses.calls)
    assert {url: count for url, count in requests.items() if count > 1} == {}


@pytest.mark.integration
@pytest.mark.usefixtures("bookstack")
def test_shelf_dropped_by_a_filter_gets_no_copy(tmp_path):
    files = _export(tmp_path, "pages", "filters: {shelves: {exclude: [beta]}}\n")

    assert {path.split("/")[0] for path in files} == {"alpha", "unassigned"}
    assert set(_under(files, "alpha/shared/")) == _SHARED_BOOK_FILES["pages"]


@pytest.mark.integration
@pytest.mark.parametrize("level,node_id", [("pages", 21), ("chapters", 30), ("books", 10)])
@pytest.mark.usefixtures("bookstack")
def test_failures_in_a_shared_book_are_counted_once(tmp_path, level, node_id):
    responses.replace(responses.GET, _IMAGE_URL, status=404)
    responses.replace(
        responses.GET, f"{_HOST}/api/{level}/{node_id}/export/html", status=404)

    result = _run(tmp_path, level)

    assert result.status is ExportStatus.PARTIAL
    assert len(result.failed_nodes) == 1
    assert len(result.failed_assets) == 1
