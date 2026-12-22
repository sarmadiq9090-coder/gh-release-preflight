"""Check responsive offline reports using an actual Chromium browser in CI."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright
import gh_release_preflight as preflight
from gh_release_report import render_report
from tests.test_preflight import FakeAPI, run


def main():
    report = preflight.inspect("example/project", FakeAPI([run(conclusion="failure")]),
                               required_workflows=("Build",))
    with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
        path = Path(temp) / "report.html"
        path.write_text(render_report(report), encoding="utf-8")
        browser = playwright.chromium.launch()
        try:
            for width, height, theme in ((390, 844, "light"), (1366, 900, "dark")):
                page = browser.new_page(viewport={"width": width, "height": height}, color_scheme=theme)
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(path.resolve().as_uri())
                assert page.locator("h1").inner_text() == "Release readiness"
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert page.locator("article").first.locator(".status").inner_text() == "FAIL"
                page.locator("summary").first.click()
                assert page.locator("details").first.get_attribute("open") is not None
                assert not errors, errors
                page.close()
                print(f"{width}x{height} {theme}: responsive report passed")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
