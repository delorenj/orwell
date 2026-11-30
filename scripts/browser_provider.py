"""Lazy browser adapter: legacy native behavior, explicitly confined rehearsal provider."""
import os


def _provider():
    mode = os.environ.get("ORWELL_BROWSER_PROVIDER", "native")
    if mode == "fixture":
        from fixture_browser import provider
        return provider
    if mode != "native":
        raise RuntimeError("Unknown Orwell browser provider")
    # Do not import auth in fixture mode: it reads dotenv/vault at import time.
    import auth
    from camoufox.async_api import AsyncCamoufox as native_browser

    class Native:
        browser = staticmethod(native_browser)
        log_in = staticmethod(auth.log_in)
        navigate_to_timesheet = staticmethod(auth.navigate_to_timesheet)

    return Native


def AsyncCamoufox(**kwargs):
    return _provider().browser(**kwargs)


async def log_in(page):
    await _provider().log_in(page)


async def navigate_to_timesheet(page):
    await _provider().navigate_to_timesheet(page)
