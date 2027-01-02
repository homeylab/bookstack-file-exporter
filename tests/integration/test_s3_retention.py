"""Checks which archives retention deletes from a real S3-compatible server.

`task test:integration` starts that server, a MinIO. Each test uses its own new bucket.
"""
# pylint: disable=missing-function-docstring,redefined-outer-name
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
import pytest
from botocore.config import Config

from bookstack_file_exporter.archiver.s3_archiver import S3CompatibleArchiver
from bookstack_file_exporter.config_helper.models import S3StorageConfig
from bookstack_file_exporter.config_helper.remote import S3ProviderConfig

_ENDPOINT = os.environ.get("TEST_S3_ENDPOINT", "")
# The local MinIO's own login, see CONTRIBUTING.md
_LOGIN = "minioadmin"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _ENDPOINT, reason="needs a real S3: run `task test:integration`"),
]

# Oldest first
_COMPLETE = [
    "bookstack_export_2025-12-31_23-59-59.tgz",
    "bookstack_export_2026-01-01_00-00-00.tgz",
    "bookstack_export_2026-01-01_00-00-01.tgz",
    "bookstack_export_2026-02-01_00-00-00.tgz",
]
_PARTIAL = [
    "bookstack_export_2025-06-01_00-00-00_partial.tgz",
    "bookstack_export_2026-03-01_00-00-00_partial.tgz",
    "bookstack_export_2026-03-02_00-00-00_partial.tgz",
]


def _for_level(names: list[str], level: str) -> list[str]:
    """Names of pages archives don't include the level."""
    if level == "pages":
        return names
    return [name.replace("bookstack_export_", f"bookstack_export_{level}_") for name in names]


_ALL_LEVELS = {name for level in ("pages", "chapters", "books")
               for name in _for_level(_COMPLETE + _PARTIAL, level)}


@pytest.fixture(scope="module", autouse=True)
def only_this_computer():
    """Never delete anything from somebody's real storage."""
    if urlsplit(f"//{_ENDPOINT}").hostname not in ("localhost", "127.0.0.1"):
        pytest.fail(f"TEST_S3_ENDPOINT must be on this computer, not {_ENDPOINT}")


@pytest.fixture
def bucket(monkeypatch):
    """A new bucket, removed after the test."""
    # A proxy would look up localhost on its own computer
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.setenv(name, "localhost,127.0.0.1")
    storage = boto3.resource(
        "s3", endpoint_url=f"http://{_ENDPOINT}", region_name="us-east-1",
        aws_access_key_id=_LOGIN, aws_secret_access_key=_LOGIN,
        config=Config(max_pool_connections=20, s3={"addressing_style": "path"}))
    new_bucket = storage.create_bucket(Bucket=f"test-{uuid4()}")
    yield new_bucket
    new_bucket.objects.delete()
    new_bucket.delete()


def _archiver(bucket, keep_last, prefix=""):
    return S3CompatibleArchiver(S3ProviderConfig(S3StorageConfig(
        name="test", endpoint=_ENDPOINT, secure=False, bucket=bucket.name, prefix=prefix,
        access_key=_LOGIN, secret_key=_LOGIN, keep_last=keep_last)))


def _upload(archiver, names, folder):
    """Upload the newest archives first, so that upload order is the opposite of their dates."""
    for name in sorted(names, reverse=True):
        archive = folder / name
        archive.write_bytes(b"archive")
        archiver.upload_backup(str(archive))


def _keys(bucket) -> set[str]:
    return {item.key for item in bucket.objects.all()}


@pytest.mark.parametrize("level", ["pages", "chapters", "books"])
def test_deletes_only_the_oldest_of_each_group_in_one_level(bucket, tmp_path, level):
    archiver = _archiver(bucket, keep_last=2)
    _upload(archiver, _ALL_LEVELS, tmp_path)
    assert _keys(bucket) == _ALL_LEVELS

    deleted = archiver.clean_up(".tgz", level)

    assert _ALL_LEVELS - _keys(bucket) == set(_for_level([
        "bookstack_export_2025-12-31_23-59-59.tgz",
        "bookstack_export_2026-01-01_00-00-00.tgz",
        "bookstack_export_2025-06-01_00-00-00_partial.tgz",
    ], level))
    assert deleted == 3


def test_deletes_only_archives_directly_under_the_prefix(bucket, tmp_path):
    archiver = _archiver(bucket, keep_last=1, prefix="backups")
    _upload(archiver, _COMPLETE, tmp_path)
    others = {
        _COMPLETE[0],
        f"backups/bookstack_export_old/{_COMPLETE[0]}",
        f"backups-2/{_COMPLETE[0]}",
        "backups/my_bookstack_export_2020-01-01_00-00-00.tgz",
        "backups/bookstack_export_2020-01-01_00-00-00.txt",
    }
    for key in others:
        bucket.put_object(Key=key, Body=b"not ours")

    archiver.clean_up(".tgz", "pages")

    assert _keys(bucket) == others | {f"backups/{_COMPLETE[-1]}"}


def test_keep_last_zero_deletes_nothing(bucket, tmp_path):
    archiver = _archiver(bucket, keep_last=0)
    _upload(archiver, _COMPLETE, tmp_path)
    assert archiver.clean_up(".tgz", "pages") == 0
    assert _keys(bucket) == set(_COMPLETE)


def test_deletes_more_than_s3_lists_or_deletes_at_once(bucket):
    """S3 lists and deletes at most 1000 objects per request."""
    first = datetime(2026, 1, 1)
    names = [f"bookstack_export_{first + timedelta(hours=hour):%Y-%m-%d_%H-%M-%S}.tgz"
             for hour in range(1003)]
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(lambda name: bucket.meta.client.put_object(
            Bucket=bucket.name, Key=name, Body=b"archive"), names))

    assert _archiver(bucket, keep_last=2).clean_up(".tgz", "pages") == 1001

    assert _keys(bucket) == {"bookstack_export_2026-02-11_17-00-00.tgz",
                             "bookstack_export_2026-02-11_18-00-00.tgz"}
