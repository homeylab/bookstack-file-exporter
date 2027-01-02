"""Add sample content to the local BookStack, through its API. See `task dev:up`."""
import base64
import sys

import requests

# The server and token in scripts/local/config.yml
_HOST = "http://localhost:16875"
_HEADERS = {"Authorization": "Token local-dev-only:local-dev-only"}
_TIMEOUT = 30

_SHELF = "Sample shelf"
# A one-pixel image
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def _call(method: str, path: str, **kwargs) -> dict:
    response = requests.request(method, f"{_HOST}/api/{path}", headers=_HEADERS,
                                timeout=_TIMEOUT, **kwargs)
    response.raise_for_status()
    return response.json()


def _create(path: str, **fields) -> dict:
    return _call("POST", path, json=fields)


def _upload(path: str, file_field: str, file: tuple[str, bytes], **fields) -> dict:
    return _call("POST", path, data=fields, files={file_field: file})


def _add_content() -> None:
    book = _create("books", name="Sample book")
    chapter = _create("chapters", book_id=book["id"], name="Sample chapter")
    page = _create("pages", chapter_id=chapter["id"], name="Page with files", markdown="# Files")
    image = _upload("image-gallery", "image", ("pic.png", _PNG),
                    type="gallery", uploaded_to=page["id"])
    attachment = _upload("attachments", "file", ("notes.txt", b"Sample notes\n"),
                         name="notes.txt", uploaded_to=page["id"])
    _call("PUT", f"pages/{page['id']}", json={
        "markdown": f"# Files\n\n![pic]({image['url']})\n\n"
                    f"[notes]({_HOST}/attachments/{attachment['id']})"})
    _create("pages", book_id=book["id"], name="HTML page", html="<p>Written in HTML</p>")
    unshelved_book = _create("books", name="Book on no shelf")
    _create("pages", book_id=unshelved_book["id"], name="Unshelved page", markdown="Not on a shelf")
    # Last, because it marks the sample content as complete
    _create("shelves", name=_SHELF, books=[book["id"]])


def main() -> None:
    """Add the sample content, unless it is already there."""
    shelves = _call("GET", "shelves", params={"filter[name]": _SHELF})
    if shelves["total"]:
        print("The sample content is already there")
        return
    if _call("GET", "books", params={"filter[name]": "Sample book"})["total"]:
        sys.exit("The sample content is incomplete. Run `task dev:down`, then `task dev:up`")
    _add_content()
    print("Added the sample content")


if __name__ == "__main__":
    main()
