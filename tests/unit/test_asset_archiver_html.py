# pylint: disable=missing-class-docstring,missing-function-docstring
# pylint: disable=redefined-outer-name,protected-access
"""Unit tests for update_asset_links_html (Phase 3)."""
import logging


# ---------------------------------------------------------------------------
# Phase 3 — HTML rewrite
# ---------------------------------------------------------------------------

class TestPhase3HtmlRewrite:
    """Tests for update_asset_links_html byte-exact replacement."""

    def test_update_asset_links_html_skips_when_empty_asset_nodes(
        self, asset_archiver, html_anchor_wrapped_page
    ):
        """update_asset_links_html should return page_data unchanged when asset_nodes is empty."""
        result = asset_archiver.update_asset_links_html(
            "my-page", html_anchor_wrapped_page, []
        )
        assert result == html_anchor_wrapped_page

    def test_update_asset_links_html_rewrites_anchor_href(
        self, asset_archiver, image_node, html_anchor_wrapped_page
    ):
        """update_asset_links_html should rewrite outer anchor href to local path."""
        result = asset_archiver.update_asset_links_html(
            "my-page", html_anchor_wrapped_page, [image_node]
        )
        outer_url = (
            b"https://wiki.example.com/uploads/images/gallery/2024-01/screenshot.png"
        )
        local_path = image_node.get_relative_path("my-page").encode()

        assert outer_url not in result
        assert local_path in result

    def test_update_asset_links_html_rewrites_wrapped_base64_src(
        self, asset_archiver, image_node, html_anchor_wrapped_page
    ):
        """update_asset_links_html must slim wrapped base64 src to the anchor's local path
        (Phase 2). The fixture uses <a href=canonical><img src=data:...> where canonical
        is the image_node's page_url, so the blob is replaced by images/my-page/screenshot.png."""
        result = asset_archiver.update_asset_links_html(
            "my-page", html_anchor_wrapped_page, [image_node]
        )
        local_path = image_node.get_relative_path("my-page").encode()
        assert b"data:image/png;base64," not in result, (
            "wrapped base64 blob must be slimmed to local path (Phase 2)"
        )
        assert local_path in result

    def test_update_asset_links_html_rewrites_attachment_href(
        self, asset_archiver, attachment_node, attachment_api_content, html_attachment_page
    ):
        """update_asset_links_html should rewrite attachment <a href> to local path."""
        attachment_node.set_page_url(attachment_api_content)

        result = asset_archiver.update_asset_links_html(
            "my-page", html_attachment_page, [attachment_node]
        )
        attachment_url = b"https://wiki.example.com/attachments/99"
        local_path = attachment_node.get_relative_path("my-page").encode()

        assert attachment_url not in result
        assert local_path in result

    def test_update_asset_links_html_preserves_non_asset_anchors(
        self, asset_archiver, attachment_node, attachment_api_content, html_attachment_page
    ):
        """update_asset_links_html must not rewrite anchors that are not asset URLs."""
        attachment_node.set_page_url(attachment_api_content)

        result = asset_archiver.update_asset_links_html(
            "my-page", html_attachment_page, [attachment_node]
        )
        assert b"https://wiki.example.com/books/my-book" in result

    def test_apply_url_substitutions_logs_debug_on_zero_match(
        self, asset_archiver, caplog
    ):
        """_apply_url_substitutions should log debug when a URL has zero matches in page_data."""
        # url_map contains a URL that does NOT appear in page_data
        url_map = {"https://wiki.example.com/missing-url.png": "images/page/foo.png"}
        page_data = b"<html><body><p>No image here</p></body></html>"

        logger_name = "bookstack_file_exporter.archiver.asset_archiver"
        with caplog.at_level(logging.DEBUG, logger=logger_name):
            result = asset_archiver._apply_url_substitutions(page_data, url_map)

        # page_data unchanged
        assert result == page_data
        debug_msgs = [r.message for r in caplog.records if r.levelno == logging.DEBUG]
        assert any("zero matches" in m.lower() for m in debug_msgs)

    def test_apply_url_substitutions_prefix_overlapping_urls_no_corruption(
        self, asset_archiver
    ):
        """Two attachment URLs where one is a prefix of the other (IDs 6 vs 60)
        must both rewrite cleanly. Insertion-order iteration would replace the
        shorter URL first and orphan the trailing '0' from ID 60, producing
        e.g. 'local/a.dat0'. Length-descending sort prevents this."""
        url_map = {
            "https://wiki.example.com/attachments/6":  "attachments/page/a.dat",
            "https://wiki.example.com/attachments/60": "attachments/page/b.dat",
        }
        page_data = (
            b"[a](https://wiki.example.com/attachments/6) "
            b"text "
            b"[b](https://wiki.example.com/attachments/60)"
        )
        result = asset_archiver._apply_url_substitutions(page_data, url_map)

        assert b"attachments/page/a.dat0" not in result, (
            "shorter URL replaced first corrupts longer URL's trailing chars"
        )
        assert b"[a](attachments/page/a.dat)" in result
        assert b"[b](attachments/page/b.dat)" in result
        assert b"https://wiki.example.com/attachments/" not in result, (
            "no remote URL fragments should remain"
        )
