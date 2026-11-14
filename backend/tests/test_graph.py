# Project map: the Graphify build (a real run, no model involved) and how the map is rendered into prompts.
# Run: python -m pytest tests/test_graph.py -n 0
import json
import subprocess
import sys
from pathlib import Path

import pytest
import graph

BACKEND = Path(__file__).resolve().parent.parent
FILES = {
    "api/server.py": "from api.db import get_user, save_booking\n\n\nclass BookingService:\n    def create(self, user_id, slot):\n        user = get_user(user_id)\n        return save_booking(user, slot)\n\n\ndef health():\n    return {'ok': True}\n",
    "api/db.py": "def get_user(uid):\n    return {'id': uid}\n\n\ndef save_booking(user, slot):\n    return {'user': user, 'slot': slot}\n",
    "web/db.py": "def connect():\n    return None\n",
    "app.js": "import { book } from './client.js';\nexport function onSubmit(form) { return book(form.slot); }\n",
    "client.js": "export async function book(slot) { return fetch('/api/bookings', { method: 'POST' }); }\n",
    "docs/requirements.md": "# Requirements\n\n## Booking\nUsers book a slot.\n\n## Payments\nUse Stripe.\n",
    "index.html": "<!doctype html><html><body><h1>Sweet Crumb</h1></body></html>",
}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("graph")
    for rel, text in FILES.items():
        (base / "src" / rel).parent.mkdir(parents=True, exist_ok=True)
        (base / "src" / rel).write_text(text, encoding="utf-8")
    p = subprocess.run([sys.executable, str(BACKEND / "graph_build.py"), str(base / "src"), str(base / "out")], capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr[-500:]
    stats = json.loads(p.stdout.strip().splitlines()[-1])
    return stats, json.loads((base / "out" / "graph.json").read_text(encoding="utf-8")), base


def test_build_keeps_real_paths_and_links(built):
    stats, data, base = built
    by_file = {}
    for n in data["nodes"]:
        by_file.setdefault(n["file"], set()).add(n["label"])
    # two files with the same name in different folders stay apart
    assert "get_user()" in by_file["api/db.py"] and "connect()" in by_file["web/db.py"] and "get_user()" not in by_file["web/db.py"]
    assert "BookingService" in by_file["api/server.py"] and "Payments" in by_file["docs/requirements.md"]
    assert "index.html" not in by_file                      # not mapped: agents keep seeing such files directly
    assert stats["files"] == 6 and stats["nodes"] == len(data["nodes"]) > 10
    assert (base / "out" / "graph.html").exists()


def test_map_text_and_related_files(built):
    _, data, _ = built
    text, related = graph.render_map(data, None, "Add a cancel method to the booking service")
    assert text.startswith("PROJECT MAP")
    assert "- api/server.py: BookingService, health() -> uses api/db.py" in text
    assert "- app.js: onSubmit() -> uses client.js" in text
    assert related[0] == "api/server.py" and "api/db.py" in related      # the best match, and what it depends on
    assert len(text) < 900                                               # a whole project in a few lines


def test_map_respects_what_the_agent_may_see(built):
    _, data, _ = built
    text, related = graph.render_map(data, {"app.js", "client.js"}, "booking service")
    assert "api/server.py" not in text and "app.js" in text and all(r in ("app.js", "client.js") for r in related)
    assert graph.render_map(data, set(), "anything") == ("", [])
    assert graph.render_map(data, None, "")[1] == []                     # no task text: a map, but no guesses


def test_empty_folder_builds_an_empty_graph(tmp_path):
    (tmp_path / "src").mkdir()
    p = subprocess.run([sys.executable, str(BACKEND / "graph_build.py"), str(tmp_path / "src"), str(tmp_path / "out")], capture_output=True, text=True, timeout=120)
    assert p.returncode == 0 and json.loads(p.stdout.strip().splitlines()[-1])["nodes"] == 0
    assert graph.render_map(json.loads((tmp_path / "out" / "graph.json").read_text()), None, "x") == ("", [])
