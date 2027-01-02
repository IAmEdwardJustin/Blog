"""修订日志测试：解析、公开筛选、排序、转义、更新日期与标签本地化。"""

from __future__ import annotations

import unittest
from datetime import date

import revisions


class ParseRevisionsTests(unittest.TestCase):
    def test_list_of_lines_sorted_desc_with_visibility(self):
        entries = revisions.parse_revisions([
            "2027-01-03 | 补充数据 | private",
            "2027-01-05 | 修正错别字 | public",
            "2027-01-04 | 调整小节顺序",
        ])
        self.assertEqual(
            [entry["date"] for entry in entries],
            ["2027-01-05", "2027-01-04", "2027-01-03"],
        )
        self.assertEqual(entries[0]["summary"], "修正错别字")
        self.assertIs(entries[0]["public"], True)
        self.assertIs(entries[1]["public"], True, "省略第三列应默认公开")
        self.assertIs(entries[2]["public"], False)
        self.assertEqual(entries[2]["summary"], "补充数据")
        for entry in entries:
            self.assertEqual(set(entry), {"date", "summary", "public"})

    def test_visibility_tokens(self):
        lines = [
            "2027-01-01 | 公开写法一 | public",
            "2027-01-02 | 私密写法一 | private",
            "2027-01-03 | 公开写法二 | 公开",
            "2027-01-04 | 私密写法二 | 私密",
            "2027-01-05 | 大写写法 | PUBLIC",
            "2027-01-06 | 混合大小写 | Private",
            "2027-01-07 | 不公开写法 | 不公开",
            "2027-01-08 | 尾竖线缺省 |",
        ]
        entries = {entry["summary"]: entry["public"] for entry in revisions.parse_revisions(lines)}
        self.assertIs(entries["公开写法一"], True)
        self.assertIs(entries["私密写法一"], False)
        self.assertIs(entries["公开写法二"], True)
        self.assertIs(entries["私密写法二"], False)
        self.assertIs(entries["大写写法"], True)
        self.assertIs(entries["混合大小写"], False)
        self.assertIs(entries["不公开写法"], False)
        self.assertIs(entries["尾竖线缺省"], True, "空白的第三列等同于省略，默认公开")

    def test_unknown_visibility_fails_closed(self):
        entries = revisions.parse_revisions(["2027-01-02 | 摘要 | 秘密", "2027-01-03 | 只给两列 | 待定"])
        by_summary = {entry["summary"]: entry for entry in entries}
        self.assertIs(by_summary["摘要 | 秘密"]["public"], False, "无法识别的第三列必须按私密处理")
        self.assertEqual(by_summary["摘要 | 秘密"]["summary"], "摘要 | 秘密", "未知第三列时保留整段文字为摘要")
        self.assertIs(by_summary["只给两列 | 待定"]["public"], False)
        self.assertEqual(by_summary["只给两列 | 待定"]["summary"], "只给两列 | 待定")

    def test_summary_may_contain_bar_when_visibility_recognized(self):
        entries = revisions.parse_revisions(["2027-01-02 | 修复 A | B 两处 | public"])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["summary"], "修复 A | B 两处")
        self.assertIs(entries[0]["public"], True)

    def test_fullwidth_bar_and_spaces(self):
        entries = revisions.parse_revisions(["  2027-01-02 ｜  全角竖线  ｜  私密  "])
        self.assertEqual(entries, [{"date": "2027-01-02", "summary": "全角竖线", "public": False}])

    def test_bad_lines_are_skipped_not_raised(self):
        entries = revisions.parse_revisions([
            "",
            "   ",
            "没有日期的修订 | public",
            "2027-13-01 | 月份非法 | public",
            "2027-02-30 | 日期不存在 | public",
            "2027/01/02 | 斜杠日期 | public",
            "20270102 | 紧凑日期 | public",
            "2027-1-2 | 缺前导零 | public",
            "2027-01-02 |  | public",
            "2027-01-02 |",
            "2027-01-02 只有摘要没有分隔符",
            None,
            "2027-01-09 | 唯一合法的一条",
        ])
        self.assertEqual(entries, [{"date": "2027-01-09", "summary": "唯一合法的一条", "public": True}])

    def test_string_input_split_by_lines(self):
        raw = "2027-01-02 | 第一条\r\n2027-01-04 | 第二条 | private\n\n坏行\n2027-01-03 | 第三条\n"
        entries = revisions.parse_revisions(raw)
        self.assertEqual([entry["date"] for entry in entries], ["2027-01-04", "2027-01-03", "2027-01-02"])
        self.assertEqual([entry["public"] for entry in entries], [False, True, True])

    def test_empty_and_garbage_inputs(self):
        for value in (None, "", "   ", [], (), 0, 12, 3.5, object()):
            self.assertEqual(revisions.parse_revisions(value), [], f"输入 {value!r} 应返回空列表")

    def test_dict_entries_accepted(self):
        entries = revisions.parse_revisions([
            {"date": "2027-01-02", "summary": "字典条目", "public": True},
            {"date": "2027-01-03", "summary": "字符串私密", "public": "私密"},
            {"date": "2027-01-04", "summary": "字符串公开", "public": "公开"},
            {"date": "2027-01-05", "summary": "布尔假", "public": False},
            {"date": "2027-01-06", "summary": "未知标记", "public": "maybe"},
            {"date": "2027-01-07", "summary": "", "public": True},
            {"date": "坏日期", "summary": "跳过", "public": True},
            {"summary": "缺日期", "public": True},
            {"date": date(2027, 1, 8), "summary": "日期对象"},
        ])
        by_summary = {entry["summary"]: entry for entry in entries}
        self.assertIs(by_summary["字典条目"]["public"], True)
        self.assertIs(by_summary["字符串私密"]["public"], False)
        self.assertIs(by_summary["字符串公开"]["public"], True)
        self.assertIs(by_summary["布尔假"]["public"], False)
        self.assertIs(by_summary["未知标记"]["public"], False)
        self.assertNotIn("", by_summary)
        self.assertNotIn("跳过", by_summary)
        self.assertNotIn("缺日期", by_summary)
        self.assertEqual(by_summary["日期对象"]["date"], "2027-01-08")
        self.assertIs(by_summary["日期对象"]["public"], True)

    def test_single_dict_input(self):
        self.assertEqual(
            revisions.parse_revisions({"date": "2027-01-02", "summary": "单条", "public": False}),
            [{"date": "2027-01-02", "summary": "单条", "public": False}],
        )

    def test_same_date_keeps_input_order(self):
        entries = revisions.parse_revisions([
            "2027-01-02 | 先写的一条",
            "2027-01-02 | 后写的一条",
            "2027-01-03 | 更新的一条",
        ])
        self.assertEqual([entry["summary"] for entry in entries], ["更新的一条", "先写的一条", "后写的一条"])


