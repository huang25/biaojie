"""Run inside the configured API container to verify the actual object-store interface."""
import uuid

from app.config import Settings
from app.storage import S3Storage


def main():
    settings = Settings()
    settings.validate()
    if settings.storage_backend != "s3":
        raise SystemExit("This check requires STORAGE_BACKEND=s3")
    storage = S3Storage(settings)
    key = f"{settings.cloud_prefix.rstrip('/')}/_connection-check/{uuid.uuid4().hex}.txt".lstrip("/")
    created = False
    try:
        metadata = storage.put(key, b"biaojie-storage-check")
        created = True
        assert storage.read(key, metadata["etag"], metadata["version"]) == b"biaojie-storage-check"
        assert key in storage.list(key)
        print("PASS: upload, HEAD, conditional GET and prefix listing")
    finally:
        if created:
            storage.delete(key)
            print("Removed the check object created by this run")


if __name__ == "__main__":
    main()
