# pylint: disable=protected-access
"""Unit tests for the module-level config parsing seams extracted in R2."""
import logging
from argparse import Namespace
from types import SimpleNamespace

import pytest
import responses
import yaml
from pydantic import ValidationError

from bookstack_file_exporter.common.util import EXPORT_BASENAME, HttpHelper
from bookstack_file_exporter.config_helper import models
from bookstack_file_exporter.config_helper.config_helper import (
    ConfigNode,
    build_user_input,
    load_yaml_config,
)

# Minimal dict that satisfies UserInput's required fields
_VALID_RAW = {
    "host": "https://wiki.example.com",
    "credentials": {"token_id": "abc", "token_secret": "def"},
    "formats": ["markdown"],
}

# Dict with an invalid value to trigger pydantic ValidationError
_INVALID_RAW = {
    "host": "https://wiki.example.com",
    "formats": "not-a-list",  # must be a list
}


# ---------------------------------------------------------------------------
# load_yaml_config
# ---------------------------------------------------------------------------

def test_load_yaml_config_raises_file_not_found_for_missing_path():
    """load_yaml_config must raise FileNotFoundError for a path that does not exist."""
    with pytest.raises(FileNotFoundError):
        load_yaml_config("/tmp/this-file-absolutely-does-not-exist-xyz.yml")


def test_load_yaml_config_returns_parsed_dict(tmp_path):
    """load_yaml_config returns the YAML content as a dict for a valid file."""
    config_file = tmp_path / "config.yml"
    config_file.write_text(yaml.dump(_VALID_RAW), encoding="utf-8")

    result = load_yaml_config(str(config_file))

    assert isinstance(result, dict)
    assert result["host"] == "https://wiki.example.com"
    assert result["formats"] == ["markdown"]


@pytest.mark.parametrize("content", ["", "   \n  \n"])
def test_load_yaml_config_raises_value_error_on_empty_file(tmp_path, content):
    """An empty / whitespace-only config yields a clear ValueError, not AttributeError."""
    empty = tmp_path / "empty.yml"
    empty.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match="empty"):
        load_yaml_config(str(empty))


def test_non_mapping_yaml_root_raises_clear_error(tmp_path):
    """load_yaml_config must reject a YAML root that is not a mapping."""
    cfg = tmp_path / "config.yml"
    cfg.write_text("- just\n- a\n- list\n", encoding="utf-8")
    with pytest.raises(ValueError, match="mapping"):
        load_yaml_config(str(cfg))


def test_load_yaml_config_raises_yaml_error_on_invalid_yaml(tmp_path):
    """load_yaml_config must propagate yaml.YAMLError for malformed YAML."""
    bad_yaml = tmp_path / "bad.yml"
    # Tabs are not allowed in YAML indentation; this reliably causes a scanner error.
    bad_yaml.write_text("key:\n\t- broken", encoding="utf-8")

    with pytest.raises(yaml.YAMLError):
        load_yaml_config(str(bad_yaml))


def test_load_yaml_config_logs_error_on_yaml_failure(tmp_path, caplog):
    """load_yaml_config logs an error message before re-raising yaml.YAMLError."""
    bad_yaml = tmp_path / "bad.yml"
    bad_yaml.write_text("key:\n\t- broken", encoding="utf-8")

    logger_name = "bookstack_file_exporter.config_helper.config_helper"
    with caplog.at_level(logging.ERROR, logger=logger_name):
        with pytest.raises(yaml.YAMLError):
            load_yaml_config(str(bad_yaml))

    assert any(
        "Failed to load yaml configuration file" in r.message
        for r in caplog.records
        if r.name == logger_name
    )


# ---------------------------------------------------------------------------
# build_user_input
# ---------------------------------------------------------------------------

def test_build_user_input_returns_user_input_for_valid_dict():
    """build_user_input returns a models.UserInput instance for a valid raw dict."""
    result = build_user_input(dict(_VALID_RAW))

    assert isinstance(result, models.UserInput)
    assert result.host == "https://wiki.example.com"
    assert "markdown" in result.formats