class UpdatedIsoTests(unittest.TestCase):
    def test_no_revisions_returns_published(self):
        self.assertEqual(revisions.updated_iso([], "2027-01-02"), "2027-01-02")
        self.assertEqual(revisions.updated_iso(None, "2027-01-02"), "2027-01-02")

    def test_private_revisions_do_not_move_date(self):
        revs = ["2027-02-01 | 内部调整 | private"]
        self.assertEqual(revisions.updated_iso(revs, "2027-01-02"), "2027-01-02")

    def test_older_public_revision_keeps_published(self):
        revs = ["2026-12-20 | 发表前的修订 | public"]
        self.assertEqual(revisions.updated_iso(revs, "2027-01-02"), "2027-01-02")

    def test_newer_public_revision_wins(self):
        revs = [
            "2027-01-03 | 第一次修订 | public",
            "2027-01-08 | 第二次修订 | public",
            "2027-01-20 | 内部记录 | private",
        ]
        self.assertEqual(revisions.updated_iso(revs, "2027-01-02"), "2027-01-08")

    def test_same_day_revision_equals_published(self):
        self.assertEqual(revisions.updated_iso(["2027-01-02 | 当天修订 | public"], "2027-01-02"), "2027-01-02")

    def test_accepts_parsed_entries_and_raw_string(self):
        parsed = [{"date": "2027-02-02", "summary": "已解析", "public": True}]
        self.assertEqual(revisions.updated_iso(parsed, "2027-01-02"), "2027-02-02")
        self.assertEqual(revisions.updated_iso("2027-02-03 | 原始字符串 | public", "2027-01-02"), "2027-02-03")

    def test_invalid_published_falls_back_to_latest_public(self):
        revs = ["2027-02-05 | 修订 | public"]
        self.assertEqual(revisions.updated_iso(revs, "2027/01/02"), "2027-02-05")
        self.assertEqual(revisions.updated_iso([], "2027/01/02"), "2027/01/02", "无修订时原样返回 published_iso")


