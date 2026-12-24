"""Direct browser destinations for activities explicitly requested by the desktop user.

Programs come from the local catalog. Only a direct user command can supply
a home page or search query. Model output is never used as a URL or argument.
"""
import ctypes
from ctypes import wintypes
from pathlib import Path
import re
import subprocess
import sys
import time

import window_control as windows
import web_pages
from desk import RENDER_TYPES
from desktop_sequences import is_game_request
from orchestrator import GOOGLE_SEARCH, _request, public_google_query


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
NO_DEFAULT_BROWSER = "Relay couldn't match your default browser. Name Firefox, Chrome, Edge or Brave in the request."
SEARCH_UNVERIFIED = "The search was sent. Check the browser because Relay could not verify the results title."
INVALID_SITE = "Give me just the website domain, without a path, port or sign-in details. I use HTTPS."
BROWSER_CONFLICT = "Please name just one browser for the website."
BROWSER_MISSING = "I couldn't find that browser in Relay's installed browsers. Name another browser."
SITE_LAUNCH_FAILED = "I couldn't start the browser with that address. Check the browser installation."
SITE_UNVERIFIED = "I sent the address to the browser but couldn't confirm the page title. Check the new tab before trying again."
SITE_UNCLEAR = "I didn't open a site. Ask for one website in one browser without additional steps."
SUBMISSION_BLOCKED = "Live Desktop stopped before a possible submission. Check the window yourself."
SPOKEN_ERRORS = (NO_DEFAULT_BROWSER, SEARCH_UNVERIFIED, INVALID_SITE, BROWSER_MISSING, BROWSER_CONFLICT,
                 SITE_LAUNCH_FAILED, SITE_UNVERIFIED, SITE_UNCLEAR, SUBMISSION_BLOCKED)
_BROWSER_NAME = r"(?:(?:mozilla )?firefox|(?:google )?chrome|(?:microsoft )?edge|brave)"
_SITE_REQUEST = re.compile(
    rf"(?:(?:open|launch|start) (?:(?:a )?new tab in )?(?P<first>{_BROWSER_NAME})"
    r"(?:,? (?:and (?:then )?|then )?|,))?"
    r"(?P<verb>go to|navigate to|visit|open) (?P<address>\S+?)"
    rf"(?: (?:in|on|using) (?P<last>{_BROWSER_NAME}|(?:(?:my|the|a) )?(?:web )?browser))?[.?!]?",
    re.I | re.ASCII)
_BROWSER_TITLE = re.compile(r"\s+[-–—]\s+(?:Mozilla Firefox|Google Chrome|Microsoft Edge|Brave)$", re.I)
_BROWSER_WORD = re.compile(rf"\b{_BROWSER_NAME}\b",re.I | re.ASCII)
_LOCAL_SUFFIXES = RENDER_TYPES | {".exe", ".html", ".htm", ".zip", ".py", ".js", ".ini", ".cmd",
                                 ".bat", ".css", ".ps1", ".dll", ".lnk", ".svg", ".xml"}
_SITE_TOKEN = re.compile(r"\w\.+[^\W\d_]{2,}\b|://|\b(?:\d+\.){3}\d+\b|\blocalhost\b|"
                         r"\[[a-f0-9]*:[a-f0-9:]+\]|\b(?:javascript|data|file):",re.I)
# Independent vetoes for an erroneous positive classification. The domain itself
# is excluded from the check, so e.g. a site label isn't treated as an action.
_UNSAFE_VISIT = re.compile(
    r"""["“”`]|(?<!\w)['‘]|\b(?:if|unless|whether|instead|never|not|don't|didn't|couldn't|won't|"""
    r"avoid|without|stop|cancel|leave|pretend|imagine|example of|explain|instructions?|how|why|what if|"
    r"click|type|paste|press|enter|log ?in|sign ?in|download|submit|send|search|read|summari[sz]e|"
    r"opera|safari|vivaldi|tor|chromium|waterfox)\b",re.I)
_OTHER_BROWSER = re.compile(r"\b(?:use|using|through|via|in|with) +"
                            r"(?!(?:(?:a|the|my|your) )?(?:(?:new|default|web|fresh|current) )*"
                            r"(?:browser|tab|window|front|view)\b)\w+",re.I)
