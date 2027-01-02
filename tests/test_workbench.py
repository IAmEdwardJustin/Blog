"""Offline regression checks for the enhanced writing and publishing workflow."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import books
import build
import publisher
import workbench


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()

    def test_redirects(self):
        with patch.object(build,"BASE_DIR",self.root):
            file=self.root/"redirects.json"
            article=SimpleNamespace(slug="current",draft=False)
            file.write_text('{"old":"current"}',"utf8")
            self.assertIn("/en/posts/old /en/posts/current 301",build.legacy_routes([article]))
            article.draft=True
            with self.assertRaises(build.BuildError):
                build.legacy_routes([article])
            file.write_text('{"current":"current"}',"utf8")
            article.draft=False
            with self.assertRaises(build.BuildError):
                build.legacy_routes([article])

    def test_vault(self):
        with patch.object(books,"VAULT",self.root/"vault"):
            def op(action,**args):
                return books.handle(dict(op=action,**args),None)
            saved=op("save",title="First",content="Hello",star=True,folder="A",labels="read")
            with self.assertRaises(publisher.PublishError):
                op("trash",**saved)
            op("trash",**saved,confirm=True)
            self.assertFalse(op("list")["items"])
            self.assertEqual(len(op("bin")["items"]),1)
            op("recover",**saved,confirm=True)
            self.assertEqual(op("read",**saved)["folder"],"A")

    def test_variant_provenance(self):
        source=self.root/"static/images/test.jpg"
        source.parent.mkdir(parents=True)
        source.write_bytes(b"original")
        variant=source.with_name("test-w480.webp")
        variant.write_bytes(b"derived")
        record=workbench.record(self.root,source)
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps(dict(source=workbench.digest(source),
            files={variant.name:workbench.digest(variant)})),"utf8")
        self.assertEqual(workbench.verified(self.root,source),["static/images/test-w480.webp"])
        variant.write_bytes(b"changed")
        with self.assertRaises(publisher.PublishError):
            workbench.verified(self.root,source)

    def test_diff_offline(self):
        f=self.root/"a.md"
        f.write_text("after","utf8")
        def git(op,*args):
            return {"rev-parse":"a"*40,"ls-tree":"posts/a.md","show":"before"}[op]
        with patch.object(build,"POSTS_DIR",self.root),patch.object(build,"load_posts",return_value=([SimpleNamespace(slug="a",source=f)],0)),patch.object(publisher,"git",git),patch("management.online",side_effect=OSError):
            diff=workbench.compare(dict(slug="a"))
            self.assertFalse(diff["live"])
            self.assertIn("-before",diff["lines"])
            self.assertIn("+after",diff["lines"])
