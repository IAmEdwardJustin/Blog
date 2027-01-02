"""V4.1 双语、摄影与音乐体验的单元测试。

覆盖：

* ``media_meta``：摄影 / 音乐元数据的白名单解析、GPS / 位置字段丢弃、危险协议与
  ``..`` 路径拦截、空值、转义、markup 复用 library、front matter 往返（配合
  ``build.parse_front_matter``）；
* Studio 前端契约：``studio.html`` 的翻译进度入口 / 弹窗、摄影与音乐输入框、
  不出现 GPS 输入字段；
* ``studio/studio.js`` 的翻译进度纯函数：用 Node DOM stub 加载脚本，验证状态判定、
  统计、行渲染（只写 textContent）、打开文章与「确认已同步」回调；
* ``node --check`` 全部 studio 脚本、``node tools/check_i18n.js`` 字典完整性。

只用标准库；不启动 Studio 服务、不写仓库文件、不访问网络。Node 可执行文件按
``STUDIO_NODE`` / ``NODE`` / ``PATH`` / fnm 安装目录的顺序查找，找不到时跳过需要
Node 的用例（其余用例照常运行）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import build
import library
import media_meta

from tests.support import REPO_ROOT, remove_tree

STUDIO = REPO_ROOT / "studio"
NODE_CHECK_TARGETS = (
    "studio/studio.js",
    "studio/i18n.js",
    "studio/console.js",
    "studio/manager.js",
    "studio/desk.js",
    "studio/books.js",
    "studio/workbench.js",
    "studio/paper.js",
    "studio/find.js",
)

#: 固定时间点：updated_at 的毫秒值（UTC 04:00:00）。
UPDATED_AT = "2027-01-02T12:00:00+08:00"
UPDATED_MS = int(datetime.fromisoformat(UPDATED_AT).timestamp() * 1000)


def find_node() -> str | None:
    """按环境变量、PATH、fnm 安装目录、默认安装路径的顺序找 node.exe。"""

    candidates: list[str | None] = [os.environ.get("STUDIO_NODE"), os.environ.get("NODE"), shutil.which("node")]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend(
            str(path)
            for path in sorted(Path(appdata).glob("fnm/node-versions/*/installation/node.exe"), reverse=True)
        )
    candidates.extend([r"C:\Program Files\nodejs\node.exe", r"C:\Program Files (x86)\nodejs\node.exe"])
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def run_node(node: str, args: list[str], *, stdin: str | None = None, timeout: int = 90):
    """运行 node；统一 UTF-8 解码，返回 CompletedProcess。"""

    return subprocess.run(
        [node, *args],
        cwd=str(REPO_ROOT),
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def studio_list_item(**overrides):
    """构造一条与 /api/posts 列表项形状一致的文章数据（V4.2 起带源文件内容摘要 version）。"""

    post = {
        "slug": "sample",
        "title": "示例文章",
        "title_en": "",
        "summary_en": "",
        "has_zh": True,
        "has_en": False,
        "draft": False,
        "version": "v1",
        "updated_at": UPDATED_AT,
    }
    post.update(overrides)
    return post


def studio_full_post(**overrides):
    """构造一条完整文章（/api/posts/<slug> 或保存回包形状：带 content / content_en）。"""

    post = {
        "slug": "sample",
        "title": "示例文章",
        "summary": "中文摘要",
        "content": "中文正文",
        "title_en": "Sample Post",
        "summary_en": "English summary",
        "content_en": "English body.",
        "has_zh": True,
        "has_en": True,
        "draft": False,
        "version": "v1",
        "updated_at": UPDATED_AT,
    }
    post.update(overrides)
    return post


# ---------------------------------------------------------------------------
# media_meta：摄影元数据解析
# ---------------------------------------------------------------------------


class AlbumMetaParseTests(unittest.TestCase):
    def test_whitelisted_dict_is_kept_in_canonical_order(self):
        meta = {
            "caption": "秋日午后，窗边的光。",
            "camera": "Nikon FM2",
            "shot_date": "2025-10-01",
            "lens": "50mm f/1.4",
            "film": "Kodak Portra 400",
        }
        parsed = media_meta.parse_album_meta(meta)
        self.assertEqual(list(parsed), ["shot_date", "camera", "lens", "film", "caption"])
        self.assertEqual(parsed["camera"], "Nikon FM2")
        self.assertEqual(parsed["caption"], "秋日午后，窗边的光。")

    def test_gps_and_location_fields_are_dropped(self):
        meta = {
            "shot_date": "2025-10-01",
            "camera": "Nikon FM2",
            "gps": "30.5728,104.0668",
            "location": "成都 · 玉林路",
            "lat": 30.5728,
            "latitude": 30.5728,
            "lng": 104.0668,
            "longitude": 104.0668,
            "coordinates": "30.5728N 104.0668E",
            "altitude": 500,
            "city": "成都",
            "address": "某条街 1 号",
            "geo": {"lat": 30.5728, "lng": 104.0668},
        }
        parsed = media_meta.parse_album_meta(meta)
        self.assertEqual(parsed, {"shot_date": "2025-10-01", "camera": "Nikon FM2"})
        dumped = json.dumps(parsed, ensure_ascii=False)
        for leaked in ("30.5728", "104.0668", "成都", "玉林路", "某条街", "gps", "location", "coordinates", "altitude", "city", "address"):
            self.assertNotIn(leaked, dumped, f"位置字段 {leaked} 不应出现在解析结果里")

    def test_only_location_fields_yields_empty_dict(self):
        meta = {"gps": "30.5,104.0", "location": "成都", "lat": 30.5, "lng": 104.0, "geo": {"lat": 1}}
        self.assertEqual(media_meta.parse_album_meta(meta), {})

    def test_front_matter_list_of_key_value_pairs(self):
        value = [
            "shot_date=2025-10-01",
            'camera=Nikon FM2 "silver"',
            "lens=50mm f/1.4",
            "film=Kodak Portra 400",
            "caption=秋日午后，窗边的光。",
            "gps=30.5728,104.0668",
            "location=成都",
        ]
        parsed = media_meta.parse_album_meta(value)
        self.assertEqual(parsed["shot_date"], "2025-10-01")
        self.assertEqual(parsed["camera"], 'Nikon FM2 "silver"')
        self.assertEqual(parsed["caption"], "秋日午后，窗边的光。")
        self.assertNotIn("gps", parsed)
        self.assertNotIn("location", parsed)

    def test_value_may_contain_equals_and_colons(self):
        parsed = media_meta.parse_album_meta(["caption=a=b: c", "camera=X:Y"])
        self.assertEqual(parsed["caption"], "a=b: c")
        self.assertEqual(parsed["camera"], "X:Y")

    def test_json_string_and_flow_map_string(self):
        self.assertEqual(
            media_meta.parse_album_meta('{"shot_date": "2025-10-01", "gps": "1,2", "camera": "FM2"}'),
            {"shot_date": "2025-10-01", "camera": "FM2"},
        )
        self.assertEqual(
            media_meta.parse_album_meta('{shot_date: "2025-10-01", caption: "秋日，窗边", location: "成都"}'),
            {"shot_date": "2025-10-01", "caption": "秋日，窗边"},
        )

    def test_semicolon_and_newline_separated_string(self):
        self.assertEqual(
            media_meta.parse_album_meta("shot_date=2025-10-01; camera=Nikon FM2\nfilm=Tri-X 400"),
            {"shot_date": "2025-10-01", "camera": "Nikon FM2", "film": "Tri-X 400"},
        )

    def test_comma_separated_single_line_only_when_every_chunk_is_a_pair(self):
        self.assertEqual(
            media_meta.parse_album_meta("shot_date=2025-10-01, camera=Nikon FM2"),
            {"shot_date": "2025-10-01", "camera": "Nikon FM2"},
        )
        # caption 自身带逗号时不会被切碎。
        self.assertEqual(
            media_meta.parse_album_meta("camera=Nikon FM2; caption=秋日午后，窗边的光。"),
            {"camera": "Nikon FM2", "caption": "秋日午后，窗边的光。"},
        )

    def test_keys_are_normalised_and_unknown_keys_ignored(self):
        parsed = media_meta.parse_album_meta({"Shot-Date": "2025-10-01", "CAMERA": "FM2", "rating": "5", "tags": ["a"]})
        self.assertEqual(parsed, {"shot_date": "2025-10-01", "camera": "FM2"})

    def test_empty_values_and_non_scalars_are_skipped(self):
        for value in (
            None,
            True,
            [],
            {},
            {"camera": "", "lens": "   ", "film": None, "caption": ["x"], "shot_date": {"a": 1}},
        ):
            with self.subTest(value=value):
                self.assertEqual(media_meta.parse_album_meta(value), {})

    def test_numeric_values_are_stringified(self):
        self.assertEqual(media_meta.parse_album_meta({"shot_date": 20251001}), {"shot_date": "20251001"})

    def test_whitespace_and_control_characters_are_cleaned(self):
        parsed = media_meta.parse_album_meta({"camera": "  Nikon\n\tFM2  ", "caption": "a\x00b"})
        self.assertEqual(parsed["camera"], "Nikon FM2")
        self.assertEqual(parsed["caption"], "a b")

    def test_values_are_capped(self):
        parsed = media_meta.parse_album_meta({"caption": "长" * 800})
        self.assertEqual(len(parsed["caption"]), media_meta.MAX_VALUE_LENGTH)


# ---------------------------------------------------------------------------
# media_meta：音乐元数据解析
# ---------------------------------------------------------------------------


class MusicMetaParseTests(unittest.TestCase):
    def test_info_fields_and_relative_links(self):
        parsed = media_meta.parse_music_meta(
            {
                "work": "夜曲",
                "artist": "Edward",
                "album": "夜曲集",
                "year": 2026,
                "score": "static/music/nocturne.pdf",
                "audio": "static/录音/夜曲.mp3",
                "notes": "posts/nocturne.html",
            }
        )
        self.assertEqual(
            parsed,
            {
                "work": "夜曲",
                "artist": "Edward",
                "album": "夜曲集",
                "year": "2026",
                "score": "static/music/nocturne.pdf",
                "audio": "static/录音/夜曲.mp3",
                "notes": "posts/nocturne.html",
            },
        )
        self.assertEqual(list(parsed), list(media_meta.MUSIC_KEYS))

    def test_http_and_https_links_are_allowed(self):
        parsed = media_meta.parse_music_meta(
            {
                "audio": "https://example.com/nocturne.mp3",
                "score": "http://example.com/score.pdf?x=1#page=2",
                "notes": "https://example.com/notes",
            }
        )
        self.assertEqual(parsed["audio"], "https://example.com/nocturne.mp3")
        self.assertEqual(parsed["score"], "http://example.com/score.pdf?x=1#page=2")
        self.assertEqual(parsed["notes"], "https://example.com/notes")

    def test_dangerous_protocols_and_traversal_are_dropped(self):
        for value in (
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            " javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "file:///C:/secret.pdf",
            "mailto:someone@example.com",
            "//evil.example/score.pdf",
            "../secret.pdf",
            "static/../../secret.pdf",
            "%2e%2e/secret.pdf",
            "static/%2e%2e/%2e%2e/secret.pdf",
            "static/%2f..%2fsecret.pdf",
            "static\\secret.pdf",
            "#only-fragment",
            "?only=query",
            "https://exa mple.com/score.pdf",
            "   ",
        ):
            with self.subTest(value=value):
                parsed = media_meta.parse_music_meta({"score": value, "audio": "static/music/ok.mp3"})
                self.assertNotIn("score", parsed, f"危险链接不应保留：{value!r}")
                self.assertEqual(parsed.get("audio"), "static/music/ok.mp3", "同组里合法的字段仍应保留")

    def test_relative_paths_are_normalised_without_leading_dot_or_slash(self):
        self.assertEqual(media_meta.parse_music_meta({"score": "/static/x.pdf"})["score"], "static/x.pdf")
        self.assertEqual(media_meta.parse_music_meta({"score": "./static/x.pdf"})["score"], "static/x.pdf")
        self.assertEqual(
            media_meta.parse_music_meta({"score": "static/乐谱/第一页 乐谱.pdf"})["score"],
            "static/乐谱/第一页 乐谱.pdf",
        )

    def test_year_must_be_four_digits(self):
        for bad in ("26", "20266", "abcd", "2026 年", "２０２６", -1):
            with self.subTest(year=bad):
                self.assertNotIn("year", media_meta.parse_music_meta({"work": "夜曲", "year": bad}))
        for good in ("2026", 2026, " 1999 "):
            with self.subTest(year=good):
                self.assertIn("year", media_meta.parse_music_meta({"work": "夜曲", "year": good}))

    def test_unknown_fields_are_dropped(self):
        parsed = media_meta.parse_music_meta(
            {"work": "夜曲", "gps": "30.5,104.0", "location": "成都", "video": "x.mp4", "bpm": 72}
        )
        self.assertEqual(parsed, {"work": "夜曲"})

    def test_empty_or_non_mapping_returns_empty_dict(self):
        for value in (None, True, [], {}, "x", {"work": "  ", "audio": "javascript:void(0)", "year": "x"}):
            with self.subTest(value=value):
                self.assertEqual(media_meta.parse_music_meta(value), {})

    def test_front_matter_list_and_json_string(self):
        self.assertEqual(
            media_meta.parse_music_meta(["work=夜曲", "artist=Edward", "year=2026", "score=static/music/a.pdf"]),
            {"work": "夜曲", "artist": "Edward", "year": "2026", "score": "static/music/a.pdf"},
        )
        self.assertEqual(
            media_meta.parse_music_meta('{"work": "夜曲", "audio": "javascript:alert(1)", "year": "2026"}'),
            {"work": "夜曲", "year": "2026"},
        )


# ---------------------------------------------------------------------------
# media_meta：渲染
# ---------------------------------------------------------------------------


class AlbumMarkupTests(unittest.TestCase):
    def test_reuses_library_output_for_clean_meta(self):
        meta = {
            "shot_date": "2025-10-01",
            "camera": "Nikon FM2",
            "lens": "50mm f/1.4",
            "film": "Kodak Portra 400",
            "caption": "秋日午后，窗边的光。",
        }
        self.assertEqual(media_meta.album_markup(meta), library.album_meta_markup(meta))

    def test_gps_is_never_rendered(self):
        clean = {"shot_date": "2025-10-01", "camera": "Nikon FM2"}
        meta = dict(clean, gps="30.5728,104.0668", location="成都 · 玉林路", coordinates="30.5728N 104.0668E", lat=30.5728)
        out = media_meta.album_markup(meta)
        self.assertEqual(out, library.album_meta_markup(clean))
        for leaked in ("30.5728", "104.0668", "成都", "玉林路", "gps", "location", "coordinates"):
            self.assertNotIn(leaked, out)

    def test_values_are_escaped(self):
        out = media_meta.album_markup({"camera": 'Fujifilm <X-T5> & "friends"', "caption": "<script>alert(1)</script>"})
        self.assertNotIn("<script", out)
        self.assertNotIn("<X-T5>", out)
        self.assertIn("Fujifilm &lt;X-T5&gt; &amp; &quot;friends&quot;", out)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", out)

    def test_empty_or_location_only_returns_empty_string(self):
        for meta in (None, "x", [], {}, {"camera": "", "lens": "   "}, {"gps": "30.5,104.0", "location": "成都"}):
            with self.subTest(meta=meta):
                self.assertEqual(media_meta.album_markup(meta), "")

    def test_accepts_front_matter_list(self):
        out = media_meta.album_markup(["camera=Nikon FM2", "gps=30.5,104.0"])
        self.assertIn("<dd>Nikon FM2</dd>", out)
        self.assertNotIn("30.5", out)

    def test_english_labels_and_gps_still_dropped(self):
        clean = {
            "shot_date": "2025-10-01",
            "camera": "Nikon FM2",
            "lens": "50mm f/1.4",
            "film": "Kodak Portra 400",
            "caption": "Autumn light by the window.",
        }
        meta = dict(
            clean,
            gps="30.5728,104.0668",
            location="成都 · 玉林路",
            lat=30.5728,
            lng=104.0668,
            coordinates="30.5728N 104.0668E",
            altitude=500,
        )
        out = media_meta.album_markup(meta, lang="en")
        rows = re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", out)
        self.assertEqual(
            rows,
            [
                ("Shot", "2025-10-01"),
                ("Camera", "Nikon FM2"),
                ("Lens", "50mm f/1.4"),
                ("Film", "Kodak Portra 400"),
                ("Caption", "Autumn light by the window."),
            ],
        )
        self.assertEqual(out, media_meta.album_markup(clean, lang="en"), "英文标签下 GPS / 位置字段同样必须完全忽略")
        self.assertEqual(out, library.album_meta_markup(clean, lang="en"))
        for leaked in ("30.5728", "104.0668", "成都", "玉林路", "gps", "location", "coordinates", "altitude", "拍摄时间", "相机"):
            self.assertNotIn(leaked, out, f"英文摄影元数据不应输出 {leaked}")
        # 默认（不传 lang）保持 V4.1 的中文标签；显式 lang="zh" 同理。
        zh = media_meta.album_markup({"camera": "Nikon FM2"})
        self.assertEqual(zh, '<dl class="album-meta"><div class="album-meta-row"><dt>相机</dt><dd>Nikon FM2</dd></div></dl>')
        self.assertEqual(media_meta.album_markup({"camera": "Nikon FM2"}, lang="zh"), zh)
        # 只有位置字段时，英文下也返回空串。
        self.assertEqual(media_meta.album_markup({"gps": "30.5,104.0", "location": "成都"}, lang="en"), "")


class MusicMarkupTests(unittest.TestCase):
    def test_info_rows_are_rendered_and_escaped(self):
        out = media_meta.music_markup(
            {"work": "夜曲 <Nocturne>", "artist": 'Edward & "friends"', "album": "夜曲集", "year": "2026"}
        )
        self.assertTrue(out.startswith('<dl class="music-meta">'))
        self.assertTrue(out.endswith("</dl>"))
        rows = re.findall(r'<div class="music-meta-row"><dt>(.*?)</dt><dd>(.*?)</dd></div>', out)
        self.assertEqual(
            rows,
            [
                ("作品", "夜曲 &lt;Nocturne&gt;"),
                ("艺术家", "Edward &amp; &quot;friends&quot;"),
                ("专辑", "夜曲集"),
                ("发行年份", "2026"),
            ],
        )
        self.assertNotIn("<Nocturne>", out)
        self.assertNotIn("<script", out)

    def test_relative_links_match_library_output(self):
        meta = {"score": "static/music/nocturne.pdf", "audio": "static/录音/夜曲.mp3", "notes": "posts/nocturne.html"}
        out = media_meta.music_markup(meta)
        self.assertEqual(out, library.music_links_markup(meta))
        self.assertTrue(out.startswith('<ul class="music-links"'))
        self.assertIn('href="static/%E5%BD%95%E9%9F%B3/%E5%A4%9C%E6%9B%B2.mp3"', out)

    def test_external_http_links_are_rendered_with_rel_noopener(self):
        out = media_meta.music_markup(
            {"audio": "https://example.com/nocturne.mp3", "score": "static/music/a.pdf", "notes": "http://example.com/notes"}
        )
        self.assertIn('<ul class="music-links"', out, "站内相对链接仍由 library.music_links_markup 渲染")
        self.assertIn('href="static/music/a.pdf"', out)
        self.assertIn('class="music-links music-links--external"', out)
        self.assertIn('href="https://example.com/nocturne.mp3" data-music-kind="audio" target="_blank" rel="noopener noreferrer"', out)
        self.assertIn('href="http://example.com/notes" data-music-kind="notes" target="_blank" rel="noopener noreferrer"', out)
        # 外链列表里的顺序固定为 score / audio / notes。
        external = out.split('music-links--external', 1)[1]
        self.assertLess(external.index("data-music-kind=\"audio\""), external.index("data-music-kind=\"notes\""))

    def test_only_external_links_has_no_relative_list(self):
        out = media_meta.music_markup({"audio": "https://example.com/a.mp3"})
        self.assertNotIn('<ul class="music-links" aria-label', out)
        self.assertIn('class="music-links music-links--external"', out)

    def test_dangerous_links_are_never_rendered(self):
        for value in (
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "vbscript:msgbox(1)",
            "//evil.example/x.pdf",
            "../secret.pdf",
            "static/../../secret.pdf",
        ):
            with self.subTest(value=value):
                out = media_meta.music_markup({"score": value, "work": "夜曲"})
                self.assertNotIn("javascript:", out)
                self.assertNotIn("data:", out)
                self.assertNotIn("evil.example", out)
                self.assertNotIn("secret", out)
                self.assertNotIn('data-music-kind="score"', out)
                self.assertIn("<dd>夜曲</dd>", out, "非法链接被丢弃，但合法的作品信息仍应渲染")

    def test_only_dangerous_or_empty_fields_returns_empty_string(self):
        for meta in (
            None,
            "x",
            [],
            {},
            {"score": "", "audio": None, "work": "  "},
            {"score": "javascript:void(0)", "year": "abcd"},
            {"gps": "30.5,104.0", "location": "成都"},
        ):
            with self.subTest(meta=meta):
                self.assertEqual(media_meta.music_markup(meta), "")

    def test_quotes_in_info_and_links_cannot_break_attributes(self):
        out = media_meta.music_markup({"work": '"><script>alert(1)</script>', "audio": 'https://example.com/a"onmouseover="alert(1)'})
        self.assertNotIn("<script", out)
        self.assertNotIn('onmouseover="', out)
        self.assertIn("&lt;script&gt;", out)

    def test_info_only_and_links_only(self):
        info = media_meta.music_markup({"work": "夜曲"})
        self.assertEqual(info, '<dl class="music-meta"><div class="music-meta-row"><dt>作品</dt><dd>夜曲</dd></div></dl>')
        links = media_meta.music_markup({"score": "static/music/a.pdf"})
        self.assertEqual(links, library.music_links_markup({"score": "static/music/a.pdf"}))

    def test_english_labels_for_info_and_links(self):
        meta = {
            "work": "Nocturne",
            "artist": "Edward",
            "album": "Nocturnes",
            "year": "2026",
            "score": "static/music/a.pdf",
            "audio": "https://example.com/a.mp3",
            "notes": "posts/nocturne.html",
            "gps": "30.5728,104.0668",
            "location": "成都",
        }
        out = media_meta.music_markup(meta, lang="en")
        rows = re.findall(r'<div class="music-meta-row"><dt>(.*?)</dt><dd>(.*?)</dd></div>', out)
        self.assertEqual(
            rows,
            [("Work", "Nocturne"), ("Artist", "Edward"), ("Album", "Nocturnes"), ("Year", "2026")],
        )
        self.assertIn('data-music-kind="score">Score</a>', out)
        self.assertIn('data-music-kind="notes">Notes</a>', out)
        self.assertIn('data-music-kind="audio" target="_blank" rel="noopener noreferrer">Recording</a>', out)
        self.assertIn('aria-label="Related score and recording"', out)
        for leaked in ("30.5728", "104.0668", "成都", "gps", "location", "作品", "艺术家", "专辑", "发行年份", "乐谱", "录音", "手记", "关联乐谱与录音"):
            self.assertNotIn(leaked, out, f"英文音乐元数据不应输出 {leaked}")
        # 站内相对链接部分与 library.music_links_markup(lang="en") 完全一致。
        self.assertEqual(
            media_meta.music_markup({"score": "static/music/a.pdf", "notes": "posts/nocturne.html"}, lang="en"),
            library.music_links_markup({"score": "static/music/a.pdf", "notes": "posts/nocturne.html"}, lang="en"),
        )
        # 默认 / lang="zh" 保持中文旧行为。
        zh = media_meta.music_markup({"work": "夜曲", "score": "static/music/a.pdf"})
        self.assertIn("<dt>作品</dt><dd>夜曲</dd>", zh)
        self.assertIn('data-music-kind="score">乐谱</a>', zh)
        self.assertEqual(media_meta.music_markup({"work": "夜曲", "score": "static/music/a.pdf"}, lang="zh"), zh)
        self.assertIn('data-music-kind="score">Score</a>', media_meta.music_markup({"score": "static/music/a.pdf"}, lang="en"))

    def test_english_markup_still_escapes_and_rejects_dangerous_links(self):
        out = media_meta.music_markup(
            {"work": '"><script>alert(1)</script>', "audio": 'https://example.com/a"onmouseover="alert(1)', "score": "javascript:alert(1)"},
            lang="en",
        )
        self.assertNotIn("<script", out)
        self.assertNotIn('onmouseover="', out)
        self.assertNotIn("javascript:", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertNotIn('data-music-kind="score"', out)
        for value in ("data:text/html,<script>alert(1)</script>", "//evil.example/x.pdf", "../secret.pdf", "static/../../secret.pdf"):
            with self.subTest(value=value):
                bad = media_meta.music_markup({"score": value, "work": "Nocturne"}, lang="en")
                self.assertNotIn('data-music-kind="score"', bad)
                self.assertNotIn("secret", bad)
                self.assertNotIn("evil.example", bad)
                self.assertIn("<dd>Nocturne</dd>", bad)


# ---------------------------------------------------------------------------
# media_meta 与 front matter 的往返（build.parse_front_matter 的 YAML 子集）
# ---------------------------------------------------------------------------


class FrontMatterRoundTripTests(unittest.TestCase):
    def test_indented_list_format_survives_build_parser(self):
        album = {
            "shot_date": "2025-10-01",
            "camera": 'Nikon "FM2"',
            "lens": "50mm f/1.4",
            "film": "Kodak Portra 400",
            "caption": "秋日午后，窗边的光。",
        }
        music = {
            "work": "夜曲",
            "artist": "Edward",
            "album": "夜曲集",
            "year": "2026",
            "score": "static/music/nocturne.pdf",
            "audio": "https://example.com/nocturne.mp3",
        }
        lines = ["---", "title: 测试", "date: 2027-01-02"]
        lines.append("album:")
        lines.extend(f"  - {json.dumps(line, ensure_ascii=False)}" for line in media_meta.album_front_matter(album))
        lines.append("music:")
        lines.extend(f"  - {json.dumps(line, ensure_ascii=False)}" for line in media_meta.music_front_matter(music))
        lines.extend(["---", "", "正文。", ""])
        meta, body = build.parse_front_matter("\n".join(lines))
        self.assertEqual(body.strip(), "正文。")
        self.assertIsInstance(meta["album"], list)
        self.assertIsInstance(meta["music"], list)
        self.assertEqual(media_meta.parse_album_meta(meta["album"]), album)
        self.assertEqual(media_meta.parse_music_meta(meta["music"]), music)

    def test_inline_list_format_survives_build_parser(self):
        album = {"camera": "Nikon FM2", "caption": "a, b"}
        music = {"work": "夜曲", "score": "static/music/a b.pdf"}
        album_items = ", ".join(json.dumps(line, ensure_ascii=False) for line in media_meta.album_front_matter(album))
        music_items = ", ".join(json.dumps(line, ensure_ascii=False) for line in media_meta.music_front_matter(music))
        text = f"---\ntitle: 测试\nalbum: [{album_items}]\nmusic: [{music_items}]\n---\n\n正文。\n"
        meta, _ = build.parse_front_matter(text)
        self.assertEqual(media_meta.parse_album_meta(meta["album"]), album)
        self.assertEqual(media_meta.parse_music_meta(meta["music"]), music)

    def test_front_matter_helpers_skip_empty_and_gps(self):
        self.assertEqual(media_meta.album_front_matter({"camera": "FM2", "gps": "30.5,104.0", "lens": " "}), ["camera=FM2"])
        self.assertEqual(
            media_meta.music_front_matter({"work": "夜曲", "score": "javascript:alert(1)", "gps": "x", "year": "20"}),
            ["work=夜曲"],
        )
        self.assertEqual(media_meta.album_front_matter(None), [])
        self.assertEqual(media_meta.music_front_matter([]), [])

    def test_front_matter_lines_round_trip_through_own_parser(self):
        album = {"shot_date": "2025-10-01", "camera": "Nikon FM2", "caption": "a=b; c"}
        music = {"work": "夜曲", "artist": "Edward", "year": "2026", "audio": "https://example.com/a.mp3"}
        self.assertEqual(media_meta.parse_album_meta(media_meta.album_front_matter(album)), album)
        self.assertEqual(media_meta.parse_music_meta(media_meta.music_front_matter(music)), music)


# ---------------------------------------------------------------------------
# Studio 静态契约
# ---------------------------------------------------------------------------


class StudioHtmlContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STUDIO / "studio.html").read_text(encoding="utf-8")
        cls.js = (STUDIO / "studio.js").read_text(encoding="utf-8")
        cls.css = (STUDIO / "studio.css").read_text(encoding="utf-8")
        cls.i18n = (STUDIO / "i18n.js").read_text(encoding="utf-8")

    def test_translation_panel_dialog_and_triggers_exist(self):
        for needle in (
            'data-translation-panel',
            'data-translation-heading',
            'data-translation-intro',
            'data-translation-summary',
            'data-translation-list',
            'data-translation-refresh',
            'data-translation-close',
        ):
            self.assertIn(needle, self.html, f"studio.html 缺少 {needle}")
        self.assertGreaterEqual(self.html.count("data-translation-progress"), 2, "侧栏与写作工具区都应有翻译进度入口")
        # 弹窗放在其它 dialog 之后、脚本之前，不占用常驻布局。
        self.assertLess(self.html.index("data-translation-panel"), self.html.index('src="/studio/studio.js"'))
        # 入口按钮不是常驻大块：只是普通按钮。
        for match in re.finditer(r"<button[^>]*data-translation-progress[^>]*>", self.html):
            self.assertNotIn("style=", match.group(0))

    def test_album_inputs_exist_and_only_whitelisted_fields(self):
        for field in ("shot-date", "camera", "lens", "film", "caption"):
            self.assertIn(f'data-album-{field}', self.html, f"缺少摄影字段 data-album-{field}")
        self.assertEqual(len(re.findall(r"data-album-[a-z-]+", self.html)), 5, "摄影输入框只应有五个白名单字段")
        # 说明文字允许提醒「不采集 GPS」，但不能有任何 GPS / 位置输入框。
        self.assertIsNone(
            re.search(r"data-(?:album|music)-(?:gps|lat|lng|latitude|longitude|location|coordinates|altitude|city|address|geo)", self.html),
            "不得为 GPS / 位置新增输入字段",
        )
        self.assertIsNone(re.search(r'name="(?:gps|lat|lng|location|coordinates|altitude)"', self.html))

    def test_music_inputs_exist(self):
        for field in ("work", "artist", "album", "year", "score", "audio", "notes"):
            self.assertIn(f'data-music-{field}', self.html, f"缺少音乐字段 data-music-{field}")
        self.assertEqual(len(re.findall(r"data-music-[a-z-]+", self.html)), 7, "音乐输入框只应有七个白名单字段")

    def test_meta_fields_live_inside_details_panel(self):
        start = self.html.index('id="article-details"')
        end = self.html.index('<div class="writing-tools">', start)
        details = self.html[start:end]
        for field in ("data-album-shot-date", "data-music-work"):
            self.assertIn(field, details, f"{field} 应位于「摘要与封面」details 面板内")

    def test_scripts_load_i18n_before_studio(self):
        self.assertLess(self.html.index('src="/studio/i18n.js"'), self.html.index('src="/studio/studio.js"'))

    def test_no_inline_event_handlers_in_new_markup(self):
        for needle in ("data-translation-progress", "data-album-", "data-music-", "data-translation-panel"):
            start = 0
            while True:
                index = self.html.find(needle, start)
                if index == -1:
                    break
                window = self.html[max(0, index - 400): index + 400]
                self.assertIsNone(re.search(r"\son[a-z]+\s*=", window), f"{needle} 附近不应有内联事件属性")
                start = index + len(needle)

    def test_studio_js_uses_text_content_not_html_strings(self):
        self.assertNotIn("innerHTML", self.js, "studio.js 不应使用 innerHTML 注入内容")
        self.assertNotIn("outerHTML", self.js)
        self.assertNotIn("insertAdjacentHTML", self.js)
        for needle in (
            "StudioTranslation",
            "edward-translation-sync:",
            "rememberTranslationSync",
            "translationStatus",
            "renderTranslationRows",
            "album_meta",
            "music_meta",
            "data-translation-progress",
        ):
            self.assertIn(needle, self.js, f"studio.js 缺少 {needle}")

    def test_css_has_panel_and_meta_styles(self):
        for needle in (".translation-panel", ".translation-row", ".translation-badge", ".meta-grid", ".details-field--album", ".details-field--music"):
            self.assertIn(needle, self.css, f"studio.css 缺少 {needle}")

    def test_i18n_keys_used_by_studio_exist_in_both_languages(self):
        dictionary = {}
        for match in re.finditer(r'"([A-Za-z0-9_.]+)"\s*:\s*\{\s*zh:\s*"((?:[^"\\]|\\.)*)"\s*,\s*en:\s*"((?:[^"\\]|\\.)*)"\s*\}', self.i18n):
            dictionary[match.group(1)] = (match.group(2), match.group(3))
        self.assertGreaterEqual(len(dictionary), 30, "studio/i18n.js 字典解析异常")
        used = set(re.findall(r'StudioI18n\.t\(\s*"([^"]+)"', self.js))
        for key in sorted(used):
            self.assertIn(key, dictionary, f"studio.js 引用了不存在的 i18n 键 {key}")
        for key in (
            "sidebar.bilingual",
            "editor.translation.missing",
            "editor.translation.hint",
            "translation.title",
            "translation.intro",
            "translation.note",
            "translation.refresh",
            "translation.close",
            "translation.empty",
            "translation.untitled",
            "translation.openHint",
            "translation.confirm",
            "translation.confirmHint",
            "translation.summary.total",
            "translation.syncAt",
            "translation.toast.confirmed",
            "translation.toast.confirmedBody",
            "translation.detail.untranslated",
            "translation.detail.partial",
            "translation.detail.draft",
            "translation.detail.done",
            "translation.detail.stale",
            "translation.detail.unverified",
            "meta.music.invalidLinkTitle",
            "meta.music.invalidLinkBody",
            "meta.music.invalidYearTitle",
            "meta.music.invalidYearBody",
        ):
            self.assertIn(key, dictionary, f"缺少 i18n 键 {key}")
        for status in ("untranslated", "in_progress", "done", "stale", "unverified"):
            key = f"translation.status.{status}"
            self.assertIn(key, dictionary, f"缺少状态文案 {key}")
        for key, (zh, en) in dictionary.items():
            with self.subTest(key=key):
                self.assertTrue(zh.strip(), f"{key} 缺中文")
                self.assertTrue(en.strip(), f"{key} 缺英文")
                if key.startswith("translation."):
                    self.assertNotEqual(zh, en, f"{key} 的中英文不应完全相同")

    def test_english_editor_no_longer_hardcodes_chinese_missing_hint(self):
        # 缺译徽章与提示按编辑语言取文案；英文编辑态不再固定中文。
        self.assertIn('StudioI18n.t("editor.translation.missing", english)', self.js)
        self.assertIn('StudioI18n.t("editor.translation.hint", english)', self.js)
        # 双语徽章走字典，不再是内联中文三元。
        self.assertNotIn('post.has_zh ? "双语" : "EN"', self.js)
        self.assertIn('StudioI18n.t("sidebar.bilingual", uiIsEnglish())', self.js)


# ---------------------------------------------------------------------------
# Node 侧：语法、i18n 与翻译进度纯函数
# ---------------------------------------------------------------------------

NODE_HARNESS = r'''
"use strict";
const fs = require("fs");
const vm = require("vm");

const studioPath = process.argv[2];
const i18nPath = process.argv[3];
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const store = new Map();
const fakeStorage = {
  getItem: (key) => (store.has(String(key)) ? store.get(String(key)) : null),
  setItem: (key, value) => { store.set(String(key), String(value)); },
  removeItem: (key) => { store.delete(String(key)); },
};

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.className = "";
    this._text = "";
    this.type = "";
    this.title = "";
    this.parentNode = null;
  }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map((child) => child.textContent).join(""); }
  appendChild(child) { this.children.push(child); child.parentNode = this; return child; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { (this.listeners.click || []).slice().forEach((fn) => fn({ target: this, currentTarget: this })); }
}

const sandbox = {
  console,
  localStorage: fakeStorage,
  navigator: { platform: "Win32", userAgent: "node-test" },
  document: {
    documentElement: { lang: "zh-CN", getAttribute: () => null, setAttribute: () => {} },
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => new FakeNode(tag),
  },
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(i18nPath, "utf8"), sandbox, { filename: "i18n.js" });
vm.runInContext(fs.readFileSync(studioPath, "utf8"), sandbox, { filename: "studio.js" });

const T = sandbox.window.StudioTranslation;
if (!T || typeof T.translationStatus !== "function") {
  console.error("studio.js 没有导出 window.StudioTranslation.translationStatus");
  process.exit(2);
}

function serialize(node) {
  return {
    tag: node.tagName.toLowerCase(),
    className: node.className,
    attrs: Object.assign({}, node.attributes),
    text: node.textContent,
    type: node.type || "",
    title: node.title || "",
    children: node.children.map(serialize),
  };
}
function walk(node, out) { out.push(node); node.children.forEach((child) => walk(child, out)); return out; }

const output = {};

/* V4.2：statusCases 用 record 描述本机记录：null / "self"（由 recordPost 或 post 现场生成
   V4.2 记录）/ 对象（原样传入）/ 数字（V4.1 旧时间戳，只应得到「待核对」）。 */
function statusRecordFor(item) {
  if (item.record === "self") {
    return T.buildSyncRecord(item.recordPost || item.post, { now: "2027-01-02T04:00:00.000Z" });
  }
  return item.record === undefined ? null : item.record;
}

output.statuses = input.statusCases.map((item) => {
  const record = statusRecordFor(item);
  const status = T.translationStatus(item.post, record);
  return {
    status: status,
    detailZh: T.translationDetail(item.post, status, false),
    detailEn: T.translationDetail(item.post, status, true),
  };
});

output.panels = input.panels.map((panel) => {
  /* V4.2：records[slug] = "auto"（按当前列表项生成记录）| "auto-old"（旧 version 的记录）
     | 记录对象；legacy[slug] = V4.1 旧时间戳（毫秒）。panel.syncAt 仍支持 V4.1 注入方式。 */
  const records = panel.records || {};
  const legacy = panel.legacy || {};
  const findPost = (slug) => (panel.posts || []).find((post) => post && String(post.slug || "") === slug) || {};
  const recordLookup = (slug) => {
    const spec = records[slug];
    if (spec === "auto") return T.buildSyncRecord(findPost(slug), { now: "2027-01-02T04:00:00.000Z" });
    if (spec === "auto-old") {
      const base = findPost(slug);
      return T.buildSyncRecord(Object.assign({}, base, { version: "old-version-" + String(base.version || "") }), { now: "2027-01-02T04:00:00.000Z" });
    }
    return spec && typeof spec === "object" ? spec : null;
  };
  const legacyLookup = (slug) => (Object.prototype.hasOwnProperty.call(legacy, slug) ? legacy[slug] : null);
  const options = { isEnglish: Boolean(panel.isEnglish), record: recordLookup, legacy: legacyLookup };
  if (panel.syncAt) {
    options.syncAt = (slug) => (Object.prototype.hasOwnProperty.call(panel.syncAt, slug) ? panel.syncAt[slug] : null);
  }
  const rows = T.translationRows(panel.posts, options);
  const counts = T.translationSummary(rows);
  const container = new FakeNode("div");
  const opened = [];
  const confirmed = [];
  T.renderTranslationRows(container, rows, {
    isEnglish: Boolean(panel.isEnglish),
    onOpen: (slug) => opened.push(slug),
    onConfirm: (slug) => confirmed.push(slug),
  });
  const all = walk(container, []);
  all.filter((n) => n.className === "translation-row-main").forEach((n) => n.click());
  all.filter((n) => n.className === "translation-confirm").forEach((n) => n.click());
  return {
    rows: rows.map((row) => ({
      slug: row.slug, title: row.title, status: row.status, statusLabel: row.statusLabel,
      detail: row.detail, syncLabel: row.syncLabel, canConfirm: row.canConfirm,
      legacy: Boolean(row.legacy), hasRecord: Boolean(row.hasRecord), syncAt: row.syncAt,
    })),
    counts,
    opened,
    confirmed,
    tree: serialize(container),
  };
});

output.meta = {
  album: input.album.map((value) => T.normalizeAlbumMeta(value)),
  music: input.music.map((value) => T.normalizeMusicMeta(value)),
  links: input.links.map((value) => T.safeMusicLink(value)),
  clean: input.clean.map((value) => T.cleanMetaText(value)),
};

output.i18n = {
  zh: sandbox.window.StudioI18n.t("translation.status.stale", false),
  en: sandbox.window.StudioI18n.t("translation.status.stale", true),
  bilingualZh: sandbox.window.StudioI18n.t("sidebar.bilingual", false),
  bilingualEn: sandbox.window.StudioI18n.t("sidebar.bilingual", true),
  legacyZh: sandbox.window.StudioI18n.t("translation.syncLegacy", false),
  legacyEn: sandbox.window.StudioI18n.t("translation.syncLegacy", true),
};

output.syncPrefix = T.TRANSLATION_SYNC_PREFIX;
output.syncPrefixV2 = T.TRANSLATION_SYNC_V2_PREFIX;
output.tolerance = T.TRANSLATION_SYNC_TOLERANCE_MS;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

(async () => {
  output.syncOps = [];
  for (const step of input.syncOps || []) {
    if (step.op === "remember") {
      T.rememberTranslationSync(step.previous, step.previousSlug, step.saved, step.payload);
    } else if (step.op === "set") {
      fakeStorage.setItem(step.key, step.value);
    } else if (step.op === "write") {
      T.writeTranslationSync(step.slug, step.record);
    } else if (step.op === "forget") {
      T.forgetTranslationSync(step.slug);
    } else if (step.op === "confirm") {
      T.confirmTranslationSync(step.slug, step.post);
    }
    await sleep(step.wait || 0);
    output.syncOps.push({
      store: Object.fromEntries(store),
      read: step.readSlug ? T.readTranslationSync(step.readSlug) : undefined,
      legacyRead: step.readLegacySlug ? T.readLegacyTranslationSync(step.readLegacySlug) : undefined,
    });
  }
  process.stdout.write(JSON.stringify(output));
})().catch((error) => {
  console.error(error && error.stack ? error.stack : error);
  process.exit(3);
});
'''


class StudioNodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.node = find_node()
        if not cls.node:
            raise unittest.SkipTest("找不到 Node 可执行文件，跳过需要 Node 的用例")
        cls.tmp = Path(tempfile.mkdtemp(prefix="edward-v41-node-"))
        cls.harness = cls.tmp / "harness.cjs"
        cls.harness.write_text(NODE_HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "tmp", None):
            remove_tree(cls.tmp)

    def run_harness(self, payload: dict) -> dict:
        result = run_node(
            self.node,
            [str(self.harness), str(STUDIO / "studio.js"), str(STUDIO / "i18n.js")],
            stdin=json.dumps(payload, ensure_ascii=False),
        )
        self.assertEqual(result.returncode, 0, f"Node harness 失败：\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
        return json.loads(result.stdout)

    # -- node --check / check_i18n ------------------------------------------------

    def test_node_check_all_studio_scripts(self):
        for relative in NODE_CHECK_TARGETS:
            target = REPO_ROOT / relative
            if not target.exists():
                continue
            with self.subTest(script=relative):
                result = run_node(self.node, ["--check", str(target)])
                self.assertEqual(result.returncode, 0, f"node --check {relative} 失败：{result.stderr}")

    def test_check_i18n_script_passes(self):
        result = run_node(self.node, [str(REPO_ROOT / "tools" / "check_i18n.js")])
        self.assertEqual(result.returncode, 0, f"check_i18n 失败：\n{result.stdout}\n{result.stderr}")
        self.assertIn("字典检查通过", result.stdout)
        self.assertIn("studio/i18n.js:", result.stdout)

    # -- 状态判定 ------------------------------------------------------------------

    def test_translation_status_matrix(self):
        """V4.2 内容哈希状态机：完整文章按 zhHash / enHash，列表项按 version + 英文指纹。"""

        base_item = studio_list_item(has_en=True, title_en="Sample", summary_en="English summary.")
        zh_only_item = studio_list_item(has_en=True, title_en="Sample", summary_en="English summary.", version="v2")
        en_changed_item = studio_list_item(
            has_en=True, title_en="Changed English Title", summary_en="English summary.", version="v2"
        )
        base_full = studio_full_post()
        zh_changed_full = studio_full_post(content="中文正文（改）", version="v2")
        en_changed_full = studio_full_post(content_en="English body rewritten.", version="v2")
        same_full = studio_full_post(updated_at="", version="v1")

        # (说明, 当前文章, 记录描述, 生成记录用的原稿, 期望状态)
        cases = [
            # 没有任何英文 → 未翻译
            ("no english", studio_list_item(), None, None, "untranslated"),
            ("full no english", studio_full_post(title_en="", summary_en="", content_en=""), None, None, "untranslated"),
            # 只有英文标题 / 摘要、正文未译 → 翻译中
            ("title only", studio_list_item(title_en="Sample"), None, None, "in_progress"),
            ("summary only", studio_list_item(summary_en="An English summary."), None, None, "in_progress"),
            # 有英文正文但仍是草稿 → 翻译中（有无记录都一样）
            ("draft", studio_list_item(has_en=True, draft=True), None, None, "in_progress"),
            ("draft with record", studio_list_item(has_en=True, draft=True), "self", None, "in_progress"),
            # 英文已完成：没有记录 / 只有 V4.1 旧时间戳 → 待核对，绝不误报已完成
            ("no record", base_item, None, None, "unverified"),
            ("legacy timestamp", base_item, 1767326400000, None, "unverified"),
            ("full no record", base_full, None, None, "unverified"),
            # 记录与当前文件一致 → 已完成（列表项走 version）
            ("list done", base_item, "self", None, "done"),
            # 中文改了（源文件 version 变了），英文标题 / 摘要没变 → 待同步
            ("list stale", zh_only_item, "self", base_item, "stale"),
            # 英文标题变了（version 也变了）→ 待核对
            ("list en title changed", en_changed_item, "self", base_item, "unverified"),
            # 完整文章：真实内容哈希
            ("full done", base_full, "self", None, "done"),
            ("full stale zh body", zh_changed_full, "self", base_full, "stale"),
            ("full stale zh only", studio_full_post(content="中文正文（改）", title_en="Sample Post", version="v2"), "self", base_full, "stale"),
            ("full en changed", en_changed_full, "self", base_full, "unverified"),
            # 记录一致时与 updated_at / mtime 无关
            ("mtime empty", same_full, "self", None, "done"),
            # 英文已完成但没有中文原文 → 已完成，不误报待同步 / 待核对
            ("english only", studio_list_item(has_en=True, has_zh=False), None, None, "done"),
            ("english only legacy", studio_list_item(has_en=True, has_zh=False), 1767326400000, None, "done"),
            # 给了 content_en 时以正文为准：空正文 → 未翻译；非空正文 → 有英文
            ("content_en empty", studio_list_item(has_en=False, content_en="", draft=False), None, None, "untranslated"),
            ("content_en nonempty", studio_list_item(has_en=False, content_en="English body.", draft=False), None, None, "unverified"),
            ("content_en draft", studio_list_item(has_en=False, content_en="English body.", draft=True), None, None, "in_progress"),
            # 损坏 / 字段不全的记录按无记录处理
            ("broken record", base_item, {"zhHash": "x"}, None, "unverified"),
            ("legacy-shaped record", base_item, {"zhHash": "x", "enHash": "y"}, None, "unverified"),
        ]
        status_cases = []
        for _, post, record, record_post, _ in cases:
            entry = {"post": post, "record": record}
            if record_post is not None:
                entry["recordPost"] = record_post
            status_cases.append(entry)
        payload = {"statusCases": status_cases, "panels": [], "album": [], "music": [], "links": [], "clean": []}
        output = self.run_harness(payload)
        actual = [item["status"] for item in output["statuses"]]
        for index, (label, _, _, _, want) in enumerate(cases):
            with self.subTest(index=index, label=label):
                self.assertEqual(actual[index], want, label)
        self.assertEqual(len(actual), len(cases))

    def test_details_follow_status(self):
        original = studio_list_item(has_en=True)
        stale = studio_list_item(has_en=True, version="v2")
        cases = [
            (studio_list_item(title_en="Sample"), None, None),
            (studio_list_item(has_en=True, draft=True), None, None),
            (studio_list_item(has_en=True), None, None),
            (stale, "self", original),
            (studio_list_item(has_en=True), "self", None),
            (studio_list_item(), None, None),
        ]
        payload = {
            "statusCases": [
                {"post": post, "record": record, **({"recordPost": record_post} if record_post is not None else {})}
                for post, record, record_post in cases
            ],
            "panels": [],
            "album": [],
            "music": [],
            "links": [],
            "clean": [],
        }
        output = self.run_harness(payload)
        zh = [item["detailZh"] for item in output["statuses"]]
        en = [item["detailEn"] for item in output["statuses"]]
        self.assertEqual(
            zh,
            [
                "只有英文标题或摘要，正文还没译",
                "英文稿还是草稿",
                "还没有可用的内容哈希记录，无法确认是否同步",
                "中文内容在上次英文保存之后又更新了，请核对英文",
                "英文稿已完成，内容哈希与记录一致",
                "还没有英文稿",
            ],
        )
        self.assertEqual(
            en,
            [
                "English title or summary only; the body is not translated yet",
                "The English draft is still marked as draft",
                "No usable content-hash record yet, so sync cannot be confirmed",
                "The Chinese content changed after the last English save; review the English",
                "English is complete and matches the recorded content hashes",
                "No English draft yet",
            ],
        )

    # -- 面板行、统计与渲染 ---------------------------------------------------------

    def panel_posts(self):
        return [
            studio_list_item(slug="done-post", title="已完成篇", has_en=True),
            studio_list_item(slug="draft-post", title="草稿篇", has_en=True, draft=True),
            studio_list_item(slug="raw-post", title="未译篇"),
            studio_list_item(slug="stale-post", title="待同步篇", has_en=True),
            studio_list_item(slug="unverified-post", title="待核对篇", has_en=True),
        ]

    def test_rows_counts_and_callbacks_zh(self):
        posts = self.panel_posts()
        # V4.2：done-post 的记录与当前 version 一致；stale-post 的记录来自旧 version；draft-post 是草稿。
        records = {
            "done-post": "auto",
            "draft-post": "auto",
            "stale-post": "auto-old",
        }
        output = self.run_harness({"statusCases": [], "panels": [{"posts": posts, "records": records, "isEnglish": False}], "album": [], "music": [], "links": [], "clean": []})
        panel = output["panels"][0]
        self.assertEqual(
            [row["status"] for row in panel["rows"]],
            ["done", "in_progress", "untranslated", "stale", "unverified"],
        )
        self.assertEqual(
            [row["statusLabel"] for row in panel["rows"]],
            ["已完成", "翻译中", "未翻译", "原文更新后待同步", "待核对"],
        )
        self.assertEqual(
            [row["title"] for row in panel["rows"]],
            ["已完成篇", "草稿篇", "未译篇", "待同步篇", "待核对篇"],
        )
        self.assertEqual(
            panel["counts"],
            {"total": 5, "untranslated": 1, "in_progress": 1, "done": 1, "stale": 1, "unverified": 1},
        )
        # 只有待同步 / 待核对两行出现「确认已同步」。
        self.assertEqual([row["canConfirm"] for row in panel["rows"]], [False, False, False, True, True])
        self.assertEqual(panel["opened"], ["done-post", "draft-post", "raw-post", "stale-post", "unverified-post"])
        self.assertEqual(panel["confirmed"], ["stale-post", "unverified-post"])
        # 记录时间只显示在有待核对 / 待同步记录的行上；没有记录的行不显示。
        self.assertIn("英文上次保存", panel["rows"][0]["syncLabel"])
        self.assertEqual(panel["rows"][2]["syncLabel"], "")
        self.assertEqual(panel["rows"][4]["syncLabel"], "")
        self.assertFalse(panel["rows"][0]["legacy"], "V4.2 记录不是旧版时间记录")
        self.assertTrue(panel["rows"][0]["hasRecord"])
        self.assertFalse(panel["rows"][4]["hasRecord"])

    def test_rendered_tree_uses_text_content_and_expected_classes(self):
        posts = self.panel_posts() + [studio_list_item(slug="xss-post", title='<img src=x onerror="alert(1)">', has_en=True)]
        records = {"done-post": "auto", "stale-post": "auto-old", "xss-post": "auto"}
        output = self.run_harness({"statusCases": [], "panels": [{"posts": posts, "records": records, "isEnglish": False}], "album": [], "music": [], "links": [], "clean": []})
        panel = output["panels"][0]
        tree = panel["tree"]
        self.assertEqual(tree["className"], "")
        rows = [child for child in tree["children"] if child["className"] == "translation-row"]
        self.assertEqual(len(rows), 6)
        self.assertEqual([row["attrs"]["data-status"] for row in rows], ["done", "in_progress", "untranslated", "stale", "unverified", "done"])
        self.assertEqual([row["attrs"]["data-slug"] for row in rows], ["done-post", "draft-post", "raw-post", "stale-post", "unverified-post", "xss-post"])
        for row in rows:
            self.assertEqual(row["tag"], "div")
            main = row["children"][0]
            side = row["children"][1]
            self.assertEqual(main["className"], "translation-row-main")
            self.assertEqual(main["tag"], "button")
            self.assertEqual(main["type"], "button")
            self.assertEqual(main["attrs"]["data-translation-open"], row["attrs"]["data-slug"])
            self.assertEqual(main["title"], "打开这篇文章")
            title = main["children"][0]
            self.assertEqual(title["className"], "translation-row-title")
            meta = main["children"][1]
            self.assertEqual(meta["className"], "translation-row-meta")
            badge = side["children"][0]
            self.assertEqual(badge["className"], "translation-badge is-" + row["attrs"]["data-status"])
            self.assertEqual(badge["tag"], "span")
            confirm = [child for child in side["children"] if child["className"] == "translation-confirm"]
            if row["attrs"]["data-status"] in ("stale", "unverified"):
                self.assertEqual(len(confirm), 1)
                self.assertEqual(confirm[0]["text"], "确认已同步")
                self.assertEqual(confirm[0]["attrs"]["data-translation-confirm"], row["attrs"]["data-slug"])
            else:
                self.assertEqual(confirm, [])
        # 标题按纯文本写入：尖括号原样留在 textContent 里，没有变成子节点或属性。
        xss = rows[-1]
        self.assertEqual(xss["children"][0]["children"][0]["text"], '<img src=x onerror="alert(1)">')
        self.assertEqual(xss["children"][0]["children"][0]["children"], [])
        tags = []

        def collect_tags(node):
            tags.append(node["tag"])
            for child in node["children"]:
                collect_tags(child)

        def collect_attrs(node):
            values = list(node["attrs"].values())
            for child in node["children"]:
                values.extend(collect_attrs(child))
            return values

        collect_tags(tree)
        self.assertNotIn("img", tags, "标题里的 <img> 只能作为文本，不能变成真实元素")
        self.assertFalse(any("onerror" in value for value in collect_attrs(tree)), "标题里的 onerror 不能进入任何属性")
        self.assertNotIn("innerHTML", json.dumps(tree, ensure_ascii=False))
        # 行内 meta 含说明与英文保存时间。
        done_meta = rows[0]["children"][0]["children"][1]
        self.assertIn("英文稿已完成，内容哈希与记录一致", done_meta["text"])
        self.assertIn("英文上次保存", done_meta["text"])
        stale_meta = rows[3]["children"][0]["children"][1]
        self.assertIn("中文内容在上次英文保存之后又更新了，请核对英文", stale_meta["text"])

    def test_rows_summary_for_empty_list(self):
        output = self.run_harness({"statusCases": [], "panels": [{"posts": [], "sync": {}, "isEnglish": False}], "album": [], "music": [], "links": [], "clean": []})
        panel = output["panels"][0]
        self.assertEqual(panel["rows"], [])
        self.assertEqual(panel["counts"], {"total": 0, "untranslated": 0, "in_progress": 0, "done": 0, "stale": 0, "unverified": 0})
        self.assertEqual(panel["tree"]["children"], [])
        self.assertEqual(panel["opened"], [])
        self.assertEqual(panel["confirmed"], [])

    def test_english_panel_labels_and_untitled_fallback(self):
        posts = [
            studio_list_item(slug="en-done", title="", title_en="English Only Title", has_en=True, has_zh=False),
            studio_list_item(slug="en-empty", title="", title_en="", has_en=False),
            studio_list_item(slug="en-stale", title="中文标题", title_en="Stale Title", has_en=True),
        ]
        # en-stale 的记录来自旧 version（英文标题 / 摘要未变）→ 待同步。
        records = {"en-stale": "auto-old"}
        output = self.run_harness({"statusCases": [], "panels": [{"posts": posts, "records": records, "isEnglish": True}], "album": [], "music": [], "links": [], "clean": []})
        panel = output["panels"][0]
        self.assertEqual([row["status"] for row in panel["rows"]], ["done", "untranslated", "stale"])
        self.assertEqual([row["statusLabel"] for row in panel["rows"]], ["Done", "Untranslated", "Needs sync"])
        self.assertEqual([row["title"] for row in panel["rows"]], ["English Only Title", "Untitled", "中文标题"])
        self.assertEqual(panel["rows"][0]["detail"], "English is complete and matches the recorded content hashes")
        self.assertEqual(panel["rows"][1]["detail"], "No English draft yet")
        self.assertEqual(panel["rows"][2]["detail"], "The Chinese content changed after the last English save; review the English")
        self.assertTrue(panel["rows"][2]["syncLabel"].startswith("English last saved"))
        tree = panel["tree"]
        rows = [child for child in tree["children"] if child["className"] == "translation-row"]
        confirm = [c for c in rows[2]["children"][1]["children"] if c["className"] == "translation-confirm"]
        self.assertEqual(confirm[0]["text"], "Mark as synced")
        self.assertEqual(confirm[0]["title"], "Confirm the English covers the latest Chinese and record the current Chinese and English content hashes as synced")
        self.assertEqual(rows[1]["children"][0]["children"][0]["text"], "Untitled")

    def test_i18n_dictionary_has_both_languages(self):
        output = self.run_harness({"statusCases": [], "panels": [], "album": [], "music": [], "links": [], "clean": []})
        self.assertEqual(output["i18n"]["zh"], "原文更新后待同步")
        self.assertEqual(output["i18n"]["en"], "Needs sync")
        self.assertEqual(output["i18n"]["bilingualZh"], "双语")
        self.assertEqual(output["i18n"]["bilingualEn"], "Bilingual")
        self.assertEqual(output["i18n"]["legacyZh"], "旧版时间记录")
        self.assertEqual(output["i18n"]["legacyEn"], "Legacy time record")
        self.assertEqual(output["syncPrefix"], "edward-translation-sync:")
        self.assertEqual(output["syncPrefixV2"], "edward-translation-sync-v2:")
        self.assertEqual(output["tolerance"], 2000)

    def test_sync_record_rules(self):
        """V4.2 localStorage 记录（内容哈希）：
        英文变了 / 中英都没变 → 写当前 zhHash + enHash + version；
        只改中文 → 保留旧记录（→ 待同步）；清空英文 → 删除记录；
        改 slug → 迁移；旧 v1 时间记录只读、只显示「待核对」；损坏记录按无记录处理。"""

        empty = {"title": "", "summary": "", "content": "", "title_en": "", "summary_en": "", "content_en": ""}
        prev1 = {"title": "中文", "summary": "", "content": "正文", "title_en": "English", "summary_en": "", "content_en": "Body"}
        prev2 = {"title": "中文改", "summary": "", "content": "正文改", "title_en": "English", "summary_en": "", "content_en": "Body"}
        prev3 = {"title": "中文改", "summary": "", "content": "正文改", "title_en": "English", "summary_en": "", "content_en": "Body v2"}
        prev4 = dict(prev3)
        prev5 = {"title": "中文再改", "summary": "", "content": "正文再改", "title_en": "English", "summary_en": "", "content_en": "Body v2"}
        cleared = {"title": "中文再改", "summary": "", "content": "正文再改", "title_en": "", "summary_en": "", "content_en": ""}
        legacy_prev = {"title": "旧", "summary": "", "content": "旧", "title_en": "EN", "summary_en": "", "content_en": "Body"}
        legacy_payload = {"title": "旧改", "summary": "", "content": "旧改", "title_en": "EN", "summary_en": "", "content_en": "Body"}
        confirm_post = studio_full_post(slug="c", version="v9")
        steps = [
            # 1. 新稿首次保存且英文非空 → 写入 V4.2 记录（内容哈希 + version）
            {"op": "remember", "previous": empty, "previousSlug": None, "saved": {"slug": "a", "version": "v1"}, "payload": prev1, "wait": 15, "readSlug": "a"},
            # 2. 只改中文、英文没动 → 保留旧记录（面板会显示「原文更新后待同步」）
            {"op": "remember", "previous": prev1, "previousSlug": "a", "saved": {"slug": "a", "version": "v2"}, "payload": prev2, "wait": 15, "readSlug": "a"},
            # 3. 英文更新 → 写入新的 enHash 与 version
            {"op": "remember", "previous": prev2, "previousSlug": "a", "saved": {"slug": "a", "version": "v3"}, "payload": prev3, "wait": 15, "readSlug": "a"},
            # 4. 原样保存（中英文都没变）→ 刷新记录到新 version，避免误报待同步
            {"op": "remember", "previous": prev3, "previousSlug": "a", "saved": {"slug": "a", "version": "v4"}, "payload": prev4, "wait": 15, "readSlug": "a"},
            # 5. 改 slug 且只改中文 → 把旧记录迁移到新键（保留旧哈希 / 旧 version）
            {"op": "remember", "previous": prev4, "previousSlug": "a", "saved": {"slug": "b", "version": "v5"}, "payload": prev5, "wait": 15, "readSlug": "b"},
            # 6. 英文被清空 → 删除记录
            {"op": "remember", "previous": prev5, "previousSlug": "b", "saved": {"slug": "b", "version": "v6"}, "payload": cleared, "wait": 15, "readSlug": "b"},
            # 7. 没有旧记录的旧文章只改中文 → 不写记录，保持「待核对」
            {"op": "remember", "previous": legacy_prev, "previousSlug": "legacy", "saved": {"slug": "legacy", "version": "v1"}, "payload": legacy_payload, "wait": 15, "readSlug": "legacy"},
            # 8. V4.2 记录损坏 → 按无记录处理（待核对）
            {"op": "set", "key": "edward-translation-sync-v2:bad", "value": "not-json", "readSlug": "bad"},
            # 9. V4.1 旧时间记录仍可读，但 readTranslationSync 不把它当 V4.2 记录
            {"op": "set", "key": "edward-translation-sync:old-v1", "value": "2027-01-01T00:00:00.000Z", "readSlug": "old-v1", "readLegacySlug": "old-v1"},
            # 10. 面板「确认已同步」：对完整文章写入当前内容哈希
            {"op": "confirm", "slug": "c", "post": confirm_post, "wait": 15, "readSlug": "c"},
        ]
        payload = {"statusCases": [], "panels": [], "album": [], "music": [], "links": [], "clean": [], "syncOps": steps}
        output = self.run_harness(payload)
        ops = output["syncOps"]
        v2 = "edward-translation-sync-v2:"
        v1 = "edward-translation-sync:"
        r1 = ops[0]["read"]
        self.assertIsInstance(r1, dict, "首次保存应写入 V4.2 记录对象")
        for field in ("zhHash", "enHash", "syncedAt", "version", "basis", "enHead"):
            self.assertIn(field, r1, f"V4.2 记录缺少 {field}")
        self.assertEqual(r1["basis"], "content")
        self.assertEqual(r1["version"], "v1")
        self.assertEqual(len(r1["zhHash"]), 24)
        self.assertEqual(len(r1["enHash"]), 24)
        self.assertIn(v2 + "a", ops[0]["store"])
        self.assertNotIn(v1 + "a", ops[0]["store"], "V4.2 保存不再写 V4.1 的 ISO 时间键")

        self.assertEqual(ops[1]["read"], r1, "只改中文时记录必须原样保留（旧哈希 / 旧 version）")
        self.assertEqual(json.loads(ops[1]["store"][v2 + "a"])["version"], "v1", "存储里的 version 不应被中文保存刷新")

        r3 = ops[2]["read"]
        self.assertEqual(r3["version"], "v3", "英文更新后 version 应刷新")
        self.assertNotEqual(r3["enHash"], r1["enHash"], "英文更新后 enHash 应变化")
        self.assertNotEqual(r3["zhHash"], r1["zhHash"], "zhHash 应反映第 2 步的中文修改")
        self.assertGreaterEqual(r3["syncedAt"], r1["syncedAt"])

        r4 = ops[3]["read"]
        self.assertEqual(r4["version"], "v4", "原样保存应刷新记录到新 version")
        self.assertEqual(r4["zhHash"], r3["zhHash"])
        self.assertEqual(r4["enHash"], r3["enHash"])

        self.assertEqual(ops[4]["read"], r4, "改 slug 且只改中文时保留旧哈希 / 旧 version")
        self.assertNotIn(v2 + "a", ops[4]["store"], "旧 slug 的 V4.2 记录应被清掉")
        self.assertIn(v2 + "b", ops[4]["store"])

        self.assertIsNone(ops[5]["read"], "英文清空后应删除记录")
        self.assertNotIn(v2 + "b", ops[5]["store"])
        self.assertNotIn(v1 + "b", ops[5]["store"])

        self.assertIsNone(ops[6]["read"], "没有旧记录且只改中文时不应写入，保持待核对")
        self.assertNotIn(v2 + "legacy", ops[6]["store"])

        self.assertIsNone(ops[7]["read"], "损坏的 V4.2 记录按无记录处理")
        self.assertIsNone(ops[8]["read"], "V4.1 旧时间键不会被当作 V4.2 记录读出")
        self.assertEqual(ops[8]["legacyRead"], 1798761600000, "V4.1 旧时间记录仍可读（毫秒）")
        self.assertIn(v1 + "old-v1", ops[8]["store"], "读取旧记录不应改动它")

        confirmed = ops[9]["read"]
        self.assertEqual(confirmed["basis"], "content", "确认已同步应写入当前内容哈希")
        self.assertEqual(confirmed["version"], "v9")
        self.assertEqual(len(confirmed["zhHash"]), 24)
        self.assertEqual(len(confirmed["enHash"]), 24)
        self.assertNotEqual(confirmed["zhHash"], r1["zhHash"])
        self.assertIn(v2 + "c", ops[9]["store"])
        # 最终存储里除显式设置的 old-v1 外，不应出现任何 V4.1 旧键。
        legacy_keys = [key for key in ops[9]["store"] if key.startswith(v1) and key != v1 + "old-v1"]
        self.assertEqual(legacy_keys, [], "V4.2 只读不写 V4.1 旧键")

    # -- JS 侧元数据校验（与 media_meta.py 规则一致） -------------------------------

    def test_js_album_normalizer_only_keeps_whitelist(self):
        values = [
            {"shot_date": "2025-10-01", "camera": " Nikon  FM2 ", "lens": "50mm", "film": "Portra 400", "caption": "秋日", "gps": "30.5,104.0", "location": "成都", "lat": 30.5, "geo": {"x": 1}},
            {"camera": "", "lens": "   ", "film": None, "caption": ["x"], "shot_date": True},
            {},
            None,
        ]
        output = self.run_harness({"statusCases": [], "panels": [], "album": values, "music": [], "links": [], "clean": []})
        self.assertEqual(output["meta"]["album"][0], {"shot_date": "2025-10-01", "camera": "Nikon FM2", "lens": "50mm", "film": "Portra 400", "caption": "秋日"})
        self.assertEqual(output["meta"]["album"][1], {})
        self.assertEqual(output["meta"]["album"][2], {})
        self.assertEqual(output["meta"]["album"][3], {})
        for leaked in ("gps", "location", "lat", "geo"):
            self.assertNotIn(leaked, json.dumps(output["meta"]["album"][0], ensure_ascii=False))

    def test_js_music_normalizer_whitelist_year_and_links(self):
        values = [
            {"work": "夜曲", "artist": "Edward", "album": "夜曲集", "year": 2026, "score": "static/music/a b.pdf", "audio": "https://example.com/a.mp3", "notes": "javascript:alert(1)", "gps": "30.5,104.0"},
            {"work": "夜曲", "year": "26", "score": "data:text/html,x", "audio": "../secret.mp3", "notes": "//evil.example/x"},
            {"work": "夜曲", "year": "abcd", "score": "static/%2e%2e/x.pdf", "audio": "static/../../x", "notes": "static\\x"},
        ]
        output = self.run_harness({"statusCases": [], "panels": [], "album": [], "music": values, "links": [], "clean": []})
        self.assertEqual(
            output["meta"]["music"][0],
            {"work": "夜曲", "artist": "Edward", "album": "夜曲集", "year": "2026", "score": "static/music/a b.pdf", "audio": "https://example.com/a.mp3"},
        )
        self.assertEqual(output["meta"]["music"][1], {"work": "夜曲"})
        self.assertEqual(output["meta"]["music"][2], {"work": "夜曲"})

    def test_js_link_validation_matches_python_rules(self):
        bad = [
            "javascript:alert(1)",
            "JavaScript:alert(1)",
            "data:text/html,x",
            "vbscript:msgbox(1)",
            "file:///C:/x.pdf",
            "mailto:a@b.c",
            "//evil.example/x.pdf",
            "../secret.pdf",
            "static/../../secret.pdf",
            "%2e%2e/secret.pdf",
            "static/%2e%2e/x.pdf",
            "static\\x.pdf",
            "#frag",
            "?q=1",
            "https://exa mple.com/x.pdf",
            "   ",
        ]
        good = {
            "static/music/nocturne.pdf": "static/music/nocturne.pdf",
            "static/乐谱/第一页 乐谱.pdf": "static/乐谱/第一页 乐谱.pdf",
            "/static/x.pdf": "static/x.pdf",
            "./static/x.pdf": "static/x.pdf",
            "https://example.com/a.mp3?x=1#t=3": "https://example.com/a.mp3?x=1#t=3",
            "http://example.com/a.pdf": "http://example.com/a.pdf",
        }
        payload = {"statusCases": [], "panels": [], "album": [], "music": [], "links": bad + list(good), "clean": ["  a\n\tb  ", None, True, 2026, {"x": 1}]}
        output = self.run_harness(payload)
        links = output["meta"]["links"]
        for value, result in zip(bad, links[: len(bad)]):
            with self.subTest(value=value):
                self.assertEqual(result, "", f"JS 侧应拒绝不安全链接 {value!r}")
        for offset, (value, expected) in enumerate(good.items()):
            with self.subTest(value=value):
                self.assertEqual(links[len(bad) + offset], expected, f"JS 侧应接受并规范化 {value!r}")
        self.assertEqual(output["meta"]["clean"][:4], ["a b", "", "", "2026"])
        self.assertEqual(output["meta"]["clean"][4], "")


# ---------------------------------------------------------------------------
# 与 library.py 的既有行为保持一致（防止两边漂移）
# ---------------------------------------------------------------------------


class LibraryParityTests(unittest.TestCase):
    def test_album_whitelist_matches_library(self):
        self.assertEqual(tuple(key for key, _ in library.ALBUM_FIELDS), media_meta.ALBUM_KEYS)
        self.assertEqual(tuple(key for key, _ in library.MUSIC_FIELDS), media_meta.MUSIC_LINK_KEYS)

    def test_music_markup_never_emits_javascript_scheme(self):
        out = media_meta.music_markup({"work": "夜曲", "score": "javascript:alert(1)", "audio": "static/music/a.mp3"})
        self.assertNotIn("javascript:", out)
        self.assertIn('href="static/music/a.mp3"', out)

    def test_english_label_tables_share_the_same_whitelist(self):
        self.assertEqual(tuple(key for key, _ in library.ALBUM_FIELDS_EN), media_meta.ALBUM_KEYS)
        self.assertEqual(tuple(key for key, _ in library.MUSIC_FIELDS_EN), media_meta.MUSIC_LINK_KEYS)
        self.assertEqual(tuple(key for key, _ in media_meta.MUSIC_INFO_LABELS_EN), ("work", "artist", "album", "year"))
        self.assertEqual(
            dict(library.ALBUM_FIELDS_EN),
            {"shot_date": "Shot", "camera": "Camera", "lens": "Lens", "film": "Film", "caption": "Caption"},
        )
        self.assertEqual(dict(library.MUSIC_FIELDS_EN), {"score": "Score", "audio": "Recording", "notes": "Notes"})
        self.assertEqual(
            dict(media_meta.MUSIC_INFO_LABELS_EN),
            {"work": "Work", "artist": "Artist", "album": "Album", "year": "Year"},
        )
        # 中文标签表保持 V4.1 原样。
        self.assertEqual(
            dict(library.ALBUM_FIELDS),
            {"shot_date": "拍摄时间", "camera": "相机", "lens": "镜头", "film": "胶片", "caption": "题注"},
        )
        self.assertEqual(dict(library.MUSIC_FIELDS), {"score": "乐谱", "audio": "录音", "notes": "手记"})

    def test_lang_defaults_follow_language_context_with_explicit_override(self):
        self.assertIn("<dt>相机</dt>", media_meta.album_markup({"camera": "FM2"}))
        with build.language(True):
            self.assertIn("<dt>Camera</dt>", media_meta.album_markup({"camera": "FM2"}), "英文上下文里省略 lang 自动切英文")
            self.assertIn('data-music-kind="audio">Recording</a>', media_meta.music_markup({"audio": "static/music/a.mp3"}))
            self.assertIn(
                "<dt>相机</dt>",
                media_meta.album_markup({"camera": "FM2"}, lang="zh"),
                "显式 lang='zh' 应覆盖英文上下文，保持中文旧行为",
            )
        self.assertIn("<dt>相机</dt>", media_meta.album_markup({"camera": "FM2"}), "退出英文上下文后恢复中文")
        self.assertIn("<dt>Camera</dt>", media_meta.album_markup({"camera": "FM2"}, lang="en"))


if __name__ == "__main__":
    unittest.main()
