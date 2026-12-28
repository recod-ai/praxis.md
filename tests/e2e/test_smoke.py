"""Browser smoke test: the main paths through the UI, in a real Chromium, against a
server on a throwaway workspace. It was written as the net for splitting the old
static/app.js into the modules under static/js/ (docs/design/restructure.md): a
missing import shows up as a page error or a view that never renders.

Not part of the default run (needs a browser and the CDN scripts). Run with:
    PRAXIS_E2E=1 uv run --with playwright pytest tests/e2e
A Chromium already on disk can be used instead of Playwright's own download:
    PRAXIS_E2E_CHROMIUM=~/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome
"""

import io
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

if not os.environ.get("PRAXIS_E2E"):
    pytest.skip("set PRAXIS_E2E=1 to run the browser smoke test", allow_module_level=True)
sync_api = pytest.importorskip("playwright.sync_api")

ROOT = Path(__file__).resolve().parents[2]
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
# Console noise that isn't ours: fonts and the agorae launcher are fetched from other hosts.
IGNORED = ("fonts.googleapis", "fonts.gstatic", "agorae-launcher", "favicon")


def _pdf() -> bytes:
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=300, height=400)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server():
    tmp = Path(tempfile.mkdtemp(prefix="praxis-e2e-"))
    port = _free_port()
    env = {
        **os.environ,
        "PRAXIS_WORKSPACE_DIR": str(tmp / "workspace"),
        "PRAXIS_STATE_DB": str(tmp / "state.db"),
        "PRAXIS_SESSION_SECRET": "e2e",
        "PRAXIS_SITE_ADMINS": "smoke2",  # the second path opens the template editor
    }
    env.pop("PRAXIS_AUTH_MODE", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(base + "/api/session").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.fail("server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture()
def page(server):
    with sync_api.sync_playwright() as p:
        exe = os.environ.get("PRAXIS_E2E_CHROMIUM")
        browser = p.chromium.launch(executable_path=os.path.expanduser(exe) if exe else None)
        context = browser.new_context(base_url=server, viewport={"width": 1440, "height": 900})
        pg = context.new_page()
        errors: list[str] = []
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.on(
            "console",
            lambda m: m.type == "error" and not any(s in m.text for s in IGNORED) and errors.append(f"console: {m.text}"),
        )
        pg.errors = errors
        yield pg
        browser.close()


def test_main_paths(page):
    api = page.request
    assert api.post("/api/login", data={"username": "smoke"}).ok
    slug = api.post("/api/projects", data={"name": "Smoke lab"}).json()["slug"]
    api.put(f"/api/projects/{slug}/workflow", data={"research": False})
    note_id = api.post(
        f"/api/projects/{slug}/items", data={"type": "knowledge", "title": "Smoke note"}
    ).json()["id"]
    api.post(f"/api/projects/{slug}/attachments", multipart={"folder": "", "file": {"name": "dot.png", "mimeType": "image/png", "buffer": PNG}})
    pdf = api.post(
        f"/api/projects/{slug}/attachments",
        multipart={"folder": "", "file": {"name": "paper.pdf", "mimeType": "application/pdf", "buffer": _pdf()}},
    ).json()["filename"]

    # Home and the sidebar
    page.goto("/")
    nav = page.locator("#nav-projects")
    nav.get_by_text("Smoke lab", exact=True).click()
    page.locator("#nav-tree").get_by_text("Tasks", exact=True).locator("visible=true").first.click()
    page.locator("#list-view").wait_for(state="visible")

    # Create a task through the dialog, edit its body, save
    page.click("#new-btn")
    page.fill("#new-title", "Smoke task")
    page.locator("#new-form").evaluate("f => f.requestSubmit()")
    page.locator("#editor-dialog[open]").wait_for()
    page.click("#toggle-read")  # opens in read mode; the body is edited in edit mode
    page.locator("#editor-pane .CodeMirror").click()
    page.keyboard.press("Control+End")
    page.keyboard.type("\nwritten in the smoke test\n")
    page.click("#save-btn")
    page.wait_for_function(
        """async ([slug]) => {
            const items = await (await fetch(`/api/projects/${slug}/items`)).json();
            const t = items.find(i => i.title === "Smoke task");
            if (!t) return false;
            const item = await (await fetch(`/api/projects/${slug}/items/${t.id}`)).json();
            return item.body.includes("written in the smoke test");
        }""",
        arg=[slug],
        timeout=10_000,
    )
    assert "written in the smoke test" in page.locator("#preview").inner_text()

    # Change its status from the header panel (shown in read mode)
    page.click("#toggle-read")
    page.select_option("#header-status", "in_progress")
    page.wait_for_function(
        """async ([slug]) => {
            const items = await (await fetch(`/api/projects/${slug}/items`)).json();
            return items.find(i => i.title === "Smoke task")?.status === "in_progress";
        }""",
        arg=[slug],
        timeout=10_000,
    )
    page.click("#editor-close")
    page.locator("#editor-dialog[open]").wait_for(state="detached")
    assert page.locator("#list-view").get_by_text("Smoke task").count() >= 1

    # Kanban renders the same task
    page.locator("#view-toggle").get_by_text("Kanban").click()
    page.locator("#kanban-view").get_by_text("Smoke task").first.wait_for()

    # Notes: the note and both attachments are listed; the note opens with a preview
    page.locator("#nav-tree").get_by_text("Notes", exact=True).locator("visible=true").first.click()
    notes = page.locator("#notes-list-view")
    notes.get_by_text("Smoke note").first.wait_for()
    notes.get_by_text("dot.png").first.wait_for()
    notes.get_by_text("Smoke note").first.click()
    page.locator("#editor-dialog[open]").wait_for()
    page.locator("#preview h1", has_text="Smoke note").wait_for()
    page.click("#editor-close")
    page.locator("#editor-dialog[open]").wait_for(state="detached")

    # The PDF opens in the reader and pdf.js draws its page
    notes.get_by_text(pdf).first.click()
    page.locator("#pdf-reader-dialog[open]").wait_for()
    page.locator("#pdf-viewer canvas").first.wait_for(timeout=15_000)
    page.click("#pdf-reader-close")

    # Settings view
    nav.locator(".nav-gear, [title*=ettings], .material-symbols-outlined:text('settings')").first.click()
    page.locator("#members-view").wait_for(state="visible")

    assert note_id
    assert page.errors == []


def test_secondary_paths(page):
    """Dialogs and views the main path skips: each lives in its own module now."""
    page.set_default_timeout(10_000)
    api = page.request
    assert api.post("/api/login", data={"username": "smoke2"}).ok
    slug = api.post("/api/projects", data={"name": "Second lab"}).json()["slug"]
    api.put(f"/api/projects/{slug}/workflow", data={"research": False})
    api.post(f"/api/projects/{slug}/items", data={"type": "task", "title": "Second task"})
    pdf = api.post(
        f"/api/projects/{slug}/attachments",
        multipart={"folder": "", "file": {"name": "second.pdf", "mimeType": "application/pdf", "buffer": _pdf()}},
    ).json()["filename"]
    kb = api.post("/api/knowledge-bases", data={"name": "Second base"}).json()["slug"]
    page.on("dialog", lambda d: d.accept("Smoke folder") if d.type == "prompt" else d.accept())

    page.goto("/")
    page.locator("#home-view").wait_for(state="visible")
    # Home tabs; the profile dialog and the theme switch inside it
    for bucket in ("now", "today", "this_week", "others", "requests"):  # to_close: research only
        page.click(f'#home-filter [data-bucket="{bucket}"]')
    page.click("#edit-profile-btn")
    page.locator("#profile-dialog[open]").wait_for()
    page.click("#theme-toggle")
    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    page.click("#theme-toggle")
    page.click("#profile-cancel")

    # the task: Now, history, fullscreen
    nav = page.locator("#nav-projects")
    nav.get_by_text("Second lab", exact=True).click()
    page.locator("#nav-tree").get_by_text("Tasks", exact=True).locator("visible=true").first.click()
    page.locator("#list-view").get_by_text("Second task").first.click()
    page.locator("#editor-dialog[open]").wait_for()
    page.click("#now-btn")
    page.wait_for_function(
        """async () => (await (await fetch('/api/me/now')).json()).items.length === 1""", timeout=10_000
    )
    page.click("#history-btn")
    page.locator("#history-dialog[open]").wait_for()
    page.locator("#history-list > div").first.wait_for()
    page.click("#history-close")
    page.click("#fullscreen-btn")
    page.click("#fullscreen-btn")
    page.click("#editor-close")
    page.locator("#editor-dialog[open]").wait_for(state="detached")

    # the create dialog and the template editor inside it
    page.click("#new-btn")
    page.locator("#new-dialog[open]").wait_for()
    page.click("#template-new-btn")
    page.locator("#template-editor-dialog[open]").wait_for()
    page.click("#template-editor-cancel")
    page.click("#new-cancel")

    # notes: grid, a new folder from the New menu, its settings
    page.locator("#nav-tree").get_by_text("Notes", exact=True).locator("visible=true").first.click()
    page.locator("#notes-list-view").wait_for(state="visible")
    page.click('#notes-view-toggle [data-view="notes-grid"]')
    page.locator("#notes-grid-view").get_by_text(pdf).first.wait_for()
    page.click("#new-btn")  # in Notes the New button opens a menu
    page.click("#new-folder-btn")
    page.locator("#notes-grid-view").get_by_text("Smoke folder").first.wait_for()
    page.click('#notes-view-toggle [data-view="notes-list"]')
    page.locator("#notes-list-view .row-settings-btn[title='Folder settings']").first.click()
    page.locator("#folder-settings-dialog[open]").wait_for()
    page.click("#folder-settings-close")

    # the reader: reference form, notes tabs, find, zoom, highlight list
    page.locator("#notes-list-view").get_by_text(pdf).first.click()
    page.locator("#pdf-reader-dialog[open]").wait_for()
    page.locator("#pdf-viewer canvas").first.wait_for(timeout=15_000)
    page.click("#pdf-zoom-in")
    page.fill("#pdf-find-input", "nothing")
    page.click("#pdf-marks-toggle")
    page.click("#pdf-ref-edit")
    page.click("#pdf-ref-done")
    page.click("#pdf-reader-close")

    # a note base opens on its notes
    page.locator("#nav-kbs").get_by_text("Second base", exact=True).click()
    page.locator("#notes-list-view, #notes-grid-view").locator("visible=true").first.wait_for()

    assert kb
    assert page.errors == []


def test_s8_rendered_markdown_is_sanitized(page):
    """S8: a note's HTML, a link's URL and a cited item's title never run script."""
    api = page.request
    assert api.post("/api/login", data={"username": "smoke3"}).ok
    slug = api.post("/api/projects", data={"name": "S8 lab"}).json()["slug"]
    api.put(f"/api/projects/{slug}/workflow", data={"research": False})
    evil_task = api.post(
        f"/api/projects/{slug}/items", data={"type": "task", "title": "<img src=x onerror=window.__xss=4>"}
    ).json()["id"]
    note = api.post(f"/api/projects/{slug}/items", data={"type": "knowledge", "title": "S8 note"}).json()["id"]
    body = (
        "# S8 note\n\n"
        '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" onerror="window.__xss=1">\n\n'
        "<script>window.__xss=2</script>\n\n"
        "[click](javascript:window.__xss=3)\n\n"
        f"cites [[{evil_task}]]\n\n"
        "$x^2$ and **bold** stay\n"
    )
    assert api.put(f"/api/projects/{slug}/items/{note}", data={"body": body}).ok

    page.goto("/")
    page.locator("#nav-projects").get_by_text("S8 lab", exact=True).click()
    page.locator("#nav-tree").get_by_text("Notes", exact=True).locator("visible=true").first.click()
    page.locator("#notes-list-view").get_by_text("S8 note").first.click()
    page.locator("#editor-dialog[open]").wait_for()
    preview = page.locator("#preview")
    preview.locator(".katex").first.wait_for()
    html = preview.inner_html()
    assert preview.locator("[onerror], script, a[href^='javascript:window']").count() == 0
    assert preview.locator("strong", has_text="bold").count() == 1
    assert "&lt;img src=x onerror=window.__xss=4&gt;" in html  # the cited title, as text
    preview.get_by_text("click").click()
    page.wait_for_timeout(300)
    assert page.evaluate("window.__xss") is None
    assert page.errors == []


def test_phase3_groups_pin_and_hide(page):
    """Phase 3: groups become sidebar sections; pin and hide are per person."""
    api = page.request
    assert api.post("/api/login", data={"username": "smoke4"}).ok
    slugs = {}
    for name, group in [("P3 alpha", "PhD"), ("P3 beta", "PhD"), ("P3 gamma", "Courses"), ("P3 delta", None)]:
        slugs[name] = api.post("/api/projects", data={"name": name}).json()["slug"]
        body = {"name": name, "icon": "folder"} | ({"group": group} if group else {})
        assert api.put(f"/api/projects/{slugs[name]}/config", data=body).ok

    page.goto("/")
    nav = page.locator("#nav-projects")
    titles = nav.locator(".nav-subsection-title")
    titles.first.wait_for()
    names = nav.locator(".nav-subsection-title > span:nth-child(2)")
    assert names.all_text_contents()[:3] == ["Courses", "PhD", "Other"]

    # collapse PhD; it stays collapsed after a reload
    nav.locator(".nav-subsection-title", has_text="PhD").click()
    assert not nav.get_by_text("P3 alpha", exact=True).is_visible()
    page.reload()
    nav.locator(".nav-subsection-title").first.wait_for()
    assert not nav.get_by_text("P3 alpha", exact=True).is_visible()

    # pin delta and hide gamma from its settings
    for name, button, section in [("P3 delta", "#scope-pin-btn", "Pinned"), ("P3 gamma", "#scope-hide-btn", None)]:
        nav.locator(f".nav-gear-btn[data-slug='{slugs[name]}']").click(force=True)
        page.locator("#scope-view-fields").wait_for()
        page.locator(button).click()
        page.wait_for_timeout(300)
    assert names.first.text_content() == "Pinned"
    assert nav.get_by_text("P3 gamma", exact=True).count() == 0
    assert page.locator("#nav-hidden").get_by_text("P3 gamma", exact=True).is_visible()

    # someone else's sidebar is untouched
    assert api.post(f"/api/projects/{slugs['P3 gamma']}/members", data={"username": "smoke5", "role": "editor"}).ok
    assert api.post("/api/login", data={"username": "smoke5"}).ok
    assert next(p for p in api.get("/api/projects").json() if p["slug"] == slugs["P3 gamma"])["hidden"] is False
    assert page.errors == []
