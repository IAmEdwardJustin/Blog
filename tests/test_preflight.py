"""发布前检查测试：字段完整性、链接、图片、公式、隐私脱敏、栏目规则、日期与 CLI。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import preflight

from tests.support import REPO_ROOT, TempDirMixin


def payload(**overrides) -> dict:
    """一份默认干净的 payload；用例只覆盖自己关心的字段。"""

    data = {
        "title": "测试文章",
        "title_en": "Test Article",
        "summary": "一段摘要",
        "summary_en": "A summary",
        "content": "第一段正文。\n\n第二段正文。",
        "content_en": "First paragraph.\n\nSecond paragraph.",
        "slug": "demo-post",
        "date": "2027-01-02",
        "section": "essays",
        "tags": ["随笔"],
        "cover": "images/cover.jpg",
        "draft": False,
        "as_of": "",
        "series": "",
        "series_order": 0,
        "sources": [],
    }
    data.update(overrides)
    return data


def codes(issues, level=None):
    return [issue["code"] for issue in issues if level is None or issue["level"] == level]


def by_code(issues, code):
    return [issue for issue in issues if issue["code"] == code]


class FieldTests(unittest.TestCase):
    def test_clean_payload_has_no_issues(self):
        self.assertEqual(preflight.run(payload()), [])

    def test_missing_title_is_error(self):
        issues = preflight.run(payload(title="", title_en=""))
        self.assertEqual(codes(issues, "error"), ["missing-title"])
        self.assertEqual(by_code(issues, "missing-title")[0]["field"], "title")
        self.assertIsNone(by_code(issues, "missing-title")[0]["line"])

    def test_english_only_title_is_not_missing(self):
        issues = preflight.run(payload(title="", title_en="English only"))
        self.assertEqual(codes(issues, "error"), [])

    def test_missing_summary_warns(self):
        issues = preflight.run(payload(summary="", summary_en=""))
        self.assertEqual(codes(issues, "warn"), ["missing-summary"])
        self.assertEqual(by_code(issues, "missing-summary")[0]["field"], "summary")
        self.assertEqual(codes(issues, "error"), [])

    def test_summary_en_only_is_accepted(self):
        issues = preflight.run(payload(summary="", summary_en="English summary"))
        self.assertEqual(codes(issues), [])

    def test_missing_cover_warns(self):
        issues = preflight.run(payload(cover=""))
        self.assertEqual(codes(issues, "warn"), ["missing-cover"])
        self.assertEqual(by_code(issues, "missing-cover")[0]["field"], "cover")

    def test_missing_translation_is_warn_not_error(self):
        issues = preflight.run(payload(content_en=""))
        self.assertEqual(codes(issues, "warn"), ["missing-translation"])
        self.assertEqual(codes(issues, "error"), [])
        self.assertEqual(by_code(issues, "missing-translation")[0]["field"], "content_en")

    def test_pure_chinese_draft_is_not_error(self):
        issues = preflight.run(payload(content_en="", draft=True, summary="", cover=""))
        self.assertEqual(codes(issues, "error"), [], "纯中文草稿不应产生 error")
        self.assertIn("missing-translation", codes(issues, "warn"))
        self.assertIn("still-draft", codes(issues, "warn"))

    def test_still_draft_warns_only_when_draft_truthy(self):
        self.assertIn("still-draft", codes(preflight.run(payload(draft=True))))
        self.assertNotIn("still-draft", codes(preflight.run(payload(draft=False))))
        self.assertNotIn("still-draft", codes(preflight.run(payload(draft="false"))), "字符串 false 不应当成草稿")
        self.assertIn("still-draft", codes(preflight.run(payload(draft="true"))))
        self.assertIn("still-draft", codes(preflight.run(payload(draft=1))))


class DateTests(unittest.TestCase):
    def test_bad_date_is_error(self):
        for value in ("2027/01/02", "2027-02-30", "2027-1-2", "20270102", "", None, "2027-01-02T08:00:00"):
            issues = preflight.run(payload(date=value))
            self.assertIn("bad-date", codes(issues, "error"), f"date={value!r} 应报 bad-date")
            self.assertEqual(by_code(issues, "bad-date")[0]["field"], "date")

    def test_missing_date_key_is_error(self):
        data = payload()
        del data["date"]
        self.assertIn("bad-date", codes(preflight.run(data), "error"))

    def test_valid_date_forms(self):
        from datetime import date

        self.assertEqual(codes(preflight.run(payload(date="2027-01-02"))), [])
        self.assertEqual(codes(preflight.run(payload(date=date(2027, 1, 2)))), [])

    def test_bad_as_of_is_error(self):
        for value in ("2026/12/31", "2026-13-01", "2026-12-31T00:00:00", "去年"):
            issues = preflight.run(payload(as_of=value, section="essays"))
            self.assertIn("bad-as-of", codes(issues, "error"), f"as_of={value!r} 应报 bad-as-of")
            self.assertEqual(by_code(issues, "bad-as-of")[0]["field"], "as_of")
            self.assertNotIn("missing-as-of", codes(issues), "as_of 有值但格式错时只报格式错误")

    def test_empty_as_of_is_not_bad_as_of(self):
        issues = preflight.run(payload(as_of="", section="essays"))
        self.assertEqual(codes(issues, "error"), [])


class SectionAndSeriesTests(unittest.TestCase):
    def test_economics_and_commentary_need_as_of(self):
        for section in ("economics", "commentary"):
            issues = preflight.run(payload(section=section))
            self.assertIn("missing-as-of", codes(issues, "warn"), f"{section} 缺 as_of 应告警")
            self.assertEqual(by_code(issues, "missing-as-of")[0]["field"], "as_of")
            self.assertEqual(codes(issues, "error"), [])

    def test_as_of_present_satisfies_rule(self):
        issues = preflight.run(payload(section="economics", as_of="2026-12-31"))
        self.assertEqual(codes(issues), [])

    def test_section_aliases_and_none(self):
        self.assertIn("missing-as-of", codes(preflight.run(payload(section="经济与金融"))))
        self.assertIn("missing-as-of", codes(preflight.run(payload(section="Economics & Finance"))))
        self.assertEqual(codes(preflight.run(payload(section="essays"))), [])
        self.assertEqual(codes(preflight.run(payload(section="none"))), [])
        self.assertEqual(codes(preflight.run(payload(section=""))), [])

    def test_unknown_section_warns(self):
        issues = preflight.run(payload(section="astrology"))
        self.assertIn("unknown-section", codes(issues, "warn"))
        self.assertEqual(by_code(issues, "unknown-section")[0]["field"], "section")

    def test_series_without_order_warns(self):
        for order in (0, "0", "x", None, -1, True, 10000):
            issues = preflight.run(payload(series="市场周记", series_order=order))
            self.assertIn("missing-series-order", codes(issues, "warn"), f"series_order={order!r} 应告警")
            self.assertEqual(by_code(issues, "missing-series-order")[0]["field"], "series_order")

    def test_series_with_valid_order_is_clean(self):
        for order in (1, 2, "3", 9999):
            issues = preflight.run(payload(series="市场周记", series_order=order))
            self.assertEqual(codes(issues), [], f"series_order={order!r} 不应告警")

    def test_no_series_no_order_rule(self):
        self.assertEqual(codes(preflight.run(payload(series="", series_order=0))), [])


class SourceTests(unittest.TestCase):
    def test_valid_sources_pass(self):
        issues = preflight.run(payload(sources=[
            "国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比",
            "https://example.com/report",
        ]))
        self.assertEqual(codes(issues), [])

    def test_invalid_source_url_warns(self):
        issues = preflight.run(payload(sources=[
            "国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比",
            "无链接来源 | not-a-url | 2026-12-01 | 内部记录",
            "坏协议 | javascript:alert(1) | 2026-12-01 | 说明",
        ]))
        bad = by_code(issues, "invalid-source-url")
        self.assertEqual(len(bad), 2, f"应只报两条坏来源：{bad}")
        self.assertTrue(all(issue["level"] == "warn" for issue in bad))
        self.assertTrue(all(issue["field"] == "sources" for issue in bad))
        self.assertIn("无链接来源", bad[0]["message"])
        self.assertIn("not-a-url", bad[0]["message"])
        self.assertEqual(codes(issues, "error"), [])

    def test_dict_sources(self):
        good = [{"org": "机构", "url": "https://example.com/a", "as_of": "2026-12-31", "note": "说明"}]
        self.assertEqual(codes(preflight.run(payload(sources=good))), [])
        bad = [{"org": "机构", "url": "ftp://example.com/a", "as_of": "", "note": ""}]
        self.assertIn("invalid-source-url", codes(preflight.run(payload(sources=bad)), "warn"))
        no_link = [{"org": "机构", "url": "", "as_of": "2026-12-31", "note": "只有文字"}]
        self.assertEqual(codes(preflight.run(payload(sources=no_link))), [], "没有提供链接的纯文字来源不告警")

    def test_sources_as_multiline_string(self):
        issues = preflight.run(payload(sources="A | https://a.example/x\nB | nope"))
        self.assertEqual(len(by_code(issues, "invalid-source-url")), 1)

    def test_other_payload_fields_do_not_break(self):
        issues = preflight.run(payload(sources=[], tags="不是列表", series="", series_order=""))
        self.assertEqual(codes(issues), [])


class LinkTests(TempDirMixin, unittest.TestCase):
    def make_base(self) -> Path:
        base = self.tmp / "site"
        (base / "dist" / "posts").mkdir(parents=True)
        (base / "dist" / "sections").mkdir(parents=True)
        (base / "dist" / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        (base / "dist" / "posts" / "built.html").write_text(
            '<!doctype html><html><body><h2 id="built-anchor">x</h2></body></html>', encoding="utf-8"
        )
        (base / "dist" / "sections" / "math.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        (base / "posts").mkdir(parents=True)
        (base / "posts" / "2027-01-01-source-only.md").write_text("---\ntitle: x\n---\n\n正文\n", encoding="utf-8")
        return base

    def test_without_base_internal_links_are_only_infos(self):
        issues = preflight.run(payload(content="[文章](posts/other.html)\n[未知栏目](sections/unknown.html)\n"))
        self.assertEqual(codes(issues, "error"), [])
        self.assertEqual(codes(issues, "warn"), [])
        self.assertEqual(codes(issues, "info"), ["link-unchecked", "link-unchecked"])
        self.assertTrue(all(issue["field"] == "content" for issue in issues))

    def test_known_section_link_needs_no_base(self):
        # 栏目页由 build 按 SECTIONS 固定生成，sections/math.html 不依赖 base 就能判定存在。
        self.assertEqual(codes(preflight.run(payload(content="[数学](sections/math.html)\n"))), [])

    def test_broken_link_warn_with_line_number(self):
        base = self.make_base()
        content = "第一行\n\n[坏链](posts/missing.html)\n\n结束\n"
        issues = preflight.run(payload(content=content), base=base)
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 1, f"应只报一条断链：{issues}")
        self.assertEqual(broken[0]["level"], "warn")
        self.assertEqual(broken[0]["line"], 3)
        self.assertEqual(broken[0]["field"], "content")
        self.assertIn("posts/missing.html", broken[0]["message"])

    def test_dist_pages_source_posts_and_sections_resolve(self):
        base = self.make_base()
        content = "\n".join([
            "[已构建](posts/built.html)",
            "[源码兜底](posts/source-only.html)",
            "[栏目页](sections/math.html)",
            "[栏目页 dist](sections/math.html)",
            "[首页](index.html)",
            "[相对首页](../index.html)",
            "[相对文章](../posts/built.html)",
            "[自身](posts/demo-post.html)",
            "[锚点](posts/built.html#built-anchor)",
        ])
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues), [], f"这些链接都应能解析：{issues}")

    def test_dist_missing_degrades_unknown_pages_to_info(self):
        base = self.tmp / "site-no-dist"
        (base / "posts").mkdir(parents=True)
        (base / "posts" / "2027-01-01-source-only.md").write_text("---\ntitle: x\n---\n", encoding="utf-8")
        content = "[首页](index.html)\n[源码](posts/source-only.html)\n[坏的](posts/missing.html)\n"
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues, "error"), [])
        self.assertEqual(len(by_code(issues, "link-unchecked")), 1, f"仅首页无法确认：{issues}")
        self.assertEqual(len(by_code(issues, "broken-link")), 1, f"缺源码的文章应报断链：{issues}")

    def test_posts_argument_validates_links_and_anchors_without_base(self):
        posts = [
            SimpleNamespace(slug="other-post", content="## Target Section\n\n正文"),
            {"slug": "dict-post", "content": "## Dict Heading\n", "content_en": ""},
        ]
        content = "\n".join([
            "[别的文章](posts/other-post.html)",
            "[锚点](posts/other-post.html#target-section)",
            "[字典文章](posts/dict-post.html#dict-heading)",
            "[坏锚点](posts/other-post.html#missing)",
            "[未知文章](posts/ghost.html)",
        ])
        issues = preflight.run(payload(content=content), posts=posts)
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 2, f"应报坏锚点与未知文章：{issues}")
        self.assertEqual({issue["line"] for issue in broken}, {4, 5})
        self.assertTrue(any("missing" in issue["message"] for issue in broken))
        self.assertTrue(any("ghost.html" in issue["message"] for issue in broken))

    def test_anchor_only_links_use_current_body(self):
        content = "## 小节 A\n\n[跳到小节](#a)\n\n[坏锚点](#nope)\n\n[脚注](#fn:1)\n"
        issues = preflight.run(payload(content=content))
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 1, f"只有 #nope 应报错：{issues}")
        self.assertEqual(broken[0]["line"], 5)
        self.assertIn("#nope", broken[0]["message"])

    def test_anchor_inside_code_is_ignored(self):
        content = "## 小节 A\n\n行内代码 `[坏](#nope)` 不算链接。\n\n```\n[坏](#nope)\n```\n"
        self.assertEqual(codes(preflight.run(payload(content=content))), [])

    def test_anchor_matches_raw_html_id(self):
        content = '## 小节\n\n<a id="custom-anchor"></a>\n\n[跳到自定义锚点](#custom-anchor)\n'
        self.assertEqual(codes(preflight.run(payload(content=content))), [])

    def test_reference_definition_links_are_checked(self):
        base = self.make_base()
        content = "[参考][ref]\n\n[ref]: posts/missing.html\n"
        issues = preflight.run(payload(content=content), base=base)
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 1, f"引用式链接的坏目标应被检查：{issues}")
        self.assertEqual(broken[0]["line"], 3)

    def test_raw_html_links_are_checked(self):
        base = self.make_base()
        content = '前\n<a href="posts/missing.html">原始 HTML 链接</a>\n'
        issues = preflight.run(payload(content=content), base=base)
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 1, f"原始 HTML 的站内链接也应被检查：{issues}")
        self.assertEqual(broken[0]["line"], 2)

    def test_links_in_code_blocks_and_inline_code_are_ignored(self):
        base = self.make_base()
        content = (
            "```markdown\n[坏](posts/missing.html)\n```\n\n"
            "~~~\n[坏](posts/missing.html)\n~~~\n\n"
            "行内代码 `[坏](posts/missing.html)` 不算。\n"
        )
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues), [], f"代码里的链接不应被当成断链：{issues}")

    def test_external_links_are_not_checked_for_existence(self):
        base = self.make_base()
        content = "[外链](https://example.com/not-built-here)\n[端口](https://example.com:8443/x)\n[IP](http://127.0.0.1:8000/x)\n"
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues), [])

    def test_suspicious_external_formats_warn(self):
        cases = {
            "[缺域名](https://)": "suspicious-link",
            "[缺协议头](www.example.com)": "suspicious-link",
            "[脚本](javascript:alert(1))": "suspicious-link",
            "[单斜杠](https:/example.com)": "suspicious-link",
            "[ftp](ftp://example.com/x)": "suspicious-link",
            "[邮箱](foo@bar.com)": "suspicious-link",
            r"[本地路径](C:\Users\me\secret.txt)": "suspicious-link",
            "[空格](<https://example.com/a b>)": "suspicious-link",
            "[无点域名](https://localhost:8000/x)": None,
        }
        for snippet, expected in cases.items():
            issues = preflight.run(payload(content=snippet))
            if expected is None:
                self.assertNotIn("suspicious-link", codes(issues), f"{snippet} 不应告警：{issues}")
            else:
                self.assertIn(expected, codes(issues, "warn"), f"{snippet} 应告警：{issues}")
                self.assertEqual(codes(issues, "error"), [], f"{snippet} 不应产生 error")
        mailto = preflight.run(payload(content="[a](mailto:a@example.com)"))
        self.assertNotIn("suspicious-link", codes(mailto), f"mailto: 链接不应被当成可疑外链：{mailto}")
        self.assertNotIn("broken-link", codes(mailto))

    def test_link_check_runs_on_english_body_with_field(self):
        base = self.make_base()
        issues = preflight.run(payload(content="中文正文。", content_en="Line one\n\n[bad](posts/missing.html)\n"), base=base)
        broken = by_code(issues, "broken-link")
        self.assertEqual(len(broken), 1)
        self.assertEqual(broken[0]["field"], "content_en")
        self.assertEqual(broken[0]["line"], 3)

    def test_absolute_site_path_and_encoded_cjk_slug(self):
        base = self.make_base()
        (base / "dist" / "posts" / "中文文章.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        content = "[根路径](/posts/built.html)\n[中文](/posts/%E4%B8%AD%E6%96%87%E6%96%87%E7%AB%A0.html)\n"
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues), [], f"根相对路径与 URL 编码的中文 slug 应能解析：{issues}")


class ImageTests(TempDirMixin, unittest.TestCase):
    def make_base(self) -> Path:
        base = self.tmp / "site"
        (base / "static" / "images").mkdir(parents=True)
        (base / "static" / "images" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (base / "posts").mkdir(parents=True)
        return base

    def test_existing_image_passes(self):
        base = self.make_base()
        issues = preflight.run(payload(content="![示意图](images/pic.png)\n"), base=base)
        self.assertEqual(codes(issues), [])

    def test_dist_image_fallback(self):
        base = self.make_base()
        (base / "dist" / "static" / "images").mkdir(parents=True)
        (base / "dist" / "static" / "images" / "dist-only.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        issues = preflight.run(payload(content="![只有构建产物](images/dist-only.png)\n"), base=base)
        self.assertEqual(codes(issues), [])

    def test_missing_image_and_missing_alt_warn_with_lines(self):
        base = self.make_base()
        content = "\n".join([
            "![正常](images/pic.png)",
            "![缺文件](images/missing.png)",
            "![](images/pic.png)",
            "![远程](https://example.com/a.png)",
            '<img src="images/pic.png" alt="原始 HTML 图">',
            '<img src="images/nope.png">',
            "```\n![代码里的不算](images/missing.png)\n```",
        ])
        issues = preflight.run(payload(content=content), base=base)
        self.assertEqual(codes(issues, "error"), [])
        missing = by_code(issues, "missing-image")
        self.assertEqual(sorted(issue["line"] for issue in missing), [2, 6], f"缺图行号不对：{missing}")
        self.assertTrue(all(issue["level"] == "warn" for issue in missing))
        alt = by_code(issues, "missing-image-alt")
        self.assertEqual(sorted(issue["line"] for issue in alt), [3, 6], f"缺 alt 行号不对：{alt}")
        self.assertTrue(all(issue["level"] == "warn" for issue in alt))

    def test_without_base_images_are_only_infos(self):
        issues = preflight.run(payload(content="![图](images/pic.png)\n"))
        self.assertEqual(codes(issues, "error"), [])
        self.assertEqual(codes(issues, "warn"), [])
        self.assertEqual(codes(issues, "info"), ["image-unchecked"])
        self.assertEqual(issues[0]["line"], 1)

    def test_missing_alt_still_warns_without_base(self):
        issues = preflight.run(payload(content="![](images/pic.png)\n"))
        self.assertEqual(codes(issues, "warn"), ["missing-image-alt"])
        self.assertEqual(codes(issues, "info"), ["image-unchecked"])

    def test_image_in_english_body_uses_english_field(self):
        base = self.make_base()
        issues = preflight.run(payload(content="中文。", content_en="\n![missing](images/nope.jpg)\n"), base=base)
        missing = by_code(issues, "missing-image")
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["field"], "content_en")
        self.assertEqual(missing[0]["line"], 2)


class FormulaTests(unittest.TestCase):
    def run_content(self, content: str):
        return preflight.run(payload(content=content))

    def test_valid_formulas_pass(self):
        content = "\n".join([
            "行内 $x^2 + y^2 = z^2$ 公式。",
            "",
            "$$",
            r"\left( a + b \right)",
            r"\begin{aligned} x &= 1 \\ y &= 2 \end{aligned}",
            "$$",
            "",
            r"括号 \(a+b\) 与方括号 \[c+d\]。",
            "",
            r"$\leftarrow$ 与 $\rightarrow$ 不算 \left/\right。",
        ])
        self.assertEqual(codes(self.run_content(content)), [])

    def test_currency_dollars_are_not_flagged(self):
        for content in (
            "价格 $5 到 $10。",
            "成本 $ 100，收入 100$。",
            "US$ 100 与 $5.00。",
            r"转义金额 \$5 与 \$x。",
        ):
            self.assertEqual(codes(self.run_content(content)), [], f"{content!r} 不应被当成公式")

    def test_unclosed_inline_dollar(self):
        issues = self.run_content("第一行\n\n公式 $x^2 没有闭合。\n")
        unclosed = by_code(issues, "unclosed-math")
        self.assertTrue(unclosed, f"应报未闭合的行内公式：{issues}")
        self.assertTrue(all(issue["level"] == "warn" for issue in unclosed))
        self.assertEqual({issue["line"] for issue in unclosed}, {3})
        self.assertEqual(codes(issues, "error"), [])

    def test_dollar_with_inner_spaces_is_flagged(self):
        issues = self.run_content("公式 $ x + y $ 写法不规范。\n")
        self.assertIn("unclosed-math", codes(issues, "warn"), f"$ 内侧带空格 build 不会识别为公式：{issues}")

    def test_odd_double_dollar(self):
        issues = self.run_content("开头\n\n$$\nx = 1\n")
        unclosed = by_code(issues, "unclosed-math")
        self.assertEqual(len(unclosed), 1, f"奇数个 $$ 应报一次：{issues}")
        self.assertEqual(unclosed[0]["line"], 3)

    def test_display_math_closed_passes(self):
        self.assertEqual(codes(self.run_content("$$\nx = 1\n$$\n")), [])

    def test_bracket_delimiters(self):
        self.assertEqual(codes(self.run_content(r"\(x\) 与 \[y\]")), [])
        unclosed = self.run_content("前\n\\(x + y\n")
        self.assertEqual(codes(unclosed), ["unclosed-math"])
        self.assertEqual(unclosed[0]["line"], 2)
        self.assertIn("unclosed-math", codes(self.run_content("前\n\\[x + y\n"), "warn"))
        extra = self.run_content("多出来的 \\) 结束符\n")
        self.assertEqual(codes(extra), ["unclosed-math"])
        self.assertEqual(extra[0]["line"], 1)

    def test_left_right_pairing(self):
        unbalanced = self.run_content("$$\n\\left( x + y\n$$\n")
        self.assertEqual(codes(unbalanced), ["unbalanced-math"])
        self.assertEqual(unbalanced[0]["line"], 2)
        extra = self.run_content("$$\nx + y \\right)\n$$\n")
        self.assertEqual(codes(extra), ["unbalanced-math"])
        self.assertEqual(extra[0]["line"], 2)
        self.assertEqual(codes(self.run_content("$\\leftarrow \\rightarrow \\leftrightarrow$")), [])

    def test_environment_pairing(self):
        self.assertEqual(codes(self.run_content("$$\\begin{matrix} a \\end{matrix}$$")), [])
        unclosed = self.run_content("$$\n\\begin{aligned}\nx = 1\n$$\n")
        self.assertEqual(codes(unclosed), ["unbalanced-math"])
        self.assertEqual(unclosed[0]["line"], 2)
        stray_end = self.run_content("$$\n\\end{matrix}\n$$\n")
        self.assertEqual(codes(stray_end), ["unbalanced-math"])
        self.assertEqual(stray_end[0]["line"], 2)
        mismatch = self.run_content("$$\\begin{a}\\begin{b}\\end{a}\\end{b}$$")
        self.assertIn("unbalanced-math", codes(mismatch), f"交叉嵌套应告警：{mismatch}")
        self.assertTrue(all(issue["line"] == 1 for issue in mismatch))
        self.assertTrue(all(issue["level"] == "warn" for issue in mismatch))

    def test_formulas_in_code_are_ignored(self):
        content = "行内代码 `$x^2` 不算。\n\n```\n$$\n\\left( x\n```\n\n~~~\n$x\n~~~\n"
        self.assertEqual(codes(self.run_content(content)), [])

    def test_english_body_formulas_use_english_field(self):
        issues = preflight.run(payload(content="中文。", content_en="Line one\n\nBad $x^2 here\n"))
        unclosed = by_code(issues, "unclosed-math")
        self.assertTrue(unclosed)
        self.assertEqual(unclosed[0]["field"], "content_en")
        self.assertEqual(unclosed[0]["line"], 3)


class PrivacyTests(unittest.TestCase):
    def test_phone_is_error_and_masked(self):
        issues = preflight.run(payload(content="第一行\n\n联系电话：13812345678。\n"))
        phone = by_code(issues, "privacy-phone")
        self.assertEqual(len(phone), 1, f"应报一条手机号：{issues}")
        self.assertEqual(phone[0]["level"], "error")
        self.assertEqual(phone[0]["line"], 3)
        self.assertEqual(phone[0]["field"], "content")
        self.assertIn("138***78", phone[0]["message"])
        self.assertNotIn("13812345678", phone[0]["message"])
        self.assertNotIn("13812345678", preflight.to_text(issues))

    def test_phone_with_separators(self):
        for raw in ("138-1234-5678", "138 1234 5678"):
            issues = preflight.run(payload(content=f"电话 {raw} 结束"))
            phone = by_code(issues, "privacy-phone")
            self.assertEqual(len(phone), 1, f"{raw!r} 应被识别为手机号：{issues}")
            self.assertIn("138***78", phone[0]["message"])
            self.assertNotIn(raw, phone[0]["message"])

    def test_short_or_long_digit_runs_are_not_phones(self):
        for content in ("订单号 1381234567 共 10 位", "流水号 138123456789 共 12 位", "编号 213812345678"):
            issues = preflight.run(payload(content=content))
            self.assertNotIn("privacy-phone", codes(issues), f"{content!r} 不应命中手机号")

    def test_email_is_warn_and_masked(self):
        issues = preflight.run(payload(content="第一行\n\n邮箱：zhangsan@example.com\n"))
        email = by_code(issues, "privacy-email")
        self.assertEqual(len(email), 1, f"应报一条邮箱：{issues}")
        self.assertEqual(email[0]["level"], "warn")
        self.assertEqual(email[0]["line"], 3)
        self.assertIn("zha***om", email[0]["message"])
        self.assertNotIn("zhangsan@example.com", email[0]["message"])
        self.assertEqual(codes(issues, "error"), [])

    def test_id_card_is_error_and_masked(self):
        issues = preflight.run(payload(content="身份证 110101199001011234 请核对。\n"))
        ident = by_code(issues, "privacy-id")
        self.assertEqual(len(ident), 1, f"应报一条身份证号：{issues}")
        self.assertEqual(ident[0]["level"], "error")
        self.assertEqual(ident[0]["line"], 1)
        self.assertIn("110***34", ident[0]["message"])
        self.assertNotIn("110101199001011234", ident[0]["message"])
        self.assertNotIn("110101199001011234", preflight.to_text(issues))

    def test_eighteen_digits_reported_once_as_id(self):
        issues = preflight.run(payload(content="卡号 622202123456789012 请核对。\n"))
        self.assertEqual(len(by_code(issues, "privacy-id")), 1, f"应报一条身份证号：{issues}")
        self.assertEqual(by_code(issues, "privacy-bank"), [], "18 位数字只按身份证号报一次，不重复报银行卡")
        self.assertIn("622***12", by_code(issues, "privacy-id")[0]["message"])
        self.assertNotIn("622202123456789012", by_code(issues, "privacy-id")[0]["message"])

    def test_bank_card_16_to_19_digits(self):
        for raw, masked in (("6222021234567890", "622***90"), ("62220212345678901", "622***01"), ("6222021234567890123", "622***23")):
            issues = preflight.run(payload(content=f"转账到 {raw} 这个账户。\n"))
            bank = by_code(issues, "privacy-bank")
            self.assertEqual(len(bank), 1, f"{raw!r} 应报银行卡：{issues}")
            self.assertEqual(bank[0]["level"], "error")
            self.assertIn(masked, bank[0]["message"])
            self.assertNotIn(raw, bank[0]["message"])

    def test_english_body_privacy_uses_english_field(self):
        issues = preflight.run(payload(content="干净正文。", content_en="Call me at\n13912345678\n"))
        phone = by_code(issues, "privacy-phone")
        self.assertEqual(len(phone), 1)
        self.assertEqual(phone[0]["field"], "content_en")
        self.assertEqual(phone[0]["line"], 2)

    def test_multiple_findings_on_same_line(self):
        issues = preflight.run(payload(content="电话 13812345678，邮箱 lisi@example.org。\n"))
        self.assertEqual(sorted(codes(issues)), ["privacy-email", "privacy-phone"])
        self.assertEqual(len(by_code(issues, "privacy-phone")), 1)
        self.assertEqual(len(by_code(issues, "privacy-email")), 1)

    def test_clean_content_has_no_privacy_issues(self):
        content = "本文提到 2027 年、123456 个读者与 3.14159，但没有隐私信息。\n"
        self.assertEqual(codes(preflight.run(payload(content=content))), [])

    def test_long_decimal_fractions_are_not_mistaken_for_bank_cards(self):
        content = '数据 {"split":3.3196041666666667,"length":7.624770833333334}。\n'
        issues = preflight.run(payload(content=content))
        self.assertEqual(codes(issues), [], f"小数不应命中卡号/手机号/身份证：{issues}")
        # 独立卡号仍然必须命中（防止边界修正削弱真实检测）。
        issues = preflight.run(payload(content="卡号 6222021234567890 请核对。\n"))
        self.assertEqual(len(by_code(issues, "privacy-bank")), 1, f"真实卡号仍应命中：{issues}")


class SummaryAndTextTests(unittest.TestCase):
    def test_summarize_counts_levels(self):
        issues = [
            {"level": "error", "code": "a", "message": "", "line": None, "field": None},
            {"level": "warn", "code": "b", "message": "", "line": 1, "field": "content"},
            {"level": "warn", "code": "c", "message": "", "line": 2, "field": "content"},
            {"level": "info", "code": "d", "message": "", "line": None, "field": None},
        ]
        self.assertEqual(preflight.summarize(issues), {"errors": 1, "warnings": 2, "infos": 1})
        self.assertEqual(preflight.summarize([]), {"errors": 0, "warnings": 0, "infos": 0})
        self.assertEqual(preflight.summarize(None), {"errors": 0, "warnings": 0, "infos": 0})
        self.assertEqual(preflight.summarize("不是列表"), {"errors": 0, "warnings": 0, "infos": 0})
        self.assertEqual(
            preflight.summarize([None, 1, {"level": "error"}, {"level": "unknown"}]),
            {"errors": 1, "warnings": 0, "infos": 0},
        )

    def test_has_errors(self):
        self.assertFalse(preflight.has_errors([]))
        self.assertTrue(preflight.has_errors([{"level": "error"}]))
        self.assertFalse(preflight.has_errors([{"level": "warn"}, {"level": "info"}]))

    def test_to_text_for_clean_list(self):
        text = preflight.to_text([])
        self.assertIn("0 个错误", text)
        self.assertIn("未发现问题", text)

    def test_to_text_contains_level_line_field_code_and_masked_value(self):
        issues = preflight.run(payload(content="第一行\n\n电话 13812345678\n"))
        text = preflight.to_text(issues)
        self.assertIn("1 个错误", text)
        self.assertIn("错误 [privacy-phone]", text)
        self.assertIn("第 3 行", text)
        self.assertIn("content", text)
        self.assertIn("138***78", text)
        self.assertNotIn("13812345678", text)
        for line in text.splitlines()[1:]:
            self.assertRegex(line, r"^(错误|警告|提示) \[[a-z0-9-]+\]")

    def test_to_text_tolerates_garbage(self):
        self.assertIn("未发现问题", preflight.to_text(None))
        self.assertIn("未发现问题", preflight.to_text("坏输入"))


class RobustnessTests(TempDirMixin, unittest.TestCase):
    def test_non_dict_payload_does_not_raise(self):
        for value in (None, "字符串", 42, ["列表"]):
            issues = preflight.run(value)
            self.assertIsInstance(issues, list)
            self.assertIn("missing-title", codes(issues, "error"))
            self.assertIn("invalid-payload", codes(issues, "info"))

    def test_weird_field_types_do_not_raise(self):
        issues = preflight.run({
            "title": None,
            "content": 12345,
            "content_en": ["不是字符串"],
            "summary": {"x": 1},
            "cover": 0,
            "date": 20270102,
            "section": ["essays"],
            "tags": 5,
            "draft": "maybe",
            "as_of": ["2026-12-31"],
            "series": 7,
            "series_order": {"n": 1},
            "sources": object(),
            "slug": None,
        })
        self.assertIsInstance(issues, list)
        self.assertIn("missing-title", codes(issues, "error"))
        self.assertIn("bad-date", codes(issues, "error"))
        self.assertIn("bad-as-of", codes(issues, "error"))

    def test_missing_base_degrades_to_info(self):
        issues = preflight.run(
            payload(content="![图](images/a.png)\n[文章](posts/a.html)\n"),
            base=self.tmp / "不存在的目录",
        )
        self.assertEqual(codes(issues, "error"), [])
        self.assertEqual(codes(issues, "warn"), [])
        self.assertIn("base-missing", codes(issues, "info"))
        self.assertIn("link-unchecked", codes(issues, "info"))
        self.assertIn("image-unchecked", codes(issues, "info"))

    def test_invalid_base_type_degrades(self):
        issues = preflight.run(payload(content="[文章](posts/a.html)\n"), base=12345)
        self.assertEqual(codes(issues, "error"), [])
        self.assertIn("base-invalid", codes(issues, "warn"))
        self.assertIn("link-unchecked", codes(issues, "info"))

    def test_string_base_is_accepted(self):
        base = self.tmp / "site"
        (base / "dist" / "posts").mkdir(parents=True)
        (base / "dist" / "posts" / "ok.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        issues = preflight.run(payload(content="[好](posts/ok.html)\n"), base=str(base))
        self.assertEqual(codes(issues), [])

    def test_garbage_posts_argument_does_not_raise(self):
        issues = preflight.run(
            payload(content="[文章](posts/a.html)\n"),
            posts=[None, 42, {"slug": ""}, SimpleNamespace()],
        )
        self.assertEqual(codes(issues, "error"), [])
        # posts 给定时视为完整文章列表：不在列表里的 posts/a.html 按断链告警，而不是静默跳过。
        self.assertIn("broken-link", codes(issues, "warn"))

    def test_every_issue_has_the_documented_shape(self):
        issues = preflight.run(
            payload(
                title="",
                summary="",
                cover="",
                content_en="",
                draft=True,
                date="2027/01/02",
                section="economics",
                series="系列",
                series_order=0,
                sources=["坏来源 | not-a-url"],
                content="电话 13812345678\n\n[坏](#nope)\n\n$x",
            )
        )
        self.assertTrue(issues)
        for issue in issues:
            self.assertEqual(set(issue), {"level", "code", "message", "line", "field"})
            self.assertIn(issue["level"], {"error", "warn", "info"})
            self.assertIsInstance(issue["code"], str)
            self.assertTrue(issue["code"])
            self.assertIsInstance(issue["message"], str)
            self.assertTrue(issue["message"])
            self.assertTrue(issue["line"] is None or (isinstance(issue["line"], int) and issue["line"] >= 1))
            self.assertTrue(issue["field"] is None or isinstance(issue["field"], str))

    def test_issue_order_field_level_first_then_lines(self):
        issues = preflight.run(
            payload(
                summary="",
                content_en="",
                content="第一行\n\n电话 13812345678\n\n[坏](#nope)\n",
            )
        )
        lines = [issue["line"] for issue in issues]
        first_content = next(index for index, line in enumerate(lines) if line is not None)
        self.assertTrue(all(line is None for line in lines[:first_content]), "字段级问题应排在正文问题之前")
        content_lines = [line for line in lines[first_content:] if line is not None]
        self.assertEqual(content_lines, sorted(content_lines), "正文问题应按行号升序")
        self.assertEqual(content_lines, [3, 5])


def _run_cli(*args: str, cwd: Path | None = None):
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "preflight.py"), *args],
        cwd=str(cwd or REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


class CliTests(TempDirMixin, unittest.TestCase):
    def write_md(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        return path

    CLEAN = (
        "---\n"
        "title: 干净的测试文章\n"
        "summary: 这是一段摘要\n"
        "cover: images/cover.jpg\n"
        "date: 2027-01-02\n"
        "section: essays\n"
        "draft: false\n"
        "tags: [随笔]\n"
        "---\n"
        "\n"
        "第一段正文。\n"
        "\n"
        "<!-- edward:en -->\n"
        "\n"
        "First paragraph.\n"
    )

    def test_clean_file_exits_zero_in_text_and_json(self):
        path = self.write_md("clean.md", self.CLEAN)
        text_result = _run_cli(str(path), "--no-base")
        self.assertEqual(text_result.returncode, 0, f"干净文章应退出 0：{text_result.stderr}")
        self.assertIn("发布前检查", text_result.stdout)
        self.assertIn("未发现问题", text_result.stdout)

        json_result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(json_result.returncode, 0, f"干净文章应退出 0：{json_result.stderr}")
        data = json.loads(json_result.stdout)
        self.assertEqual(data["summary"], {"errors": 0, "warnings": 0, "infos": 0})
        self.assertEqual(data["issues"], [])

    def test_phone_error_exits_one_and_output_is_masked(self):
        path = self.write_md(
            "phone.md",
            "---\ntitle: 有手机号的文章\nsummary: 摘要\ncover: images/c.jpg\ndate: 2027-01-02\nsection: essays\n---\n\n联系我：13812345678。\n"
            "\n<!-- edward:en -->\n\nContact me by email.\n",
        )
        result = _run_cli(str(path), "--no-base")
        self.assertEqual(result.returncode, 1, f"存在 error 应退出 1：{result.stdout}\n{result.stderr}")
        self.assertIn("privacy-phone", result.stdout)
        self.assertIn("138***78", result.stdout)
        self.assertNotIn("13812345678", result.stdout, "完整手机号不得出现在输出里")
        self.assertIn("第 1 行", result.stdout)

        json_result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(json_result.returncode, 1)
        data = json.loads(json_result.stdout)
        self.assertEqual(data["summary"]["errors"], 1)
        self.assertEqual(data["issues"][0]["code"], "privacy-phone")
        self.assertEqual(data["issues"][0]["level"], "error")
        self.assertNotIn("13812345678", json_result.stdout)

    def test_missing_file_exits_two(self):
        result = _run_cli(str(self.tmp / "nope.md"), "--no-base")
        self.assertEqual(result.returncode, 2, f"文件不存在应退出 2：{result.stdout}\n{result.stderr}")
        self.assertIn("找不到文章文件", result.stderr)

    def test_bad_date_exits_one(self):
        path = self.write_md(
            "bad-date.md",
            "---\ntitle: 日期写错\nsummary: 摘要\ncover: images/c.jpg\ndate: 2027/01/02\nsection: essays\n---\n\n正文。\n",
        )
        result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual([issue["code"] for issue in data["issues"] if issue["level"] == "error"], ["bad-date"])

    def test_front_matter_rules_reported_without_errors(self):
        path = self.write_md(
            "fields.md",
            "---\n"
            "title: 栏目字段测试\n"
            "date: 2027-01-02\n"
            "section: economics\n"
            "draft: true\n"
            "sources:\n"
            "  - 国家统计局 | https://stats.gov.cn/cpi | 2026-12-31 | CPI 同比\n"
            "  - 无链接来源 | not-a-url | 2026-12-01 | 内部记录\n"
            "---\n"
            "\n"
            "正文没有译文。\n",
        )
        result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(result.returncode, 0, f"只有 warning 时应退出 0：{result.stdout}\n{result.stderr}")
        data = json.loads(result.stdout)
        found = {issue["code"] for issue in data["issues"]}
        for expected in ("missing-summary", "missing-cover", "missing-translation", "still-draft", "missing-as-of", "invalid-source-url"):
            self.assertIn(expected, found, f"应报 {expected}：{found}")
        self.assertEqual(data["summary"]["errors"], 0)
        self.assertEqual(data["summary"]["warnings"], len(data["issues"]))

    def test_heading_title_fallback_avoids_missing_title(self):
        path = self.write_md(
            "heading.md",
            "---\nsummary: 有摘要\ncover: images/cover.jpg\ndate: 2027-01-02\nsection: essays\n---\n\n# 正文里的一级标题\n\n正文。\n",
        )
        result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(result.returncode, 0, f"标题从一级标题回退后不应报 error：{result.stdout}\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertNotIn("missing-title", {issue["code"] for issue in data["issues"]})
        self.assertEqual(data["summary"]["errors"], 0)

    def test_base_flag_checks_links(self):
        base = self.tmp / "site"
        (base / "dist" / "posts").mkdir(parents=True)
        (base / "dist" / "posts" / "ok.html").write_text("<!doctype html><html></html>", encoding="utf-8")
        path = self.write_md(
            "links.md",
            "---\ntitle: 链接测试\nsummary: 摘要\ncover: images/c.jpg\ndate: 2027-01-02\nsection: essays\n---\n\n"
            "[好的](posts/ok.html)\n[坏的](posts/missing.html)\n\n<!-- edward:en -->\n\nNo links in English.\n",
        )
        result = _run_cli(str(path), "--base", str(base), "--json")
        self.assertEqual(result.returncode, 0, f"断链只是 warning：{result.stdout}\n{result.stderr}")
        data = json.loads(result.stdout)
        broken = [issue for issue in data["issues"] if issue["code"] == "broken-link"]
        self.assertEqual(len(broken), 1, f"应只报 missing.html 一条：{data['issues']}")
        self.assertEqual(broken[0]["line"], 2)
        self.assertIn("posts/missing.html", broken[0]["message"])
        self.assertEqual(data["summary"]["errors"], 0)

    def test_no_base_flag_skips_existence_checks(self):
        base = self.tmp / "site"
        (base / "dist" / "posts").mkdir(parents=True)
        path = self.write_md(
            "links-nobase.md",
            "---\ntitle: 链接测试\nsummary: 摘要\ncover: images/c.jpg\ndate: 2027-01-02\nsection: essays\n---\n\n"
            "[坏的](posts/missing.html)\n\n<!-- edward:en -->\n\nNo links in English.\n",
        )
        result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(result.returncode, 0)
        data = json.loads(result.stdout)
        self.assertEqual([issue["code"] for issue in data["issues"]], ["link-unchecked"])

    def test_as_of_non_iso_exits_one(self):
        path = self.write_md(
            "as-of.md",
            "---\ntitle: 截止日写法\nsummary: 摘要\ncover: images/c.jpg\ndate: 2027-01-02\nsection: economics\nas_of: 2026/12/31\n---\n\n正文。\n",
        )
        result = _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(result.returncode, 1, f"as_of 非 ISO 应退出 1：{result.stdout}\n{result.stderr}")
        data = json.loads(result.stdout)
        self.assertEqual([issue["code"] for issue in data["issues"] if issue["level"] == "error"], ["bad-as-of"])

    def test_cli_does_not_modify_the_file(self):
        path = self.write_md("readonly.md", self.CLEAN)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        _run_cli(str(path), "--no-base")
        _run_cli(str(path), "--no-base", "--json")
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before, "检查不应改动文章文件")
        self.assertEqual(sorted(item.name for item in self.tmp.iterdir()), ["readonly.md"], "CLI 不应在临时目录里留下其它文件")


if __name__ == "__main__":
    unittest.main()
