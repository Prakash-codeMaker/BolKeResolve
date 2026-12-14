"""Private evidence storage with a local-disk default and S3-compatible option."""
from __future__ import annotations
import os
from pathlib import Path
from typing import Any

class EvidenceStorage:
    def __init__(self, local_dir: str | Path, *, client: Any = None, bucket: str = ""):
        self.local_dir = Path(local_dir)
        self.client = client
        self.bucket = bucket
        self.backend = "s3" if client is not None else "local"
        if self.backend == "local":
            self.local_dir.mkdir(parents=True, exist_ok=True)
        elif not bucket:
            raise RuntimeError("BOLKE_S3_BUCKET must be configured for object storage.")

    @staticmethod
    def _safe_key(key: str) -> str:
        raw = str(key or "")
        if not raw or raw in {".", ".."} or Path(raw).name != raw or "/" in raw or "\\" in raw:
            raise ValueError("Evidence object key is invalid.")
        return raw

    def save(self, key: str, content: bytes, *, content_type: str = "application/octet-stream") -> None:
        safe = self._safe_key(key)
        payload = bytes(content)
        if self.backend == "local":
            (self.local_dir / safe).write_bytes(payload)
            return
        self.client.put_object(Bucket=self.bucket, Key=safe, Body=payload, ContentType=content_type)

    def read(self, key: str) -> bytes:
        safe = self._safe_key(key)
        if self.backend == "local":
            return (self.local_dir / safe).read_bytes()
        response = self.client.get_object(Bucket=self.bucket, Key=safe)
        body = response["Body"]
        try:
            return body.read()
        finally:
            close = getattr(body, "close", None)
            if callable(close): close()

    def exists(self, key: str) -> bool:
        safe = self._safe_key(key)
        if self.backend == "local":
            return (self.local_dir / safe).is_file()
        try:
            self.client.head_object(Bucket=self.bucket, Key=safe)
            return True
        except Exception as exc:
            response = getattr(exc, "response", {}) or {}
            code = str((response.get("Error") or {}).get("Code") or "")
            status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
            if code in {"404", "NoSuchKey", "NotFound"} or status == 404:
                return False
            raise

    def delete(self, key: str) -> None:
        safe = self._safe_key(key)
        if self.backend == "local":
            (self.local_dir / safe).unlink(missing_ok=True)
            return
        self.client.delete_object(Bucket=self.bucket, Key=safe)

def create_evidence_storage(local_dir: str | Path) -> EvidenceStorage:
    backend = os.getenv("BOLKE_OBJECT_STORAGE_BACKEND", "local").strip().lower()
    if backend in {"local", "disk"}: return EvidenceStorage(local_dir)
    if backend not in {"s3", "s3-compatible"}:
        raise RuntimeError("BOLKE_OBJECT_STORAGE_BACKEND must be local or s3.")
    endpoint_url = (
        os.getenv("BOLKE_S3_ENDPOINT_URL", "").strip()
        or os.getenv("AWS_ENDPOINT_URL_S3", "").strip()
    )
    required = ("BOLKE_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_REGION")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if not endpoint_url:
        missing.insert(0, "AWS_ENDPOINT_URL_S3")
    if missing:
        raise RuntimeError("S3 evidence storage is missing required configuration: " + ", ".join(missing))
    try:
        import boto3
        from botocore.config import Config
    except ImportError as exc:
        raise RuntimeError("Install boto3 to use S3-compatible evidence storage.") from exc
    client = boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        region_name=os.environ["AWS_REGION"].strip(),
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"].strip(),
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"].strip(),
        config=Config(s3={"addressing_style": "path"}, signature_version="s3v4"),
    )
    return EvidenceStorage(local_dir, client=client, bucket=os.environ["BOLKE_S3_BUCKET"].strip())
