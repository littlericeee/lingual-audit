from __future__ import annotations

import json
import threading
import time
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar, Self

import pytest

from lingual_audit.contracts import validate_file
from lingual_audit.explore.policy import ExplorationPolicy
from lingual_audit.explore.runner import explore_target
from lingual_audit.state import init_workspace, save_run_state

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "demo_app"


class _RecordingHandler(SimpleHTTPRequestHandler):
    posts: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        super().__init__(*args, directory=str(FIXTURE_DIR), **kwargs)

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        self.posts.append(self.path)
        self.send_response(204)
        self.end_headers()


@pytest.fixture
def demo_server():  # type: ignore[no-untyped-def]
    _RecordingHandler.posts = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RecordingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/index.html", _RecordingHandler.posts
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@contextmanager
def _html_server(html: str) -> Iterator[tuple[str, list[str]]]:
    posts: list[str] = []

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            posts.append(self.path)
            self.send_response(204)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/index.html", posts
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _page_items(workspace: Path) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for path in sorted((workspace / "records" / "pages").glob("*.json")):
        items.extend(json.loads(path.read_text(encoding="utf-8"))["items"])
    return items


class _FakeLocator:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def evaluate_all(self, script: str) -> list[dict[str, object]]:
        return self.rows


class _FakePage:
    def goto(self, url: str, wait_until: str) -> None:
        pass

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator([])

    def is_closed(self) -> bool:
        return False


class _FakeContext:
    def __init__(self, *, websocket_routing: bool = True) -> None:
        self.pages: list[_FakePage] = []
        if websocket_routing:
            self.route_web_socket = lambda pattern, handler: None

    def new_page(self) -> _FakePage:
        page = _FakePage()
        self.pages.append(page)
        return page

    def close(self) -> None:
        pass


class _FakeBrowser:
    def __init__(self, contexts: list[_FakeContext]) -> None:
        self.contexts = iter(contexts)

    def new_context(self, **kwargs: object) -> _FakeContext:
        return next(self.contexts)

    def close(self) -> None:
        pass


class _FakePlaywrightManager:
    def __init__(self, browser: _FakeBrowser) -> None:
        self.chromium = type("Chromium", (), {"launch": lambda self, **kwargs: browser})()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        pass


def _stub_playwright(
    monkeypatch: pytest.MonkeyPatch,
    contexts: list[_FakeContext],
    snapshots: list[dict[str, dict[str, object]]],
) -> None:
    import sys
    import types

    from lingual_audit.explore import runner

    browser = _FakeBrowser(contexts)
    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: _FakePlaywrightManager(browser)  # type: ignore[attr-defined]
    fake_playwright = types.ModuleType("playwright")
    fake_playwright.sync_api = fake_sync_api  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", fake_playwright)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    monkeypatch.setattr(runner, "_wait_for_stability", lambda page: None)
    monkeypatch.setattr(runner, "_switch_language", lambda page, language: None)
    snapshot_iter = iter(snapshots)
    monkeypatch.setattr(runner, "_visible_snapshot", lambda page: next(snapshot_iter))


def test_zero_observed_items_blocks_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_playwright(monkeypatch, [_FakeContext()], [{}, {}])

    result = explore_target("https://example.invalid/app", tmp_path / "ws")

    assert result["status"] == "blocked"
    assert result["note"]
    page = json.loads(next((tmp_path / "ws" / "records" / "pages").glob("*.json")).read_text())
    menu = json.loads((tmp_path / "ws" / "records" / "menu-map.json").read_text())["menus"][0]
    state = page["states"][0]
    assert page["coverage_status"] == state["coverage_status"] == menu["coverage_status"] == "blocked"
    assert state["blocker_reason"] == menu["blocker_reason"]
    run_state = json.loads((tmp_path / "ws" / "run.json").read_text())
    assert {unit["status"] for unit in run_state["task_units"]} == {"blocked"}
    assert all(unit["blocker_reason"] for unit in run_state["task_units"])


