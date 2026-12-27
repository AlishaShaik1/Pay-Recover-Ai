import hashlib
from io import BytesIO
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from minio import Minio
from minio.error import MinioException
from urllib3 import PoolManager
from urllib3.exceptions import HTTPError


class StorageUnavailable(RuntimeError):
    pass


def _location(org, checksum):
    key = f"{UUID(org)}/{checksum}"
    if os.getenv("S3_ENDPOINT"):
        client = Minio(os.environ["S3_ENDPOINT"], access_key=os.environ["S3_ACCESS_KEY"],
                       secret_key=os.environ["S3_SECRET_KEY"], secure=os.getenv("S3_SECURE", "true").lower() == "true",
                       http_client=PoolManager(timeout=5, retries=False))
        return client, os.environ["S3_BUCKET"], key
    root = Path(os.getenv("DOCUMENT_STORAGE_DIR", Path(__file__).resolve().parents[3] / ".private-documents"))
    return None, root / key, key


def store_document(org, checksum, contents):
    try:
        client, location, key = _location(org, checksum)
        if client:
            client.put_object(location, key, BytesIO(contents), len(contents))
            return
        location.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=location.parent, delete=False) as temp:
            stage = Path(temp.name)
        try:
            stage.write_bytes(contents)
            stage.replace(location)
        finally:
            stage.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, MinioException, HTTPError) as error:
        raise StorageUnavailable("Private document storage is unavailable.") from error


def read_document(org, checksum, legacy_contents):
    if legacy_contents:
        return legacy_contents
    try:
        client, location, key = _location(org, checksum)
        if client:
            response = client.get_object(location, key)
            try:
                contents = response.read(5 * 1024 * 1024 + 1)
            finally:
                response.close()
                response.release_conn()
        else:
            contents = location.read_bytes()
        if hashlib.sha256(contents).hexdigest() != checksum:
            raise StorageUnavailable("Stored document failed its integrity check.")
        return contents
    except (OSError, ValueError, KeyError, MinioException, HTTPError) as error:
        raise StorageUnavailable("Private document storage is unavailable.") from error
