from __future__ import annotations

import base64
import os
import tempfile
import time
import unittest
from pathlib import Path

from management_api.copilot_attachments import MAX_IMAGES_PER_TURN, ImageStore, image_kind, resolve_images

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
WEBP = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 16


class ImageKindTests(unittest.TestCase):
    def test_images_are_recognized_by_signature_only(self) -> None:
        self.assertEqual([image_kind(data) for data in (PNG, JPEG, WEBP, b"GIF89a" + b"\x00" * 8)], [
            "image/png", "image/jpeg", "image/webp", "image/gif"])
        for data in (b"", b"RIFF\x00\x00\x00\x00WAVE", b"<svg>", PNG[1:]):
            self.assertIsNone(image_kind(data))


class ImageStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.store = ImageStore(self.root, max_bytes=64, ttl_seconds=60)

    def tearDown(self) -> None:
        for path in sorted(self.root.glob("**/*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        self.root.rmdir()

    def test_an_image_round_trips_for_its_owner_only(self) -> None:
        record = self.store.save("user-1", PNG)
        self.assertEqual((record["type"], record["size"]), ("image/png", len(PNG)))
        self.assertEqual(self.store.data_url("user-1", record["id"]), "data:image/png;base64," + base64.b64encode(PNG).decode())
        self.assertIsNone(self.store.data_url("user-2", record["id"]))
        self.assertIsNone(self.store.data_url("user-1", "missing"))

    def test_oversized_and_non_image_uploads_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "not a PNG"):
            self.store.save("user-1", b"not an image")
        with self.assertRaisesRegex(ValueError, "limited to 0 MB"):
            self.store.save("user-1", JPEG + b"\x00" * 64)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_images_outliving_their_ttl_are_dropped_on_the_next_save(self) -> None:
        first = self.store.save("user-1", JPEG)
        stale = next((self.root / "user-1").iterdir())
        os.utime(stale, (time.time() - 120, time.time() - 120))
        second = self.store.save("user-1", PNG)
        self.assertIsNone(self.store.data_url("user-1", first["id"]))
        self.assertIsNotNone(self.store.data_url("user-1", second["id"]))


class ResolveImagesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.store = ImageStore(self.root, max_bytes=1_024, ttl_seconds=60)
        self.first = self.store.save("user-1", PNG)
        self.second = self.store.save("user-1", JPEG)

    def tearDown(self) -> None:
        for path in sorted(self.root.glob("**/*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        self.root.rmdir()

    def test_attached_images_come_first_and_earlier_ones_follow_once(self) -> None:
        images = resolve_images(self.store, "user-1", [
            {"id": self.second["id"], "type": "image/jpeg"},
            {"id": "library.csv", "type": "text/csv"},
        ], [self.first["id"], self.second["id"], "expired"])
        self.assertEqual(images, [
            self.store.data_url("user-1", self.second["id"]),
            self.store.data_url("user-1", self.first["id"]),
        ])

    def test_an_attached_image_that_is_gone_fails_the_turn(self) -> None:
        with self.assertRaisesRegex(ValueError, "no longer available"):
            resolve_images(self.store, "user-1", [{"id": "expired", "type": "image/png"}])

    def test_a_turn_takes_a_bounded_number_of_distinct_images(self) -> None:
        ids = [self.store.save("user-1", JPEG + bytes([index]) + bytes(8))["id"] for index in range(MAX_IMAGES_PER_TURN)]
        self.assertEqual(len(resolve_images(self.store, "user-1", [], ids + ids)), MAX_IMAGES_PER_TURN)
        ids.append(self.store.save("user-1", PNG + bytes(8))["id"])
        with self.assertRaisesRegex(ValueError, f"at most {MAX_IMAGES_PER_TURN} images"):
            resolve_images(self.store, "user-1", [], ids)


if __name__ == "__main__":
    unittest.main()
