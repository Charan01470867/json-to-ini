"""
S3 adapter implementation using boto3. Use this when json_to_ini runs as a standalone project.
"""
import logging
from typing import List, Optional

_logger = logging.getLogger(__name__)


class Boto3S3Adapter:
    """
    Implements the S3 adapter interface using boto3. Pass bucket, region, and credentials.
    """

    def __init__(self, bucket: str, region: str, access_key: str, secret_key: str):
        self.bucket = bucket
        self.region = region
        self._s3_client = None
        self._access_key = access_key
        self._secret_key = secret_key

    def _get_client(self):
        if self._s3_client is None:
            import boto3
            from botocore.config import Config
            self._s3_client = boto3.client(
                "s3",
                region_name=self.region,
                aws_access_key_id=self._access_key or None,
                aws_secret_access_key=self._secret_key or None,
                config=Config(signature_version="s3v4"),
            )
        return self._s3_client

    def list_objects(self, prefix: str) -> List[str]:
        try:
            paginator = self._get_client().get_paginator("list_objects_v2")
            keys = []
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents") or []:
                    keys.append(obj["Key"])
            return keys
        except Exception as e:
            _logger.warning("S3 list_objects failed: prefix=%s error=%s", prefix, e)
            return []

    def list_common_prefixes(self, prefix: str, delimiter: str = "/") -> List[str]:
        try:
            paginator = self._get_client().get_paginator("list_objects_v2")
            prefixes = []
            for page in paginator.paginate(
                Bucket=self.bucket, Prefix=prefix, Delimiter=delimiter
            ):
                for cp in page.get("CommonPrefixes") or []:
                    p = cp.get("Prefix")
                    if p:
                        prefixes.append(p)
            return prefixes
        except Exception as e:
            _logger.warning("S3 list_common_prefixes failed: prefix=%s error=%s", prefix, e)
            return []

    def get_object(self, key: str) -> Optional[bytes]:
        try:
            resp = self._get_client().get_object(Bucket=self.bucket, Key=key)
            return resp["Body"].read()
        except Exception as e:
            _logger.warning("S3 get_object failed: key=%s error=%s", key, e)
            return None

    def copy_object(self, src_key: str, dest_key: str) -> bool:
        try:
            self._get_client().copy_object(
                CopySource={"Bucket": self.bucket, "Key": src_key},
                Bucket=self.bucket,
                Key=dest_key,
            )
            _logger.info("S3 copy: %s -> %s", src_key, dest_key)
            return True
        except Exception as e:
            _logger.warning("S3 copy failed: %s -> %s error=%s", src_key, dest_key, e)
            return False

    def delete_object(self, key: str) -> bool:
        try:
            self._get_client().delete_object(Bucket=self.bucket, Key=key)
            _logger.info("S3 delete: %s", key)
            return True
        except Exception as e:
            _logger.warning("S3 delete failed: key=%s error=%s", key, e)
            return False

    def upload_file(self, key: str, content: bytes, content_type: str = "text/plain") -> bool:
        try:
            filename = key.split("/")[-1] if "/" in key else key
            # Force .INI extension on download: use application/x-ini so clients don't default to .txt
            if filename.lower().endswith(".ini"):
                content_type = "application/x-ini"
            content_disposition = f'attachment; filename="{filename}"'
            self._get_client().put_object(
                Bucket=self.bucket,
                Key=key,
                Body=content,
                ContentType=content_type,
                ContentDisposition=content_disposition,
            )
            _logger.info("S3 upload: %s", key)
            return True
        except Exception as e:
            _logger.warning("S3 upload failed: key=%s error=%s", key, e)
            return False
