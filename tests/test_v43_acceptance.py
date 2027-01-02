"""V4.3 独立验收：全流程集成（标准库 unittest；只在临时副本里构建/写状态，不碰正式仓库）。

每个用例把正式仓库复制到系统临时目录（排除 ``.git`` / ``.studio-state`` / ``dist`` / 缓存），
在独立副本里运行真实模块；驱动脚本以子进程方式执行（``cwd=副本``、``PYTHONPATH=副本``），
保证导入的是副本里的实现、绝不写正式仓库或正式 ``.studio-state``。真实 Glade 只在临时
副本导入/发布/构建，源文件只读，前后校验 SHA-256；正式 ``works.json`` / ``static/`` 不被触碰。

覆盖流程：

* 文章：私有草稿 → 预览 → 检查 → 确认发布到 ``posts/`` → 版本 → 同草稿同 slug 再发布=修订 →
  其它 slug 冲突 409 → 回滚；不自动 commit/push（临时 git 仓库断言 HEAD 不变）。
* 研究报告：``finance`` 模板（``~~~chart`` + 追加 ``~~~backtest`` + 公式 + 参考文献）→ 发布 →
  构建后渲染标记存在；既有示例文章的研究块无回归。
* 真实 Glade：导入 → 预检（0 error、12 资源、最大 18.22 MiB < 25 MiB）→ 显式选择公开资源 →
  平台发布（``platform_ops.publish_work``）→ 构建作品详情含 ``sandbox="allow-scripts"`` iframe
  与 CSP → 更新版本（少选一个音频）→ 回滚（资源+元数据一起恢复）→ 源哈希不变；正式仓库不变。
* 摄影发布：图片合集导入 → Pillow 压缩（去 EXIF/限边）→ 显式公开派生件 → 作品元数据 →
  发布 → 构建作品集索引/详情；私有源件不公开。
* 双语更新：作品与草稿的英文标题/简介/正文更新 → 发布新版本 → 构建英文页更新 → 回滚恢复。
* 备份恢复：创建 → 校验 → 恢复到新目录（哈希一致）→ 冲突/覆盖/损坏拒绝 → 不含凭据/排期/备份自身。
* 排期：到期本地发布、内容变更暂停、幂等、不 push/deploy/不调用外部进程与网络（mock + git 断言）。
* 作品升级/回滚：交互作品资源+元数据一起回滚；非交互作品仅元数据回滚。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.support import remove_tree

REPO_ROOT = Path(__file__).resolve().parents[1]
GLADE_SOURCE = Path(
    "C:/Users/q1778/OneDrive/文档/ChatGPT/古典乐/The Glade 林间空地/超技华彩版/The Glade 超技华彩版.html"
)
GLADE_SOURCE_SHA256 = "ff0aa4ea82f5c5e09039e68320e9cf4fb79765accf5e0182927d3cfa8ceaef77"
GLADE_EXPECTED_MAX_BYTES = 19_106_232  # 18.22 MiB，最大音频 asset-01.mp3
GLADE_EXPECTED_TOTAL_BYTES = 28_965_601
GLADE_EXPECTED_ENTRY_BYTES = 6_988_817
GLADE_EXPECTED_ASSET_COUNT = 12

COPY_IGNORE = shutil.ignore_patterns(
    ".git", ".studio-state", "dist", ".dist-build", ".dist-old", "__pycache__", "*.pyc", ".tmp-*", ".venv", "venv"
)

DRIVER_PRELUDE = '''\
import json, os, sys, traceback
from pathlib import Path
BASE = Path.cwd()
def emit(data):
    print("QA_JSON:" + json.dumps(data, ensure_ascii=False, default=str))
'''


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TempRepoCase(unittest.TestCase):
    """把正式仓库复制到临时目录，在副本里以子进程驱动真实实现。"""

    maxDiff = None

    def setUp(self) -> None:
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp(prefix="v43-qa-"))
        self.addCleanup(remove_tree, self.tmp)
        self.base = self.tmp / "repo"
        shutil.copytree(REPO_ROOT, self.base, ignore=COPY_IGNORE)
        self.driver_counter = 0

    # -- 子进程驱动 ---------------------------------------------------------

    def driver_env(self) -> dict[str, str]:
        env = os.environ.copy()
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(self.base) + (os.pathsep + existing if existing else "")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("COMMENTS_ADMIN_TOKEN", None)
        return env

    def run_driver(self, code: str, *, timeout: int = 300) -> dict:
        self.driver_counter += 1
        script = self.tmp / f"qa_driver_{self.driver_counter}.py"
        script.write_text(DRIVER_PRELUDE + code, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(script)],
            cwd=str(self.base),
            env=self.driver_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = proc.stdout or ""
        payload = None
        for line in output.splitlines():
            if line.startswith("QA_JSON:"):
                payload = json.loads(line[len("QA_JSON:") :])
        if proc.returncode != 0 or payload is None:
            self.fail(
                f"驱动脚本失败（退出码 {proc.returncode}）：\nSTDOUT:\n{output[-3000:]}\n"
                f"STDERR:\n{(proc.stderr or '')[-4000:]}"
            )
        return payload

    def build(self) -> str:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "build.py"],
            cwd=str(self.base),
            env=self.driver_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        output = (proc.stdout or "") + "\n" + (proc.stderr or "")
        self.assertEqual(proc.returncode, 0, f"临时副本构建失败：\n{output[-4000:]}")
        return output

    def dist_text(self, rel: str) -> str:
        path = self.base / "dist" / rel
        self.assertTrue(path.is_file(), f"构建产物缺少 dist/{rel}")
        return path.read_text(encoding="utf-8", errors="replace")

    # -- 临时 git 仓库 ------------------------------------------------------

    def git(self, *args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(self.base), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode:
            self.fail(f"git {' '.join(args)} 失败：{(proc.stderr or proc.stdout).strip()[:800]}")
        return (proc.stdout or "").strip()

    def init_git(self) -> str:
        if not shutil.which("git"):
            self.skipTest("git 不可用：已跳过“不自动 commit/push”的 git 断言")
        self.git("init", "-q")
        self.git("config", "user.email", "qa@example.invalid")
        self.git("config", "user.name", "QA")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "qa baseline")
        return self.git("rev-parse", "HEAD")

    def assert_git_untouched(self, head: str) -> None:
        self.assertEqual(self.git("rev-parse", "HEAD"), head, "流程不应产生新提交（HEAD 应保持不变）")
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), "1", "应仍只有基线一个提交")
        self.assertEqual(self.git("remote"), "", "临时仓库不应有远端（不会 push）")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "", "不应有任何暂存内容")
        status = self.git("status", "--porcelain")
        self.assertNotIn("dist/", status, "dist/ 应被忽略，不应出现在 git status")
        self.assertNotIn(".studio-state", status, ".studio-state 应被忽略，不应出现在 git status")


# ---------------------------------------------------------------------------
# 1. 文章：私有草稿 → 预览 → 检查 → 发布 → 修订 → 冲突 → 回滚
# ---------------------------------------------------------------------------


class ArticleFlowTests(TempRepoCase):
    SLUG = "qa-article-flow"
    DATE = "2027-01-03"
    POST_REL = f"posts/{DATE}-qa-article-flow.md"

    def test_article_full_flow_without_auto_commit(self) -> None:
        head = self.init_git()
        before_posts = sorted(p.name for p in (REPO_ROOT / "posts").glob("*.md"))
        first = self.run_driver(
            r'''
import creation_drafts
from creation_drafts import DraftError

posts_dir = BASE / "posts"
before = sorted(p.name for p in posts_dir.glob("*.md"))
uploads_before = sorted(p.name for p in (BASE / "static" / "images").glob("upload-*"))
payload = {
    "title": "QA 全流程文章：从私有草稿到发布",
    "title_en": "QA Article Flow: From Private Draft to Publish",
    "summary": "中文摘要 ALPHA-SUMMARY：验证私有草稿、预览、检查、发布与版本。",
    "summary_en": "English summary ALPHA-SUMMARY-EN: private draft to publish.",
    "content": "# 中文正文\n\n第一版正文标记 ALPHA-ARTICLE。\n\n> 引文：先检查，再确认。\n\n[^1]: 脚注说明。\n",
    "content_en": "# English body\n\nFirst version marker ALPHA-EN.\n",
    "kind": "article",
    "tags": ["测试", "QA"],
    "tags_en": ["Test", "QA"],
    "date": "2027-01-03",
    "slug": "qa-article-flow",
    "references": ["QA 作者 | QA 参考文献 | 2027 | https://example.com | 验收说明"],
}
draft = creation_drafts.create_draft(BASE, payload)
did = draft["id"]
out = {"draft_id": did, "slug": draft["slug"], "section": draft["section"]}
out["posts_unchanged_after_create"] = sorted(p.name for p in posts_dir.glob("*.md")) == before
out["no_dist_after_create"] = not (BASE / "dist").exists()
out["no_public_images_after_create"] = sorted(p.name for p in (BASE / "static" / "images").glob("upload-*")) == uploads_before
out["draft_file_private"] = (BASE / ".studio-state/creation/drafts" / f"{did}.json").is_file()

zh = creation_drafts.preview_draft(BASE, did)
en = creation_drafts.preview_draft(BASE, did, "en")
out["preview_zh_has_title"] = payload["title"] in zh["html"]
out["preview_zh_has_body"] = "ALPHA-ARTICLE" in zh["html"]
out["preview_en_has_body"] = "ALPHA-EN" in en["html"]
out["preview_warnings"] = list(zh.get("warnings") or [])
out["preview_html_chars"] = len(zh["html"])
out["posts_unchanged_after_preview"] = sorted(p.name for p in posts_dir.glob("*.md")) == before
out["no_dist_after_preview"] = not (BASE / "dist").exists()

check = creation_drafts.check_draft(BASE, did)
out["check_ok"] = check["ok"]
out["check_summary"] = check["summary"]
out["check_error_codes"] = [i["code"] for i in check["issues"] if i["level"] == "error"]

try:
    creation_drafts.publish_draft(BASE, did)
    out["unconfirmed_publish_raised"] = False
except DraftError as exc:
    out["unconfirmed_publish_raised"] = True
    out["unconfirmed_code"] = exc.code
out["posts_unchanged_after_unconfirmed"] = sorted(p.name for p in posts_dir.glob("*.md")) == before

pub1 = creation_drafts.publish_draft(BASE, did, confirm=True)
out["pub1"] = {k: pub1.get(k) for k in ("post_slug", "path", "url", "version_id", "updated", "date")}
md1 = (BASE / pub1["path"]).read_text(encoding="utf-8")
out["md1_has_front_matter"] = md1.startswith("---\n") and "draft: false" in md1
out["md1_has_alpha"] = "ALPHA-ARTICLE" in md1 and "ALPHA-EN" in md1
out["md1_has_reference"] = "QA 参考文献" in md1
v1 = creation_drafts.list_post_versions(BASE, pub1["post_slug"])
out["versions_after_pub1"] = [(v["id"], v["reason"]) for v in v1]
out["draft_published_record"] = (creation_drafts.get_draft(BASE, did).get("published") or {}).get("slug")

# 修订：同一草稿、同一 slug、保持日期不变 → 更新而非新建
creation_drafts.save_draft(BASE, did, {
    "summary": "修订摘要 BETA-SUMMARY：第二版。",
    "content": "# 中文正文\n\n第二版正文标记 BETA-ARTICLE。\n\n> 引文：先检查，再确认。\n",
    "content_en": "# English body\n\nSecond version marker BETA-EN.\n",
})
check2 = creation_drafts.check_draft(BASE, did)
out["check2_ok"] = check2["ok"]
out["check2_errors"] = [i["code"] for i in check2["issues"] if i["level"] == "error"]
pub2 = creation_drafts.publish_draft(BASE, did, confirm=True)
out["pub2"] = {k: pub2.get(k) for k in ("post_slug", "path", "version_id", "updated")}
md2 = (BASE / pub2["path"]).read_text(encoding="utf-8")
out["md2_has_beta"] = "BETA-ARTICLE" in md2 and "BETA-EN" in md2 and "BETA-SUMMARY" in md2
out["md2_no_alpha"] = "ALPHA-ARTICLE" not in md2
v2 = creation_drafts.list_post_versions(BASE, pub2["post_slug"])
out["versions_after_pub2"] = [(v["id"], v["reason"]) for v in v2]
out["post_files_after_revise"] = sorted(p.name for p in posts_dir.glob("*.md"))
out["first_version_id"] = pub1["version_id"]
emit(out)
'''
        )
        self.assertTrue(first["posts_unchanged_after_create"], "创建私有草稿不应写入 posts/")
        self.assertTrue(first["no_dist_after_create"], "私有草稿阶段不应产生 dist/")
        self.assertTrue(first["no_public_images_after_create"], "私有草稿不应写公开图片目录")
        self.assertTrue(first["draft_file_private"], "草稿应保存在 .studio-state/creation/drafts/ 私有状态里")
        self.assertTrue(first["preview_zh_has_title"] and first["preview_zh_has_body"], "中文预览应含标题与正文")
        self.assertTrue(first["preview_en_has_body"], "英文预览应含英文正文")
        self.assertEqual(first["preview_warnings"], [])
        self.assertTrue(first["posts_unchanged_after_preview"], "预览不应写入 posts/")
        self.assertTrue(first["no_dist_after_preview"], "预览不应产生 dist/")
        self.assertTrue(first["check_ok"], f"检查应通过：{first['check_summary']} {first['check_error_codes']}")
        self.assertEqual(first["check_error_codes"], [])
        self.assertTrue(first["unconfirmed_publish_raised"], "未确认（confirm=False）发布必须被拒绝")
        self.assertEqual(first["unconfirmed_code"], "confirm-required")
        self.assertTrue(first["posts_unchanged_after_unconfirmed"], "未确认发布不应写入 posts/")
        self.assertEqual(first["pub1"]["post_slug"], self.SLUG)
        self.assertEqual(first["pub1"]["path"], self.POST_REL)
        self.assertFalse(first["pub1"]["updated"], "首次发布 updated 应为 False")
        self.assertTrue(first["md1_has_front_matter"], "发布后的 Markdown 应带 front matter 且 draft: false")
        self.assertTrue(first["md1_has_alpha"], "第一版 Markdown 应含中英文正文")
        self.assertTrue(first["md1_has_reference"], "references 应写入 front matter")
        self.assertEqual([tuple(item) for item in first["versions_after_pub1"]], [(first["pub1"]["version_id"], "publish")])
        self.assertEqual(first["draft_published_record"], self.SLUG)
        self.assertTrue(first["check2_ok"], f"修订后检查应通过：{first['check2_errors']}")
        self.assertTrue(first["pub2"]["updated"], "同一草稿同 slug 再发布应视为修订（updated=True）")
        self.assertEqual(first["pub2"]["post_slug"], self.SLUG)
        self.assertEqual(first["pub2"]["path"], self.POST_REL)
        self.assertTrue(first["md2_has_beta"], "修订后 Markdown 应含第二版中英文正文与摘要")
        self.assertTrue(first["md2_no_alpha"], "修订后 Markdown 不应残留第一版正文")
        self.assertEqual([reason for _id, reason in first["versions_after_pub2"]], ["revise", "publish"])
        self.assertEqual(
            first["post_files_after_revise"],
            sorted(before_posts + [Path(self.POST_REL).name]),
            "修订应复用同一文章文件，不产生重复文件",
        )

        # 发布/修订后构建：文章页出现；英文页出现英文正文。
        self.build()
        zh_page = self.dist_text(f"posts/{self.SLUG}.html")
        en_page = self.dist_text(f"en/posts/{self.SLUG}.html")
        self.assertIn("第二版正文标记 BETA-ARTICLE", zh_page)
        self.assertIn("修订摘要 BETA-SUMMARY", zh_page)
        self.assertNotIn("ALPHA-ARTICLE", zh_page)
        self.assertIn("Second version marker BETA-EN", en_page)
        self.assertIn("QA Article Flow: From Private Draft to Publish", en_page)
        self.assertNotIn("ALPHA-EN", en_page)

        second = self.run_driver(
            r'''
import creation_drafts
from creation_drafts import DraftError

out = {}
posts_dir = BASE / "posts"
before = sorted(p.name for p in posts_dir.glob("*.md"))

def expect_conflict(payload, label):
    draft = creation_drafts.create_draft(BASE, payload)
    try:
        creation_drafts.publish_draft(BASE, draft["id"], confirm=True)
        return {"raised": False}
    except DraftError as exc:
        return {"raised": True, "code": exc.code, "status": getattr(exc, "status", None), "message": exc.message}

out["other_draft_same_slug"] = expect_conflict({
    "title": "另一篇草稿想占用同一个 slug",
    "title_en": "Another draft wants the same slug",
    "summary": "摘要", "summary_en": "Summary",
    "content": "正文正文。", "content_en": "Body body.",
    "slug": "qa-article-flow", "date": "2027-01-03",
}, "same-slug")
out["existing_article_slug"] = expect_conflict({
    "title": "想覆盖既有文章",
    "title_en": "Trying to overwrite an existing article",
    "summary": "摘要", "summary_en": "Summary",
    "content": "正文正文。", "content_en": "Body body.",
    "slug": "market-watch-sample", "date": "2027-01-03",
}, "existing-slug")
out["posts_unchanged_after_conflicts"] = sorted(p.name for p in posts_dir.glob("*.md")) == before

# 回滚：需要确认；恢复到第一版（ALPHA），并新增一条 before-rollback 快照。
slug = "qa-article-flow"
versions = creation_drafts.list_post_versions(BASE, slug)
first_version = [v for v in versions if v["reason"] == "publish"][0]
try:
    creation_drafts.rollback_post(BASE, slug, first_version["id"])
    out["unconfirmed_rollback_raised"] = False
except DraftError as exc:
    out["unconfirmed_rollback_raised"] = True
    out["unconfirmed_rollback_code"] = exc.code
rb = creation_drafts.rollback_post(BASE, slug, first_version["id"], confirm=True)
out["rollback"] = {k: rb.get(k) for k in ("post_slug", "path", "restored_from", "version_id")}
md = (BASE / rb["path"]).read_text(encoding="utf-8")
out["md_after_rollback_has_alpha"] = "ALPHA-ARTICLE" in md and "ALPHA-EN" in md and "ALPHA-SUMMARY" in md
out["md_after_rollback_no_beta"] = "BETA-ARTICLE" not in md and "BETA-EN" not in md
out["versions_after_rollback"] = [(v["id"], v["reason"]) for v in creation_drafts.list_post_versions(BASE, slug)]
out["posts_after_rollback"] = sorted(p.name for p in posts_dir.glob("*.md"))
emit(out)
'''
        )
        for label in ("other_draft_same_slug", "existing_article_slug"):
            with self.subTest(conflict=label):
                result = second[label]
                self.assertTrue(result["raised"], f"{label} 应被拒绝（不能覆盖/抢占已有 slug）")
                self.assertEqual(result["status"], 409, f"{label} 应返回 409：{result}")
                self.assertEqual(result["code"], "slug-exists")
        self.assertTrue(second["posts_unchanged_after_conflicts"], "冲突失败后 posts/ 不应变化")
        self.assertTrue(second["unconfirmed_rollback_raised"], "未确认回滚应被拒绝")
        self.assertEqual(second["unconfirmed_rollback_code"], "confirm-required")
        self.assertEqual(second["rollback"]["restored_from"], first["first_version_id"])
        self.assertEqual(second["rollback"]["path"], self.POST_REL)
        self.assertTrue(second["md_after_rollback_has_alpha"], "回滚后应恢复第一版中英文正文与摘要")
        self.assertTrue(second["md_after_rollback_no_beta"], "回滚后不应残留第二版内容")
        self.assertEqual(
            [reason for _id, reason in second["versions_after_rollback"]],
            ["before-rollback", "revise", "publish"],
            "回滚应保留全部历史并新增 before-rollback 快照",
        )
        self.assertEqual(second["posts_after_rollback"], sorted(before_posts + [Path(self.POST_REL).name]))
        # 正式仓库未被触碰。
        self.assertEqual(sorted(p.name for p in (REPO_ROOT / "posts").glob("*.md")), before_posts)
        self.assertFalse((REPO_ROOT / "posts" / Path(self.POST_REL).name).exists())
        # 不自动 commit / push。
        self.assert_git_untouched(head)


# ---------------------------------------------------------------------------
# 2. 研究报告：模板 + 图表 + 回测 + 公式 + 参考文献 → 发布 → 构建
# ---------------------------------------------------------------------------


class ResearchReportFlowTests(TempRepoCase):
    SLUG = "qa-research-demo"
    BACKTEST = """~~~backtest
