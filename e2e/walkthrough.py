"""Click through the running app like a customer and an admin, saving screenshots.

    uv run --group e2e python e2e/walkthrough.py [screenshot folder]

Uses the installed Edge or Chrome and the real model. It starts its own copy of the app with a
throwaway database, so the demo data is never touched. Build the web app first (npm run build).
"""

import os
import re
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import Page, expect, sync_playwright

sys.path.insert(0, str(Path(__file__).parent.parent))
from app.config import get_settings  # noqa: E402
from app.scratch_db import scratch_database  # noqa: E402

PORT = 8010
URL = f"http://localhost:{PORT}/"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "e2e/screenshots")


@contextmanager
def own_app():
    name = "supportdesk_test_e2e"
    with scratch_database(name):
        command = [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(PORT)]
        env = os.environ | {"DB_NAME": name, "COOKIE_SECURE": "false"}
        server = subprocess.Popen([*command, "--log-level", "warning"], env=env)
        try:
            for _ in range(60):
                try:
                    urllib.request.urlopen(URL + "health/ready", timeout=2)
                    break
                except OSError:
                    if server.poll() is not None:
                        sys.exit("The app did not start. Is the port in use?")
                    time.sleep(0.5)
            else:
                sys.exit("The app did not become ready.")
            yield
        finally:
            server.terminate()
            server.wait(10)


def say(page: Page, text: str) -> str:
    replies = page.locator("article.assistant")
    before = replies.count()
    page.get_by_label("Your message").fill(text)
    started = time.perf_counter()
    page.keyboard.press("Enter")
    expect(replies).to_have_count(before + 1, timeout=60_000)
    reply = replies.last.locator(".bubble").inner_text()
    print(f"  > {text}\n  < {reply}  [{time.perf_counter() - started:.1f}s]")
    return reply


def shot(page: Page, name: str) -> None:
    page.screenshot(path=OUT / f"{name}.png")


def switch_to(page: Page, name: str) -> None:
    page.get_by_title("Switch demo customer").click()
    page.get_by_role("button", name=name, exact=True).click()
    expect(page.get_by_role("heading", name=f"Hi {name}")).to_be_visible()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    problems: list[str] = []
    with own_app(), sync_playwright() as p:
        for channel in ("msedge", "chrome"):
            try:
                browser = p.chromium.launch(channel=channel)
                break
            except Exception as exc:
                problem = exc
        else:
            raise problem
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.set_default_timeout(8_000)
        page.on("pageerror", lambda e: problems.append(f"page error: {e}"))
        page.on("response", lambda r: r.status >= 500 and problems.append(f"{r.status} {r.url}"))

        page.goto(URL)
        page.get_by_label("Access code").fill("wrong")
        page.get_by_role("button", name="Continue").click()
        expect(page.get_by_role("alert")).to_contain_text("not right")
        shot(page, "1-code")
        page.get_by_label("Access code").fill(settings.access_code.get_secret_value())
        page.get_by_role("button", name="Continue").click()
        page.get_by_role("button", name="Ali", exact=True).click()
        expect(page.get_by_role("heading", name="Hi Ali")).to_be_visible()
        expect(page.locator("aside")).to_contain_text("ORD-1024")
        shot(page, "2-welcome")

        print("Ali")
        assert re.search("delay|late", say(page, "Where is my order ORD-1024?"), re.I)
        assert "14" in say(page, "I bought a keyboard 20 days ago. Can I still return it?")
        reply = say(page, "ok what about my headphones when they come")
        shot(page, "3-chat")
        page.get_by_role("button", name="Not helpful").last.click()
        expect(page.get_by_role("button", name="Not helpful").last).to_have_attribute(
            "aria-pressed", "true"
        )

        print("Daniel")
        switch_to(page, "Daniel")
        reply = say(page, "My laptop arrived with a broken screen. I want a replacement!")
        ticket = re.search(r"TKT-\d+", reply).group(0)
        expect(page.locator("aside")).to_contain_text(ticket)
        shot(page, "4-escalated")

        print("Ahmed")
        switch_to(page, "Ahmed")
        reply = say(page, "Remove just the charger from ORD-1026")
        expect(page.get_by_role("group", name="Confirm change")).to_have_count(0)
        say(page, "Change the address on ORD-1026 to 5 New Road, Lakewood")
        shot(page, "5-confirm")
        page.get_by_role("button", name="Confirm new address").click()
        done = page.locator("article.assistant").last
        expect(done).to_contain_text("will now be sent to 5 New Road")
        say(page, "actually just cancel it")
        page.get_by_role("button", name="Confirm cancellation").click()
        expect(page.locator("article.assistant").last).to_contain_text("is cancelled")
        shot(page, "6-cancelled")
        page.get_by_role("button", name="New ticket").click()
        page.get_by_label("What do you need help with?").fill("I have a question about an invoice.")
        shot(page, "7-ticket-form")
        page.get_by_role("button", name="Create ticket").click()
        expect(page.locator("aside")).to_contain_text("question about an invoice")

        page.set_viewport_size({"width": 390, "height": 800})
        shot(page, "8-phone")
        page.get_by_role("button", name="Orders").click()
        shot(page, "9-phone-menu")
        width = page.evaluate("document.documentElement.scrollWidth")
        assert width <= 390, f"page scrolls sideways on a phone ({width}px)"

        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(URL + "#/admin")
        page.get_by_label("Password").fill(settings.admin_password.get_secret_value())
        page.get_by_role("button", name="Sign in").click()
        page.get_by_role("button", name=re.compile(ticket)).click()
        page.get_by_label(re.compile("^Reply to")).fill("Sorry about that. We're checking stock.")
        page.get_by_role("button", name="Send reply").click()
        expect(page.locator(".note.human")).to_contain_text("We're checking stock")
        expect(page.get_by_label(re.compile("^Reply to"))).to_have_value("")
        shot(page, "10-admin-ticket")
        page.get_by_role("button", name="Read the chat").click()
        page.locator(".detail details summary").first.click()
        shot(page, "11-admin-chat")
        browser.close()
    if problems:
        sys.exit("Problems: " + "; ".join(problems))
    print("Walkthrough passed.")


if __name__ == "__main__":
    main()
