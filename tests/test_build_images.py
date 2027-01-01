"""build.picture_markup / responsiveize_body_images 的单元测试。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build


class PictureMarkupTests(unittest.TestCase):
    def test_webp_variants_produce_picture_source(self):
        markup = build.picture_markup(
            "images/journal-river.jpg", "../", alt="河", sizes=build.BODY_IMAGE_SIZES
        )
        self.assertIn("<picture>", markup, f"有 WebP 变体时应包 <picture>：{markup}")
        self.assertIn('type="image/webp"', markup, f"<source> 应声明 image/webp：{markup}")
        self.assertIn(
            "../static/images/journal-river-w480.webp 480w",
            markup,
            f"srcset 应列出 WebP 变体与宽度描述符：{markup}",
        )
        self.assertIn(
            'src="../static/images/journal-river.jpg"',
            markup,
            f"<img> 兜底应指向原图并带 root 前缀：{markup}",
        )
        self.assertIn(
            'sizes="(max-width: 820px) 100vw, 760px"', markup, f"sizes 应透传：{markup}"
        )
        self.assertIn('width="1536" height="1024"', markup, f"应补内在宽高：{markup}")
        self.assertIn('loading="lazy"', markup, f"默认懒加载：{markup}")
        self.assertLess(
            markup.index("<source"), markup.index("<img"), "<picture> 里 source 应在 img 之前"
        )
        self.assertTrue(markup.endswith("</picture>"), f"标签应闭合：{markup}")

    def test_no_variant_falls_back_to_plain_img(self):
        markup = build.picture_markup("images/island.svg", "", alt="岛")
        self.assertNotIn("<picture>", markup, f"没有变体时不应生成 <picture>：{markup}")
        self.assertTrue(markup.startswith("<img"), f"应退回单张 <img>：{markup}")
        self.assertIn(
            'src="static/images/island.svg"', markup, f"root 为空时不应有前缀：{markup}"
        )
        self.assertIn('alt="岛"', markup, f"alt 应保留：{markup}")

    def test_static_prefix_is_accepted(self):
        with_prefix = build.picture_markup("static/images/journal-river.jpg", "../", alt="河")
        without_prefix = build.picture_markup("images/journal-river.jpg", "../", alt="河")
        self.assertEqual(
            with_prefix,
            without_prefix,
            "传入 static/ 前缀与只传 images/ 相对路径应生成相同标记",
        )

    def test_relative_image_without_directory_gets_images_prefix(self):
        markup = build.picture_markup("journal-river.jpg", "../", alt="河")
        self.assertIn(
            'src="../static/images/journal-river.jpg"',
            markup,
            f"裸文件名应补 images/ 前缀：{markup}",
        )

    def test_external_and_data_urls_stay_single_img(self):
        for url in (
            "https://cdn.example.test/a.jpg",
            "//cdn.example.test/b.jpg",
            "data:image/png;base64,AAAA",
        ):
            with self.subTest(url=url):
                markup = build.picture_markup(url, "../", alt="远程")
                self.assertNotIn("<picture>", markup, f"外链不应被包 <picture>：{markup}")
                self.assertNotIn("static/", markup, f"外链不应加 static/ 前缀：{markup}")
                self.assertIn(f'src="{url}"', markup, f"外链 src 应原样保留：{markup}")

    def test_alt_and_title_are_escaped(self):
        markup = build.picture_markup(
            "images/island.svg", "", alt='He said "hi" & <x>', title='a "t"'
        )
        self.assertIn(
            'alt="He said &quot;hi&quot; &amp; &lt;x&gt;"',
            markup,
            f"alt 里的引号、& 与尖括号必须转义：{markup}",
        )
        self.assertIn('title="a &quot;t&quot;"', markup, f"title 里的引号必须转义：{markup}")

    def test_priority_and_loading_switch(self):
        markup = build.picture_markup(
            "images/island.svg", "", alt="岛", loading="", decoding="", priority=True
        )
        self.assertIn('fetchpriority="high"', markup, f"首屏图应提升优先级：{markup}")
        self.assertNotIn('loading="', markup, "loading 传空串时不应输出该属性")
        self.assertNotIn('decoding="', markup, "decoding 传空串时不应输出该属性")

    def test_empty_path_returns_empty_string(self):
        self.assertEqual(
            build.picture_markup("", "../", alt="空"), "", "空路径应返回空串而不是半截标签"
        )


class ResponsiveizeBodyImagesTests(unittest.TestCase):
    def test_local_image_becomes_picture(self):
        body = '<p><img src="images/journal-river.jpg" alt="河"></p>'
        output = build.responsiveize_body_images(body, "../")
        self.assertIn("<picture>", output, f"正文本地图片应升级为 <picture>：{output}")
        self.assertIn('type="image/webp"', output, f"应带上 WebP source：{output}")
        self.assertIn(
            'src="../static/images/journal-river.jpg"', output, f"应应用 root 前缀：{output}"
        )
        self.assertNotIn('src="images/journal-river.jpg"', output, "原始相对路径应被替换掉")
        self.assertIn('alt="河"', output, f"alt 应保留：{output}")

    def test_no_variant_uses_single_img(self):
        body = '<img src="images/island.svg" alt="岛">'
        output = build.responsiveize_body_images(body, "../")
        self.assertNotIn("<picture>", output, f"没有变体时应保持单张 <img>：{output}")
        self.assertIn(
            '<img src="../static/images/island.svg"', output, f"路径应被规范化：{output}"
        )
        self.assertIn('alt="岛"', output, f"alt 应保留：{output}")

    def test_external_data_and_absolute_paths_untouched(self):
        body = (
            '<img src="https://cdn.example.test/a.jpg" alt="远程">'
            '<img src="//cdn.example.test/b.jpg">'
            '<img src="data:image/png;base64,AAAA">'
            '<img src="/static/images/absolute.jpg">'
        )
        self.assertEqual(
            build.responsiveize_body_images(body, "../"),
            body,
            "外链、data: 与以 / 开头的绝对路径都不应被改写",
        )

    def test_attribute_entities_round_trip(self):
        body = '<img src="images/island.svg" alt="a &quot;b&quot; &amp; c" title="t &gt; 1">'
        output = build.responsiveize_body_images(body, "../")
        self.assertIn(
            'alt="a &quot;b&quot; &amp; c"',
            output,
            f"alt 实体应先还原再统一转义，避免二次转义：{output}",
        )
        self.assertIn('title="t &gt; 1"', output, f"title 应保持正确转义：{output}")

    def test_root_prefix_is_applied_per_page_depth(self):
        body = '<img src="images/island.svg" alt="岛">'
        self.assertIn(
            'src="static/images/island.svg"',
            build.responsiveize_body_images(body, ""),
            "根目录页面的 root 为空",
        )
        self.assertIn(
            'src="../../static/images/island.svg"',
            build.responsiveize_body_images(body, "../../"),
            "深层页面的 root 应逐级拼接",
        )


if __name__ == "__main__":
    unittest.main()