class ChangelogMarkupTests(unittest.TestCase):
    def test_no_public_revisions_returns_empty(self):
        self.assertEqual(revisions.changelog_markup([]), "")
        self.assertEqual(revisions.changelog_markup(None), "")
        self.assertEqual(revisions.changelog_markup(["2027-01-02 | 内部记录 | private"]), "")
        self.assertEqual(revisions.changelog_markup(["坏行"]), "")

    def test_structure_and_default_chinese_label(self):
        markup = revisions.changelog_markup([
            "2027-01-05 | 修正错别字 | public",
            "2027-01-03 | 补充数据 | public",
        ])
        self.assertTrue(markup.startswith('<section class="post-changelog"'))
        self.assertTrue(markup.endswith("</section>"))
        self.assertIn("修订记录", markup)
        self.assertIn('<ol class="post-changelog-list">', markup)
        self.assertIn("</ol>", markup)
        self.assertIn('<time class="post-changelog-date" datetime="2027-01-05">2027-01-05</time>', markup)
        self.assertIn("修正错别字", markup)
        self.assertIn("补充数据", markup)
        self.assertLess(markup.index("2027-01-05"), markup.index("2027-01-03"), "应按日期倒序输出")
        self.assertNotIn("更新于", markup, "「更新于」属于文章头部标记，不放在修订记录里")

    def test_private_revisions_are_not_rendered(self):
        markup = revisions.changelog_markup([
            "2027-01-05 | 公开的一条 | public",
            "2027-01-04 | 只给内部看 | private",
            "2027-01-03 | 未标注的私密 | 私密",
        ])
        self.assertIn("公开的一条", markup)
        self.assertNotIn("只给内部看", markup)
        self.assertNotIn("未标注的私密", markup)
        self.assertNotIn("2027-01-04", markup)
        self.assertNotIn("2027-01-03", markup)

    def test_summary_and_label_are_html_escaped(self):
        markup = revisions.changelog_markup([
            '2027-01-05 | 修复 <script>alert("x")</script> & 补充 | public',
        ])
        self.assertNotIn("<script>", markup)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; 补充", markup)

    def test_ui_callable_switches_labels(self):
        markup = revisions.changelog_markup(
            ["2027-01-05 | 修正 | public"],
            ui=lambda zh, en: en,
        )
        self.assertIn("Revision history", markup)
        self.assertNotIn("修订记录", markup)
        self.assertIn("修正", markup)

    def test_bad_ui_falls_back_to_chinese(self):
        for bad_ui in (None, "not-callable", lambda zh, en: "", lambda zh, en: None):
            markup = revisions.changelog_markup(["2027-01-05 | 修正 | public"], ui=bad_ui)
            self.assertIn("修订记录", markup, f"ui={bad_ui!r} 时应退回中文标签")

        def boom(zh, en):
            raise RuntimeError("翻译表坏了")

        markup = revisions.changelog_markup(["2027-01-05 | 修正 | public"], ui=boom)
        self.assertIn("修订记录", markup, "ui 抛错时应退回中文标签而不是让构建失败")

    def test_accepts_unparsed_input(self):
        markup = revisions.changelog_markup("2027-01-05 | 原始字符串 | public\n2027-01-06 | 私密 | private")
        self.assertIn("原始字符串", markup)
        self.assertNotIn("私密", markup)


class UpdatedLabelTests(unittest.TestCase):
    def test_label_default_chinese(self):
        self.assertEqual(revisions.updated_label("2027-01-05"), "更新于 2027-01-05")

    def test_label_with_ui(self):
        self.assertEqual(revisions.updated_label("2027-01-05", ui=lambda zh, en: en), "Updated 2027-01-05")

    def test_label_invalid_date_returns_empty(self):
        for value in ("", "2027/01/05", "坏", None):
            self.assertEqual(revisions.updated_label(value), "")

    def test_markup_contains_time_element(self):
        markup = revisions.updated_markup("2027-01-05")
        self.assertEqual(
            markup,
            '<span class="post-updated">更新于 <time datetime="2027-01-05">2027-01-05</time></span>',
        )
        english = revisions.updated_markup("2027-01-05", ui=lambda zh, en: en)
        self.assertIn("Updated", english)
        self.assertIn('<time datetime="2027-01-05">2027-01-05</time>', english)
        self.assertEqual(revisions.updated_markup("不是日期"), "")


if __name__ == "__main__":
    unittest.main()
