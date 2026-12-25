"""The web page's Kill, with its own functions run by node against the real service, with
and without a captcha."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from xa import service as svc  # noqa: E402
from xa import store as st  # noqa: E402

PAGE = Path(svc.__file__).parent / "webui" / "index.html"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

#: The page's functions around a stand-in for the browser. ``fetch`` answers from ``answers``.
HARNESS = r"""
const { answers, typed, submit } = JSON.parse(process.argv[2]);
const sent = [], said = [], elements = {};
const element = () => ({ style: {}, dataset: {}, value: "", open: false,
  showModal() { this.open = true; }, close() { this.open = false; } });
globalThis.document = { getElementById: (id) => (elements[id] ??= element()) };
const rel = (path) => path;
const setStatus = (text, bad) => said.push([text, !!bad]);
const load = async () => {};
globalThis.fetch = async (path, { method = "GET", body } = {}) => {
  sent.push([method, path, body ? JSON.parse(body) : null]);
  const [status, answer] = answers[`${method} ${path}`];
  return { status, ok: status < 400, statusText: "", headers: new Map([["content-type",
    "application/json"]]), json: async () => answer };
};
/* the page's functions */
(async () => {
  document.getElementById("delDialog").dataset.token = "of an earlier kill";
  await askKill("a/b", "my session");
  const dialog = document.getElementById("delDialog"), asked = dialog.open;
  const letters = document.getElementById("delCaptcha").style.display !== "none";
  document.getElementById("delAnswer").value = typed;
  if (submit) await submitKill();
  console.log(JSON.stringify({ sent, said, asked, letters, open: dialog.open }));
})();
"""


def _functions(*names: str) -> str:
    page = PAGE.read_text(encoding="utf-8")
    found = [re.search(rf"^async function {n}\(.*?^}}", page, re.M | re.S) for n in names]
    return "\n".join(m[0] for m in found)


def _kill(tmp_path, *, captcha=None, typed="", kill=(200, {"killed": "x"}), submit=True):
    """What the page does and says, with what a server run so answers to ``/captcha``."""
    home = tmp_path / ".claude"
    (home / "projects").mkdir(parents=True, exist_ok=True)
    api = svc.build_api(
        events_store=st.JsonLinesStore(tmp_path / "events.jsonl"),
        pane_store=st.FileStore(tmp_path / "panes", suffix=".log"),
        claude_home=home,
        captcha=captcha,
        include_webui=True,
    )
    got = TestClient(api).get("/captcha")
    answers = {"GET /captcha": (got.status_code, got.json()), "DELETE /sessions/a%2Fb": kill}
    script = tmp_path / "page.js"
    script.write_text(
        HARNESS.replace(
            "/* the page's functions */", _functions("api", "askKill", "submitKill")
        ),
        encoding="utf-8",
    )
    given = json.dumps({"answers": answers, "typed": typed, "submit": submit})
    done = subprocess.run(
        ["node", str(script), given], capture_output=True, text=True, encoding="utf-8"
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout), got


def test_without_a_captcha_kill_or_cancel_is_the_whole_question(tmp_path):
    did, _ = _kill(tmp_path, submit=False)
    assert did["asked"] and not did["letters"]
    assert [method for method, *_ in did["sent"]] == ["GET"]  # nothing ended yet
    did, _ = _kill(tmp_path)
    assert did["sent"][-1] == ["DELETE", "/sessions/a%2Fb", {}]
    assert did["said"] == [["killed my session", False]] and not did["open"]


def test_with_a_captcha_the_letters_are_asked_and_sent(tmp_path):
    did, got = _kill(tmp_path, captcha=svc.Captcha(key="k"), typed=" abcd ")
    assert did["asked"] and did["letters"]
    sent = {"captcha_token": got.json()["token"], "captcha_answer": "ABCD"}
    assert did["sent"][-1] == ["DELETE", "/sessions/a%2Fb", sent]


def test_a_refused_kill_keeps_the_question_open(tmp_path):
    did, _ = _kill(tmp_path, kill=(400, {"detail": "Captcha failed"}))
    assert did["open"] and did["said"] == [["kill failed: Captcha failed", True]]


def test_a_captcha_that_cannot_be_had_ends_the_kill(tmp_path, monkeypatch):
    """Only "there is none" does without it, not a server in trouble."""
    monkeypatch.setattr(
        TestClient, "get", lambda self, url: SimpleResponse(500, {"detail": "down"})
    )
    did, _ = _kill(tmp_path, submit=False)
    assert not did["asked"] and did["said"] == [["captcha failed: down", True]]


class SimpleResponse:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body

    def json(self):
        return self._body