_REQUEST = re.compile(
    r"^(?:please\s+)?(?:open(?:ing)?|launch|start)\s+(?:(?:a\s+)?new tab (?:in|on|using)\s+)?"
    r"(?:(?:mozilla|google|microsoft)\s+)?(?P<browser>firefox|chrome|edge|brave)"
    r"(?:\s+in (?:a )?new tab)?[\s,]+(?:(?:and|then)\s+)*"
    r"(?:(?:go(?:ing)? to|visit|navigate to|open|search(?:ing)?)\s+)?"
    r"(?:https?://)?(?:www\.)?(?P<engine>google|bing|duckduckgo)(?:\.com)?/?"
    r"[\s,]+(?:(?:and|then)\s+)*(?:look(?:ing)? up|search(?:ing)?(?: for)?|find|for)\s+"
    r"(?P<query>.{1,240})$", re.I)


def _home_page(host):
    url = "https://" + host + "/"
    if not re.fullmatch(r"[a-z0-9.-]+", host) or not web_pages.allowed(url):
        raise ValueError(INVALID_SITE)
    return url


def parse_website(prompt):
    """Return a browser name (or Windows default) and one literal HTTPS host."""
    match = _SITE_REQUEST.fullmatch(_request(prompt))
    if not match:
        return None
    names = {name.lower().split()[-1] for name in (match["first"], match["last"]) if name}
    names.discard("browser")
    if len(names) > 1:
        raise ValueError(BROWSER_CONFLICT)
    address = match["address"]
    if not re.search(r"[.:/@\\]", address) and not address.startswith("-") and address.lower() != "localhost":
        return None  # An app name or a control in the active window.
    # "Open" can refer to a local file, even when a browser is the viewer.
    opening = match["verb"].lower() == "open"
    if opening and not address.lower().startswith(("https://", "www.")):
        if (re.match(r"^(?:[a-zA-Z]:[\\/]|[.]{0,2}[\\/])", address)
                or Path(address).suffix.lower() in _LOCAL_SUFFIXES):
            return None
    if not address.isascii():
        raise ValueError(INVALID_SITE)
    address = address.lower()
    host = address.removeprefix("https://").removesuffix("/")
    _home_page(host)
    if (opening and not (match["first"] or match["last"]) and not address.startswith(("www.", "https://"))
            and not host.endswith((".com", ".org", ".net", ".edu", ".gov"))):
        return None
    return next(iter(names), None), host


def _canonical(browser,host):
    return "Visit "+host+(" in "+browser.capitalize() if browser else "")


def plan_website(prompt,classify):
    """Return a literal home-page command, '' to abstain, or None for a different task.

    The classifier can only distinguish intent. Both arguments come exclusively
    from this user turn, independent of chat history, screenshots or model text.
    """
    if not _SITE_TOKEN.search(prompt) or _REQUEST.fullmatch(prompt.strip()) or GOOGLE_SEARCH.fullmatch(prompt.strip()):
        return None
    words=prompt.split()
    addresses=[(i,word[:-1] if word[-1] in ".,!?" else word)
               for i,word in enumerate(words) if _SITE_TOKEN.search(word)]
    if all(Path(word).suffix.lower() in _LOCAL_SUFFIXES and "://" not in word for _,word in addresses):
        return None
    if len(addresses)!=1:
        return ""
    i,address=addresses[0]
    direct=parse_website(prompt)
    if direct and prompt==_canonical(*direct):
        return prompt  # Already canonicalized by the conversation planner.
    intent=classify(prompt) if classify else None
    if intent is None and direct:
        return _canonical(*direct)  # Retain the original strict offline shortcut.
    if intent!="visit":
        return ""
    context=" ".join(words[:i]+words[i+1:]).replace("’","'")
    if not address.isascii():
        raise ValueError(INVALID_SITE)
    if not context or _UNSAFE_VISIT.search(context):
        return ""
    names={match[0].lower().split()[-1] for match in _BROWSER_WORD.finditer(context)}
    if len(names)>1:
        raise ValueError(BROWSER_CONFLICT)
    if not names and _OTHER_BROWSER.search(context):
        return ""  # Never substitute the default for an unrecognized named program.
    host=address.lower().removeprefix("https://").removesuffix("/")
    _home_page(host)
    return _canonical(next(iter(names),None),host)


def desktop_website(prompt,studio,model,cancelled,guard):
    """Called only inside an authorized entire-desktop task, before command splitting."""
    import task_planning
    command=plan_website(prompt,lambda text:task_planning.website(studio,model,text,cancelled))
    guard()
    if command=="":
        raise ValueError(SITE_UNCLEAR)
    return command


