import logging
import os
import time

from minio import Minio
from urllib3 import PoolManager


def main():
    client = Minio(
        os.environ["S3_ENDPOINT"], access_key=os.environ["S3_ACCESS_KEY"],
        secret_key=os.environ["S3_SECRET_KEY"], secure=False,
        http_client=PoolManager(timeout=2, retries=False),
    )
    bucket = os.environ["S3_BUCKET"]
    for attempt in range(20):
        try:
            if not client.bucket_exists(bucket):
                client.make_bucket(bucket)
            return
        except Exception:
            if attempt == 19:
                raise
            logging.warning("Waiting for object storage")
            time.sleep(2)


if __name__ == "__main__":
    main()
