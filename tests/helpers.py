"""Fixtures and helpers that several test modules share; the pytest fixtures are in conftest.py (quality-9)."""

import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jedi

FIXDIR = Path(__file__).parent / "fixtures"
FIX = FIXDIR / "minirepo"

def words(text: str) -> int:
    return len(text.split())

def graph_of(root, files):
    """Straßennetz of a repo written below root from files, {relative path: source}."""
    from liniennetz.graph.build import build_graph
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return build_graph(root)

# export and parse share no production call path; only the test function calls both.
ROUNDTRIP = {
    "pkg/api.py": "def export(data):\n    return render(data)\n\ndef render(data):\n    return str(data)\n",
    "pkg/other.py": "def parse(text):\n    return text\n",
    "tests/test_roundtrip.py": ("from pkg.api import export\nfrom pkg.other import parse\n\n"
                                "def test_roundtrip():\n    assert parse(export(1)) == '1'\n"),
}

SCORES = {
    "shop/pricing.py::compute_total": 1.0,
    "shop/api.py::create_order": 0.9,
    "shop/service.py::OrderService.place": 0.8,
    "shop/pricing.py::apply_discount": 0.6,
    "shop/billing.py::build_lines": 0.5,
    "tests/test_api.py::test_create_order": 0.95,
    "shop/repo.py::save_order": 0.0,
}

def make_box(with_map: bool = True):
    from liniennetz.graph.build import build_graph
    from liniennetz.harness.position import PositionTracker
    from liniennetz.harness.tools import Toolbox
    from liniennetz.maps.model import build_map
    g = build_graph(FIX)
    m = build_map("K4", SCORES, g, words, budget=10_000) if with_map else None
    return Toolbox(FIX, g, m, PositionTracker(g, m) if m else None)

def reply_tool(name, args, p=100, c=10):
    import json
    from liniennetz.harness.llm import LLMReply, ToolCall
    return LLMReply(None, (ToolCall("c1", name, json.dumps(args)),), p, c)

def _task():
    from liniennetz.data.tasks import Task
    return Task("t1", "o/shop", "c", (FIXDIR / "issues" / "discount.md").read_text(), "")

TASK = _task()


# --- runs, mirrors and server stand-ins ---

ISSUE = (FIXDIR / "issues" / "discount.md").read_text()

FIXES = {"shop/pricing.py::apply_discount"}

def context():
    from liniennetz.graph.build import build_graph
    from liniennetz.labels.routes import label_task
    from liniennetz.maps.model import build_map
    from liniennetz.pipeline import TaskContext
    g = build_graph(FIX)
    labels = label_task("t1", "o/shop", ISSUE, FIXES, g)
    return {"t1": TaskContext(root=FIX, graph=g, labels=labels,
                              maps={"K4": build_map("K4", SCORES, g, words, budget=10_000)})}

def git(repo, *args, env=None):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                            env={**os.environ, **(env or {})})
    return result.stdout.strip()

def commit_all(repo, message, day=1):
    date = {"GIT_AUTHOR_DATE": f"2020-01-{day:02d}T00:00:00", "GIT_COMMITTER_DATE": f"2020-01-{day:02d}T00:00:00"}
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "-c", "commit.gpgsign=false", "commit", "-qm", message,
        "--allow-empty", env=date)
    return git(repo, "rev-parse", "HEAD")

def make_mirror(tmp_path, *changes):
    """Cache with a bare mirror of o/shop: the minirepo, then one commit per dict {path: text or None to delete}.

    Returns the cache and the commits, oldest first, a day apart.
    """
    src = tmp_path / "src"
    shutil.copytree(FIX, src, ignore=shutil.ignore_patterns("__pycache__"))
    git(src, "init", "-q")
    commits = []
    for day, change in enumerate([{}, *changes], start=1):
        for path, text in change.items():
            (src / path).unlink() if text is None else (src / path).write_text(text)
        commits.append(commit_all(src, f"v{day}", day))
    cache = tmp_path / "cache"
    subprocess.run(["git", "clone", "-q", "--bare", str(src), str(cache / "mirrors" / "o__shop.git")],
                   capture_output=True, check=True)
    return cache, commits

def completion(name, arguments=None, content=None):
    calls = [] if name is None else [{"id": "call_1", "type": "function",
                                      "function": {"name": name, "arguments": json.dumps(arguments)}}]
    message = {"role": "assistant", "content": content, **({"tool_calls": calls} if calls else {})}
    return {"id": "c1", "object": "chat.completion", "created": 0, "model": "qwen4",
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 7, "total_tokens": 57}}

