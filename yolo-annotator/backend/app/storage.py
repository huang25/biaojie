import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile

import boto3
from botocore.config import Config
from PIL import Image, ImageOps


Image.MAX_IMAGE_PIXELS = 60_000_000
MAX_BYTES = 50 * 1024 * 1024


class LocalStorage:
    def __init__(self, root):
        self.root = Path(root) / "objects"
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, key):
        relative = PurePosixPath(key)
        if relative.is_absolute() or ".." in relative.parts or not key:
            raise ValueError("Invalid object key")
        target = self.root.joinpath(*relative.parts)
        if not target.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("Invalid object key")
        return target

    def head(self, key):
        path = self.path(key)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return {"etag": digest.hexdigest(), "version": None, "size": path.stat().st_size}

    def read(self, key, etag=None, version=None):
        path = self.path(key)
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("图片超过 50MB 限制")
        if etag and hashlib.sha256(data).hexdigest() != etag:
            raise ValueError("云端对象已发生变化，请管理员重新导入")
        return data

    def put(self, key, data):
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(data)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return self.head(key)

    def put_file(self, key, source):
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as output, open(source, "rb") as stream:
                shutil.copyfileobj(stream, output, 1024 * 1024)
            os.replace(temp, target)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return self.head(key)

    def list(self, prefix):
        return sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*")
                      if p.is_file() and p.relative_to(self.root).as_posix().startswith(prefix))

    def iter_bytes(self, key, etag=None, version=None, chunk_size=1024 * 1024):
        if etag and self.head(key)["etag"] != etag:
            raise ValueError("Object changed")
        with self.path(key).open("rb") as stream:
            yield from iter(lambda: stream.read(chunk_size), b"")

    def download_file(self, key, target, etag=None, version=None):
        with open(target, "wb") as output:
            for chunk in self.iter_bytes(key, etag, version):
                output.write(chunk)

    def delete(self, key):
        self.path(key).unlink(missing_ok=True)


class S3Storage:
    def __init__(self, settings):
        self.bucket = settings.s3_bucket
        self.client = boto3.client(
            "s3", endpoint_url=settings.s3_endpoint, region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key, aws_secret_access_key=settings.s3_secret_key,
            config=Config(signature_version="s3v4", connect_timeout=10, read_timeout=60,
                          retries={"max_attempts": 3, "mode": "standard"},
                          # Tianyi ZOS rejects the SDK's optional aws-chunked checksum trailers.
                          request_checksum_calculation="when_required",
                          s3={"addressing_style": "path"}),
        )

    def head(self, key):
        response = self.client.head_object(Bucket=self.bucket, Key=key)
        return {"etag": response["ETag"].strip('"'), "version": response.get("VersionId"),
                "size": response["ContentLength"]}

    def read(self, key, etag=None, version=None):
        args = {"Bucket": self.bucket, "Key": key}
        if etag:
            args["IfMatch"] = f'"{etag}"'
        if version:
            args["VersionId"] = version
        response = self.client.get_object(**args)
        try:
            if response["ContentLength"] > MAX_BYTES:
                raise ValueError("图片超过 50MB 限制")
            data = response["Body"].read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("图片超过 50MB 限制")
            return data
        finally:
            response["Body"].close()

    def put(self, key, data):
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data)
        return self.head(key)

    def put_file(self, key, source):
        self.client.upload_file(str(source), self.bucket, key)
        return self.head(key)

    def list(self, prefix):
        for page in self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            for item in page.get("Contents", []):
                if not item["Key"].endswith("/"):
                    yield item["Key"]

    def iter_bytes(self, key, etag=None, version=None, chunk_size=1024 * 1024):
        args = {"Bucket": self.bucket, "Key": key}
        if etag:
            args["IfMatch"] = f'"{etag}"'
        if version:
            args["VersionId"] = version
        response = self.client.get_object(**args)
        try:
            yield from response["Body"].iter_chunks(chunk_size=chunk_size)
        finally:
            response["Body"].close()

    def download_file(self, key, target, etag=None, version=None):
        with open(target, "wb") as output:
            for chunk in self.iter_bytes(key, etag, version):
                output.write(chunk)

    def delete(self, key):
        self.client.delete_object(Bucket=self.bucket, Key=key)


def normalize(data, thumbnail=False):
    with Image.open(io.BytesIO(data)) as source:
        if source.format not in {"JPEG", "PNG", "WEBP"}:
            raise ValueError("仅支持 JPG、PNG 和 WebP 图片")
        if source.width * source.height > Image.MAX_IMAGE_PIXELS:
            raise ValueError("图片像素过大")
        source.load()
        image = ImageOps.exif_transpose(source).convert("RGB")
        dimensions = image.size
        if thumbnail:
            image.thumbnail((400, 400))
        output = io.BytesIO()
        image.save(output, "JPEG", quality=80 if thumbnail else 95, optimize=thumbnail)
        return output.getvalue(), dimensions
