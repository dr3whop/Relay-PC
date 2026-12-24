"""Direct browser destinations for activities explicitly requested by the desktop user.

Programs and destinations come from local catalogs. Only user-authored text
can supply a search query. Model output is never used as a URL or argument.
"""
from pathlib import Path
import re
import subprocess
import time

import window_control as windows
from desktop_sequences import is_game_request


_ENGINES = {
    "google": ("https://www.google.com/", "Google", " - Google Search"),
    "bing": ("https://www.bing.com/", "Bing", " - Search"),
    "duckduckgo": ("https://duckduckgo.com/", "DuckDuckGo", " at DuckDuckGo"),
}
_PUZZLES = "https://www.chiark.greenend.org.uk/~sgtatham/puzzles/js/"
_GAMES = {
    "2048": ("https://play2048.co/", "4 by 4 game board with numbered tiles"),
    "Solo": (_PUZZLES+"solo.html", "Sudoku board with given numbers and empty squares"),
    "Mines": (_PUZZLES+"mines.html", "Mines puzzle with a grid of clickable squares"),
}
_GAME_NAME = re.compile(r"\b(" + "|".join(map(re.escape, _GAMES)) + r")\b", re.I | re.ASCII)
_PROGRAMS = {"firefox":"firefox.exe","chrome":"chrome.exe","edge":"msedge.exe","brave":"brave.exe"}
_BROWSER_TITLE = re.compile(r"\s+[-–—]\s+(?:Mozilla Firefox|Google Chrome|Microsoft Edge|Brave)$", re.I)
_REQUEST = re.compile(
    r"^(?:please\s+)?(?:open(?:ing)?|launch|start)\s+(?:(?:a\s+)?new tab (?:in|on|using)\s+)?"
    r"(?:(?:mozilla|google|microsoft)\s+)?(?P<browser>firefox|chrome|edge|brave)"
    r"(?:\s+in (?:a )?new tab)?[\s,]+(?:(?:and|then)\s+)*"
    r"(?:(?:go(?:ing)? to|visit|navigate to|open|search(?:ing)?)\s+)?"
    r"(?:https?://)?(?:www\.)?(?P<engine>google|bing|duckduckgo)(?:\.com)?/?"
    r"[\s,]+(?:(?:and|then)\s+)*(?:look(?:ing)? up|search(?:ing)?(?: for)?|find|for)\s+"
    r"(?P<query>.{1,240})$", re.I)


def parse_search(prompt):
    match = _REQUEST.fullmatch(prompt.strip())
    if not match:
        return None
    query = match["query"].strip().rstrip(".").strip('"“”').strip()
    if not query or not query.isprintable() or re.search(
            r"\b(?:and|then)\s+(?:open|click|go|switch|type|select|launch|visit|send|submit|download|"
            r"enter|close|log|sign|paste|tell|summarize|report|describe|read|save|write|find|search|copy|"
            r"check|show|verify|press|scroll|compare|create|wait)\b",query,re.I):
        return None
    return match["browser"].lower(),match["engine"].lower(),query


def _new_tab(app, browser, engine):
    """Use only the registered browser and a fixed HTTPS home page."""
    windows.native()
    exe = Path(app.path)
    if not exe.is_absolute() or exe.name.casefold()!=_PROGRAMS[browser] or exe.resolve(strict=True)!=exe:
        raise ValueError("The browser's registered location changed.")
    args = [str(exe)]
    if browser == "firefox":
        args.append("-new-tab")
    args.append((_ENGINES[engine] if engine in _ENGINES else _GAMES[engine])[0])
    subprocess.Popen(args, cwd=exe.parent, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)


def _title_matches(title, expected):
    page = _BROWSER_TITLE.sub("", title.strip())
    return " ".join(page.casefold().split()) == " ".join(expected.casefold().split())


def _wait_for_tab(nav, exe, before, matches_title):
    """A browser can load the new tab in a different, background window."""
    def opened(target):
        return (target and target.app.casefold()==exe and target not in before
                and matches_title(target.title))

    end = time.monotonic()+18
    while time.monotonic()<end:
        nav.guard()
        current = windows.current_target()
        if opened(current):
            return current
        fresh = [w for w in windows.desktop_windows() if opened(w)]
        if len(fresh)==1:
            candidate = fresh[0]
            selected = windows.activate(candidate,nav.guard,nav.commit)
            nav.guard()
            if not candidate.matches(selected) or not opened(selected):
                raise ValueError("The new browser tab changed while switching windows.")
            return selected
        time.sleep(.2)
    return None


def game_options(selected, part):
    """Offer direct board links only when the user delegated a choice of game."""
    if (selected and selected.app.casefold() in _PROGRAMS.values()
            and is_game_request(part)):
        return {name:description for name,(_,description) in _GAMES.items()}
    return {}