title: 示例策略：久期轮动（合成数据）
equity:
2026-01-30, 1.000
2026-02-27, 1.012
2026-03-31, 1.006
2026-04-30, 1.021
2026-05-29, 1.034
2026-06-30, 1.028
2026-07-31, 1.041
2026-08-31, 1.055
2026-09-30, 1.048
2026-10-30, 1.062
2026-11-30, 1.071
2026-12-31, 1.085
benchmark:
2026-01-30, 1.000
2026-02-27, 1.004
2026-03-31, 1.002
2026-04-30, 1.008
2026-05-29, 1.014
2026-06-30, 1.011
2026-07-31, 1.017
2026-08-31, 1.022
2026-09-30, 1.018
2026-10-30, 1.024
2026-11-30, 1.028
2026-12-31, 1.034
periods: 12
rf: 0.02
fees: 0.0003
slippage: 0.0005
oos_start: 2026-07-31
oos_end: 2026-12-31
param_freeze: 2026-06-30
test_evidence: 样本外区间 2026-07-31 至 2026-12-31 的 6 期月度净值未参与参数拟合，仅作流程演示（合成数据）
out_of_sample: 是
method: 月频月度净值（12 期，2026-01-30 至 2026-12-31）；年化按每年 12 期（periods: 12）
source: 示例数据（合成）
as_of: 2026-12-31
note: 合成演示数据，不构成投资建议；历史回测不代表未来收益。
~~~
"""

    def test_finance_template_research_report_renders_blocks(self) -> None:
        result = self.run_driver(
            r'''
import creation_drafts, creation_templates

tpl = creation_templates.get_template("finance")
assert tpl is not None
content = tpl["content"].replace("# 在此填写研究标题", "# 利率、汇率与风险偏好：一份合成演示研究")
content += "\n\n" + BACKTEST
payload = {
    "title": "利率、汇率与风险偏好：一份合成演示研究",
    "title_en": "Rates, FX and Risk Appetite: A Synthetic Research Demo",
    "summary": "用合成数据演示研究模板：图表、回测、公式与参考文献。",
    "summary_en": "A synthetic demo of the research template: chart, backtest, formula and references.",
    "content": content,
    "content_en": "# Rates, FX and Risk Appetite\n\nA synthetic research note.\n\n> Core view: synthetic demo only.\n",
    "kind": "research",
    "tags": ["财经研究", "示例"],
    "tags_en": ["Research", "Demo"],
    "date": "2027-01-03",
    "slug": "qa-research-demo",
    "references": tpl["defaults"]["references"],
}
out = {"template_has_chart": "~~~chart" in tpl["content"], "template_has_formula": "$" in tpl["content"]}
out["template_has_footnote"] = "[^1]" in tpl["content"]
out["template_has_references"] = bool(tpl["defaults"]["references"])
draft = creation_drafts.create_draft(BASE, payload)
did = draft["id"]
out["draft_slug"] = draft["slug"]
preview = creation_drafts.preview_draft(BASE, did)
out["preview_has_chart"] = "chart" in preview["html"]
out["preview_has_formula"] = "formula" in preview["html"]
out["preview_has_backtest"] = "backtest" in preview["html"]
check = creation_drafts.check_draft(BASE, did)
out["check_ok"] = check["ok"]
out["check_summary"] = check["summary"]
out["check_errors"] = [(i["code"], i["message"][:80]) for i in check["issues"] if i["level"] == "error"]
out["check_warnings"] = [i["code"] for i in check["issues"] if i["level"] == "warn"]
pub = creation_drafts.publish_draft(BASE, did, confirm=True)
out["pub"] = {k: pub.get(k) for k in ("post_slug", "path", "version_id", "updated")}
emit(out)
'''.replace("BACKTEST", repr(self.BACKTEST))
        )
        self.assertTrue(result["template_has_chart"], "finance 模板应含 ~~~chart")
        self.assertTrue(result["template_has_formula"], "finance 模板应含公式")
        self.assertTrue(result["template_has_footnote"], "finance 模板应含脚注")
        self.assertTrue(result["template_has_references"], "finance 模板应带默认参考文献")
        self.assertEqual(result["draft_slug"], self.SLUG)
        self.assertTrue(result["preview_has_chart"] and result["preview_has_formula"], "预览应含图表与公式")
        self.assertTrue(result["preview_has_backtest"], "预览应含回测块")
        self.assertTrue(result["check_ok"], f"研究稿检查应通过：{result['check_errors']} {result['check_summary']}")
        self.assertEqual(result["check_errors"], [])
        self.assertEqual(result["pub"]["post_slug"], self.SLUG)
        self.assertFalse(result["pub"]["updated"])

        self.build()
        zh = self.dist_text(f"posts/{self.SLUG}.html")
        for marker in (
            "backtest-report",
            "backtest-metrics",
            "backtest-metric",
            "chart-figure",
            "chart-line",
            'class="formula"',
            "post-references",
            "post-reference",
            "参考文献",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, zh, f"研究稿页面缺少渲染标记：{marker}")
        self.assertIn("利率、汇率与风险偏好：一份合成演示研究", zh)
        self.assertIn("<svg", zh, "图表应渲染为内联 SVG")
        self.assertIn("formula.js", zh, "公式页应加载本地公式脚本")
        self.assertIn("合成", zh, "研究稿应保留合成数据说明")
        self.assertNotIn("Traceback", zh)
        self.assertNotIn("BuildError", zh)

        en = self.dist_text(f"en/posts/{self.SLUG}.html")
        self.assertIn("Rates, FX and Risk Appetite: A Synthetic Research Demo", en)
        self.assertIn("A synthetic research note.", en)
        self.assertIn("post-references", en, "英文页也应渲染参考文献")

        # 无公式/图表回归：既有示例文章的研究块与公式/图表能力保持。
        sample_zh = self.dist_text("posts/market-watch-sample.html")
        sample_en = self.dist_text("en/posts/market-watch-sample.html")
        for label, text in (("zh", sample_zh), ("en", sample_en)):
            with self.subTest(sample=label):
                for marker in ("backtest-report", "chart-figure", "review-card", "data-snapshot", "<svg"):
                    self.assertIn(marker, text, f"示例文章（{label}）研究块回归：缺少 {marker}")
        self.assertIn("市场观察示例", sample_zh)
        # 既有文章页仍在。
        for rel in ("posts/market-watch-sample.html", "posts/unsospironelcielosereno.html", "index.html"):
            self.assertTrue((self.base / "dist" / rel).is_file(), f"构建产物缺少既有页面：{rel}")


# ---------------------------------------------------------------------------
# 3. 真实 Glade：导入 → 预检 → 显式公开 → 平台发布 → 构建 → 升级 → 回滚
# ---------------------------------------------------------------------------


class RealGladeFlowTests(TempRepoCase):
    WID = "the-glade-qa"

    def setUp(self) -> None:
        super().setUp()
        if not GLADE_SOURCE.is_file():
            self.skipTest(f"真实 Glade 源文件不在当前环境（只读验收用，不进仓库）：{GLADE_SOURCE.name}")
        actual = _sha256_file(GLADE_SOURCE)
        self.assertEqual(actual, GLADE_SOURCE_SHA256, "真实 Glade 源文件 SHA-256 与约定不一致，拒绝继续")
        self.official_works_before = (REPO_ROOT / "works.json").read_bytes()
        self.official_static_before = sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "static").rglob("*") if p.is_file())

    def tearDown(self) -> None:
        # 真实源文件只读：测试结束再次校验哈希。
        if GLADE_SOURCE.is_file():
            self.assertEqual(_sha256_file(GLADE_SOURCE), GLADE_SOURCE_SHA256, "真实 Glade 源文件哈希在验收后发生变化")
        super().tearDown()

    def test_real_glade_import_preflight_publish_build_upgrade_rollback(self) -> None:
        result = self.run_driver(
            r'''
import creation_drafts, interactive, platform_ops, works_registry

SRC = Path(GLADE_SOURCE)
WID = "the-glade-qa"
before_hash = __import__("hashlib").sha256(SRC.read_bytes()).hexdigest()
data = SRC.read_bytes()
out = {"source_bytes": len(data), "source_hash_before": before_hash}

imported = interactive.import_source(
    BASE, filename=SRC.name, data=data, title="The Glade 林间空地 — 超技华彩版",
    title_en="The Glade — Virtuoso Edition", summary="本地隔离验收（不公开）",
    summary_en="Local isolated acceptance only", category="interactive",
    tags=["交互作品", "音乐"], license="", work_id=WID,
)
work = imported["work"]
out["work_id"] = work["id"]
out["work_kind"] = work["kind"]
out["visibility_after_import"] = work.get("visibility")
report = imported["report"]
out["report_ok"] = report["ok"]
out["report_summary"] = report["summary"]
out["issue_levels"] = [(i["level"], i["code"]) for i in report["issues"]]
out["assets"] = [(a["path"], a["size"], a["kind"], bool(a["entry"]), bool(a["required"])) for a in report["assets"]]
out["asset_count"] = len(report["assets"])
out["entry"] = report["entry"]
out["total_bytes"] = report["total_bytes"]
out["max_file_bytes"] = report["max_file_bytes"]
out["pages_limit"] = report["pages_limit"]
out["external_urls"] = list(report["external_urls"])
out["sandbox_iframe"] = report["sandbox"]["iframe"]
out["sandbox_csp"] = report["sandbox"]["csp"]
out["audio_assets"] = [a["path"] for a in report["assets"] if a["kind"] == "audio"]

state = BASE / ".studio-state/creation/interactive" / WID
work_dir = state / "work"
entry_text = (work_dir / "index.html").read_text(encoding="utf-8")
manifest = json.loads((state / "manifest.json").read_text(encoding="utf-8"))
out["state_manifest_source_hash"] = manifest.get("source_hash")
out["state_manifest_source_name"] = manifest.get("source_name")
out["entry_has_csp_meta"] = 'http-equiv="Content-Security-Policy"' in entry_text
out["entry_has_form_action_none"] = "form-action 'none'" in entry_text
out["entry_has_referrer"] = 'name="referrer"' in entry_text
out["entry_has_form_shim"] = "__edwardFormShim" in entry_text
out["entry_has_resolver"] = "__edwardResolveData" in entry_text
out["entry_large_base64_runs"] = len(__import__("re").findall(r"[A-Za-z0-9+/]{65536,}", entry_text))
out["entry_leaks_source_name"] = "超技华彩版.html" in entry_text
out["no_public_before_publish"] = not (BASE / "static/interactive" / WID).exists()
out["works_json_untouched_before_publish"] = "the-glade-qa" not in (BASE / "works.json").read_text(encoding="utf-8")

paths = [a["path"] for a in report["assets"]]
def expect_error(fn):
    try:
        fn()
        return {"raised": False}
    except Exception as exc:
        return {"raised": True, "code": getattr(exc, "code", ""), "status": getattr(exc, "status", None), "message": str(exc)[:160]}

# 显式选择公开资源：未选 / 空 / 未知 / 缺入口都应被拒绝；仅选入口是允许的，但这里不发布。
out["publish_without_assets"] = expect_error(lambda: interactive.publish(BASE, WID, confirm=True))
out["publish_empty_assets"] = expect_error(lambda: interactive.publish(BASE, WID, confirm=True, public_assets=[]))
out["publish_unknown_asset"] = expect_error(lambda: interactive.publish(BASE, WID, confirm=True, public_assets=["index.html", "assets/embedded/nope.mp3"]))
out["publish_missing_entry"] = expect_error(lambda: interactive.publish(BASE, WID, confirm=True, public_assets=[paths[1]]))
out["platform_publish_unconfirmed"] = expect_error(lambda: platform_ops.publish_work(BASE, WID))
out["no_public_after_rejected"] = not (BASE / "static/interactive" / WID).exists()

check = platform_ops.check_work(BASE, WID)
out["check_work_ok"] = check["ok"]
out["check_work_errors"] = [(i["level"], i["code"]) for i in check["issues"] if i["level"] == "error"]

# 平台发布 v1：显式选择全部 12 个资源（入口 + 11 段音频）。
pub1 = platform_ops.publish_work(BASE, WID, confirm=True, public_assets=paths)
out["pub1"] = {k: pub1.get(k) for k in ("work_id", "kind", "published", "version", "interactive_version")}
out["pub1_files"] = [(f["path"], f["size"], f["sha256"]) for f in pub1.get("files") or []]
public_dir = BASE / "static/interactive" / WID
out["public_files_v1"] = sorted(p.relative_to(public_dir).as_posix() for p in public_dir.rglob("*") if p.is_file())
out["public_hashes_v1"] = {rel: __import__("hashlib").sha256((public_dir / rel).read_bytes()).hexdigest() for rel in out["public_files_v1"]}
wj = json.loads((BASE / "works.json").read_text(encoding="utf-8"))
entry = [w for w in wj["works"] if w.get("id") == WID]
out["works_has_glade_after_publish"] = len(entry) == 1
out["public_entry_v1"] = {k: (entry[0].get(k) if entry else None) for k in ("id", "kind", "title", "title_en", "summary_en", "visibility", "status", "version")}
out["public_entry_interactive_v1"] = (entry[0].get("interactive") or {}) if entry else None

# 更新版本 v2：改英文元数据，并故意少选最后一个音频（asset-11）→ 公开资源集合变化。
works_registry.save_work(BASE, {"id": WID, "title_en": "The Glade — QA Revised", "summary_en": "Revised summary for v2"})
subset = [p for p in paths if not p.endswith("asset-11.mp3")]
pub2 = platform_ops.publish_work(BASE, WID, confirm=True, public_assets=subset)
out["pub2"] = {k: pub2.get(k) for k in ("work_id", "version", "interactive_version")}
out["public_files_v2"] = sorted(p.relative_to(public_dir).as_posix() for p in public_dir.rglob("*") if p.is_file())
wj2 = json.loads((BASE / "works.json").read_text(encoding="utf-8"))
entry2 = [w for w in wj2["works"] if w.get("id") == WID][0]
out["public_entry_v2"] = {k: entry2.get(k) for k in ("title_en", "summary_en", "version")}
out["public_entry_interactive_v2"] = (entry2.get("interactive") or {}).get("version")

# 回滚到 v1 的发布快照：资源（asset-11 音频）与元数据（title_en/summary_en）一起恢复。
versions = works_registry.list_versions(BASE, WID)
v1_snapshot = None
for item in versions:
    snap = works_registry.get_version(BASE, WID, item["id"])
    if item["reason"] == "publish" and (snap["work"].get("interactive") or {}).get("version") == 1:
        v1_snapshot = item["id"]
        break
out["version_meta"] = [(v["id"], v["reason"], v["version"], v["public"]) for v in versions]
out["v1_snapshot"] = v1_snapshot
out["rollback_unconfirmed"] = expect_error(lambda: platform_ops.rollback_work(BASE, WID, v1_snapshot or "x"))
rb = platform_ops.rollback_work(BASE, WID, v1_snapshot, confirm=True)
out["rollback"] = {k: rb.get(k) for k in ("work_id", "kind", "rolled_back", "version", "interactive_version", "restored_from")}
out["rollback_files"] = [(f["path"], f["sha256"]) for f in rb.get("files") or []]
out["public_files_after_rollback"] = sorted(p.relative_to(public_dir).as_posix() for p in public_dir.rglob("*") if p.is_file())
out["public_hashes_after_rollback"] = {rel: __import__("hashlib").sha256((public_dir / rel).read_bytes()).hexdigest() for rel in out["public_files_after_rollback"]}
wj3 = json.loads((BASE / "works.json").read_text(encoding="utf-8"))
entry3 = [w for w in wj3["works"] if w.get("id") == WID][0]
out["public_entry_after_rollback"] = {k: entry3.get(k) for k in ("title", "title_en", "summary_en", "version")}
out["public_entry_interactive_after_rollback"] = (entry3.get("interactive") or {}).get("version")
out["versions_after_rollback"] = [(v["id"], v["reason"]) for v in works_registry.list_versions(BASE, WID)]
out["releases_after_rollback"] = [(r["version"], r["is_current"], r["published"]) for r in interactive.list_releases(BASE, WID)]
out["release_files"] = [(r["version"], sorted(f["path"] for f in r.get("files") or [])) for r in interactive.list_releases(BASE, WID)]

after_hash = __import__("hashlib").sha256(SRC.read_bytes()).hexdigest()
out["source_hash_after"] = after_hash
out["source_unchanged"] = before_hash == after_hash
emit(out)
'''.replace("GLADE_SOURCE", repr(str(GLADE_SOURCE))),
            timeout=420,
        )

        self.assertEqual(result["source_hash_before"], GLADE_SOURCE_SHA256)
        self.assertEqual(result["source_hash_after"], GLADE_SOURCE_SHA256)
        self.assertTrue(result["source_unchanged"], "真实 Glade 源文件哈希前后必须一致（只读）")
        self.assertEqual(result["work_id"], self.WID)
        self.assertEqual(result["work_kind"], "interactive")
        self.assertEqual(result["visibility_after_import"], "private")
        # 预检：0 error、12 资源、最大 18.22 MiB < 25 MiB、总量 27.62 MB、入口 6.66 MB。
        self.assertTrue(result["report_ok"], f"真实 Glade 预检应通过：{result['issue_levels']}")
        self.assertEqual(result["report_summary"]["errors"], 0)
        self.assertEqual(result["issue_levels"], [])
        self.assertEqual(result["asset_count"], GLADE_EXPECTED_ASSET_COUNT)
        self.assertEqual(result["max_file_bytes"], GLADE_EXPECTED_MAX_BYTES)
        self.assertLess(result["max_file_bytes"], 25 * 1024 * 1024, "最大文件应小于 25 MiB")
        self.assertEqual(result["total_bytes"], GLADE_EXPECTED_TOTAL_BYTES)
        self.assertEqual(result["entry"], "index.html")
        entry_asset = result["assets"][0]
        self.assertEqual(entry_asset[0], "index.html")
        self.assertEqual(entry_asset[1], GLADE_EXPECTED_ENTRY_BYTES)
        self.assertTrue(entry_asset[3] and entry_asset[4], "入口 HTML 应标记为 entry 且 required")
        self.assertEqual(len(result["audio_assets"]), 11, "应拆分出 11 段音频资源")
        self.assertEqual(result["external_urls"], [], "真实 Glade 不应有自动外链请求")
        self.assertEqual(result["sandbox_iframe"], "allow-scripts")
        for directive in ("form-action 'none'", "connect-src 'none'", "default-src 'none'"):
            self.assertIn(directive, result["sandbox_csp"])
        self.assertEqual(result["pages_limit"], 25 * 1024 * 1024)
        # 入口处理：CSP/referrer/shim/resolver，无超大 base64 残留，不泄露源文件名。
        self.assertTrue(result["entry_has_csp_meta"])
        self.assertTrue(result["entry_has_form_action_none"])
        self.assertTrue(result["entry_has_referrer"])
        self.assertTrue(result["entry_has_form_shim"], "入口应注入合成 submit shim（__edwardFormShim）")
        self.assertTrue(result["entry_has_resolver"], "入口应注入 __edwardResolveData resolver")
        self.assertEqual(result["entry_large_base64_runs"], 0, "拆分后入口不应残留 >=64KiB 的裸 base64")
        self.assertFalse(result["entry_leaks_source_name"], "入口不应写入原文件名（只留在 state manifest）")
        self.assertEqual(result["state_manifest_source_hash"], GLADE_SOURCE_SHA256)
        self.assertEqual(result["state_manifest_source_name"], GLADE_SOURCE.name)
        # 导入后仍未公开；works.json 未写入。
        self.assertTrue(result["no_public_before_publish"], "导入后 static/interactive/<id>/ 不应存在")
        self.assertTrue(result["works_json_untouched_before_publish"], "导入后 works.json 不应出现该作品")
        # 显式选择公开资源的拒绝路径。
        for label in ("publish_without_assets", "publish_empty_assets", "publish_unknown_asset", "publish_missing_entry"):
            with self.subTest(rejected=label):
                self.assertTrue(result[label]["raised"], f"{label} 应被拒绝（必须显式选择公开资源且含入口）")
                self.assertIn(result[label]["status"], (400, 409, 422), f"{label} 应带 4xx 状态：{result[label]}")
        self.assertEqual(result["publish_without_assets"]["code"], "invalid-public-assets")
        self.assertEqual(result["publish_empty_assets"]["code"], "entry-not-selected")
        self.assertEqual(result["publish_unknown_asset"]["code"], "unknown-asset")
        self.assertEqual(result["publish_missing_entry"]["code"], "entry-not-selected")
        self.assertTrue(result["platform_publish_unconfirmed"]["raised"], "平台发布未确认必须被拒绝")
        self.assertEqual(result["platform_publish_unconfirmed"]["code"], "confirm-required")
        self.assertTrue(result["no_public_after_rejected"], "被拒绝的发布不应留下公开目录")
        self.assertTrue(result["check_work_ok"], f"平台检查应通过（无隐私误报）：{result['check_work_errors']}")
        self.assertEqual(result["check_work_errors"], [])
        # 平台发布 v1。
        self.assertEqual(result["pub1"]["kind"], "interactive")
        self.assertTrue(result["pub1"]["published"])
        self.assertEqual(result["pub1"]["interactive_version"], 1)
        self.assertEqual(len(result["pub1_files"]), GLADE_EXPECTED_ASSET_COUNT)
        self.assertEqual(result["pub1"]["version"], result["public_entry_v1"]["version"])
        self.assertEqual(result["public_files_v1"], sorted(path for path, _size, _kind, _entry, _req in result["assets"]))
        self.assertEqual(sum(size for _p, size, _k, _e, _r in result["assets"]), GLADE_EXPECTED_TOTAL_BYTES)
        self.assertTrue(result["works_has_glade_after_publish"], "平台发布后（临时副本）works.json 应有该作品")
        self.assertEqual(result["public_entry_v1"]["title"], "The Glade 林间空地 — 超技华彩版")
        self.assertEqual(result["public_entry_v1"]["title_en"], "The Glade — Virtuoso Edition")
        self.assertEqual(result["public_entry_v1"]["status"], "published")
        self.assertEqual(result["public_entry_interactive_v1"]["sandbox"], "allow-scripts")
        self.assertEqual(result["public_entry_interactive_v1"]["version"], 1)
        # 更新版本 v2（少选一个音频）。
        self.assertEqual(result["pub2"]["interactive_version"], 2)
        self.assertNotIn("assets/embedded/asset-11.mp3", result["public_files_v2"], "v2 少选音频后公开目录不应含 asset-11")
        self.assertIn("assets/embedded/asset-11.mp3", result["public_files_v1"])
        self.assertEqual(result["public_entry_v2"]["title_en"], "The Glade — QA Revised")
        self.assertEqual(result["public_entry_v2"]["summary_en"], "Revised summary for v2")
        self.assertEqual(result["public_entry_interactive_v2"], 2)
        # 回滚：资源 + 元数据一起恢复。
        self.assertTrue(result["v1_snapshot"], "应能找到 v1 的发布快照")
        self.assertTrue(result["rollback_unconfirmed"]["raised"], "未确认回滚应被拒绝")
        self.assertEqual(result["rollback"]["kind"], "interactive")
        self.assertTrue(result["rollback"]["rolled_back"])
        self.assertEqual(result["rollback"]["interactive_version"], 1)
        self.assertEqual(result["rollback"]["restored_from"], result["v1_snapshot"])
        self.assertEqual(result["public_files_after_rollback"], result["public_files_v1"], "回滚后公开资源应与 v1 完全一致")
        self.assertEqual(result["public_hashes_after_rollback"], result["public_hashes_v1"], "回滚后公开文件哈希应与 v1 一致")
        self.assertIn("assets/embedded/asset-11.mp3", result["public_files_after_rollback"], "回滚应恢复 v2 少选的音频")
        self.assertEqual(result["public_entry_after_rollback"]["title_en"], "The Glade — Virtuoso Edition")
        self.assertEqual(result["public_entry_after_rollback"]["summary_en"], "Local isolated acceptance only")
        self.assertEqual(result["public_entry_interactive_after_rollback"], 1)
        self.assertEqual(len(result["rollback_files"]), GLADE_EXPECTED_ASSET_COUNT)
        reasons = [reason for _id, reason in result["versions_after_rollback"]]
        self.assertIn("rollback", reasons, "回滚应新增一条 rollback 快照，不删除历史")
        self.assertGreaterEqual(len(reasons), 4)
        self.assertEqual([r[0] for r in result["releases_after_rollback"]], [1, 2], "release 历史不应被删除")
        self.assertEqual([r[1] for r in result["releases_after_rollback"]], [True, False], "当前指针应回到 v1")

        # 构建：作品详情（中英文）含 sandbox iframe；入口含 CSP；_headers 有交互规则；sitemap 收录。
        self.build()
        zh_detail = self.dist_text(f"works/{self.WID}.html")
        en_detail = self.dist_text(f"en/works/{self.WID}.html")
        for label, text in (("zh", zh_detail), ("en", en_detail)):
            with self.subTest(detail=label):
                self.assertRegex(
                    text,
                    r'<iframe[^>]*src="(?:\.\./)+static/interactive/the-glade-qa/index\.html"[^>]*>',
                    f"{label} 作品详情应含指向公开入口的 iframe",
                )
                iframe = text[text.index("<iframe") : text.index(">", text.index("<iframe")) + 1]
                self.assertIn('sandbox="allow-scripts"', iframe, f"{label} iframe 必须 sandbox=allow-scripts")
                self.assertNotIn("allow-same-origin", iframe, f"{label} iframe 不应允许 allow-same-origin")
                self.assertIn('allow="autoplay"', iframe, f"{label} iframe 应允许 autoplay")
                self.assertIn("referrerpolicy", iframe.lower(), f"{label} iframe 应限制 referrer")
        self.assertIn("The Glade 林间空地 — 超技华彩版", zh_detail)
        self.assertIn("The Glade — Virtuoso Edition", en_detail)
        works_zh = self.dist_text("works.html")
        works_en = self.dist_text("en/works.html")
        self.assertIn("The Glade 林间空地 — 超技华彩版", works_zh, "作品集索引应列出该交互作品（临时副本）")
        self.assertIn("The Glade — Virtuoso Edition", works_en)
        public_entry = self.base / "dist" / "static" / "interactive" / self.WID / "index.html"
        self.assertTrue(public_entry.is_file(), "dist 应包含公开入口 HTML")
        dist_entry_text = public_entry.read_text(encoding="utf-8", errors="replace")
        self.assertIn('http-equiv="Content-Security-Policy"', dist_entry_text)
        self.assertIn("form-action 'none'", dist_entry_text)
        self.assertIn("__edwardFormShim", dist_entry_text)
        self.assertIn("__edwardResolveData", dist_entry_text)
        dist_files = sorted(p.relative_to(self.base / "dist" / "static" / "interactive" / self.WID).as_posix() for p in (self.base / "dist" / "static" / "interactive" / self.WID).rglob("*") if p.is_file())
        self.assertEqual(dist_files, result["public_files_v1"], "dist 应包含回滚后（v1）的 12 个公开文件")
        headers = self.dist_text("_headers")
        self.assertIn("/static/interactive/*", headers)
        self.assertIn("sandbox allow-scripts", headers)
        self.assertIn("form-action 'none'", headers)
        sitemap = self.dist_text("sitemap.xml")
        for path in ("/works/the-glade-qa", "/en/works/the-glade-qa", "/works", "/en/works"):
            with self.subTest(sitemap=path):
                self.assertIn(path, sitemap, f"sitemap.xml 应收录 {path}")

        # 正式仓库 / 正式 works.json / 正式 static 未被触碰。
        self.assertEqual((REPO_ROOT / "works.json").read_bytes(), self.official_works_before, "正式 works.json 不应被改动")
        self.assertEqual(
            sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "static").rglob("*") if p.is_file()),
            self.official_static_before,
            "正式 static/ 不应新增/修改文件",
        )
        self.assertFalse((REPO_ROOT / "static" / "interactive").exists(), "正式仓库不应出现 static/interactive/")
        # The author's real Studio may legitimately keep runtime state (e.g. a
        # schedule lock); only test-specific Glade artifacts must be absent.
        creation_state = REPO_ROOT / ".studio-state" / "creation"
        leaked = (
            [p.relative_to(REPO_ROOT).as_posix() for p in creation_state.rglob("*") if "the-glade-qa" in p.name]
            if creation_state.exists()
            else []
        )
        self.assertEqual(leaked, [], "正式仓库不应出现真实 Glade 验收作品的状态")
        official = json.loads(self.official_works_before.decode("utf-8"))
        self.assertEqual([w.get("id") for w in official["works"]], ["market-watch-sample", "unsospironelcielosereno"])
        self.assertEqual(_sha256_file(GLADE_SOURCE), GLADE_SOURCE_SHA256, "验收结束后真实 Glade 源文件哈希必须不变")


# ---------------------------------------------------------------------------
# 4. 摄影发布：图片合集 → 压缩 → 显式公开 → 作品元数据 → 发布 → 索引/详情
# ---------------------------------------------------------------------------


class PhotographyFlowTests(TempRepoCase):
    WID = "qa-photo-set"

    def test_photo_collection_compress_select_publish_and_build(self) -> None:
        result = self.run_driver(
            r'''
import base64, io
try:
    from PIL import Image
except Exception as exc:
    emit({"pillow": False, "error": str(exc)})
    raise SystemExit(0)

import creation_importers, media_library, platform_ops, works_registry

uploads_before = sorted(p.name for p in (BASE / "static" / "images").glob("upload-*"))

def jpeg_bytes(color, size=(2400, 1600), tag="QA-Camera"):
    im = Image.new("RGB", size, color)
    for x in range(0, size[0], 24):
        for y in range(0, size[1], 96):
            im.putpixel((x, y), (x % 256, y % 256, (x + y) % 256))
    exif = Image.Exif()
    exif[0x010F] = tag
    exif[0x0110] = "QA-Phone"
    exif[0x0112] = 1
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=92, exif=exif.tobytes())
    return buf.getvalue()

a = jpeg_bytes((180, 120, 80), tag="QA-Camera-A")
b = jpeg_bytes((80, 140, 180), tag="QA-Camera-B")
out = {"pillow": True, "original_a_bytes": len(a), "original_b_bytes": len(b)}
out["original_a_sha"] = __import__("hashlib").sha256(a).hexdigest()
out["original_b_sha"] = __import__("hashlib").sha256(b).hexdigest()
orig_exif = Image.open(io.BytesIO(a)).getexif()
out["original_has_exif"] = 0x010F in orig_exif and 0x0110 in orig_exif

imported = creation_importers.import_images(BASE, [
    {"name": "a.jpg", "data_base64": base64.b64encode(a).decode()},
    {"name": "b.jpg", "data_base64": base64.b64encode(b).decode()},
    {"name": "a-copy.jpg", "data_base64": base64.b64encode(a).decode()},
], title_prefix="林间光影 · ")
out["import_assets"] = [(x["id"], x["title"], x["kind"], x["size"], x["sha256"]) for x in imported["assets"]]
out["import_duplicates"] = len(imported.get("duplicates") or [])
out["import_errors"] = list(imported.get("errors") or [])
aid = imported["assets"][0]["id"]
out["asset_id"] = aid
out["private_only_after_import"] = (not (BASE / "static/portfolio").exists()) and sorted(p.name for p in (BASE / "static" / "images").glob("upload-*")) == uploads_before
out["asset_private_after_import"] = not (media_library.get_asset(BASE, aid).get("public"))

compressed = media_library.compress_asset(BASE, aid)
derivative = compressed.get("derivative") or {}
compression = compressed.get("compression") or derivative.get("compression") or {}
out["compress_status"] = compression.get("status") or ("ok" if derivative.get("size") else "skipped")
out["compress_note"] = compression.get("note") or derivative.get("note") or ""
out["derivative"] = {k: derivative.get(k) for k in ("name", "size", "width", "height", "mime", "sha256")}
out["exif_removed_flag"] = bool((derivative.get("compression") or {}).get("exif_removed"))
if out["compress_status"] != "ok":
    emit(out)
    raise SystemExit(0)
src_dir = BASE / ".studio-state/creation/media/sources" / aid
out["source_files"] = sorted(p.name for p in src_dir.iterdir())
out["source_bytes_after_compress"] = (src_dir / "a.jpg").read_bytes() == a
deriv_bytes = (BASE / ".studio-state/creation/media" / "derivatives" / aid / derivative["name"]).read_bytes()
deriv_exif = Image.open(io.BytesIO(deriv_bytes)).getexif()
out["derivative_has_exif"] = (0x010F in deriv_exif) or (0x0110 in deriv_exif) or (0x0112 in deriv_exif)
out["derivative_smaller"] = derivative["size"] < len(a)
out["derivative_dims"] = [Image.open(io.BytesIO(deriv_bytes)).size[0], Image.open(io.BytesIO(deriv_bytes)).size[1]]
out["derivative_sha"] = __import__("hashlib").sha256(deriv_bytes).hexdigest()
out["no_public_after_compress"] = not (BASE / "static/portfolio").exists()

public_asset = media_library.select_public(BASE, aid, variant="derivative")
pub = public_asset.get("public") or {}
out["public"] = {k: pub.get(k) for k in ("path", "url", "variant", "sha256", "size", "filename")}
public_path = BASE / pub["path"]
out["public_file_exists"] = public_path.is_file()
out["public_file_sha"] = __import__("hashlib").sha256(public_path.read_bytes()).hexdigest() if public_path.is_file() else ""
out["public_dir_files"] = sorted(p.name for p in (BASE / "static/portfolio").iterdir())
out["original_not_public"] = not any(__import__("hashlib").sha256(p.read_bytes()).hexdigest() == out["original_a_sha"] for p in (BASE / "static/portfolio").iterdir())
out["sources_still_private"] = sorted(p.name for p in src_dir.iterdir()) == ["a.jpg"]
size_report = media_library.size_report(BASE)
out["size_report"] = {k: size_report.get(k) for k in ("count", "public_count", "public_bytes", "total_bytes", "over_limit", "orphans")}

wid = "qa-photo-set"
saved = works_registry.save_work(BASE, {
    "id": wid, "kind": "photography", "category": "photography",
    "title": "林间光影：摄影图集", "title_en": "Light in the Woods: A Photo Set",
    "summary": "两张合成测试图，仅用于验收。", "summary_en": "Two synthetic test images for acceptance only.",
    "description": "中文简介 ALPHA-PHOTO：合成测试图，不涉及真实作品。",
    "description_en": "English description ALPHA-PHOTO-EN: synthetic test images only.",
    "tags": ["摄影", "测试"], "tags_en": ["Photography", "Test"],
    "date": "2027-01-03", "cover": pub["url"], "license": "CC BY-NC 4.0",
})
out["saved_visibility"] = saved.get("visibility")
out["works_json_after_save_has_id"] = wid in (BASE / "works.json").read_text(encoding="utf-8")
published = platform_ops.publish_work(BASE, wid, confirm=True)
out["publish"] = {k: published.get(k) for k in ("work_id", "kind", "published", "version")}
wj = json.loads((BASE / "works.json").read_text(encoding="utf-8"))
entry = [w for w in wj["works"] if w.get("id") == wid][0]
out["public_entry"] = {k: entry.get(k) for k in ("id", "kind", "title", "title_en", "summary_en", "cover", "license", "version")}
# 公开后被作品引用：取消公开应被拒绝（引用保护）。
try:
    media_library.unselect_public(BASE, aid)
    out["unselect_while_referenced"] = {"raised": False}
except Exception as exc:
    out["unselect_while_referenced"] = {"raised": True, "code": getattr(exc, "code", ""), "message": str(exc)[:120]}
refs = media_library.references(BASE)
out["references_orphans"] = list(refs.get("orphans") or [])
emit(out)
'''
        )
        if not result.get("pillow"):
            self.skipTest(f"Pillow 不可用：已跳过摄影压缩验收（{result.get('error', '')}）")
        self.assertEqual(result["import_errors"], [])
        self.assertEqual(len(result["import_assets"]), 2, "图片合集应去重为 2 个素材")
        self.assertEqual(result["import_duplicates"], 1, "重复图片应被哈希去重")
        for asset in result["import_assets"]:
            self.assertEqual(asset[2], "image")
        self.assertTrue(result["private_only_after_import"], "导入图片不应自动写入公开目录")
        self.assertTrue(result["asset_private_after_import"], "导入素材默认私有（public 为空）")
        self.assertEqual(result["compress_status"], "ok", f"Pillow 压缩应成功：{result.get('compress_note')}")
        self.assertEqual(result["derivative_dims"], [2000, 1333], "压缩应限制最长边 2000（2400x1600 → 2000x1333）")
        self.assertTrue(result["derivative_smaller"], "派生件应小于原图")
        self.assertTrue(result["exif_removed_flag"], "压缩记录应标明已去 EXIF")
        self.assertTrue(result["original_has_exif"], "测试原图应带 EXIF（用于验证去除）")
        self.assertFalse(result["derivative_has_exif"], "派生件不应保留 EXIF（相机/机型/方向）")
        self.assertTrue(result["source_bytes_after_compress"], "压缩必须保留源件原字节")
        self.assertEqual(result["source_files"], ["a.jpg"], "私有源件目录应只保留原件")
        self.assertTrue(result["no_public_after_compress"], "压缩本身不应公开任何文件")
        self.assertEqual(result["public"]["variant"], "derivative", "显式公开默认应使用派生件")
        self.assertTrue(result["public_file_exists"], "公开副本应写入 static/portfolio/")
        self.assertEqual(result["public"]["path"].split("/")[0:2], ["static", "portfolio"])
        self.assertEqual(result["public_file_sha"], result["derivative_sha"], "公开副本应与派生件逐字节一致")
        self.assertEqual(result["public_dir_files"], [result["public"]["filename"]], "static/portfolio 只应有本次公开的派生件")
        self.assertTrue(result["original_not_public"], "原始 JPEG 不应进入 static/portfolio/")
        self.assertTrue(result["sources_still_private"], "源件仍应保留在私有 state/media/sources/")
        self.assertEqual(result["size_report"]["public_count"], 1)
        self.assertEqual(result["size_report"]["over_limit"], [], "公开素材均未超过 25 MiB")
        self.assertIn(result["asset_id"], result["size_report"]["orphans"], "尚未被作品/文章引用时，素材应被列为孤儿")
        self.assertNotIn(result["asset_id"], result["references_orphans"], "作品发布后该公开素材不应再是孤儿")
        self.assertEqual(len(result["references_orphans"]), 1, "另一张未公开/未引用的图片仍是孤儿")
        self.assertEqual(result["saved_visibility"], "private", "保存作品元数据不应自动公开")
        self.assertFalse(result["works_json_after_save_has_id"], "保存私有作品不应写 works.json")
        self.assertTrue(result["publish"]["published"])
        self.assertEqual(result["public_entry"]["kind"], "photography")
        self.assertEqual(result["public_entry"]["cover"], result["public"]["url"])
        self.assertEqual(result["public_entry"]["title_en"], "Light in the Woods: A Photo Set")
        self.assertEqual(result["public_entry"]["license"], "CC BY-NC 4.0")
        self.assertTrue(result["unselect_while_referenced"]["raised"], "被作品引用的公开素材不应允许取消公开")

        self.build()
        works_zh = self.dist_text("works.html")
        works_en = self.dist_text("en/works.html")
        self.assertIn("林间光影：摄影图集", works_zh, "作品集索引应列出摄影作品（中文）")
        self.assertIn("Light in the Woods: A Photo Set", works_en, "作品集索引应列出摄影作品（英文）")
        self.assertIn("static/portfolio/" + result["public"]["filename"], works_zh, "作品集卡片应引用公开派生图")
        self.assertIn("摄影", works_zh, "作品集应显示摄影类型/分类")
        self.assertIn("Photography", works_en)
        detail_zh = self.dist_text(f"works/{self.WID}.html")
        detail_en = self.dist_text(f"en/works/{self.WID}.html")
        self.assertIn("林间光影：摄影图集", detail_zh)
        self.assertIn("中文简介 ALPHA-PHOTO", detail_zh)
        self.assertIn("static/portfolio/" + result["public"]["filename"], detail_zh)
        self.assertRegex(detail_zh, r"<img[^>]+static/portfolio/", "详情页应显示公开派生图")
        self.assertIn("Light in the Woods: A Photo Set", detail_en)
        self.assertIn("English description ALPHA-PHOTO-EN", detail_en)
        self.assertIn("static/portfolio/" + result["public"]["filename"], detail_en)
        # dist 只含公开派生件；原始/私有源件不进入 dist。
        dist_portfolio = sorted(p.name for p in (self.base / "dist" / "static" / "portfolio").iterdir() if p.is_file())
        self.assertEqual(dist_portfolio, [result["public"]["filename"]], "dist/static/portfolio 只应包含显式公开的派生件")
        dist_portfolio_sha = _sha256_file(self.base / "dist" / "static" / "portfolio" / dist_portfolio[0])
        self.assertEqual(dist_portfolio_sha, result["derivative_sha"])
        for root_name in ("static/portfolio", "static/images"):
            root = self.base / "dist" / root_name
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotEqual(_sha256_file(path), result["original_a_sha"], f"原始 JPEG 不应进入 dist：{path}")
                    self.assertNotEqual(_sha256_file(path), result["original_b_sha"], f"原始 JPEG 不应进入 dist：{path}")
        self.assertFalse((self.base / "dist" / ".studio-state").exists())
        self.assertFalse((self.base / "dist" / "static" / "media").exists(), "私有媒体源件不应进入 dist")


# ---------------------------------------------------------------------------
# 5. 双语更新：作品与草稿的英文内容更新 → 新版本 → 构建英文页 → 回滚恢复
# ---------------------------------------------------------------------------


class BilingualFlowTests(TempRepoCase):
    def test_work_bilingual_update_and_rollback(self) -> None:
        wid = "qa-bilingual-work"
        first = self.run_driver(
            r'''
import platform_ops, works_registry
wid = "qa-bilingual-work"
saved = works_registry.save_work(BASE, {
    "id": wid, "kind": "original", "category": "original",
    "title": "双语作品：原版中文标题", "title_en": "Bilingual Work: Original English Title",
    "summary": "中文摘要 ALPHA-ZH：原版。", "summary_en": "English summary ALPHA-EN: original.",
    "description": "中文简介 ALPHA-DESC：原版。", "description_en": "English description ALPHA-DESC-EN: original.",
    "tags": ["测试"], "tags_en": ["Test"], "date": "2027-01-03",
})
pub = platform_ops.publish_work(BASE, wid, confirm=True)
emit({"saved_version": saved.get("version"), "pub_version": pub.get("version")})
'''
        )
        self.assertEqual(first["saved_version"], 1)
        self.build()
        en_detail = self.dist_text(f"en/works/{wid}.html")
        zh_detail = self.dist_text(f"works/{wid}.html")
        self.assertIn("Bilingual Work: Original English Title", en_detail)
        self.assertIn("English summary ALPHA-EN: original.", en_detail)
        self.assertIn("English description ALPHA-DESC-EN: original.", en_detail)
        self.assertIn("双语作品：原版中文标题", zh_detail)
        self.assertIn("中文简介 ALPHA-DESC：原版。", zh_detail)
        self.assertIn("Bilingual Work: Original English Title", self.dist_text("en/works.html"))
        self.assertIn("双语作品：原版中文标题", self.dist_text("works.html"))

        second = self.run_driver(
            r'''
import platform_ops, works_registry
wid = "qa-bilingual-work"
works_registry.save_work(BASE, {
    "id": wid,
    "title_en": "Bilingual Work: Revised English Title",
    "summary_en": "English summary BETA-EN: revised.",
    "description_en": "English description BETA-EN: revised.",
})
pub = platform_ops.publish_work(BASE, wid, confirm=True)
emit({"pub_version": pub.get("version")})
'''
        )
        self.assertGreater(second["pub_version"], first["pub_version"])
        self.build()
        en_detail = self.dist_text(f"en/works/{wid}.html")
        en_index = self.dist_text("en/works.html")
        self.assertIn("Bilingual Work: Revised English Title", en_detail)
        self.assertIn("English summary BETA-EN: revised.", en_detail)
        self.assertIn("English description BETA-EN: revised.", en_detail)
        self.assertNotIn("Original English Title", en_detail, "英文页应更新为新版本标题")
        self.assertNotIn("ALPHA-EN", en_detail)
        self.assertIn("Bilingual Work: Revised English Title", en_index)
        self.assertNotIn("Original English Title", en_index)
        # 中文内容未被英文更新影响。
        zh_detail = self.dist_text(f"works/{wid}.html")
        self.assertIn("双语作品：原版中文标题", zh_detail)
        self.assertIn("中文简介 ALPHA-DESC：原版。", zh_detail)

        third = self.run_driver(
            r'''
import platform_ops, works_registry
wid = "qa-bilingual-work"
versions = works_registry.list_versions(BASE, wid)
v1 = None
for item in versions:
    snap = works_registry.get_version(BASE, wid, item["id"])
    if item["reason"] == "publish" and snap["work"].get("title_en") == "Bilingual Work: Original English Title":
        v1 = item["id"]
        break
rb = platform_ops.rollback_work(BASE, wid, v1, confirm=True)
entry = [w for w in json.loads((BASE / "works.json").read_text(encoding="utf-8"))["works"] if w.get("id") == wid][0]
emit({
    "v1": v1,
    "rollback": {k: rb.get(k) for k in ("kind", "rolled_back", "version", "restored_from", "interactive", "files")},
    "entry_title_en": entry.get("title_en"),
    "entry_summary_en": entry.get("summary_en"),
    "entry_version": entry.get("version"),
    "versions_after": [(v["id"], v["reason"]) for v in works_registry.list_versions(BASE, wid)],
})
'''
        )
        self.assertTrue(third["v1"], "应能找到 v1 的发布快照")
        self.assertEqual(third["rollback"]["kind"], "original")
        self.assertTrue(third["rollback"]["rolled_back"])
        self.assertIsNone(third["rollback"]["interactive"], "非交互作品回滚只涉及元数据")
        self.assertEqual(third["rollback"]["files"], [])
        self.assertEqual(third["entry_title_en"], "Bilingual Work: Original English Title")
        self.assertEqual(third["entry_summary_en"], "English summary ALPHA-EN: original.")
        self.assertIn("rollback", [reason for _id, reason in third["versions_after"]])
        self.build()
        en_detail = self.dist_text(f"en/works/{wid}.html")
        en_index = self.dist_text("en/works.html")
        self.assertIn("Bilingual Work: Original English Title", en_detail, "回滚后英文页应恢复原版标题")
        self.assertIn("English summary ALPHA-EN: original.", en_detail)
        self.assertIn("English description ALPHA-DESC-EN: original.", en_detail)
        self.assertNotIn("Revised English Title", en_detail)
        self.assertNotIn("BETA-EN", en_detail)
        self.assertIn("Bilingual Work: Original English Title", en_index)
        self.assertNotIn("Revised English Title", en_index)

    def test_draft_bilingual_update_publish_and_rollback(self) -> None:
        slug = "qa-bilingual-draft"
        first = self.run_driver(
            r'''
import creation_drafts
draft = creation_drafts.create_draft(BASE, {
    "title": "双语草稿：原版中文", "title_en": "Bilingual Draft: Original English",
    "summary": "中文摘要 GAMMA-ZH：原版。", "summary_en": "English summary GAMMA-SUMMARY: original.",
    "content": "# 中文正文\n\n中文正文标记 GAMMA-ZH。\n",
    "content_en": "# English body\n\nEnglish body marker GAMMA-EN.\n",
    "kind": "article", "tags": ["测试"], "tags_en": ["Test"],
    "date": "2027-01-03", "slug": "qa-bilingual-draft",
})
did = draft["id"]
check = creation_drafts.check_draft(BASE, did)
pub = creation_drafts.publish_draft(BASE, did, confirm=True)
emit({"draft_id": did, "check_ok": check["ok"], "errors": [i["code"] for i in check["issues"] if i["level"] == "error"],
      "pub": {k: pub.get(k) for k in ("post_slug", "path", "version_id", "updated")}})
'''
        )
        self.assertTrue(first["check_ok"], f"双语草稿检查应通过：{first['errors']}")
        self.assertEqual(first["pub"]["post_slug"], slug)
        self.build()
        zh_page = self.dist_text(f"posts/{slug}.html")
        en_page = self.dist_text(f"en/posts/{slug}.html")
        self.assertIn("中文正文标记 GAMMA-ZH", zh_page)
        self.assertIn("双语草稿：原版中文", zh_page)
        self.assertIn("Bilingual Draft: Original English", en_page)
        self.assertIn("English body marker GAMMA-EN", en_page)
        self.assertIn("English summary GAMMA-SUMMARY: original.", en_page)

        second = self.run_driver(
            r'''
import creation_drafts
did = [d["id"] for d in creation_drafts.list_drafts(BASE) if (d.get("title_en") or "") == "Bilingual Draft: Original English"][0]
creation_drafts.save_draft(BASE, did, {
    "title_en": "Bilingual Draft: Revised English",
    "summary_en": "English summary DELTA-SUMMARY: revised.",
    "content_en": "# English body\n\nEnglish body marker DELTA-EN.\n",
})
check = creation_drafts.check_draft(BASE, did)
pub = creation_drafts.publish_draft(BASE, did, confirm=True)
emit({"draft_id": did, "check_ok": check["ok"], "errors": [i["code"] for i in check["issues"] if i["level"] == "error"],
      "pub": {k: pub.get(k) for k in ("post_slug", "path", "version_id", "updated")}})
'''
        )
        self.assertTrue(second["check_ok"], f"修订后检查应通过：{second['errors']}")
        self.assertTrue(second["pub"]["updated"], "同一草稿同 slug 再发布应为修订")
        self.build()
        zh_page = self.dist_text(f"posts/{slug}.html")
        en_page = self.dist_text(f"en/posts/{slug}.html")
        self.assertIn("Bilingual Draft: Revised English", en_page)
        self.assertIn("English body marker DELTA-EN", en_page)
        self.assertIn("English summary DELTA-SUMMARY: revised.", en_page)
        self.assertNotIn("GAMMA-EN", en_page, "英文页应更新为第二版正文")
        self.assertNotIn("Original English", en_page)
        self.assertIn("中文正文标记 GAMMA-ZH", zh_page, "英文更新不应影响中文正文")
        self.assertIn("双语草稿：原版中文", zh_page)

        third = self.run_driver(
            r'''
import creation_drafts
slug = "qa-bilingual-draft"
versions = creation_drafts.list_post_versions(BASE, slug)
v1 = [v for v in versions if v["reason"] == "publish"][0]
rb = creation_drafts.rollback_post(BASE, slug, v1["id"], confirm=True)
md = (BASE / rb["path"]).read_text(encoding="utf-8")
emit({
    "v1": v1["id"],
    "rollback": {k: rb.get(k) for k in ("post_slug", "path", "restored_from", "version_id")},
    "md_has_gamma": "GAMMA-EN" in md and "Bilingual Draft: Original English" in md,
    "md_no_delta": "DELTA-EN" not in md and "Revised English" not in md,
    "versions_after": [(v["id"], v["reason"]) for v in creation_drafts.list_post_versions(BASE, slug)],
})
'''
        )
        self.assertEqual(third["rollback"]["restored_from"], first["pub"]["version_id"])
        self.assertEqual(third["rollback"]["post_slug"], slug)
        self.assertTrue(third["md_has_gamma"], "回滚后 Markdown 应恢复原版英文标题与正文")
        self.assertTrue(third["md_no_delta"], "回滚后 Markdown 不应残留修订版英文")
        self.assertEqual(
            [reason for _id, reason in third["versions_after"]],
            ["before-rollback", "revise", "publish"],
            "回滚应保留历史并新增 before-rollback 快照",
        )


# ---------------------------------------------------------------------------
# 6. 备份恢复：创建 → 校验 → 恢复新目录 → 冲突/损坏拒绝 → 排除项
# ---------------------------------------------------------------------------


class BackupRestoreFlowTests(TempRepoCase):
    def test_backup_verify_restore_and_rejections(self) -> None:
        result = self.run_driver(
            r'''
import base64, hashlib, io, json, zipfile
import creation_drafts, creation_inbox, interactive, media_library, platform_backup, platform_ops, platform_schedule, works_registry

out = {}
# --- 种子数据（跨模块） ---
draft = creation_drafts.create_draft(BASE, {
    "title": "备份流程草稿", "title_en": "Backup Flow Draft",
    "summary": "摘要", "summary_en": "Summary",
    "content": "中文正文 SECRET-DRAFT-MARKER：只应进入备份，不进公开目录。",
    "content_en": "English body.", "slug": "qa-backup-draft", "date": "2027-01-03",
})
works_registry.save_work(BASE, {
    "id": "qa-backup-work", "kind": "original", "title": "备份流程作品", "title_en": "Backup Flow Work",
    "summary": "摘要", "summary_en": "Summary", "description": "简介", "description_en": "Desc", "date": "2027-01-03",
})
platform_ops.publish_work(BASE, "qa-backup-work", confirm=True)
jpg = b"\x89PNG\r\n\x1a\n" + bytes((i * 13) % 256 for i in range(4096))
asset = media_library.add_asset(BASE, filename="backup-photo.png", data=jpg, title="备份图")["asset"]
asset = media_library.select_public(BASE, asset["id"], variant="original")
html = b"<!doctype html><html><head><title>Backup Interactive</title></head><body><p>hi</p></body></html>"
inter = interactive.import_source(BASE, filename="backup-interactive.html", data=html, title="Backup Interactive", work_id="qa-backup-interactive")
interactive.publish(BASE, "qa-backup-interactive", confirm=True, public_assets=[a["path"] for a in inter["report"]["assets"]])
creation_inbox.add_entry(BASE, kind="inspiration", title="备份灵感", text="idea")
schedule_task = platform_schedule.add_task(BASE, target_type="draft", target_id=draft["id"], due="2027-01-04T09:00", now="2027-01-03T08:00:00+08:00")

# --- 应被排除的文件：凭据、排期、发布日志 ---
(BASE / ".env").write_text("COMMENTS_ADMIN_TOKEN=supersecret-value-should-not-be-backed-up\n", encoding="utf-8")
(BASE / "credentials.json").write_text('{"token": "not-backed-up"}', encoding="utf-8")
(BASE / "deploy.key").write_text("PRIVATE KEY", encoding="utf-8")
(BASE / ".studio-state" / "publish-log.json").write_text('[{"status": "pushed"}]', encoding="utf-8")
(BASE / ".studio-state" / "queue.json").write_text('{"slug": {"status": "等待发布"}}', encoding="utf-8")

portfolio_name = Path(asset["public"]["path"]).name
out["asset_id"] = asset["id"]
out["portfolio_rel"] = "static/portfolio/" + portfolio_name
out["draft_id"] = draft["id"]

# --- 创建备份 ---
backup = platform_backup.create_backup(BASE, note="QA 全流程备份")
out["backup"] = {k: backup.get(k) for k in ("id", "name", "file_count", "total_bytes", "ok", "note")}
out["backup_counts"] = backup.get("counts")
backup_path = BASE / ".studio-state/creation/backups" / backup["name"]
out["backup_exists"] = backup_path.is_file()
out["listed"] = [b["id"] for b in platform_backup.list_backups(BASE)]

members = sorted(zipfile.ZipFile(backup_path).namelist())
out["member_count"] = len(members)
out["has_manifest"] = "manifest.json" in members
out["has_posts"] = "posts/2027-01-02-market-watch-sample.md" in members
out["has_works"] = "works.json" in members
out["has_portfolio"] = out["portfolio_rel"] in members
out["has_interactive_public"] = "static/interactive/qa-backup-interactive/index.html" in members
out["has_draft_state"] = f".studio-state/creation/drafts/{draft['id']}.json" in members
out["has_work_state"] = ".studio-state/creation/works/qa-backup-work.json" in members
out["has_media_source"] = any(m.startswith(f".studio-state/creation/media/sources/{asset['id']}/") for m in members)
out["has_inbox"] = ".studio-state/creation/inbox.json" in members
out["has_interactive_state"] = ".studio-state/creation/interactive/qa-backup-interactive/manifest.json" in members
out["has_versions"] = any(m.startswith(".studio-state/creation/versions/") for m in members)
out["excluded"] = {
    "env": not any(m == ".env" for m in members),
    "credentials": not any("credential" in m.lower() for m in members),
    "private_key": not any(m.endswith(".key") or m.endswith(".pem") for m in members),
    "schedule_queue": not any("schedule" in m.lower() or m.endswith("queue.json") for m in members),
    "publish_log": not any("publish-log" in m for m in members),
    "backups_self": not any(m.startswith(".studio-state/creation/backups") for m in members),
    "studio_queue": not any(m == ".studio-state/queue.json" for m in members),
}
out["member_prefixes"] = sorted({m.split("/")[0] for m in members})

# --- 校验 ---
verified = platform_backup.verify_backup(BASE, backup["id"])
out["verify"] = {k: verified.get(k) for k in ("ok", "verified", "files", "file_count", "total_bytes", "errors")}
# 清单哈希与 ZIP 实际内容一致。
manifest = json.loads(zipfile.ZipFile(backup_path).read("manifest.json").decode("utf-8"))
with zipfile.ZipFile(backup_path) as zf:
    mismatches = []
    for entry in manifest["files"]:
        raw = zf.read(entry["path"])
        if len(raw) != entry["size"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
            mismatches.append(entry["path"])
out["manifest_mismatches"] = mismatches
out["manifest_file_count"] = len(manifest["files"])
out["manifest_excluded_note"] = len(manifest.get("excluded") or [])

# --- 恢复默认到新目录 ---
key_files = ["posts/2027-01-02-market-watch-sample.md", "works.json", out["portfolio_rel"],
             "static/interactive/qa-backup-interactive/index.html",
             f".studio-state/creation/drafts/{draft['id']}.json"]
before = {rel: hashlib.sha256((BASE / rel).read_bytes()).hexdigest() for rel in key_files}
restored = platform_backup.restore_backup(BASE, backup["id"], confirm=True)
target = Path(restored["restored_to"])
out["restore"] = {k: restored.get(k) for k in ("files", "file_count", "total_bytes", "verified", "explicit_target", "target_existed", "overwritten")}
out["restored_rel"] = target.relative_to(BASE).as_posix()
out["restored_is_new_dir"] = target.resolve() != BASE.resolve() and target.is_dir()
out["restored_hashes_match"] = {rel: (target / rel).is_file() and hashlib.sha256((target / rel).read_bytes()).hexdigest() == before[rel] for rel in key_files}
out["restored_draft_marker"] = "SECRET-DRAFT-MARKER" in (target / f".studio-state/creation/drafts/{draft['id']}.json").read_text(encoding="utf-8")
out["restored_manifest"] = (target / "manifest.json").is_file()
out["current_untouched"] = all(hashlib.sha256((BASE / rel).read_bytes()).hexdigest() == before[rel] for rel in key_files)
out["restored_excludes"] = {
    "env": not (target / ".env").exists(),
    "credentials": not (target / "credentials.json").exists(),
    "key": not (target / "deploy.key").exists(),
    "schedule": not any((target / ".studio-state" / "creation").glob("schedule/*")),
    "backups": not (target / ".studio-state/creation/backups").exists(),
}
# 恢复需确认。
try:
    platform_backup.restore_backup(BASE, backup["id"])
    out["unconfirmed_restore"] = {"raised": False}
except Exception as exc:
    out["unconfirmed_restore"] = {"raised": True, "code": getattr(exc, "code", "")}

# --- 显式目标 + 冲突 + 覆盖 ---
explicit = BASE / "qa-restore-explicit"
r2 = platform_backup.restore_backup(BASE, backup["id"], target_dir=str(explicit), confirm=True)
out["explicit_restored"] = Path(r2["restored_to"]) == explicit.resolve() and r2["explicit_target"] is True
try:
    platform_backup.restore_backup(BASE, backup["id"], target_dir=str(explicit), confirm=True)
    out["conflict"] = {"raised": False}
except Exception as exc:
    out["conflict"] = {"raised": True, "code": getattr(exc, "code", ""), "status": getattr(exc, "status", None)}
try:
    platform_backup.restore_backup(BASE, backup["id"], target_dir=str(explicit), confirm=True, overwrite=True)
except platform_backup.BackupError as exc:
    out["overwrite"] = exc.code
# 恢复到 live 树被拒绝。
for bad in ("posts", "static", ".studio-state/creation", "."):
    try:
        platform_backup.restore_backup(BASE, backup["id"], target_dir=str(BASE / bad), confirm=True)
        out.setdefault("bad_targets", {})[bad] = {"raised": False}
    except Exception as exc:
        out.setdefault("bad_targets", {})[bad] = {"raised": True, "code": getattr(exc, "code", "")}

# --- 损坏拒绝：篡改 ZIP 内 works.json（不改 manifest）---
raw_zip = backup_path.read_bytes()
with zipfile.ZipFile(io.BytesIO(raw_zip)) as src:
    entries = [(info.filename, src.read(info.filename)) for info in src.infolist()]
with zipfile.ZipFile(backup_path, "w", compression=zipfile.ZIP_DEFLATED) as dst:
    for name, raw in entries:
        if name == "works.json":
            raw = raw.replace(b"market-watch-sample", b"market-watch-sampleX", 1)
        dst.writestr(name, raw)
def expect_raise(fn):
    try:
        fn()
        return {"raised": False}
    except Exception as exc:
        return {"raised": True, "code": getattr(exc, "code", ""), "status": getattr(exc, "status", None), "message": str(exc)[:120]}
out["verify_tampered"] = expect_raise(lambda: platform_backup.verify_backup(BASE, backup["id"]))
out["restore_tampered"] = expect_raise(lambda: platform_backup.restore_backup(BASE, backup["id"], confirm=True))
out["listed_after_tamper"] = [(b["id"], bool(b.get("ok"))) for b in platform_backup.list_backups(BASE)]
emit(out)
'''
        )
        self.assertTrue(result["backup_exists"], "备份 ZIP 应写入 state/backups/")
        self.assertTrue(result["backup"]["ok"])
        self.assertEqual(result["backup"]["note"], "QA 全流程备份")
        self.assertEqual(result["listed"], [result["backup"]["id"]])
        self.assertEqual(result["manifest_file_count"], result["backup"]["file_count"])
        self.assertEqual(result["manifest_mismatches"], [], "清单中每个文件的 SHA-256/大小应与 ZIP 实际内容一致")
        self.assertGreaterEqual(result["manifest_excluded_note"], 1)
        # 包含：公开文章、works.json、公开素材、交互公开文件、私有草稿/作品/素材/收件箱/交互/版本。
        for flag in (
            "has_manifest", "has_posts", "has_works", "has_portfolio", "has_interactive_public",
            "has_draft_state", "has_work_state", "has_media_source", "has_inbox",
            "has_interactive_state", "has_versions",
        ):
            with self.subTest(included=flag):
                self.assertTrue(result[flag], f"备份应包含：{flag}")
        # 排除：凭据、排期、备份自身、发布日志。
        for flag, value in result["excluded"].items():
            with self.subTest(excluded=flag):
                self.assertTrue(value, f"备份不应包含：{flag}")
        # 校验。
        self.assertTrue(result["verify"]["ok"] and result["verify"]["verified"])
        self.assertEqual(result["verify"]["files"], result["manifest_file_count"])
        self.assertEqual(result["verify"]["errors"], [])
        # 恢复到新目录。
        self.assertEqual(result["restore"]["files"], result["manifest_file_count"])
        self.assertTrue(result["restore"]["verified"])
        self.assertFalse(result["restore"]["explicit_target"])
        self.assertFalse(result["restore"]["target_existed"])
        self.assertTrue(result["restored_is_new_dir"])
        self.assertRegex(result["restored_rel"], r"^\.studio-state/creation/restores/[0-9]{8}-[0-9]{6}(-\d+)?$")
        self.assertTrue(result["restored_manifest"])
        self.assertTrue(result["restored_draft_marker"], "恢复目录应包含私有草稿内容")
        for rel, same in result["restored_hashes_match"].items():
            with self.subTest(restored_file=rel):
                self.assertTrue(same, f"恢复后的关键文件应与当前/备份哈希一致：{rel}")
        self.assertTrue(result["current_untouched"], "恢复不应覆盖/修改当前工作区")
        for flag, value in result["restored_excludes"].items():
            with self.subTest(restored_excluded=flag):
                self.assertTrue(value, f"恢复目录不应包含被排除项：{flag}")
        self.assertTrue(result["unconfirmed_restore"]["raised"], "恢复备份需要显式确认")
        self.assertEqual(result["unconfirmed_restore"]["code"], "confirm-required")
        self.assertTrue(result["explicit_restored"], "显式 target_dir 应恢复到该目录")
        self.assertTrue(result["conflict"]["raised"], "非空目标默认应报冲突")
        self.assertEqual(result["conflict"]["code"], "restore-conflict")
        self.assertEqual(result["conflict"]["status"], 409)
        self.assertEqual(result["overwrite"], "restore-conflict")
        for bad, info in result["bad_targets"].items():
            with self.subTest(bad_target=bad):
                self.assertTrue(info["raised"], f"恢复到 live 树（{bad}）应被拒绝")
                self.assertEqual(info["code"], "bad-target")
        # 损坏拒绝。
        self.assertTrue(result["verify_tampered"]["raised"], "篡改内容后校验应失败")
        self.assertEqual(result["verify_tampered"]["code"], "backup-invalid")
        self.assertTrue(result["restore_tampered"]["raised"], "篡改内容后恢复应失败")
        self.assertEqual(result["restore_tampered"]["code"], "backup-invalid")
        self.assertIn(result["backup"]["id"], [item[0] for item in result["listed_after_tamper"]], "损坏备份仍应能被列出（校验时才报错）")

        # 父进程直接核对：恢复目录中关键文件与当前副本逐字节一致。
        restored = self.base / result["restored_rel"]
        for rel in (
            "posts/2027-01-02-market-watch-sample.md",
            "works.json",
            result["portfolio_rel"],
            "static/interactive/qa-backup-interactive/index.html",
        ):
            with self.subTest(parent_compare=rel):
                self.assertTrue((restored / rel).is_file(), f"恢复目录缺少 {rel}")
                self.assertEqual((restored / rel).read_bytes(), (self.base / rel).read_bytes(), f"恢复文件应与当前副本一致：{rel}")
        self.assertFalse((restored / ".env").exists())
        self.assertFalse((restored / "deploy.key").exists())
        self.assertFalse((restored / "credentials.json").exists())
        self.assertFalse((restored / ".studio-state" / "creation" / "schedule").exists())
        self.assertFalse((restored / ".studio-state" / "creation" / "backups").exists())


# ---------------------------------------------------------------------------
# 7. 排期：到期本地发布、内容变更暂停、不 push/deploy/不调用外部进程
# ---------------------------------------------------------------------------


class ScheduleFlowTests(TempRepoCase):
    def test_due_local_publish_pause_and_no_external_calls(self) -> None:
        head = self.init_git()
        result = self.run_driver(
            r'''
import creation_drafts, platform_schedule, platform_ops, works_registry
from unittest import mock

out = {}

def forbidden(*args, **kwargs):
    raise AssertionError("排期 tick 不应调用外部进程/网络：%r" % (args[:2],))

draft = creation_drafts.create_draft(BASE, {
    "title": "定时发布草稿", "title_en": "Scheduled Draft", "summary": "摘要", "summary_en": "Summary",
    "content": "定时发布的正文 LOCAL-SCHEDULED-BODY。", "content_en": "Scheduled body.",
    "slug": "qa-scheduled-post", "date": "2027-01-03",
})
out["draft_id"] = draft["id"]
task = platform_schedule.add_task(BASE, target_type="draft", target_id=draft["id"], due="2027-01-03T09:00", now="2027-01-03T08:00:00+08:00")
out["task"] = {k: task.get(k) for k in ("id", "target_type", "target_id", "status", "due", "due_iso")}
post_path = BASE / "posts/2027-01-03-qa-scheduled-post.md"

patches = [
    mock.patch("subprocess.run", forbidden), mock.patch("subprocess.Popen", forbidden),
    mock.patch("subprocess.check_output", forbidden), mock.patch("os.system", forbidden),
    mock.patch("urllib.request.urlopen", forbidden), mock.patch("socket.create_connection", forbidden),
]
for p in patches:
    p.start()
try:
    early = platform_schedule.tick(BASE, now="2027-01-03T08:30:00+08:00")
    out["early_processed"] = early["processed"]
    out["post_before_due"] = post_path.exists()
    due = platform_schedule.tick(BASE, now="2027-01-03T09:00:30+08:00")
    out["due_processed"] = [(p["status"], p.get("result")) for p in due["processed"]]
    out["due_local_only"] = due.get("local_only")
    out["due_note"] = due.get("note")
    out["post_after_due"] = post_path.exists()
    out["post_text"] = post_path.read_text(encoding="utf-8") if post_path.exists() else ""
    again = platform_schedule.tick(BASE, now="2027-01-03T09:05:00+08:00")
    out["again_processed"] = again["processed"]
    out["task_status_after"] = [(t["id"], t["status"]) for t in again["queue"]]
    # 内容变更：暂停而不发布。
    draft2 = creation_drafts.create_draft(BASE, {
        "title": "会暂停的草稿", "title_en": "Paused Draft", "summary": "摘要", "summary_en": "Summary",
        "content": "原始正文。", "content_en": "Original body.", "slug": "qa-scheduled-paused", "date": "2027-01-03",
    })
    task2 = platform_schedule.add_task(BASE, target_type="draft", target_id=draft2["id"], due="2027-01-03T10:00", now="2027-01-03T08:00:00+08:00")
    creation_drafts.save_draft(BASE, draft2["id"], {"content": "被改过的正文 PAUSED-BODY。"})
    changed = platform_schedule.tick(BASE, now="2027-01-03T10:01:00+08:00")
    out["changed_processed"] = [(p["status"], p.get("reason", "")) for p in changed["processed"]]
    out["paused_post_exists"] = (BASE / "posts/2027-01-03-qa-scheduled-paused.md").exists()
    out["task2_status"] = [t["status"] for t in changed["queue"] if t["id"] == task2["id"]]
    # 作品目标：到期本地发布到 works.json。
    works_registry.save_work(BASE, {
        "id": "qa-scheduled-work", "kind": "original", "title": "定时发布作品", "title_en": "Scheduled Work",
        "summary": "摘要", "summary_en": "Summary", "description": "简介", "description_en": "Desc", "date": "2027-01-03",
    })
    task3 = platform_schedule.add_task(BASE, target_type="work", target_id="qa-scheduled-work", due="2027-01-03T11:00", now="2027-01-03T08:00:00+08:00")
    work_due = platform_schedule.tick(BASE, now="2027-01-03T11:01:00+08:00")
    out["work_processed"] = [(p["status"], p.get("result")) for p in work_due["processed"]]
    out["works_json_has_scheduled"] = "qa-scheduled-work" in (BASE / "works.json").read_text(encoding="utf-8")
    out["queue_after"] = [(t["id"], t["target_type"], t["status"]) for t in work_due["queue"]]
finally:
    for p in patches:
        p.stop()
emit(out)
'''
        )
        self.assertEqual(result["task"]["status"], "waiting")
        self.assertEqual(result["task"]["due"], "2027-01-03T09:00")
        self.assertEqual(result["early_processed"], [], "未到期不应执行")
        self.assertFalse(result["post_before_due"], "未到期不应发布文章")
        self.assertEqual(len(result["due_processed"]), 1)
        status, summary = result["due_processed"][0]
        self.assertEqual(status, "done", f"到期应本地发布成功：{result['due_processed']}")
        self.assertEqual(summary.get("post_slug"), "qa-scheduled-post")
        self.assertTrue(result["due_local_only"], "tick 应声明仅本地发布")
        self.assertIn("推送", result["due_note"], "tick 说明应写明不推送/不部署")
        self.assertRegex(result["due_note"], r"不会|不推送|不部署", "tick 说明应明确不推送/不部署")
        self.assertTrue(result["post_after_due"], "到期后应写出 posts/ 文章")
        self.assertIn("LOCAL-SCHEDULED-BODY", result["post_text"])
        self.assertIn("draft: false", result["post_text"])
        self.assertEqual(result["again_processed"], [], "重复 tick 应幂等（不再发布）")
        self.assertIn((result["task"]["id"], "done"), [tuple(item) for item in result["task_status_after"]])
        # 内容变更暂停。
        self.assertEqual(len(result["changed_processed"]), 1)
        self.assertEqual(result["changed_processed"][0][0], "paused", "内容变更后应暂停而不是发布")
        self.assertIn("发生了变化", result["changed_processed"][0][1])
        self.assertFalse(result["paused_post_exists"], "被暂停的排期不应发布文章")
        self.assertEqual(result["task2_status"], ["paused"])
        # 作品目标。
        self.assertEqual(len(result["work_processed"]), 1)
        self.assertEqual(result["work_processed"][0][0], "done")
        self.assertEqual(result["work_processed"][0][1].get("work_id"), "qa-scheduled-work")
        self.assertTrue(result["works_json_has_scheduled"], "到期后应本地发布到 works.json")
        self.assertIn(("work", "done"), [(t[1], t[2]) for t in result["queue_after"]])

        # 构建：定时发布的文章页与作品页出现；被暂停的文章不存在。
        self.build()
        post_page = self.dist_text("posts/qa-scheduled-post.html")
        self.assertIn("LOCAL-SCHEDULED-BODY", post_page)
        self.assertIn("定时发布草稿", post_page)
        self.assertFalse((self.base / "dist" / "posts" / "qa-scheduled-paused.html").exists(), "被暂停的排期不应产生页面")
        work_page = self.dist_text("works/qa-scheduled-work.html")
        self.assertIn("定时发布作品", work_page)
        self.assertIn("qa-scheduled-work", self.dist_text("works.html"))

        # 不 push / deploy / 不产生提交：git 断言 + 静态断言（源码不引入进程/网络模块）。
        self.assert_git_untouched(head)
        source = (REPO_ROOT / "platform_schedule.py").read_text(encoding="utf-8")
        for forbidden in ("import subprocess", "import urllib", "import socket", "import requests", "import http.client"):
            with self.subTest(static=forbidden):
                self.assertNotIn(forbidden, source, f"platform_schedule.py 不应引入外部进程/网络：{forbidden}")
        self.assertNotIn("git push", source)
        # 正式仓库未被触碰。
        self.assertFalse((REPO_ROOT / "posts" / "2027-01-03-qa-scheduled-post.md").exists())
        self.assertNotIn("qa-scheduled-work", (REPO_ROOT / "works.json").read_text(encoding="utf-8"))
        creation_state = REPO_ROOT / ".studio-state" / "creation"
        leaked = (
            [p.name for p in creation_state.rglob("*") if "qa-scheduled" in p.name]
            if creation_state.exists()
            else []
        )
        self.assertEqual(leaked, [], "正式仓库不应出现排期验收的临时状态")


# ---------------------------------------------------------------------------
# 8. 作品升级/回滚：交互作品资源+元数据一起回滚；非交互作品仅元数据
# ---------------------------------------------------------------------------


class WorkUpgradeRollbackTests(TempRepoCase):
    def test_interactive_work_rolls_back_resources_and_metadata_together(self) -> None:
        result = self.run_driver(
            r'''
import base64, hashlib
import interactive, platform_ops, works_registry

wid = "qa-interactive-upgrade"
mp3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + bytes((i * 37) % 256 for i in range(60000))
png = b"\x89PNG\r\n\x1a\n" + bytes((i * 11) % 256 for i in range(60000))
html = (
    '<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>升级回滚样例</title></head><body>'
    '<img id="pic" src="data:image/png;base64,' + base64.b64encode(png).decode() + '">'
    '<audio id="snd" preload="auto" src="data:audio/mpeg;base64,' + base64.b64encode(mp3).decode() + '"></audio>'
    '<a href="https://example.com/x">link</a><script>window.__qa = 1;</script></body></html>'
).encode("utf-8")
out = {}
imported = interactive.import_source(BASE, filename="upgrade.html", data=html, title="交互作品升级样例",
    title_en="Interactive Upgrade Sample", summary="v1 摘要", summary_en="v1 summary", work_id=wid)
report = imported["report"]
paths = [a["path"] for a in report["assets"]]
out["assets"] = [(a["path"], a["kind"], a["size"]) for a in report["assets"]]
out["report_ok"] = report["ok"]
out["audio_sha"] = hashlib.sha256((BASE / ".studio-state/creation/interactive" / wid / "work/assets/embedded/asset-02.mp3").read_bytes()).hexdigest()

public_dir = BASE / "static/interactive" / wid
def public_files():
    return sorted(p.relative_to(public_dir).as_posix() for p in public_dir.rglob("*") if p.is_file()) if public_dir.is_dir() else []
def entry():
    return [w for w in json.loads((BASE / "works.json").read_text(encoding="utf-8"))["works"] if w.get("id") == wid][0]

p1 = platform_ops.publish_work(BASE, wid, confirm=True, public_assets=paths)
out["v1"] = {"version": p1.get("version"), "interactive_version": p1.get("interactive_version"),
             "files": [f["path"] for f in p1.get("files") or []], "public": public_files()}
out["v1_entry"] = {k: entry().get(k) for k in ("title", "title_en", "summary_en")}
out["v1_interactive_version"] = (entry().get("interactive") or {}).get("version")

interactive.update_metadata(BASE, wid, {"title_en": "Interactive Upgrade Sample v2", "summary_en": "v2 summary"})
subset = [p for p in paths if not p.endswith(".mp3")]
p2 = platform_ops.publish_work(BASE, wid, confirm=True, public_assets=subset)
out["v2"] = {"version": p2.get("version"), "interactive_version": p2.get("interactive_version"),
             "files": [f["path"] for f in p2.get("files") or []], "public": public_files()}
out["v2_entry"] = {k: entry().get(k) for k in ("title", "title_en", "summary_en")}
out["v2_interactive_version"] = (entry().get("interactive") or {}).get("version")

versions = works_registry.list_versions(BASE, wid)
v1_snapshot = None
for item in versions:
    snap = works_registry.get_version(BASE, wid, item["id"])
    if item["reason"] == "publish" and (snap["work"].get("interactive") or {}).get("version") == 1:
        v1_snapshot = item["id"]
        break
out["v1_snapshot"] = v1_snapshot
out["versions_before_rollback"] = [(v["id"], v["reason"], v["version"], v["public"]) for v in versions]
rb = platform_ops.rollback_work(BASE, wid, v1_snapshot, confirm=True)
out["rollback"] = {"kind": rb.get("kind"), "rolled_back": rb.get("rolled_back"), "version": rb.get("version"),
                   "interactive_version": rb.get("interactive_version"), "restored_from": rb.get("restored_from"),
                   "files": [f["path"] for f in rb.get("files") or []]}
out["after_rollback_public"] = public_files()
out["after_rollback_entry"] = {k: entry().get(k) for k in ("title", "title_en", "summary_en")}
out["after_rollback_interactive_version"] = (entry().get("interactive") or {}).get("version")
out["after_rollback_audio_sha"] = hashlib.sha256((public_dir / "assets/embedded/asset-02.mp3").read_bytes()).hexdigest() if (public_dir / "assets/embedded/asset-02.mp3").is_file() else ""
out["versions_after_rollback"] = [(v["id"], v["reason"]) for v in works_registry.list_versions(BASE, wid)]
out["releases"] = [(r["version"], r["is_current"], r["published"]) for r in interactive.list_releases(BASE, wid)]
emit(out)
'''
        )
        self.assertTrue(result["report_ok"])
        self.assertEqual([a[0] for a in result["assets"]], ["index.html", "assets/embedded/asset-01.png", "assets/embedded/asset-02.mp3"])
        self.assertEqual(result["v1"]["interactive_version"], 1)
        self.assertEqual(result["v1"]["files"], ["index.html", "assets/embedded/asset-01.png", "assets/embedded/asset-02.mp3"])
        self.assertEqual(result["v1"]["public"], ["assets/embedded/asset-01.png", "assets/embedded/asset-02.mp3", "index.html"])
        self.assertEqual(result["v1_entry"]["title_en"], "Interactive Upgrade Sample")
        self.assertEqual(result["v1_interactive_version"], 1)
        self.assertEqual(result["v2"]["interactive_version"], 2)
        self.assertEqual(result["v2"]["files"], ["index.html", "assets/embedded/asset-01.png"], "v2 少选音频后公开资源应减少")
        self.assertEqual(result["v2"]["public"], ["assets/embedded/asset-01.png", "index.html"])
        self.assertEqual(result["v2_entry"]["title_en"], "Interactive Upgrade Sample v2")
        self.assertEqual(result["v2_entry"]["summary_en"], "v2 summary")
        self.assertEqual(result["v2_interactive_version"], 2)
        self.assertTrue(result["v1_snapshot"])
        self.assertEqual(result["rollback"]["kind"], "interactive")
        self.assertTrue(result["rollback"]["rolled_back"])
        self.assertEqual(result["rollback"]["interactive_version"], 1)
        self.assertEqual(result["rollback"]["restored_from"], result["v1_snapshot"])
        self.assertEqual(result["rollback"]["files"], ["index.html", "assets/embedded/asset-01.png", "assets/embedded/asset-02.mp3"])
        self.assertEqual(result["after_rollback_public"], result["v1"]["public"], "交互作品回滚应同时恢复公开资源")
        self.assertEqual(result["after_rollback_audio_sha"], result["audio_sha"], "回滚恢复的音频应与原资源哈希一致")
        self.assertEqual(result["after_rollback_entry"]["title_en"], "Interactive Upgrade Sample", "交互作品回滚应同时恢复元数据")
        self.assertEqual(result["after_rollback_entry"]["summary_en"], "v1 summary")
        self.assertEqual(result["after_rollback_interactive_version"], 1)
        reasons = [reason for _id, reason in result["versions_after_rollback"]]
        self.assertIn("rollback", reasons, "回滚应新增 rollback 快照，不删除历史")
        self.assertEqual(len(reasons), len(result["versions_before_rollback"]) + 1)
        self.assertEqual([r[0] for r in result["releases"]], [1, 2], "release 历史不应被删除")
        self.assertEqual([r[1] for r in result["releases"]], [True, False])
        self.assertFalse((REPO_ROOT / "static" / "interactive" / "qa-interactive-upgrade").exists())

    def test_interactive_metadata_saved_via_portfolio_registry_survives_publish(self) -> None:
        """交互作品从「作品集」页签保存元数据（works_registry.save_work）后发布新版本，改动不应被旧值覆盖。"""

        result = self.run_driver(
            r'''
import base64, json
import interactive, platform_ops, works_registry

wid = "qa-interactive-registry-meta"
html = (
    '<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>作品集改元数据</title></head><body>'
    '<p>meta</p><script>window.__qa = 1;</script></body></html>'
).encode("utf-8")
res = interactive.import_source(BASE, filename="meta.html", data=html, title="交互元数据样例",
    title_en="Interactive Meta Sample", summary="v1 摘要", summary_en="v1 summary", work_id=wid)
paths = [a["path"] for a in res["report"]["assets"]]
p1 = platform_ops.publish_work(BASE, wid, confirm=True, public_assets=paths)
works_registry.save_work(BASE, {
    "id": wid, "title": "交互元数据样例 v2", "title_en": "Interactive Meta Sample v2",
    "summary": "v2 摘要", "summary_en": "v2 summary",
})
saved_private = json.loads((BASE / ".studio-state/creation/works" / f"{wid}.json").read_text(encoding="utf-8"))
p2 = platform_ops.publish_work(BASE, wid, confirm=True, public_assets=paths)
entry = [w for w in json.loads((BASE / "works.json").read_text(encoding="utf-8"))["works"] if w.get("id") == wid][0]
emit({
    "v1": p1.get("version"), "v2": p2.get("version"),
    "saved_private_title_en": saved_private.get("title_en"),
    "entry_title": entry.get("title"), "entry_title_en": entry.get("title_en"),
    "entry_summary_en": entry.get("summary_en"),
    "interactive_version": (entry.get("interactive") or {}).get("version"),
})
'''
        )
        self.assertEqual(result["saved_private_title_en"], "Interactive Meta Sample v2")
        self.assertEqual(result["entry_title"], "交互元数据样例 v2", "作品集页签保存的中文标题应在发布后保留")
        self.assertEqual(result["entry_title_en"], "Interactive Meta Sample v2", "作品集页签保存的英文标题应在发布后保留")
        self.assertEqual(result["entry_summary_en"], "v2 summary", "作品集页签保存的英文摘要应在发布后保留")
        self.assertEqual(result["interactive_version"], 2)

    def test_non_interactive_work_rollback_is_metadata_only(self) -> None:
        result = self.run_driver(
            r'''
import json
import platform_ops, works_registry

wid = "qa-meta-work"
out = {}
saved = works_registry.save_work(BASE, {
    "id": wid, "kind": "original", "category": "original",
    "title": "元数据原版中文", "title_en": "Metadata Original",
    "summary": "原版摘要", "summary_en": "Original summary",
    "description": "原版简介", "description_en": "Original description",
    "tags": ["测试"], "tags_en": ["Test"], "date": "2027-01-03",
})
pub1 = platform_ops.publish_work(BASE, wid, confirm=True)
static_before = sorted(p.relative_to(BASE).as_posix() for p in (BASE / "static").rglob("*") if p.is_file())
works_text_before = (BASE / "works.json").read_text(encoding="utf-8")

works_registry.save_work(BASE, {
    "id": wid, "title": "元数据新版中文", "title_en": "Metadata Revised",
    "summary": "新版摘要", "summary_en": "Revised summary",
    "description": "新版简介", "description_en": "Revised description",
})
pub2 = platform_ops.publish_work(BASE, wid, confirm=True)
entry2 = [w for w in json.loads((BASE / "works.json").read_text(encoding="utf-8"))["works"] if w.get("id") == wid][0]
out["v2"] = {k: entry2.get(k) for k in ("title", "title_en", "summary_en", "description_en", "version")}
out["v2_pub_version"] = pub2.get("version")

versions = works_registry.list_versions(BASE, wid)
v1_snapshot = None
for item in versions:
    snap = works_registry.get_version(BASE, wid, item["id"])
    if item["reason"] == "publish" and snap["work"].get("title_en") == "Metadata Original":
        v1_snapshot = item["id"]
        break
out["v1_snapshot"] = v1_snapshot
static_before_rollback = sorted(p.relative_to(BASE).as_posix() for p in (BASE / "static").rglob("*") if p.is_file())
rb = platform_ops.rollback_work(BASE, wid, v1_snapshot, confirm=True)
entry3 = [w for w in json.loads((BASE / "works.json").read_text(encoding="utf-8"))["works"] if w.get("id") == wid][0]
out["rollback"] = {k: rb.get(k) for k in ("kind", "rolled_back", "version", "restored_from", "interactive", "files")}
out["after"] = {k: entry3.get(k) for k in ("title", "title_en", "summary", "summary_en", "description_en", "version")}
out["static_unchanged"] = static_before == static_before_rollback == sorted(p.relative_to(BASE).as_posix() for p in (BASE / "static").rglob("*") if p.is_file())
out["no_interactive_dirs"] = not (BASE / "static/interactive").exists() and not (BASE / "static/portfolio").exists()
out["versions_after"] = [(v["id"], v["reason"]) for v in works_registry.list_versions(BASE, wid)]
out["works_changed"] = (BASE / "works.json").read_text(encoding="utf-8") != works_text_before
emit(out)
'''
        )
        self.assertTrue(result["v1_snapshot"])
        self.assertEqual(result["v2"]["title_en"], "Metadata Revised")
        self.assertEqual(result["v2"]["summary_en"], "Revised summary")
        self.assertEqual(result["v2"]["description_en"], "Revised description")
        self.assertEqual(result["rollback"]["kind"], "original")
        self.assertTrue(result["rollback"]["rolled_back"])
        self.assertIsNone(result["rollback"]["interactive"], "非交互作品回滚不涉及交互资源")
        self.assertEqual(result["rollback"]["files"], [])
        self.assertEqual(result["rollback"]["restored_from"], result["v1_snapshot"])
        self.assertEqual(result["after"]["title"], "元数据原版中文")
        self.assertEqual(result["after"]["title_en"], "Metadata Original")
        self.assertEqual(result["after"]["summary_en"], "Original summary")
        self.assertEqual(result["after"]["description_en"], "Original description")
        self.assertGreater(result["after"]["version"], result["v2"]["version"], "回滚后的版本号应继续递增")
        self.assertTrue(result["static_unchanged"], "非交互作品回滚不应改动 static/")
        self.assertTrue(result["no_interactive_dirs"], "非交互作品不应产生 static/interactive 或 static/portfolio")
        self.assertTrue(result["works_changed"], "回滚应把旧元数据写回 works.json")
        self.assertIn("rollback", [reason for _id, reason in result["versions_after"]])
        self.assertFalse((REPO_ROOT / "static" / "interactive" / "qa-interactive-upgrade").exists())
        self.assertNotIn("qa-meta-work", (REPO_ROOT / "works.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
