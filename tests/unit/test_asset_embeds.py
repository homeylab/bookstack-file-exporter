# pylint: disable=missing-class-docstring,missing-function-docstring
"""Tests for rewriting links to attachments that a page embeds or opens in the browser."""
import pytest

from bookstack_file_exporter.archiver.asset_archiver import AttachmentNode

_WIKI = "https://wiki.example.com/attachments"


def _attachment(id_: int) -> AttachmentNode:
    node = AttachmentNode(
        {"id": id_, "uploaded_to": 1, "name": "clip.mp4", "extension": "mp4"},
        "https://wiki.example.com/api/attachments")
    node.set_page_url({"links": {"html": f'<a href="{_WIKI}/{id_}">clip.mp4</a>'}})
    return node


@pytest.fixture(name="rewrite", params=["markdown", "html"])
def fixture_rewrite(request, asset_archiver):
    """Rewrite a page's links as an export in each format does."""
    update = {"markdown": asset_archiver.update_asset_links,
              "html": asset_archiver.update_asset_links_html}[request.param]

    def rewrite(page: str, *ids: int) -> str:
        return update("my-page", page.encode(), [_attachment(id_) for id_ in ids]).decode()
    return rewrite


class TestEmbeddedAttachments:
    # Each page holds a single link, so a link that is missed can't be hidden by another.
    @pytest.mark.parametrize("ending", ["", "?open=true"])
    @pytest.mark.parametrize("page", [
        '<video src="{url}" controls width="480" height="270"></video>',
        '<video controls><source src="{url}" type="video/mp4"></video>',
        '<audio controls src="{url}"></audio>',
        '<iframe src="{url}"></iframe>',
        '<embed src="{url}" type="application/pdf">',
        '<object data="{url}" type="application/pdf"></object>',
        '<a href="{url}">clip</a>',
    ])
    def test_link_points_to_local_file(self, rewrite, page, ending):
        result = rewrite(page.format(url=f"{_WIKI}/6{ending}"), 6)
        assert result == page.format(url="attachments/my-page/6-clip.mp4")

    @pytest.mark.parametrize("ending", ["#page=3", "?open=true#page=3"])
    @pytest.mark.parametrize("page", [
        '<iframe src="{url}"></iframe>',
        '<a href="{url}">page 3</a>',
    ])
    def test_fragment_is_kept(self, rewrite, page, ending):
        result = rewrite(page.format(url=f"{_WIKI}/6{ending}"), 6)
        assert result == page.format(url="attachments/my-page/6-clip.mp4#page=3")

    def test_video_and_plain_link_to_same_attachment(self, rewrite):
        page = '<a href="{link}">clip</a><video src="{video}"></video>'
        result = rewrite(page.format(link=f"{_WIKI}/6", video=f"{_WIKI}/6?open=true"), 6)
        local = "attachments/my-page/6-clip.mp4"
        assert result == page.format(link=local, video=local)

    def test_ids_that_start_the_same(self, rewrite):
        page = '<video src="{first}"></video><video src="{second}"></video>'
        result = rewrite(
            page.format(first=f"{_WIKI}/6?open=true", second=f"{_WIKI}/60?open=true"), 6, 60)
        assert result == page.format(first="attachments/my-page/6-clip.mp4",
                                     second="attachments/my-page/60-clip.mp4")

    def test_attachment_missing_from_archive_keeps_its_link(self, rewrite):
        page = '<video src="{first}"></video><video src="{second}"></video>'
        skipped = f"{_WIKI}/60?open=true"
        result = rewrite(page.format(first=f"{_WIKI}/6?open=true", second=skipped), 6)
        assert result == page.format(first="attachments/my-page/6-clip.mp4", second=skipped)

    def test_embed_from_another_site_is_unchanged(self, rewrite):
        page = '<iframe src="https://www.youtube.com/embed/6?open=true"></iframe>'
        assert rewrite(page, 6) == page