def test_build_user_input_raises_on_invalid_schema():
    """build_user_input raises (pydantic ValidationError) for a dict with bad values."""
    with pytest.raises(ValidationError):
        build_user_input(dict(_INVALID_RAW))


def test_prune_on_partial_key_is_rejected():
    """The removed (never-shipped) prune_on_partial key must fail-loud, not be
    silently ignored (StrictModel forbids extras)."""
    raw = dict(_VALID_RAW)
    raw["prune_on_partial"] = False
    with pytest.raises(ValidationError):
        build_user_input(raw)


def test_build_user_input_logs_error_on_schema_failure(caplog):
    """build_user_input logs the schema validation error message before re-raising."""
    logger_name = "bookstack_file_exporter.config_helper.config_helper"
    with caplog.at_level(logging.ERROR, logger=logger_name):
        with pytest.raises(ValidationError):
            build_user_input(dict(_INVALID_RAW))

    assert any(
        "Yaml configuration failed schema validation" in r.message
        for r in caplog.records
        if r.name == logger_name
    )


def test_build_user_input_no_warning_without_legacy_key(caplog):
    """No warnings are emitted for a clean assets config using modify_links."""
    raw = dict(_VALID_RAW)
    raw["assets"] = {"modify_links": True}

    logger_name = "bookstack_file_exporter.config_helper.models"
    with caplog.at_level(logging.WARNING, logger=logger_name):
        build_user_input(raw)

    deprecation_warnings = [
        r for r in caplog.records
        if r.levelno == logging.WARNING and r.name == logger_name
        and "DEPRECATED" in r.message
    ]
    assert deprecation_warnings == []


# ---------------------------------------------------------------------------
# _generate_urls — scheme detection (Fix-1)
# ---------------------------------------------------------------------------
def _config_with_host(host: str) -> ConfigNode:
    """Build a bare ConfigNode exposing only what _generate_urls reads."""
    node = ConfigNode.__new__(ConfigNode)
    node.user_inputs = SimpleNamespace(host=host)
    return node


@pytest.mark.parametrize("host", [
    "myhttphost.local",       # contains 'http' but no scheme
    "wiki.example.com",       # plain host, no scheme
    "https-portal.internal",  # contains 'https' but no scheme
])
def test_generate_urls_adds_https_when_no_scheme(host):
    """Hosts without an http(s):// scheme get the https:// default,
    even when 'http' appears as a substring of the hostname (Fix-1)."""
    urls = _config_with_host(host)._generate_urls()
    assert urls["books"] == f"https://{host}/api/books"


@pytest.mark.parametrize("host", [
    "http://wiki.example.com",
    "https://wiki.example.com",
])
def test_generate_urls_preserves_existing_scheme(host):
    """Hosts that already carry a scheme are left untouched (no prefix added)."""
    urls = _config_with_host(host)._generate_urls()
    assert urls["books"] == f"{host}/api/books"


# ---------------------------------------------------------------------------
# ConfigNode.headers: additional_headers vs generated headers
# ---------------------------------------------------------------------------
def _sent_headers(tmp_path, monkeypatch, additional_headers):
    """Headers that reach BookStack for a config with these additional_headers."""
    monkeypatch.delenv("BOOKSTACK_TOKEN_ID", raising=False)
    monkeypatch.delenv("BOOKSTACK_TOKEN_SECRET", raising=False)
    config_file = tmp_path / "config.yml"
    config_file.write_text(yaml.dump({
        **_VALID_RAW, "http_config": {"additional_headers": additional_headers},
    }), encoding="utf-8")
    config = ConfigNode(Namespace(config_file=str(config_file), output_dir=""))
    client = HttpHelper(config.headers, config.user_inputs.http_config, config.base_url)
    with responses.RequestsMock() as mock:
        mock.get("https://wiki.example.com/api/books")
        client.http_get_request("https://wiki.example.com/api/books")
        return mock.calls[0].request.headers


@pytest.mark.parametrize("name", [
    "Authorization", "authorization", "AUTHORIZATION",
    "Content-Type", "content-type", "CONTENT-TYPE",
])
def test_user_header_replaces_generated_one_in_any_letter_case(tmp_path, monkeypatch, name):
    """Header names are case-insensitive, so the user's value wins however it is written."""
    sent = _sent_headers(tmp_path, monkeypatch, {name: "user-value"})

    assert sent[name] == "user-value"


