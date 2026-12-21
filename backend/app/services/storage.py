"""File storage abstraction for brand logos and future restaurant imagery.

Adapters:
- `NullStorageProvider` (default when STORAGE_PROVIDER='none'): honestly reports
  that file storage is not configured instead of pretending uploads succeeded.
- `LocalDiskStorageProvider` (STORAGE_PROVIDER='local', dev/test ONLY): validates
  root containment against path traversal, MIME allowlist, magic bytes, and size limits.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from app.core.config import Settings
from app.core.exceptions import AppError, ServiceUnavailableError

_ALLOWED_IMAGE_TYPES: dict[str, str] = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class InvalidUploadError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="invalid_upload",
            message=message,
            status_code=400,
        )


@dataclass(frozen=True)
class StoredObject:
    backend: str
    object_key: str
    original_filename: str
    content_type: str
    byte_size: int
    sha256_checksum: str


class StorageProvider(Protocol):
    backend_name: str
    is_configured: bool

    def put_image(
        self,
        *,
        organization_id: uuid.UUID,
        purpose: str,
        filename: str,
        content_type: str,
        data: bytes,
    ) -> StoredObject: ...

    def read_bytes(self, *, object_key: str) -> bytes: ...

    def delete(self, *, object_key: str) -> None: ...


def sanitize_filename(raw_filename: str | None) -> str:
    if not raw_filename:
        return "asset"
    # Strip any path separators (Windows or POSIX) and unsafe characters.
    leaf = raw_filename.replace("\\", "/").split("/")[-1].strip()
    cleaned = _SAFE_FILENAME_RE.sub("_", leaf).strip("._")
    if not cleaned:
        return "asset"
    return cleaned[:160]


def validate_image_upload(*, content_type: str, data: bytes, max_bytes: int) -> str:
    """Validate MIME allowlist, file size, and binary magic-byte signature.

    Returns normalized extension ('png', 'jpg', or 'webp').
    """
    normalized_type = content_type.split(";")[0].strip().lower()
    if normalized_type not in _ALLOWED_IMAGE_TYPES:
        allowed = ", ".join(sorted(_ALLOWED_IMAGE_TYPES))
        raise InvalidUploadError(f"Unsupported image type '{normalized_type}'. Allowed: {allowed}.")

    if len(data) == 0:
        raise InvalidUploadError("Uploaded file is empty.")
    if len(data) > max_bytes:
        raise InvalidUploadError(f"Uploaded file exceeds maximum allowed size ({max_bytes} bytes).")

    # Verify actual file signature bytes (prevents spoofed Content-Type executables/HTML/SVG).
    if normalized_type == "image/png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise InvalidUploadError("File content does not match PNG signature.")
    if normalized_type == "image/jpeg" and not data.startswith(b"\xff\xd8\xff"):
        raise InvalidUploadError("File content does not match JPEG signature.")
    if normalized_type == "image/webp" and not (
        len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    ):
        raise InvalidUploadError("File content does not match WebP signature.")

    return _ALLOWED_IMAGE_TYPES[normalized_type]


class NullStorageProvider:
    """Honest no-op adapter used when no object storage backend is configured."""

    backend_name = "none"
    is_configured = False

    def put_image(
        self,
        *,
        organization_id: uuid.UUID,
        purpose: str,
        filename: str,
        content_type: str,
        data: bytes,
    ) -> StoredObject:
        del organization_id, purpose, filename, content_type, data
        raise ServiceUnavailableError(
            "File storage is not configured in this environment. Logo upload is unavailable."
        )

    def read_bytes(self, *, object_key: str) -> bytes:
        del object_key
        raise ServiceUnavailableError("File storage is not configured in this environment.")

    def delete(self, *, object_key: str) -> None:
        del object_key


class LocalDiskStorageProvider:
    """Development/test local filesystem adapter with strict root-containment checks."""

    backend_name = "local"
    is_configured = True

    def __init__(self, *, root_dir: str, max_bytes: int) -> None:
        self._root = Path(root_dir).resolve()
        self._max_bytes = max_bytes
        self._root.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, object_key: str) -> Path:
        if ".." in object_key or object_key.startswith(("/", "\\")):
            raise InvalidUploadError("Invalid object key.")
        target = (self._root / object_key).resolve()
        if not target.is_relative_to(self._root):
            raise InvalidUploadError("Object key escapes storage root.")
        return target

    def put_image(
        self,
        *,
        organization_id: uuid.UUID,
        purpose: str,
        filename: str,
        content_type: str,
        data: bytes,
    ) -> StoredObject:
        ext = validate_image_upload(
            content_type=content_type, data=data, max_bytes=self._max_bytes
        )
        safe_purpose = _SAFE_FILENAME_RE.sub("_", purpose.strip().lower()).strip("_") or "asset"
        safe_name = sanitize_filename(filename)
        key = f"org/{organization_id}/{safe_purpose}/{uuid.uuid4().hex}.{ext}"
        target = self._safe_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

        return StoredObject(
            backend=self.backend_name,
            object_key=key,
            original_filename=safe_name,
            content_type=content_type.split(";")[0].strip().lower(),
            byte_size=len(data),
            sha256_checksum=hashlib.sha256(data).hexdigest(),
        )

    def read_bytes(self, *, object_key: str) -> bytes:
        target = self._safe_path(object_key)
        if not target.is_file():
            raise FileNotFoundError("Stored object not found.")
        return target.read_bytes()

    def delete(self, *, object_key: str) -> None:
        target = self._safe_path(object_key)
        if target.is_file():
            target.unlink()


def build_storage_provider(settings: Settings) -> StorageProvider:
    if settings.STORAGE_PROVIDER == "local":
        return LocalDiskStorageProvider(
            root_dir=settings.STORAGE_LOCAL_ROOT,
            max_bytes=settings.MAX_UPLOAD_BYTES,
        )
    return NullStorageProvider()
