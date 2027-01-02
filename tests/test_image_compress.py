"""上传后的自动压缩：过大的原图会被缩小并去除元数据，同时生成响应式变体。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # CI 或未装 Pillow 的环境跳过
    Image = None

import workbench


@unittest.skipUnless(Image is not None, "需要本机 Pillow")
class ImageCompressionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="enbx-compress-")
        self.base = Path(self._tmp.name) / "repo"
        self.images = self.base / "static" / "images"
        self.images.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _big_photo(self, name="upload-test.jpg", size=(3000, 2000)):
        image = Image.new("RGB", size)
        pixels = image.load()
        for y in range(0, size[1], 4):
            for x in range(0, size[0], 4):
                color = ((x * 7 + y * 3) % 256, (x * 2 + y * 5) % 256, (x + y) % 256)
                for dy in range(4):
                    for dx in range(4):
                        if x + dx < size[0] and y + dy < size[1]:
                            pixels[x + dx, y + dy] = color
        exif = image.getexif()
        exif[0x010F] = "TestPhone"
        path = self.images / name
        image.save(path, "JPEG", quality=95, exif=exif.tobytes())
        return path

    def test_large_upload_is_compressed_backed_up_and_stripped(self):
        path = self._big_photo()
        before = path.stat().st_size
        result = workbench.optimize_ex(self.base, path)
        after = path.stat().st_size
        self.assertLess(after, before * 0.6, "大图应明显变小")
        self.assertIsNotNone(result["compressed"])
        self.assertEqual(result["compressed"]["before"], before)
        self.assertEqual(result["compressed"]["after"], after)
        backup = self.base / ".studio-state" / "originals" / path.name
        self.assertTrue(backup.is_file(), "原图必须备份到本机")
        self.assertEqual(backup.stat().st_size, before)
        with Image.open(path) as check:
            self.assertLessEqual(max(check.size), 2000)
            self.assertFalse(bool(check.getexif()), "重新编码后不应保留 EXIF")
        record = json.loads((self.base / ".studio-state" / "variants" / (path.name + ".json")).read_text("utf8"))
        self.assertEqual(record["source"], workbench.digest(path))
        self.assertEqual(record["compressed"]["after"], after)
        self.assertTrue(any(name.endswith(".webp") for name in result["variants"]))

    def test_tiny_image_is_left_alone(self):
        path = self.images / "upload-tiny.png"
        Image.new("RGB", (60, 40), (200, 30, 30)).save(path, "PNG")
        before = path.read_bytes()
        result = workbench.optimize_ex(self.base, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertIsNone(result["compressed"])

    def test_animated_or_gif_is_skipped(self):
        path = self.images / "upload-anim.gif"
        frames = [Image.new("RGB", (40, 30), (i * 40, 60, 90)) for i in range(3)]
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=100, loop=0)
        before = path.read_bytes()
        result = workbench.optimize_ex(self.base, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result["variants"], [])

    def test_existing_small_jpeg_keeps_metadata(self):
        path = self.images / "upload-small.jpg"
        image = Image.new("RGB", (80, 60), (10, 120, 200))
        exif = image.getexif()
        exif[0x010F] = "KeepMe"
        image.save(path, "JPEG", quality=90, exif=exif.tobytes())
        before = path.read_bytes()
        result = workbench.optimize_ex(self.base, path)
        self.assertEqual(path.read_bytes(), before)
        self.assertIsNone(result["compressed"])


if __name__ == "__main__":
    unittest.main()