def game_plan(options, goals):
    """Keep a delegated game choice on a known board even if planning was vague."""
    match = _GAME_NAME.search(" ".join(goals))
    name = match[1].title() if match else next(iter(options))
    return [f"Open {name}", "Verify the " + options[name]]


def open_game(nav, part, goals):
    options = game_options(nav.selected,part)
    if not options:
        return None
    # The planner can choose among fixed destinations. Ignore arbitrary URL text.
    match = _GAME_NAME.search(" ".join(goals))
    if not match:
        return None
    name = match[1].title()
    exe = nav.selected.app.casefold()
    browser = next(b for b,p in _PROGRAMS.items() if p==exe)
    app = next((a for a in nav.apps if Path(a.path).name.casefold()==exe),None)
    if not app:
        return None
    def game_title(title):
        page = _BROWSER_TITLE.sub("",title.strip())
        return bool(re.match(re.escape(name)+r"(?:$|\s*•\s*Play\b|, from Simon Tatham\b)",page,re.I))

    nav.guard()
    before = set(windows.desktop_windows())
    # Focus may have moved while the planner was choosing a game. Reuse the
    # same live window if it already shows the chosen game.
    existing = next((w for w in before if nav.selected.matches(w) and game_title(w.title)),None)
    if existing:
        current = windows.activate(existing,nav.guard,nav.commit)
        nav.guard()
        if not existing.matches(current) or not game_title(current.title):
            raise ValueError("The game tab changed while switching windows.")
        nav.selected = nav.task.choice.target = current
        nav.record(f"Found {name} in {app.name}")
        return name
    nav.stage(f"Opening {name} in {app.name}")
    nav.commit(lambda:_new_tab(app,browser,name))
    nav.record(f"Requested {name} in a new {app.name} tab")
    selected = _wait_for_tab(nav,exe,before,game_title)
    if not selected:
        raise ValueError(f"Could not confirm the new {name} tab. Check {app.name} before trying again.")
    nav.selected = nav.task.choice.target = selected
    nav.record(f"Opened {name} in {app.name}")
    # The title often appears before the board. The caller must also
    # inspect a fresh frame before reporting a playable game.
    for _ in range(6):
        nav.guard()
        time.sleep(.2)
    return name


def _search(nav, selected, query):
    """Use the search engine's focused search box on its newly opened home page."""
    from noca_win.inputs import WindowsInput
    device = WindowsInput()
    api = windows.native()
    def submit(action, focus=None):
        batch = windows.records(device, action, None)
        windows.verify(api, selected)
        control = windows.focused_control(api, selected.handle)
        if (api.active_root_handle()!=selected.handle or api.focus_root_handle()!=selected.handle
                or not control or (focus and control!=focus) or not batch or None in batch):
            raise ValueError("The browser lost focus. The search was not sent.")
        if any(api._user32.GetAsyncKeyState(k) & 0x8000 for k in (1,2,4,16,17,18,27,91,92)):
            raise ValueError("A mouse button or modifier is down. The search was not sent.")
        if device.submit_batch(batch)!=len(batch):
            raise ValueError("Search input was interrupted. Check the browser before retrying.")
        return control
    # Firefox can process a shortcut after the text in the same input batch.
    # Send only the user's query and re-check the target before submitting it.
    focus = nav.commit(lambda: submit(dict(action="type", text=query)))
    time.sleep(.4)
    nav.guard()
    nav.commit(lambda: submit(dict(action="key", key="enter"), focus))


def browser_search(nav, prompt):
    parsed = parse_search(prompt)
    if not parsed:
        return None
    browser, engine, query = parsed
    exe = _PROGRAMS[browser]
    app = next((a for a in nav.apps if Path(a.path).name.casefold()==exe),None)
    if not app:
        return None
    home, landing, suffix = _ENGINES[engine]
    nav.stage(f"Opening {home} in a new {app.name} tab")
    before = {w for w in windows.desktop_windows() if w.app.casefold()==exe}
    nav.commit(lambda:_new_tab(app,browser,engine))
    nav.record("Requested a new tab in " + app.name)
    selected = _wait_for_tab(nav,exe,before,lambda title: _title_matches(title,landing))
    if not selected:
        raise ValueError("The search home page did not come to the front. Check the new browser tab.")
    nav.record("Opened " + home)
    nav.stage("Searching " + landing)
    time.sleep(1)
    nav.guard()
    _search(nav, selected, query)
    nav.record("Submitted the search in " + app.name)
    end = time.monotonic()+20
    while time.monotonic()<end:
        nav.guard()
        result = windows.current_target()
        if result and not selected.matches(result):
            raise ValueError("The search was sent, but the browser lost focus before verification.")
        if result and _title_matches(result.title, query + suffix):
            nav.task.choice.target = result
            nav.record("Verified the search results title")
            return f"Opened a new {app.name} tab and searched {landing} for “{query}”."
        time.sleep(.2)
    raise ValueError("The search was sent. Check the browser because Relay could not verify the results title.")
