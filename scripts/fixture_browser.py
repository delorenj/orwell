"""Inert page/clock boundary for explicit disposable rehearsals; no auth imports."""
import asyncio
import json
import os
from pathlib import Path

from clock_state import today_row_label


def fixture_root():
    raw = os.environ.get("ORWELL_FIXTURE_ROOT", "")
    root = Path(raw)
    if not raw or not root.is_absolute() or root.is_symlink() or root.resolve() != root:
        raise RuntimeError("An absolute canonical fixture root is required")
    for name in (".orwell-fixture", "clock.json", "events.jsonl", "outputs", "scenario.json", "delay.consumed"):
        if (root / name).is_symlink():
            raise RuntimeError("Fixture links refused")
    if Path.cwd() != root or (root / ".orwell-fixture").read_text() != "disposable-orwell-fixture-v1\n":
        raise RuntimeError("Fixture root/cwd marker mismatch")
    return root


def event(kind):
    with (fixture_root() / "events.jsonl").open("a") as stream:
        stream.write(json.dumps({"event": kind}) + "\n")


class Button:
    def __init__(self, label):
        self.label = label

    async def evaluate(self, _script):
        return {"text": self.label, "disabled": False}

    async def is_visible(self):
        return True

    async def is_enabled(self):
        return True

    async def bounding_box(self):
        return {"y": 0, "width": 10, "height": 10}

    async def scroll_into_view_if_needed(self):
        pass

    async def click(self):
        root = fixture_root()
        status = "clocked_in" if self.label == "clock in" else "clocked_out"
        (root / "clock.json").write_text(json.dumps({"status": status}))
        event("fake-click:" + self.label)


class Page:
    url = "about:blank#orwell-fixture"

    async def query_selector_all(self, selector):
        if selector != "button":
            raise RuntimeError("Unexpected fixture selector")
        return [Button("clock in"), Button("clock out")]

    def locator(self, selector):
        if selector != "body":
            raise RuntimeError("Unexpected fixture locator")
        return self

    async def inner_text(self):
        return "fixture clock"

    async def wait_for_function(self, _script, **kwargs):
        arg = kwargs.get("arg")
        if isinstance(arg, str) and "aria-modal" in arg:
            raise TimeoutError("No fixture modal")

    async def evaluate(self, script):
        if "data-group-date" not in script:
            raise RuntimeError("Unexpected fixture evaluation")
        status = json.loads((fixture_root() / "clock.json").read_text())["status"]
        if status == "unknown":
            return []
        return [{"group": today_row_label(), "isFooter": False, "hasDelete": True,
                 "start_time": "09:00 am" if status != "error" else "",
                 "end_time": "05:00 pm" if status in ("clocked_out", "error") else "",
                 "total": "8.00 hrs" if status == "clocked_out" else ""}]

    async def screenshot(self, path, **kwargs):
        target = fixture_root() / path
        if target.parent != fixture_root() / "outputs" or target.is_symlink() or target.with_suffix(".fixture.txt").is_symlink():
            raise RuntimeError("Fixture screenshot escape")
        # Deliberately not an image: never mistake a fake screenshot for browser evidence.
        target.with_suffix(".fixture.txt").write_text("No browser launched; fixture screenshot event\n")
        event("fake-screenshot:" + target.name)

    async def title(self):
        return "Orwell inert fixture"


class Browser:
    async def __aenter__(self):
        fixture_root()
        event("fake-browser-open")
        return self

    async def __aexit__(self, *args):
        event("fake-browser-close")

    async def new_context(self):
        return self

    async def new_page(self):
        return Page()


class Provider:
    @staticmethod
    def browser(**kwargs):
        return Browser()

    @staticmethod
    async def log_in(page):
        root = fixture_root()
        scenario_path = root / "scenario.json"
        scenario = json.loads(scenario_path.read_text()) if scenario_path.exists() else {}
        delay = scenario.get("delaySeconds", 0)
        if type(delay) not in (int, float) or not 0 <= delay <= 10:
            raise RuntimeError("Invalid fixture delay")
        # Occupancy probes: delay only the first provider call, so queued requests
        # behind it run at full speed (mirrors an owner busy on an unrelated call).
        if type(scenario.get("delayOnce", False)) is not bool:
            raise RuntimeError("Invalid fixture delayOnce")
        if scenario.get("delayOnce", False):
            marker = root / "delay.consumed"
            if marker.exists():
                delay = 0
            else:
                marker.write_text("consumed\n")
        event("fake-login-no-credentials")
        await asyncio.sleep(delay)

    @staticmethod
    async def navigate_to_timesheet(page):
        event("fake-navigate")


provider = Provider()
