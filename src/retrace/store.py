from io import BytesIO
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from PIL import Image

from .images import MAX_IMAGE_BYTES, Photo


class PrivateStore:
    def __init__(self, settings):
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3", endpoint_url=settings.s3_endpoint, region_name="us-east-1",
            aws_access_key_id=settings.s3_access_key.get_secret_value(),
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            config=Config(signature_version="s3v4", connect_timeout=3, read_timeout=8,
                          retries={"total_max_attempts": 2}, s3={"addressing_style": "path"}),
        )

    def initialize_bucket(self, *, create: bool = False):
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if not create or exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404:
                raise
            self.client.create_bucket(Bucket=self.bucket)

    def put(self, scope: str, jpeg: bytes) -> str:
        key = f"{scope}/{uuid4().hex}.jpg"
        self.client.put_object(Bucket=self.bucket, Key=key, Body=jpeg,
                               ContentType="image/jpeg", CacheControl="no-store")
        return key

    def get(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            data = body.read(MAX_IMAGE_BYTES + 1)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("Stored photo exceeds the configured limit.")
            return data
        finally:
            body.close()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)


def moderated_preview(photo: Photo) -> bytes:
    resized = photo.image.copy()
    resized.thumbnail((160, 160), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    resized.save(buffer, "JPEG", quality=75)
    return buffer.getvalue()
