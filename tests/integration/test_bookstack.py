"""Exports the sample content from a real BookStack and checks the archive.

`task test:integration` starts that BookStack. scripts/local/bookstack_seed.py adds the content.
"""
# pylint: disable=missing-function-docstring,redefined-outer-name
import base64
import io
import os
import re
import subprocess
import sys
import tarfile
import zipfile
from posixpath import dirname, join, normpath
from urllib.parse import urlsplit

import pytest
import yaml

_URL = os.environ.get("TEST_BOOKSTACK_URL", "")
_TOKEN = "local-dev-only"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _URL, reason="needs a real BookStack: run `task test:integration`"),
]

_EXTENSIONS = (".md", ".html", ".pdf", ".txt", ".zip", "_meta.json")
_BOOK = "sample-shelf/sample-book"
_CHAPTER = f"{_BOOK}/sample-chapter"
_UNSHELVED_BOOK = "unassigned/book-on-no-shelf"
_IMAGE = "images/page-with-files/ID-pic.png"
_ATTACHMENT = "attachments/page-with-files/ID-notes.txt"

# For each level, the exported documents without their extensions, and the folder of their assets
_LEVELS = {
    "pages": ({f"{_BOOK}/html-page", f"{_CHAPTER}/page-with-files",
               f"{_UNSHELVED_BOOK}/unshelved-page"}, _CHAPTER),
    "chapters": ({f"{_CHAPTER}/sample-chapter"}, _CHAPTER),
    "books": ({f"{_BOOK}/sample-book", f"{_UNSHELVED_BOOK}/book-on-no-shelf"}, _BOOK),
}
# For each level, a text from the sample pages and the document it belongs in
_TEXTS = {
    "pages": {"Written in HTML": f"{_BOOK}/html-page",
              "Not on a shelf": f"{_UNSHELVED_BOOK}/unshelved-page"},
    "chapters": {"Page with files": f"{_CHAPTER}/sample-chapter"},
    "books": {"Written in HTML": f"{_BOOK}/sample-book",
              "Not on a shelf": f"{_UNSHELVED_BOOK}/book-on-no-shelf"},
}
# The document that contains the image and the attachment
_WITH_FILES = {
    "pages": f"{_CHAPTER}/page-with-files",
    "chapters": f"{_CHAPTER}/sample-chapter",
    "books": f"{_BOOK}/sample-book",
}

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@pytest.fixture(scope="module", autouse=True)
def only_this_computer():
    """Never run against somebody's real BookStack."""
    if urlsplit(_URL).hostname not in ("localhost", "127.0.0.1"):
        pytest.fail(f"TEST_BOOKSTACK_URL must be on this computer, not {_URL}")


def _export(folder, level="pages", token=_TOKEN):
    config = {
        "host": _URL,
        "credentials": {"token_id": token, "token_secret": token},
        "formats": ["markdown", "html", "pdf", "plaintext", "zip"],
        "export_level": level,
        "output_path": str(folder),
        "assets": {"export_images": True, "export_attachments": True,
                   "modify_links": True, "export_meta": True},
    }
    config_file = folder / "config.yml"
    config_file.write_text(yaml.safe_dump(config), encoding="utf-8")
    # These would win over the config
    env = {key: value for key, value in os.environ.items()
           if key not in ("BOOKSTACK_TOKEN_ID", "BOOKSTACK_TOKEN_SECRET", "APPRISE_URLS")}
    # A proxy would look up localhost on its own computer
    env["NO_PROXY"] = env["no_proxy"] = "localhost,127.0.0.1"
    return subprocess.run(
        [sys.executable, "-m", "bookstack_file_exporter", "-c", str(config_file)],
        env=env, capture_output=True, text=True, timeout=120, check=False)


def _read_archive(folder) -> dict[str, bytes]:
    """Contents by path, without the archive's top folder."""
    [archive] = folder.glob("*.tgz")
    with tarfile.open(archive) as tar:
        return {member.name.split("/", 1)[1]: tar.extractfile(member).read()
                for member in tar.getmembers() if member.isfile()}


@pytest.fixture(scope="module", params=_LEVELS)
def export(request, tmp_path_factory):
    """The export level, and the archive's contents by path."""
    folder = tmp_path_factory.mktemp(request.param)
    result = _export(folder, request.param)
    assert result.returncode == 0, result.stderr
    return request.param, _read_archive(folder)


def _without_ids(path: str) -> str:
    """BookStack numbers its images and attachments, so the IDs depend on what was added before."""
    return re.sub(r"/\d+-", "/ID-", path)


def test_archive_has_every_file(export):
    level, files = export
    documents, asset_folder = _LEVELS[level]
    expected = {document + extension for document in documents for extension in _EXTENSIONS}
    expected |= {f"{asset_folder}/{_IMAGE}", f"{asset_folder}/{_ATTACHMENT}"}
    assert {_without_ids(path) for path in files} == expected


def test_assets_are_unchanged(export):
    level, files = export
    contents = {_without_ids(path): content for path, content in files.items()}
    asset_folder = _LEVELS[level][1]
    assert contents[f"{asset_folder}/{_IMAGE}"] == _PNG
    assert contents[f"{asset_folder}/{_ATTACHMENT}"] == b"Sample notes\n"


def test_links_point_into_the_archive(export):
    level, files = export
    document = _WITH_FILES[level]
    markdown_links = re.findall(r"\]\(([^)]+)\)", files[f"{document}.md"].decode())
    # BookStack puts images inside its HTML exports, so only the attachment has a link there
    html_links = re.findall(r'<a [^>]*href="([^"#]+)"', files[f"{document}.html"].decode())

    assert {_without_ids(link) for link in markdown_links} == {_IMAGE, _ATTACHMENT}
    assert {_without_ids(link) for link in html_links} == {_ATTACHMENT}
    for link in markdown_links + html_links:
        assert normpath(join(dirname(document), link)) in files


def test_documents_have_the_page_content(export):
    level, files = export
    for text, document in _TEXTS[level].items():
        for extension in (".md", ".html", ".txt"):
            assert text in files[document + extension].decode()
    document = _WITH_FILES[level]
    assert files[f"{document}.pdf"].startswith(b"%PDF-")
    with zipfile.ZipFile(io.BytesIO(files[f"{document}.zip"])) as zip_export:
        assert "data.json" in zip_export.namelist()


def test_wrong_token_fails_the_run(tmp_path):
    result = _export(tmp_path, token="wrong")
    assert result.returncode == 1
    assert "401" in result.stderr
    assert not list(tmp_path.glob("*.tgz"))
