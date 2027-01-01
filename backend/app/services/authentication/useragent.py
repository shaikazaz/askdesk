"""Browser and OS names from a User-Agent header, for the Devices page and the new-login
email (SPEC A11, A12). A few ordered rules cover the browsers students use; anything else
is "Other". No IP or location is looked up, and the full header is not stored."""

import re

# Order matters: Edge, Opera and Samsung Internet also say "Chrome"; Chrome also says "Safari".
_BROWSERS: list[tuple[str, re.Pattern[str]]] = [
    ("Edge", re.compile(r"\bEdg(e|A|iOS)?/")),
    ("Opera", re.compile(r"\bOPR/|\bOpera\b")),
    ("Samsung Internet", re.compile(r"\bSamsungBrowser/")),
    ("Firefox", re.compile(r"\b(Firefox|FxiOS)/")),
    ("Chrome", re.compile(r"\b(Chrome|CriOS)/")),
    ("Safari", re.compile(r"\bVersion/[\d.]+.*\bSafari/")),
]
_OSES: list[tuple[str, re.Pattern[str]]] = [
    ("Android", re.compile(r"\bAndroid\b")),
    ("iPhone", re.compile(r"\biPhone\b")),
    ("iPad", re.compile(r"\biPad\b")),
    ("Windows", re.compile(r"\bWindows\b")),
    ("ChromeOS", re.compile(r"\bCrOS\b")),
    ("macOS", re.compile(r"\bMac OS X\b|\bMacintosh\b")),
    ("Linux", re.compile(r"\bLinux\b")),
]
MAX_HEADER = 512  # longer headers are cut before matching (cheap, and no regex blow-up)


def describe(user_agent: str | None) -> tuple[str, str]:
    """(browser, os), e.g. ("Chrome", "Windows"); unknown parts are "Other"."""
    ua = (user_agent or "")[:MAX_HEADER]
    browser = next((name for name, rx in _BROWSERS if rx.search(ua)), "Other browser")
    system = next((name for name, rx in _OSES if rx.search(ua)), "Other OS")
    return browser, system


def device_label(browser: str, system: str) -> str:
    return f"{browser} on {system}"