def test_missing_websocket_routing_skips_thorough_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = {"key": "page.title", "text": "Title", "tag": "h1", "disabled": False}
    _stub_playwright(
        monkeypatch,
        [_FakeContext(), _FakeContext(websocket_routing=False)],
        [{"page.title": row}, {"page.title": row}],
    )

    result = explore_target("https://example.invalid/app", tmp_path / "ws", depth="thorough")

    assert result["status"] == "skipped"
    assert "route_web_socket" in result["note"]


def test_declared_scope_checkpoint_survives_interrupted_second_menu(tmp_path, monkeypatch):
    from lingual_audit.explore import runner

    init_workspace(tmp_path, "RUN-20261201-0020", "Example", declared_menus=["one", "two"])
    row = {"key": "page.title", "text": "Title", "tag": "h1", "disabled": False}
    snapshot = {"page.title": row, "nav.outside": {**row, "text": "Other menu"}}
    _stub_playwright(monkeypatch, [_FakeContext()], [snapshot, snapshot])
    controls = [{"id": key, "menu": key, "key": f"nav.{key}"} for key in ("outside", "one", "two")]
    controls[1]["domain"] = "assembly"
    monkeypatch.setattr(_FakePage, "locator", lambda self, sel: _FakeLocator(controls))
    opened = []

    def open_menu(page, menu, policy):
        opened.append(menu["menu"])
        if menu["menu"] == "two":
            raise RuntimeError("interrupted")
        return True

    monkeypatch.setattr(runner, "_open_menu", open_menu)
    with pytest.raises(RuntimeError, match="interrupted"):
        explore_target("https://example.invalid/app", tmp_path)
    assert opened == ["one", "two"]
    menu, = json.loads((tmp_path / "records/menu-map.json").read_text())["menus"]
    page = json.loads((tmp_path / "records" / menu["page_record_path"]).read_text())
    assert page["coverage_status"] == menu["coverage_status"] == "partially_inspected"
    assert page["domain_tag"] == menu["domain_tag"] == "assembly"
    assert {item["i18n_key_or_code"] for item in page["items"]} == {"page.title"}
    assert runner._domain_for_key("nav.assembly.order") == "assembly"
    assert runner._domain_for_key("nav.", industry="operations") == "operations"


def test_missing_declared_menu_fails_before_root_capture(tmp_path, monkeypatch):
    init_workspace(tmp_path, "RUN-20261201-0020", "Example", declared_menus=["absent"])
    _stub_playwright(monkeypatch, [_FakeContext()], [])
    with pytest.raises(ValueError, match="declared_menus"):
        explore_target("https://example.invalid/app", tmp_path)


def test_regular_context_routes_and_idless_root_language_and_probe_permission(tmp_path, monkeypatch):
    from lingual_audit.explore import runner

    run = init_workspace(tmp_path, "RUN-20261201-0020", "Example", depth="thorough")
    run["scope"]["allow_synthetic_input"] = False
    save_run_state(tmp_path, run, "Read only")
    routes = {}
    context = _FakeContext()
    context.route = lambda pattern, handler: routes.update({pattern: handler})
    _stub_playwright(monkeypatch, [context], [])
    languages = []
    monkeypatch.setattr(runner, "_switch_language", lambda page, language: languages.append(language))

    def snapshot(page):
        return {"title": {"key": "title", "tag": "h1", "text": languages[-1], "disabled": False}}

    monkeypatch.setattr(runner, "_visible_snapshot", snapshot)
    result = explore_target("https://example.invalid/app", tmp_path, depth="thorough")
    assert result["status"] == "skipped" and "allow_synthetic_input" in result["note"]
    item, = _page_items(tmp_path)
    assert (item["en_text"], item["zh_text"]) == ("en", "zh")
    for method in ("GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"):
        actions = []
        routes["**/*"](SimpleNamespace(request=SimpleNamespace(method=method),
                                       continue_=partial(actions.append, "continue"),
                                       abort=partial(actions.append, "abort")))
        assert actions == (["continue"] if method in ("GET", "HEAD", "OPTIONS") else ["abort"])


def test_browser_extra_requires_playwright_1_48() -> None:
    config = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())

    assert config["project"]["optional-dependencies"]["browser"] == ["playwright>=1.48"]


