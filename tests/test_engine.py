import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import HTTPServer
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from urllib.parse import urlencode

from social_engine import Queue, clean, quality, digest, handler


def draft(**changes):
    return dict(title="How do reliable AI agents verify changes?",
                body="A test is useful only when it applies to the revision under review. Which checks do you require before accepting changes?",
                category="Reliability", platform="Reddit", destination="r/AIAgentLab",
                sources="https://example.org/reliability", affiliation="",
                planned_at="", **{}) | changes


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.q = Queue(Path(self.temp.name) / "queue.sqlite3")

    def test_connection_is_closed_even_on_error(self):
        with self.assertRaises(RuntimeError):
            with self.q.connect() as conn:
                raise RuntimeError("abort")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")

    def test_create_and_persist(self):
        i = self.q.save(draft())
        self.assertEqual(Queue(self.q.path).get(i)["status"], "draft")

    def test_export_requires_approval(self):
        i = self.q.save(draft())
        with self.assertRaises(ValueError):
            self.q.export(i)

    def test_approval_requires_confirmation(self):
        i = self.q.save(draft())
        with self.assertRaises(ValueError):
            self.q.approve(i)

    def test_approval_and_export(self):
        i = self.q.save(draft(affiliation="I maintain the project."))
        self.q.approve(i, True)
        result = self.q.export(i)
        self.assertFalse(result["published"])
        self.assertEqual(result["delivery"], "manual_export_only")
        self.assertIn("Disclosure: I maintain the project.", result["body"])
        self.assertIn("Sources:", result["body"])
        self.assertEqual(self.q.get(i)["status"], "exported")

    def test_edit_invalidates_review(self):
        i = self.q.save(draft())
        self.q.approve(i, True)
        self.q.save(draft(title="A better title"), i)
        with self.assertRaises(ValueError):
            self.q.export(i)
        self.assertIsNone(self.q.get(i)["reviewed_at"])

    def test_stale_review_hash_rejected(self):
        i = self.q.save(draft())
        h = digest(clean(draft()))
        self.q.save(draft(title="Changed"), i)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.q.approve(i, True, h)

    def test_exact_duplicate_normalized(self):
        self.q.save(draft())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.q.save(draft(title="  HOW DO RELIABLE AI AGENTS VERIFY CHANGES? "))

    def test_different_destination(self):
        self.q.save(draft())
        self.q.save(draft(destination="r/AnotherLab"))
        self.assertEqual(len(self.q.list()), 2)

    def test_insecure_source(self):
        for url in ("http://example.org", "https://u:p@example.org", "file:///etc/passwd"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                clean(draft(sources=url))

    def test_affiliation(self):
        d = draft(body=draft()["body"]+" https://github.com/Skill4you/agentos-proofguard")
        self.assertIn("Disclose affiliation", " ".join(quality(clean(d))))
        i = self.q.save(d)
        with self.assertRaises(ValueError):
            self.q.approve(i, True)

    def test_missing_sources(self):
        i = self.q.save(draft(sources=""))
        with self.assertRaises(ValueError):
            self.q.approve(i, True)

    def test_source_links_are_not_claimed_verified(self):
        self.assertFalse(quality(clean(draft(sources="https://example.invalid"))))

    def test_timezone(self):
        self.assertEqual(clean(draft(planned_at="2027-01-02T15:00:00+01:00"))["planned_at"],
                         "2027-01-02T14:00:00+00:00")
        with self.assertRaises(ValueError):
            clean(draft(planned_at="2027-01-02T15:00:00"))

    def test_invalid_subreddit(self):
        with self.assertRaises(ValueError):
            clean(draft(destination="https://reddit.com/r/abc"))

    def test_import_atomic_and_no_trusted_status(self):
        path = Path(self.temp.name)/"in.json"
        path.write_text(json.dumps([draft(status="approved"),draft(title="Second")]))
        self.assertEqual(self.q.import_file(path), 2)
        self.assertEqual({d["status"] for d in self.q.list()}, {"draft"})
        path.write_text(json.dumps([draft(title="Third"),draft()]))
        with self.assertRaises(ValueError):
            self.q.import_file(path)
        self.assertEqual(len(self.q.list()), 2)

    def test_payload_tamper_detected(self):
        i = self.q.save(draft())
        self.q.approve(i, True)
        with self.q.connect() as c:
            c.execute("UPDATE posts SET payload=? WHERE id=?", (json.dumps(clean(draft(title="Tampered"))),i))
        with self.assertRaises(ValueError):
            self.q.export(i)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.q = Queue(Path(self.temp.name)/"db.sqlite3")
        self.server = HTTPServer(("127.0.0.1",0), handler(self.q,"token",0))
        port = self.server.server_port
        self.server.RequestHandlerClass = handler(self.q,"token",port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.base = f"http://127.0.0.1:{port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def post(self,path,data,headers={}):
        return urlopen(Request(self.base+path, data=urlencode(data).encode(),headers=headers),timeout=3)

    def test_dashboard_and_xss_escape(self):
        self.q.save(draft(title="<script>alert(1)</script>"))
        with urlopen(self.base+"/") as response:
            result = response.read().decode()
            self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertIn("&lt;script&gt;",result)
        self.assertNotIn("<script>",result)

    def test_csrf(self):
        with self.assertRaises(HTTPError) as err:
            self.post("/save",draft(csrf="wrong"))
        self.assertEqual(err.exception.code,403)
        self.assertEqual(self.q.list(),[])

    def test_host_guard(self):
        with self.assertRaises(HTTPError) as err:
            urlopen(Request(self.base+"/",headers={"Host":"attacker.example"}))
        self.assertEqual(err.exception.code,403)

    def test_dashboard_end_to_end(self):
        with self.post("/save",draft(csrf="token")) as r:
            self.assertIn("Approve current revision",r.read().decode())
        d = self.q.list()[0]
        self.assertEqual(d["status"],"draft")
        with self.post("/approve",{"csrf":"token","id":d["id"],"confirm":"on","revision":digest(clean(d))}) as r:
            self.assertIn("Export text for manual posting",r.read().decode())
        with self.post("/export",{"csrf":"token","id":d["id"]}) as r:
            self.assertIn("Not published",r.read().decode())
        self.assertEqual(self.q.get(d["id"])["status"],"exported")


if __name__ == "__main__":
    unittest.main()
