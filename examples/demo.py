from pathlib import Path
from tempfile import TemporaryDirectory
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from social_engine import Queue

with TemporaryDirectory() as d:
    q=Queue(Path(d)/"queue.db")
    assert q.import_file(Path(__file__).with_name("starter-posts.json")) == 8
    posts=q.list()
    assert len(posts)==8 and all(p["status"]=="draft" for p in posts)
    i=posts[0]["id"]
    try:
        q.export(i)
    except ValueError:
        print("Unreviewed export: BLOCKED")
    else:
        raise AssertionError("Unreviewed export succeeded.")
    q.approve(i,True)
    result=q.export(i)
    assert result["published"] is False
    print("Human-reviewed manual export: PASS")
    q.save(posts[0],i)
    try:
        q.export(i)
    except ValueError:
        print("Edited revision: BLOCKED until reapproved")
    else:
        raise AssertionError("Stale approval succeeded.")
    print("8 starter drafts loaded; no social API called.")
