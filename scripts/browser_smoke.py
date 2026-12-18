"""Optional desktop/mobile smoke test. Requires Playwright and Chromium."""

import os
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

from catalog_search.engine import Product
from catalog_search.server import Handler, Reader
from catalog_search.storage import Store


def main():
    with TemporaryDirectory() as d, sync_playwright() as playwright:
        store = Store(Path(d))
        old = store.build([Product("one", "Pine lantern", "outdoors")])
        handler = partial(Handler, reader=Reader(store))
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            host = f"http://127.0.0.1:{server.server_port}"
            opt = {"executable_path": os.environ["CHROMIUM"]} if "CHROMIUM" in os.environ else {}
            try:
                with playwright.chromium.launch(**opt) as browser:
                    for width, height in [(1365, 860), (390, 840)]:
                        with browser.new_page(viewport={"width": width, "height": height}) as page:
                            errors = []
                            page.on("pageerror", lambda error: errors.append(str(error)))
                            page.goto(host)
                            field = page.get_by_role("textbox", name="Search the catalog")
                            field.fill("lantern")
                            page.get_by_role("button", name="Search", exact=True).click()
                            expect(page.get_by_role("heading", name="Pine lantern")).to_be_visible()
                            expect(page.get_by_role("status")).to_contain_text(old.ref["id"][:8])
                            page.get_by_label("Category").select_option("outdoors")
                            expect(page.get_by_role("heading", name="Pine lantern")).to_be_visible()
                            page.get_by_text("Why this matched").click()
                            expect(page.get_by_text("matching documents", exact=False)).to_be_visible()
                            field.fill("lant")
                            page.get_by_role("button", name="lantern", exact=True).click()
                            expect(field).to_have_value("lantern")

                            new = store.apply(
                                [
                                    {
                                        "op": "upsert",
                                        "product": Product("one", "Pine charger", "outdoors").row(),
                                    }
                                ]
                            )
                            field.fill("charger")
                            field.press("Enter")
                            expect(page.get_by_role("heading", name="Pine charger")).to_be_visible()
                            expect(page.get_by_role("status")).to_contain_text(new.ref["id"][:8])
                            expect(page.get_by_role("heading", name="Pine lantern")).to_have_count(0)
                            field.fill("nomatches1234")
                            field.press("Enter")
                            expect(page.get_by_text("No matches.", exact=False)).to_be_visible()
                            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                            assert not errors, errors
                            print(
                                f"PASS {width}×{height}: search, atomic generation swap without restart, no-match state, no horizontal overflow."
                            )
                            old = store.apply(
                                [
                                    {
                                        "op": "upsert",
                                        "product": Product("one", "Pine lantern", "outdoors").row(),
                                    }
                                ]
                            )
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