def offered_ids(prompt):
    """Function ids listed in a K3 selection prompt, in their order."""
    return [line.strip() for line in prompt.splitlines() if line.startswith("  ") and "::" in line]

class Server:
    """Stand-in for llama-server on a free port of 127.0.0.1.

    GET /health answers health and GET /props props; POST /tokenize counts one token per word. A chat request with
    only the tool suche gets a call of suche (or probe, a status and body), one with other tools a call of antworte
    with answer; without tools a K3 selection prompt gets the offered ids as JSON list, any other prompt one
    sentence. Other paths answer 404.
    """

    def __init__(self, health=(200, {"status": "ok"}), answer=("apply_discount",), probe=None):
        self.health, self.answer, self.probe, self.chats, self.bodies = health, list(answer), probe, 0, []
        self.props = {"build_info": "b5000-abc123", "model_path": "/m/qwen4.gguf"}
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                stub._send(self, *{"/health": stub.health, "/props": (200, stub.props)}.get(self.path, (404, {})))

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
                stub._send(self, *stub._post(self.path, body))

            def log_message(self, *args):
                pass

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._http.server_address[1]}"
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def _post(self, path, body):
        if path == "/tokenize":
            return 200, {"tokens": body["content"].split()}
        if path != "/v1/chat/completions":
            return 404, {}
        self.chats += 1
        self.bodies.append(body)
        tools = [tool["function"]["name"] for tool in body.get("tools", [])]
        prompt = body["messages"][-1]["content"]
        if tools == ["suche"]:
            return self.probe or (200, completion("suche", {"text": "compute_total"}))
        if tools:
            return 200, completion("antworte", {"funktionen": self.answer, "begruendung": ["weil"] * len(self.answer)})
        if "JSON-Liste" in prompt:
            return 200, completion(None, content=json.dumps(offered_ids(prompt)))
        return 200, completion(None, content="Eine Datei des Shops.")

    @staticmethod
    def _send(handler, status, value):
        data = json.dumps(value).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def close(self):
        self._http.shutdown()
        self._http.server_close()

def closed_port_url():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"

def call(server, path: str, body: dict | None = None) -> tuple[int, dict]:
    """Status and JSON answer of the mock server (devtools.mock_server) for a GET, or a POST of body."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data=data,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")

class K3Model:
    """LLM for K3: one sentence per file summary; a selection gets all offered ids in their order."""

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools=None, max_tokens=1024):
        self.calls += 1
        prompt = messages[-1]["content"]
        text = json.dumps(offered_ids(prompt)) if "JSON-Liste" in prompt else "Eine Datei des Shops."
        from liniennetz.harness.llm import LLMReply
        return LLMReply(text, (), 10, 2)

def workdir_with_tasks(root, splits=("dev", "test", "reserve_a", "reserve_b")):
    from liniennetz.data.tasks import Task, save_tasks_jsonl
    from liniennetz.pipeline import Workdir
    wd = Workdir(root)
    root.mkdir(parents=True, exist_ok=True)
    for split in splits:
        save_tasks_jsonl([Task(f"{split}-1", "o/shop", "c" * 40, ISSUE, "")], wd.tasks_file(split))
    return wd

def runnable(tmp_path, iid):
    """Work dir and cache in which run can take iid under K0 (no maps): graph, labels and a checked-out tree."""
    from liniennetz.graph.build import build_graph
    from liniennetz.labels.routes import label_task
    from liniennetz.pipeline import write_json
    wd = workdir_with_tasks(tmp_path / "work")
    g = build_graph(FIX)
    write_json(wd.graph_file(iid), g.to_json())
    write_json(wd.labels_file(iid), label_task(iid, "o/shop", ISSUE, FIXES, g).to_json())
    tree = tmp_path / "cache" / "trees" / f"o__shop@{'c' * 12}"
    shutil.copytree(FIX, tree, ignore=shutil.ignore_patterns("__pycache__"))
    (tree / ".liniennetz-ok").touch()  # checkout finds the tree without git
    return wd, tmp_path / "cache"

def failing_goto(monkeypatch, fails):
    """jedi.Script.goto raises at the call sites for which fails(path, line) is true, as Jedi does on pandas."""
    goto = jedi.Script.goto
    def flaky(self, line, column, **kwargs):
        if fails(self.path.name, line):
            raise AttributeError("lambda is not named.")
        return goto(self, line, column, **kwargs)
    monkeypatch.setattr(jedi.Script, "goto", flaky)