def test_generated_headers_sent_alongside_unrelated_user_header(tmp_path, monkeypatch):
    """A user header with another name leaves the generated ones in place."""
    sent = _sent_headers(tmp_path, monkeypatch, {"X-Test": "user-value"})

    assert sent["X-Test"] == "user-value"
    assert sent["Authorization"] == "Token abc:def"
    assert sent["Content-Type"] == "application/json; charset=utf-8"


# ---------------------------------------------------------------------------
# _generate_remote_config — orchestration loop (list build + per-entry validate)
# ---------------------------------------------------------------------------
def _config_with_object_storage(entries) -> ConfigNode:
    """Build a bare ConfigNode exposing only what _generate_remote_config reads."""
    node = ConfigNode.__new__(ConfigNode)
    node.user_inputs = SimpleNamespace(object_storage=entries)
    return node


def test_generate_remote_config_empty_when_unset():
    """No object_storage configured → empty list (not None, not a dict)."""
    result = _config_with_object_storage(None)._generate_remote_config()
    assert isinstance(result, list)
    assert result == []  # pylint: disable=use-implicit-booleaness-not-comparison


def test_generate_remote_config_builds_resolved_list():
    """Each entry becomes a boto3-ready S3ProviderConfig with resolved endpoint_url /
    region / addressing_style, in order.

    Exercises the full orchestration seam: list iteration, _resolve_endpoint_url (custom
    store scheme://endpoint vs AWS None), _resolve_region (endpoint default vs explicit),
    _resolve_addressing (path vs auto), and _resolve_credentials.
    """
    entries = [
        models.S3StorageConfig(name="one", bucket="b1", endpoint="minio.local:9000",
                                 access_key="a", secret_key="s"),
        models.S3StorageConfig(name="two", bucket="b2", region="eu-west-1",
                                 access_key="a", secret_key="s"),
    ]
    result = _config_with_object_storage(entries)._generate_remote_config()
    assert [c.name for c in result] == ["one", "two"]
    assert [c.bucket for c in result] == ["b1", "b2"]
    # custom store: scheme from secure (default True) + path addressing + region default
    assert result[0].endpoint_url == "https://minio.local:9000"
    assert result[0].region == "us-east-1"
    assert result[0].addressing_style == "path"
    assert result[0].access_key == "a" and result[0].secret_key == "s"
    # AWS S3: no endpoint -> None endpoint_url, explicit region, virtual addressing
    assert result[1].endpoint_url is None
    assert result[1].region == "eu-west-1"
    assert result[1].addressing_style == "auto"


def test_generate_remote_config_raises_on_invalid_entry():
    """An AWS S3 entry (no endpoint) without a region now raises at construction time
    (fail-closed schema validation), not inside _generate_remote_config."""
    with pytest.raises(ValidationError, match="region"):
        models.S3StorageConfig(name="t", bucket="b", access_key="a", secret_key="s")


# ---------------------------------------------------------------------------
# ConfigNode.output_dir — CLI -o vs config output_path precedence (Change A)
# ---------------------------------------------------------------------------

def test_output_dir_prefers_cli_over_config_output_path(tmp_path):
    """When both -o (args.output_dir) and config output_path are set to different
    values, the CLI flag must win end-to-end: config.output_dir (and therefore
    base_dir_name) resolves to the -o path, not the config path. This is the actual
    bug: create_export_dir previously read output_path raw and ignored -o, so the
    archive and the pre-create mkdir could target different directories."""
    raw = dict(_VALID_RAW)
    raw["output_path"] = "config/dir"
    config_file = tmp_path / "config.yml"
    config_file.write_text(yaml.dump(raw), encoding="utf-8")

    args = SimpleNamespace(config_file=str(config_file), output_dir="/cli/dir")
    config = ConfigNode(args)

    assert config.output_dir == "/cli/dir"
    assert config.base_dir_name == f"/cli/dir/{EXPORT_BASENAME}"
