# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Render the brand images of the integration from assets/icon.svg.

Run with ``just brand``. Writes the icon and the logo, light and dark, at
1x and 2x into custom_components/net_billing/brand/. The logo is the icon
with the name set in Lato, which has to be installed.
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "custom_components" / "net_billing" / "brand"
ICON = (ROOT / "assets" / "icon.svg").read_text()

PAGE = """<!doctype html>
<html><body style="margin:0;background:transparent">
<div id="icon" style="display:inline-block;width:256px;height:256px">{icon}</div>
<div id="logo" style="display:inline-flex;align-items:center;gap:28px;padding:0;
  font:700 76px/1 Lato,sans-serif;letter-spacing:-1px;color:{color}">
  <div style="width:128px;height:128px">{icon}</div><span>Net Billing</span>
</div>
</body></html>"""


def main() -> None:
    BRAND.mkdir(exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("CHROMIUM") or None
        )
        for scale, suffix in ((1, ""), (2, "@2x")):
            page = browser.new_page(device_scale_factor=scale)
            for prefix, color in (("", "#1f2937"), ("dark_", "#f3f4f6")):
                page.set_content(PAGE.format(icon=ICON, color=color))
                page.locator("#logo").screenshot(
                    path=BRAND / f"{prefix}logo{suffix}.png", omit_background=True
                )
            page.locator("#icon").screenshot(
                path=BRAND / f"icon{suffix}.png", omit_background=True
            )
            page.close()
        browser.close()
    sys.stdout.write(f"written to {BRAND}\n")


if __name__ == "__main__":
    main()
