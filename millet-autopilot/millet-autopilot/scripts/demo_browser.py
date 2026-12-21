"""Drives the real UI the way the grader will: add topic -> generate 2-3 channels -> approve -> schedule +10 min -> close browser."""
import sys
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", headless=True, args=["--no-sandbox"])
    pg = b.new_page(viewport={"width": 1280, "height": 900})
    pg.on("dialog", lambda d: d.accept())
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto(BASE)
    pg.wait_for_selector("nav button")
    # Channels: add a test subscriber, check connections
    pg.click("nav >> text=Channels")
    pg.wait_for_selector("text=Newsletter list")
    pg.fill("input[placeholder='test@example.com']", "founder.test@example.com")
    pg.click("button:has-text('Add')")
    pg.wait_for_timeout(600)
    for btn in pg.locator("button:has-text('Check connection')").all():
        btn.click(); pg.wait_for_timeout(500)
    pg.screenshot(path="shots/1_channels.png")
    # Create
    pg.click("nav >> text=Create")
    pg.wait_for_selector("text=New content")
    pg.fill("input[placeholder='…or type your own topic']", "Why we love ragi chips at the 4pm desk slump")
    pg.select_option("select >> nth=1", "Snack moments")
    pg.check("label:has-text('Email') input")           # telegram + linkedin + email
    pg.click("button:has-text('in 10 minutes')")
    pg.click("button:has-text('Generate')")
    pg.wait_for_selector("text=Drafts")
    pg.wait_for_timeout(800)
    pg.screenshot(path="shots/2_drafts.png", full_page=True)
    # approve every draft that is waiting
    for _ in range(5):
        btns = pg.locator("button:has-text('Approve & schedule')")
        if btns.count() == 0:
            break
        btns.first.click()
        pg.wait_for_timeout(900)
        pg.click("nav >> text=Create") if False else None
        # the Create view re-renders after approve; regenerate is not needed, go to Review instead
        break
    pg.click("nav >> text=Review")
    pg.wait_for_timeout(700)
    pg.screenshot(path="shots/3_review.png", full_page=True)
    while pg.locator("button:has-text('Approve & schedule')").count():
        pg.locator("button:has-text('Approve & schedule')").first.click()
        pg.wait_for_timeout(900)
    pg.click("nav >> text=This month")
    pg.wait_for_timeout(700)
    pg.screenshot(path="shots/4_month.png", full_page=True)
    print("JS errors:", errors)
    b.close()          # browser closed here: the worker must publish with nobody online
print("browser closed")
