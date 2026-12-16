"""Public files (posters) over the S3 API: MinIO from docker-compose.yml in dev and tests,
Cloudflare R2 in production. Only the settings differ."""

import logging

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi.concurrency import run_in_threadpool

from app.config import settings
from app.errors import AppError

log = logging.getLogger(__name__)

CONFIG = Config(
    connect_timeout=5,
    read_timeout=15,
    retries={"max_attempts": 3},
    # Otherwise boto3 sends uploads to an https endpoint (R2) as aws-chunked with a trailing
    # checksum, but a plain body over http (MinIO in dev), so dev would not test what
    # production sends.
    request_checksum_calculation="when_required",
)

# One client per process; boto3 blocks, so every call runs in the threadpool.
_s3 = boto3.client(
    "s3",
    endpoint_url=settings.s3_endpoint_url or None,
    aws_access_key_id=settings.s3_access_key_id,
    aws_secret_access_key=settings.s3_secret_access_key,
    region_name="auto",
    config=CONFIG,
)


async def save_public(key: str, data: bytes, content_type: str) -> str:
    """Stores a file anyone may read and returns its URL. 503 if storage cannot be reached."""
    try:
        await run_in_threadpool(
            _s3.put_object,
            Bucket=settings.s3_bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            # Safe to cache for a year: keys carry a UUID and are never reused.
            CacheControl="public, max-age=31536000, immutable",
        )
    except (BotoCoreError, ClientError) as e:
        log.warning("could not store %s: %s", key, e)
        raise AppError(
            503, "SERVICE_UNAVAILABLE", "Poster storage is unavailable. Please try again."
        ) from e
    return f"{settings.media_base_url}/{key}"


async def delete_public(url: str | None) -> None:
    """Deletes a file save_public stored. Other URLs are ignored; a failure is only logged."""
    prefix = f"{settings.media_base_url}/"
    if not url or not url.startswith(prefix):
        return
    key = url.removeprefix(prefix)
    try:
        await run_in_threadpool(_s3.delete_object, Bucket=settings.s3_bucket, Key=key)
    except (BotoCoreError, ClientError) as e:
        log.warning("could not delete %s, it stays in the bucket: %s", key, e)
