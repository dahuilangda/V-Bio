"""Images attached to Copilot turns, kept for the lifetime of the conversation that uses them."""

from __future__ import annotations

import base64
import re
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF8", "gif", "image/gif"),
)
WEBP = ("webp", "image/webp")
MAX_IMAGES_PER_TURN = 6


def image_kind(data: bytes) -> Optional[str]:
    """MIME type of a PNG, JPEG, WebP or GIF image, by its file signature."""
    for signature, _, mime in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return WEBP[1]
    return None


def _segment(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(value or ""))


class ImageStore:
    """Per-user image files under a root directory, dropped once they outlive their time to live."""

    def __init__(self, root: Path, *, max_bytes: int, ttl_seconds: int) -> None:
        self._root = Path(root)
        self._max_bytes = int(max_bytes)
        self._ttl_seconds = int(ttl_seconds)

    def save(self, user_id: str, data: bytes) -> Dict[str, Any]:
        mime = image_kind(data)
        if mime is None:
            raise ValueError("The file is not a PNG, JPEG, WebP or GIF image.")
        if len(data) > self._max_bytes:
            raise ValueError(f"Images are limited to {self._max_bytes // (1024 * 1024)} MB.")
        self.prune()
        image_id = uuid.uuid4().hex
        directory = self._root / _segment(user_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{image_id}.{mime.rsplit('/', 1)[-1]}").write_bytes(data)
        return {"id": image_id, "type": mime, "size": len(data)}

    def data_url(self, user_id: str, image_id: str) -> Optional[str]:
        """The stored image as a data URL, or None once it is gone."""
        for path in (self._root / _segment(user_id)).glob(f"{_segment(image_id)}.*"):
            mime = image_kind(path.read_bytes()[:16])
            if mime:
                return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"
        return None

    def prune(self) -> None:
        deadline = time.time() - self._ttl_seconds
        for path in self._root.glob("*/*"):
            if path.is_file() and path.stat().st_mtime < deadline:
                path.unlink()


def resolve_images(
    store: ImageStore,
    user_id: str,
    attachments: Sequence[Dict[str, Any]],
    earlier_ids: Sequence[str] = (),
) -> List[str]:
    """Data URLs of a turn's attached images followed by the conversation's earlier ones that are still stored."""
    images: List[str] = []
    for attachment in attachments:
        if not str(attachment.get("type") or "").startswith("image/"):
            continue
        url = store.data_url(user_id, str(attachment.get("id") or ""))
        if url is None:
            raise ValueError("An attached image is no longer available. Attach it again.")
        images.append(url)
    for image_id in earlier_ids:
        url = store.data_url(user_id, str(image_id or ""))
        if url and url not in images:
            images.append(url)
    if len(images) > MAX_IMAGES_PER_TURN:
        raise ValueError(f"A turn takes at most {MAX_IMAGES_PER_TURN} images.")
    return images