def parse_search(prompt):
    match = _REQUEST.fullmatch(prompt.strip()) or GOOGLE_SEARCH.fullmatch(prompt.strip())
    if not match:
        return None
    query = match["query"].strip().rstrip(".?!").strip('"“”').strip()
    if not query or not query.isprintable() or re.search(
            r"(?:\b(?:and|then)\s+|,\s*)(?:please\s+)?(?:open|click|go|switch|type|select|launch|visit|"
            r"send|email|share|submit|download|"
            r"enter|close|log|sign|paste|tell|summarize|report|describe|read|save|write|find|search|copy|"
            r"check|show|verify|press|scroll|compare|create|wait)\b",query,re.I):
        return None
    if match.re is GOOGLE_SEARCH:
        return (None, "google", query) if public_google_query(query) else None
    if match["engine"].lower() == "google" and not public_google_query(query):
        return None
    return match["browser"].lower(),match["engine"].lower(),query


def _default_browser_path():
    """Ask Windows for the HTTPS executable, never a command line or arguments."""
    if sys.platform != "win32":
        return ""
    try:
        query = ctypes.WinDLL("shlwapi").AssocQueryStringW
        query.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                          wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
        query.restype = ctypes.c_long
        path = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(path))
        # ASSOCF_IS_PROTOCOL, ASSOCSTR_EXECUTABLE. Only accept S_OK.
        if query(0x1000, 2, "https", "open", path, ctypes.byref(size)) == 0:
            return path.value
    except (AttributeError, OSError):
        pass
    return ""


def _new_tab(app, browser, engine=None, *, host=None):
    """Pass one checked HTTPS destination directly to the registered program."""
    windows.native()
    exe = Path(app.path)
    if not exe.is_absolute() or exe.name.casefold()!=_PROGRAMS[browser] or exe.resolve(strict=True)!=exe:
        raise ValueError("The browser's registered location changed.")
    args = [str(exe)]
    if browser == "firefox":
        args.append("-new-tab")
    args.append(_home_page(host) if host is not None else
                (_ENGINES[engine] if engine in _ENGINES else _GAMES[engine])[0])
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


def _browser(nav, browser):
    if browser is None:
        default = _default_browser_path().casefold()
        app = next((a for a in nav.apps if a.path and a.path.casefold() == default), None)
        exe = Path(app.path).name.casefold() if app else ""
        browser = next((name for name, program in _PROGRAMS.items() if program == exe), None)
        if not browser:
            raise ValueError(NO_DEFAULT_BROWSER)
    else:
        exe = _PROGRAMS[browser]
        app = next((a for a in nav.apps if Path(a.path).name.casefold()==exe),None)
        if not app:
            raise ValueError(BROWSER_MISSING)
    return browser, app, exe


def _site_title(title, host):
    """A relevant title is evidence of a tab change, never proof of the final URL."""
    page = _BROWSER_TITLE.sub("", title.strip()).casefold()
    if any(page.endswith(suffix.casefold()) for _, _, suffix in _ENGINES.values()):
        return False
    name = host.removeprefix("www.")
    labels = {name, host}
    if name in ("example.com", "example.org", "example.net"):
        labels.add("example domain")
    if name.count(".") == 1:
        labels.add(name.split(".")[0])
    parts = re.split(r"\s+[-–—|•]\s+|:\s+", page)
    return parts[0] in labels or parts[-1] in labels


def open_website(nav, prompt):
    parsed = parse_website(prompt)
    if not parsed:
        return None
    browser, host = parsed
    browser, app, exe = _browser(nav, browser)
    nav.guard()
    nav.stage("Opening a new tab in " + app.name)
    before = {w for w in windows.desktop_windows() if w.app.casefold() == exe}
    try:
        nav.commit(lambda: _new_tab(app, browser, host=host))
    except OSError:
        raise ValueError(SITE_LAUNCH_FAILED) from None
    nav.record("Sent the website address to " + app.name)
    selected = _wait_for_tab(nav, exe, before, lambda title: _site_title(title, host))
    nav.guard()
    if not selected:
        raise ValueError(SITE_UNVERIFIED)
    nav.selected = nav.task.choice.target = selected
    nav.record("Found a matching browser title")
    return f"I sent {host} to {app.name} and saw a matching page title."


def browser_search(nav, prompt):
    parsed = parse_search(prompt)
    if not parsed:
        named = _REQUEST.fullmatch(prompt.strip())
        if (GOOGLE_SEARCH.fullmatch(prompt.strip()) or
                named and named["engine"].lower() == "google" and not public_google_query(named["query"])):
            raise ValueError("Ask for one short public Google search without private details or other steps.")
        return None
    browser, engine, query = parsed
    browser, app, exe = _browser(nav, browser)
    nav.guard()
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
    raise ValueError(SEARCH_UNVERIFIED)
