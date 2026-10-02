"""Headed-browser login handoff (Phase 2).

Never takes passwords through chat. On a login wall on an allowlisted
site, the bot opens a visible browser window where the USER logs in
themselves, then says "done". Only the cookie profile is kept, under
browser_profiles/<site>/ (git-ignored). Only the URL + outcome is logged.
"""

import json
import logging
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import config

logger = logging.getLogger(__name__)

SITE_ALLOWLIST = ("studocu.com", "scribd.com", "vtucircle.com")

VERIFY_SELECTORS = {
    "studocu.com": ['a[href*="download"]', '[data-testid="download-button"]'],
    "scribd.com": ['button[aria-label*="Download"]', 'a[href*="download"]'],
    "vtucircle.com": ['a[href$=".pdf"]', "a.download"],
}

PENDING_FILE = config.BASE_DIR / "browser_profiles" / "pending_login.json"


def site_of(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def allowed(url: str) -> bool:
    host = site_of(url)
    return any(host == s or host.endswith("." + s) for s in SITE_ALLOWLIST)


def _profile_dir(site: str) -> Path:
    d = config.BASE_DIR / "browser_profiles" / site
    d.mkdir(parents=True, exist_ok=True)
    return d


def request_login(url: str) -> dict:
    """Open a headed browser for the user to log in themselves."""
    if not allowed(url):
        return {
            "status": "unsupported_site",
            "message": (
                "That site is not in my browser allowlist "
                f"({', '.join(SITE_ALLOWLIST)}). Paste a direct PDF link "
                "or upload the file instead."
            ),
        }
    site = site_of(url)
    browser = shutil.which("google-chrome") or shutil.which("chromium") or "chromium"
    try:
        subprocess.Popen(
            [browser, f"--user-data-dir={_profile_dir(site)}", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        return {"status": "error", "message": f"Could not open browser: {exc}."}
    PENDING_FILE.parent.mkdir(parents=True, exist_ok=True)
    PENDING_FILE.write_text(json.dumps({"site": site, "url": url}))
    logger.info("[browser] login handoff opened for %s", url)
    return {
        "status": "login_opened",
        "site": site,
        "message": (
            f"I opened a browser window on {site} — log in there yourself "
            "and say 'done' when finished. I never see your password; "
            "only the login session is kept for your downloads."
        ),
    }


def confirm_login() -> dict:
    """Verify a completed handoff by checking for a download affordance."""
    if not PENDING_FILE.exists():
        return {
            "status": "no_pending",
            "message": "There is no pending login. Send me a download link first.",
        }
    pending = json.loads(PENDING_FILE.read_text())
    site, url = pending["site"], pending["url"]
    selectors = VERIFY_SELECTORS.get(site, ['a[href$=".pdf"]'])
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(_profile_dir(site)),
                headless=True,
                args=["--no-sandbox"],
            )
            page = ctx.new_page()
            page.goto(url, timeout=45000)
            found = any(page.query_selector(sel) is not None for sel in selectors)
            ctx.close()
    except Exception as exc:
        logger.info("[browser] verify %s outcome=error", url)
        return {
            "status": "verify_error",
            "message": f"Could not verify the login: {exc}. Say 'done' to retry.",
        }
    logger.info("[browser] verify %s outcome=%s", url, "ok" if found else "no_button")
    if not found:
        return {
            "status": "not_verified",
            "message": (
                "I checked the page but found no download button — the login "
                "may not have completed, or the file is premium-only. "
                "Finish logging in and say 'done', or paste a direct PDF link."
            ),
        }
    PENDING_FILE.unlink()
    return {
        "status": "verified",
        "site": site,
        "url": url,
        "message": (
            "Login verified — I can see the download button. "
            "Tell me which file to download and I will fetch it."
        ),
    }