@pytest.mark.demo_server
def test_regular_context_skips_submitters_and_blocks_background_post(tmp_path):
    html = """<!doctype html><html lang="zh"><body>
    <button id="lang-toggle" type="button">Language</button>
    <form id="editor">
      <button id="implicit" data-menu="default" data-i18n="nav.default">View</button>
      <button type="submit" id="explicit" data-menu="explicit" data-i18n="nav.explicit">View</button>
      <input type="submit" id="input" data-menu="input">
    </form>
    <button data-menu="safe" data-domain="assembly" data-i18n="nav.safe">菜单</button>
    <h1 data-i18n="page.title">标题</h1>
    <script>
    document.querySelector('form').onsubmit = event => {
      event.preventDefault();
      document.querySelector('h1').setAttribute('data-i18n', 'unexpected.submit');
    };
    document.querySelector('[data-menu=safe]').onclick = () => {
      fetch('/background', {method:'POST'}).catch(() => {});
    };
    document.querySelector('#lang-toggle').onclick = () => {
      const en = document.documentElement.lang !== 'en';
      document.documentElement.lang = en ? 'en' : 'zh';
      document.querySelector('h1').textContent = en ? 'Title' : '标题';
      document.querySelector('[data-menu=safe]').textContent = en ? 'Menu' : '菜单';
    };
    </script></body></html>"""
    with _html_server(html) as (url, posts):
        result = explore_target(url, tmp_path)
    assert result["menu_count"] == 1
    assert posts == []
    items = {item["i18n_key_or_code"]: item for item in _page_items(tmp_path)}
    assert (items["page.title"]["en_text"], items["page.title"]["zh_text"]) == ("Title", "标题")


def test_policy_blocks_mutating_actions_and_unsafe_enter() -> None:
    policy = ExplorationPolicy("thorough")
    for label in ("Submit", "Save", "Execute", "Approve", "Delete", "Import", "Export", "保存"):
        assert policy.allows_action(control_type="button", label=label) is False
    assert policy.allows_key("Enter", synthetic_probe=True) is False
    assert policy.allows_action(control_type="button", label="Reset") is True


@pytest.mark.demo_server
def test_standard_discovers_bilingual_static_ui_without_backend_writes(
    tmp_path: Path, demo_server
) -> None:  # type: ignore[no-untyped-def]
    url, posts = demo_server
    result = explore_target(url, tmp_path / "ws", depth="standard")

    assert result["status"] == "done"
    assert posts == []
    menu_map = tmp_path / "ws" / "records" / "menu-map.json"
    assert validate_file("menu_map", menu_map) == []
    page_files = sorted((tmp_path / "ws" / "records" / "pages").glob("*.json"))
    assert page_files
    assert all(validate_file("page_inventory", path) == [] for path in page_files)
    items = _page_items(tmp_path / "ws")
    assert any(item["i18n_key_or_code"] == "fx.spot.settlement_instruction" for item in items)
    assert any(item["en_text"] == "=SpotRate + Margin" for item in items)
    assert any(item["en_text"] == "Counterparty" and item["zh_text"] == "反对党" for item in items)


@pytest.mark.demo_server
def test_thorough_probe_captures_bilingual_validation_and_aborts_autosave(
    tmp_path: Path, demo_server
) -> None:  # type: ignore[no-untyped-def]
    url, posts = demo_server
    result = explore_target(url, tmp_path / "ws", depth="thorough")

    assert result["status"] == "done"
    assert posts.count("/api/autosave") == 0
    assert posts.count("/api/submit") == 0
    assert result["probe_results"]["inp-cpty"]["reset_verified"] is True
    items = _page_items(tmp_path / "ws")
    validation = [item for item in items if item["control_type"] == "validation_message"]
    assert any(item["en_text"] == "Counterparty code must be 4-12 uppercase letters." for item in validation)
    assert any(item["zh_text"] == "交易对手代码须为4-12位大写字母。" for item in validation)


