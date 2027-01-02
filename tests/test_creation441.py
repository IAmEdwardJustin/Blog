import base64
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import interactive
import platform_ops
import publisher
import management
import work_release
import sheet_import
import preflight

class CreationTests(unittest.TestCase):
    def test_sheet(self):
        try:
            from openpyxl import Workbook
        except ImportError:
            self.skipTest("Studio Excel dependency")
        b = Workbook()
        b.active.append(["date","value"])
        b.active.append(["2026-01-02",0])
        def read():
            out = io.BytesIO()
            b.save(out)
            return sheet_import.sheet(base64.b64encode(out.getvalue()))
        self.assertEqual(read()[1],["2026-01-02","0"])
        b.active.append(["2026-01-03","=1+1"])
        with self.assertRaises(ValueError):
            read()

    def test_context(self):
        issues=[]
        preflight._check_section_rules(dict(section="economics",content="~~~chart\nA, 2\nB, 1\n~~~\n~~~backtest\n模拟数据\n~~~"),issues)
        self.assertTrue({"synthetic-label","chart-context","out-of-sample"} <= {x["code"] for x in issues})

    def test_isolated_release_and_retry(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            with patch.object(publisher,"BASE",root), patch.object(management,"PENDING",root/"pending.json"), patch.object(publisher,"log_publish"), patch.object(publisher,"audit_build"):
                git=publisher.git
                git("init","-b","main")
                git("config","user.name","Synthetic")
                git("config","user.email","sample@example.invalid")
                (root/"works.json").write_text('{"works":[]}',encoding="utf8")
                git("add","works.json")
                git("commit","-m","base")
                (root/"private.md").write_text("unrelated")
                wid="synthetic"
                interactive.import_source(root,filename="test.html",data=b"<html><body>hello</body></html>",work_id=wid,title="Demo",category="music")
                platform_ops.publish_work(root,wid,confirm=True,public_assets=["index.html"])
                proposal=work_release.plan(wid)
                self.assertEqual(set(proposal["files"]),{"works.json","static/interactive/synthetic/index.html"})
                req=dict(action="release.send",confirm=True,id=wid,plan=proposal)
                def main(**kw):
                    return git("rev-parse","HEAD")
                with patch.object(publisher,"check_main",side_effect=main), patch.object(work_release.build,"build_site"), patch.object(publisher,"send_revision",side_effect=[publisher.PublishError("offline"),None]):
                    with self.assertRaisesRegex(publisher.PublishError,"offline"):
                        work_release.handle(req)
                    rev=git("rev-parse","HEAD")
                    self.assertNotIn("private",git("ls-files"))
                    work_release.handle(dict(action="release.send",confirm=True,id=wid,revision=rev,target=publisher.settings()))
                    self.assertEqual(git("rev-parse","HEAD"),rev)
                (root/"static/interactive/synthetic/index.html").write_text("changed")
                with self.assertRaises(publisher.PublishError):
                    work_release.plan(wid)

    def test_note_unlink_withdraw_and_rollback(self):
        import works_registry
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root/"posts").mkdir()
            article = root/"posts/2026-01-01-note.md"
            article.write_text("---\ntitle: Test\nslug: note\ndraft: false\n---\nText",encoding="utf8")
            wid="note-demo"
            interactive.import_source(root,filename="demo.html",data=b"<html><button>Play</button></html>",work_id=wid,title="Demo")
            interactive.update_metadata(root,wid,{"post":"note"})
            def publish():
                return platform_ops.publish_work(root,wid,confirm=True,public_assets=["index.html"])
            publish()
            version = next(v["id"] for v in works_registry.list_versions(root,wid) if v["public"])
            self.assertEqual(works_registry.public_entry(root,wid)["post"],"note")
            interactive.update_metadata(root,wid,{"post":"","title":"New"})
            publish()
            self.assertFalse(works_registry.public_entry(root,wid).get("post"))
            platform_ops.unpublish_work(root,wid,confirm=True)
            self.assertFalse((root/"static/interactive"/wid).exists())
            platform_ops.rollback_work(root,wid,version,confirm=True)
            self.assertEqual(interactive.get_work(root,wid)["work"]["post"],"note")
            self.assertEqual(works_registry.public_entry(root,wid)["title"],"Demo")
            self.assertTrue((root/"static/interactive"/wid/"index.html").is_file())
            article.write_text("---\ntitle: Test\nslug: note\ndraft: true\n---\nPrivate",encoding="utf8")
            with self.assertRaisesRegex(Exception,"手记"):
                publish()
