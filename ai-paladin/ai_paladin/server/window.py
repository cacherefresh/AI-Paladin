"""
Open the AI-Paladin setup window.

There is no GUI toolkit to rely on after `pip install`: Python's Tk is a
separate system package on Ubuntu (python3-tk), and installing it needs
sudo. So the window is a browser in app mode - Chrome, Chromium, Edge or
Brave started with --app=URL, which shows the page in a small window with
no tabs and no address bar. It uses its own profile folder, so it does not
touch the person's browser profile, extensions or sign-ins.

None of those browsers is required. Without one, the page opens in the
system's default browser as an ordinary tab (Firefox has no app mode),
through Python's `webbrowser`, which uses xdg-open and so follows whatever
the desktop has set, on any distribution.

Under WSL the Windows default browser is used, through `wslview` or
`explorer.exe`, and the address is http://localhost:PORT, which Windows
forwards into WSL. That forwarding is WSL's own (on by default in WSL 2);
if it is switched off, the page will not load and the terminal setup
(`ai-paladin setup --terminal`) is the way.

Without a screen at all (SSH, a server, CI) nothing is opened and the
caller falls back to the terminal.

The window only shows a page the router serves on 127.0.0.1. Everything it
can do goes through the router's API and its checks (api_guard, the
confirmation challenges, the off-grid and sovereign postures).

Never opened when AI_PALADIN_NO_WINDOW is set.
"""

import os
import shutil
import subprocess
import sys
import webbrowser

APP_BROWSERS = ("google-chrome", "google-chrome-stable", "chromium",
                "chromium-browser", "microsoft-edge", "microsoft-edge-stable",
                "brave-browser")
SIZE = (620, 760)


def disabled() -> bool:
    return os.environ.get("AI_PALADIN_NO_WINDOW", "").strip() not in ("", "0")


WSL_OPENERS = ("wslview", "explorer.exe")


def is_wsl(env=None, osrelease="/proc/sys/kernel/osrelease") -> bool:
    env = os.environ if env is None else env
    if env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP"):
        return True
    try:
        with open(osrelease, encoding="utf-8") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return False


def wsl_opener(which=shutil.which):
    """A program that hands a URL to Windows' default browser, or None."""
    for name in WSL_OPENERS:
        path = which(name)
        if path:
            return path
    return None


def has_screen(env=None, which=shutil.which) -> bool:
    env = os.environ if env is None else env
    if sys.platform.startswith("linux"):
        if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
            return True
        # WSL without WSLg has no Linux display, but Windows has a browser.
        return is_wsl(env) and bool(wsl_opener(which))
    return True


def setup_url(port: int, env=None) -> str:
    """Where the setup page is. Under WSL the Windows browser reaches the
    router by the name localhost, which WSL forwards."""
    host = "localhost" if is_wsl(env) else "127.0.0.1"
    return "http://%s:%d/setup" % (host, port)


def app_browser(which=shutil.which):
    for name in APP_BROWSERS:
        path = which(name)
        if path:
            return path
    return None


def profile_dir(env=None) -> str:
    """The window's own browser profile. Always in the user's state folder,
    never in the log folder (which --demo points into the repo)."""
    env = os.environ if env is None else env
    state = env.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state")
    return os.path.join(state, "ai-paladin", "window-profile")


def command(browser: str, url: str, profile: str) -> list:
    return [browser, "--app=" + url,
            "--window-size=%d,%d" % SIZE,
            "--user-data-dir=" + profile,
            "--no-first-run", "--no-default-browser-check",
            "--class=AI-Paladin"]


def open_window(url: str, which=shutil.which, popen=subprocess.Popen,
                fallback=webbrowser.open) -> str:
    """
    Open `url` as the setup window. Returns how: 'app', 'tab' or '' (not
    opened). Never raises.
    """
    if disabled() or not has_screen(which=which):
        return ""
    if is_wsl():
        opener = wsl_opener(which)
        if opener:
            try:
                popen([opener, url], stdin=subprocess.DEVNULL,
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                      start_new_session=True)
                return "tab"
            except OSError:
                pass
    browser = app_browser(which)
    if browser:
        try:
            profile = profile_dir()
            os.makedirs(profile, mode=0o700, exist_ok=True)
            popen(command(browser, url, profile),
                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                  stderr=subprocess.DEVNULL, start_new_session=True)
            return "app"
        except OSError:
            pass
    try:
        return "tab" if fallback(url) else ""
    except Exception:                       # webbrowser can raise many things
        return ""