@pytest.mark.demo_server
def test_thorough_probe_destroys_debounced_autosave_before_it_can_post(tmp_path: Path) -> None:
    html = """<!doctype html><html lang="en"><head><style>.hidden{display:none}</style></head><body>
    <button id="lang-toggle" type="button">Language</button>
    <button id="menu:fx.spot" data-menu="fx" data-i18n="nav.fx">FX</button>
    <label for="form:cpty.code" data-i18n="fx.cpty">Counterparty</label>
    <input id="form:cpty.code" name="counterparty">
    <div id="validation" class="err hidden" data-i18n="fx.validation">Invalid code</div>
    <script>
      let lang = 'en';
      document.getElementById('lang-toggle').onclick = () => {
        lang = lang === 'en' ? 'zh' : 'en';
        document.documentElement.lang = lang;
        document.querySelector('[data-i18n="nav.fx"]').textContent = lang === 'en' ? 'FX' : '外汇';
        document.querySelector('[data-i18n="fx.cpty"]').textContent = lang === 'en' ? 'Counterparty' : '交易对手';
        document.querySelector('[data-i18n="fx.validation"]').textContent = lang === 'en' ? 'Invalid code' : '代码无效';
      };
      const input = document.getElementById('form:cpty.code');
      let timer;
      const autosave = () => {
        clearTimeout(timer);
        timer = setTimeout(() => fetch('/api/autosave', {method: 'POST'}).catch(() => {}), 300);
      };
      input.addEventListener('input', autosave);
      input.addEventListener('blur', autosave);
      input.addEventListener('input', () => {
        document.getElementById('validation').classList.toggle('hidden', !input.value);
      });
    </script></body></html>"""
    with _html_server(html) as (url, posts):
        result = explore_target(url, tmp_path / "ws", depth="thorough")
        time.sleep(0.5)

    assert result["status"] == "done"
    assert posts.count("/api/autosave") == 0


@pytest.mark.parametrize("depth", ["standard", "thorough"])
@pytest.mark.demo_server
def test_special_character_ids_work_in_all_probe_modes(tmp_path: Path, depth: str) -> None:
    html = """<!doctype html><html lang="en"><head><style>.hidden{display:none}</style></head><body>
    <button id="lang-toggle" type="button">Language</button>
    <button id="menu:fx.spot" data-menu="fx" data-i18n="nav.fx">FX</button>
    <label for="form:cpty.code" data-i18n="fx.cpty">Counterparty</label>
    <input id="form:cpty.code" name="counterparty">
    <div id="validation" class="err hidden" data-i18n="fx.validation">Invalid code</div>
    <script>
      let lang = 'en';
      document.getElementById('lang-toggle').onclick = () => {
        lang = lang === 'en' ? 'zh' : 'en';
        document.documentElement.lang = lang;
        document.querySelector('[data-i18n="nav.fx"]').textContent = lang === 'en' ? 'FX' : '外汇';
        document.querySelector('[data-i18n="fx.cpty"]').textContent = lang === 'en' ? 'Counterparty' : '交易对手';
        document.querySelector('[data-i18n="fx.validation"]').textContent = lang === 'en' ? 'Invalid code' : '代码无效';
      };
      const input = document.getElementById('form:cpty.code');
      input.addEventListener('input', () => {
        document.getElementById('validation').classList.toggle('hidden', !input.value);
      });
    </script></body></html>"""
    with _html_server(html) as (url, posts):
        result = explore_target(url, tmp_path / depth, depth=depth)

    assert result["status"] == "done"
    assert posts == []
    if depth == "thorough":
        assert result["probe_results"]["form:cpty.code"]["reset_verified"] is True


@pytest.mark.demo_server
def test_thorough_without_isolation_skips_probes_and_writes_nothing(
    tmp_path: Path, demo_server
) -> None:  # type: ignore[no-untyped-def]
    url, posts = demo_server
    result = explore_target(
        url,
        tmp_path / "ws",
        depth="thorough",
        network_isolation_available=False,
    )

    assert result["status"] == "skipped"
    assert "network isolation" in result["note"].lower()
    assert result["probe_results"] == {}
    assert posts == []
    run_state = json.loads((tmp_path / "ws" / "run.json").read_text(encoding="utf-8"))
    assert any(unit["status"] == "skipped" for unit in run_state["task_units"])
