"""Run the iPhone layout matrix against an isolated Relay or a running PC copy."""
import argparse
from getpass import getpass
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import wave
from zipfile import ZipFile
import time
from urllib import error, request
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SIZES = [(320, 640), (375, 667), (375, 812), (390, 844), (402, 874), (440, 956)]
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
          "AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1")
OPENER = request.build_opener(request.ProxyHandler({}))
AUDIT = """() => {
  const seen=new WeakMap(), violations=new Set();
  const canvas=document.createElement('canvas').getContext('2d',{willReadFrequently:true});
  const colors=new Map();
  function rgba(color){
    if(colors.has(color))return colors.get(color);
    canvas.clearRect(0,0,1,1); canvas.fillStyle=color;
    canvas.fillRect(0,0,1,1);
    const [r,g,b,a]=canvas.getImageData(0,0,1,1).data;
    const result=[r,g,b,a/255];
    colors.set(color,result);
    return result;
  }
  function mix(front,back){
    return front.slice(0,3).map((c,i)=>c*front[3]+back[i]*(1-front[3])).concat(1);
  }
  function background(el){
    if(!el)return [255,255,255,1];
    if(!seen.has(el)){
      const color=rgba(getComputedStyle(el).backgroundColor);
      seen.set(el,color[3]===1?color:mix(color,background(el.parentElement)));
    }
    return seen.get(el);
  }
  const luminance=rgb=>rgb.slice(0,3).map(c=>c/255).map(c=>c<=.04045?c/12.92:
    ((c+.055)/1.055)**2.4).reduce((sum,c,i)=>sum+c*[.2126,.7152,.0722][i],0);
  const dialog=document.querySelector('dialog[open]');
  const root=dialog||document.body;
  const width=document.documentElement.clientWidth;
  let checked=0, minimum=Infinity;
  const viewport={right:width,bottom:window.visualViewport.height};
  for(const el of root.querySelectorAll('*')){
    if(el instanceof SVGElement||el.closest('.sr-only,[aria-hidden=true]'))continue;
    let concealed=false;
    for(let parent=el.parentElement;parent;parent=parent.parentElement){
      if(parent.matches('details:not([open])')&&!parent.querySelector(':scope > summary')?.contains(el)){
        concealed=true;break;
      }
    }
    if(concealed)continue;
    const style=getComputedStyle(el),rect=el.getBoundingClientRect();
    if(!rect.width||!rect.height||style.visibility==='hidden'||style.opacity==='0')continue;
    if(matchMedia('(max-width:640px), (pointer:coarse)').matches&&
       el.matches('input,textarea,select')&&parseFloat(style.fontSize)<16)
      violations.add(el.id+' input '+style.fontSize);
    if(el.matches('#shell,#mainView,#page,#box,#composerGrid,dialog,.listrow,.card,.stack,fieldset')&&
       el.clientWidth>0&&el.scrollWidth-el.clientWidth>2)
      violations.add((el.id||el.className)+' overflow '+(el.scrollWidth-el.clientWidth));
    if(el.closest('button:disabled,[aria-disabled=true]')||
       !Array.from(el.childNodes).some(n=>n.nodeType===Node.TEXT_NODE&&n.data.trim())&&
       !el.matches('input:not([type=checkbox],[type=radio]),textarea,select'))continue;
    if(rect.right<=0||rect.left>=viewport.right||rect.top>=viewport.bottom||rect.bottom<=0)continue;
    const bg=background(el);
    const ink=el.matches('input:placeholder-shown,textarea:placeholder-shown')?
      getComputedStyle(el,'::placeholder').color:style.color;
    const a=luminance(mix(rgba(ink),bg)),b=luminance(bg);
    const ratio=(Math.max(a,b)+.05)/(Math.min(a,b)+.05);
    minimum=Math.min(minimum,ratio);checked++;
    if(ratio<4.5)violations.add((el.id||el.className||el.tagName)+' '+el.textContent.trim().slice(0,33)+' '+ratio.toFixed(2));
  }
  if(document.documentElement.scrollWidth>width)violations.add('document width');
  return {checked,minimum:Number.isFinite(minimum)?minimum:null,violations:[...violations]};
}"""


def api(base, headers, route, data=None):
    req = request.Request(base+"/api/"+route, data=json.dumps(data or {}).encode(), headers=headers)
    try:
        with OPENER.open(req, timeout=15) as result:
            return json.load(result)
    except error.HTTPError as exc:
        raise RuntimeError(f"{route}: {exc.code} {json.load(exc).get('error')}") from None


@contextmanager
def target(options):
    if options.installed:
        if not sys.stdin.isatty():
            raise ValueError("Run the installed audit from an interactive console.")
        pin = getpass("PC unlock code from the Relay tray: ").strip()
        if len(pin) != 10 or not pin.isascii() or not pin.isdecimal():
            raise ValueError("Enter the ten-digit PC unlock code.")
        yield options.url.rstrip("/"), pin, None
        return
    import relay
    import uvicorn
    from model import ORA


    with tempfile.TemporaryDirectory(prefix="relay-webkit-") as folder, socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        relay.PORT = listener.getsockname()[1]
        relay.LOCAL = f"http://127.0.0.1:{relay.PORT}"
        core = relay.Relay(folder)
        core.persist("model", ORA)
        server = uvicorn.Server(uvicorn.Config(relay.make_app(core), access_log=False, log_level="warning"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic()+12
            while not server.started and worker.is_alive() and time.monotonic()<deadline:
                time.sleep(.03)
            assert server.started, "The isolated Relay HTTP listener failed to start."
            yield relay.LOCAL, core.pin, core
        finally:
            server.should_exit = True
            worker.join(15)
            core.close()


@contextmanager
def paired_proxy(base, paired):
    """Simulate Serve at the HTTP boundary, including streaming response bodies."""
    upstream = urlsplit(base)
    forwarded = {key:paired[key] for key in ("Origin","Tailscale-User-Login","X-Forwarded-For")}

    class Serve(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def forward(self):
            headers = {key:value for key,value in self.headers.items()
                       if key.lower() not in ("host","connection","origin")}
            headers.update(forwarded)
            length = int(self.headers.get("Content-Length",0))
            body = self.rfile.read(length) if length else None
            connection = HTTPConnection(upstream.hostname,upstream.port,timeout=12)
            try:
                connection.request(self.command,self.path,body,headers)
                with connection.getresponse() as response:
                    self.send_response(response.status)
                    for key,value in response.getheaders():
                        if key.lower() not in ("transfer-encoding","connection"):
                            self.send_header(key,value)
                    self.end_headers()
                    while chunk := response.read1(32768):
                        self.wfile.write(chunk)
                        self.wfile.flush()
            except (ConnectionError, TimeoutError):
                pass
            finally:
                connection.close()

        do_GET = do_POST = forward

    with ThreadingHTTPServer(("127.0.0.1",0),Serve) as server:
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            yield f"http://localhost:{server.server_port}"
        finally:
            server.shutdown()
            thread.join(5)


def click(page, selector):
    page.locator(selector).filter(visible=True).first.click()


def wait_js(page, expression):
    end = time.monotonic()+4
    while time.monotonic()<end:
        if page.evaluate(expression):
            return
        page.wait_for_timeout(25)
    raise AssertionError(expression)


def shell_geometry(page, *, mobile):
    return page.evaluate("""phone => {
        const nav=document.querySelector('#primaryViews');
        const composer=document.querySelector('.today-composer #prompt');
        const parent=nav.parentElement.id;
        const dock=nav.getBoundingClientRect();
        const targets=[...nav.querySelectorAll('button')].map(button=>button.getBoundingClientRect());
        const settings=document.querySelector('[data-shell-view=settings]').getBoundingClientRect();
        return {parent, bottom:Math.round(dock.bottom), count:targets.length,
          minTarget:Math.min(...targets.map(rect=>Math.min(rect.width,rect.height))),
          gaps:targets.slice(1).map((rect,index)=>Math.round(rect.left-targets[index].right)),
          settings:settings.width>=40&&settings.height>=40,
          composer:!!composer&&composer.getBoundingClientRect().width>=240,
          overflow:document.documentElement.scrollWidth>document.documentElement.clientWidth};
    }""",mobile)


def audit_mobile_keyboard(page,width,height):
    prompt=page.locator(".today-composer #prompt")
    draft="Preserve this draft when the keyboard opens."
    prompt.fill(draft)
    page.evaluate("""() => {
      Object.defineProperty(window.visualViewport,'height',{value:innerHeight-220,configurable:true});
      window.visualViewport.dispatchEvent(new Event('resize'));
    }""")
    try:
        page.locator("#primaryViews").wait_for(state="hidden")
        assert prompt.is_visible() and prompt.input_value()==draft
        assert page.evaluate("document.documentElement.clientWidth") == width
    finally:
        page.evaluate("""() => {
          delete window.visualViewport.height;
          window.visualViewport.dispatchEvent(new Event('resize'));
        }""")
        page.locator("#primaryViews").wait_for(state="visible")
    page.set_viewport_size({"width":height,"height":width})
    try:
        assert prompt.is_visible() and prompt.input_value()==draft
    finally:
        page.set_viewport_size({"width":width,"height":height})
    prompt.fill("")


def layout(page, width, height, owner, scheme, *, evidence_expected=False):
    measurements = []
    def sample(name):
        report = page.evaluate(AUDIT)
        assert report["checked"], name
        measurements.append((name, report))
    page.locator("#shell").wait_for()
    assert page.evaluate("document.documentElement.dataset.relayTheme") == ("paper" if scheme=="light" else "midnight")
    assert page.evaluate("innerWidth") == width
    click(page, '#primaryViews [data-do="today"]')
    page.get_by_role("heading",name="Today",exact=True).wait_for()
    page.get_by_text("Loading Today…",exact=True).wait_for(state="hidden")
    shell = shell_geometry(page, mobile=True)
    assert shell["parent"]=="mainView" and shell["count"]==3 and shell["composer"], shell
    assert page.locator('#primaryViews button[aria-current="page"]').get_attribute("data-shell-view")=="today"
    assert page.locator("#primaryViews button.active").count()==0
    assert shell["minTarget"]>=44 and shell["settings"] and min(shell["gaps"])>=8, shell
    assert height-18<=shell["bottom"]<=height and not shell["overflow"], shell
    if width==402 and not owner and scheme=="dark":
        audit_mobile_keyboard(page,width,height)
    sample("Today")
    click(page, '#primaryViews [data-do="new"]')
    sample("Chat")
    if not owner:
        assert not page.get_by_text("See my screen & guide me",exact=True).is_visible()
        assert page.get_by_role("button",name="Check the weather").is_visible()
    if page.locator("#quickDeck").is_visible():
        click(page, "#quickDeck summary")
        sample("Quick actions")
        click(page, "#quickDeck summary")
    click(page, "#composerToolsToggle")
    assert page.locator('[data-do="takePhoto"]').is_visible()
    assert page.locator("#cameraPick").get_attribute("capture") == "environment"
    sample("Composer tray")
    prompt = page.locator("#prompt")
    prompt.fill("This is hard to see")
    assert prompt.evaluate("""el => el.scrollHeight === el.clientHeight &&
        Math.abs(el.clientHeight - parseFloat(getComputedStyle(el).lineHeight) - 20)<1""")
    field_width = prompt.bounding_box()["width"]
    assert field_width>=page.locator("#box").bounding_box()["width"]-12 and field_width>=.82*width, field_width
    prompt.fill("Line 1\nLine 2\nLine 3\nLine 4\nLine 5\nLine 6")
    assert 118 <= prompt.bounding_box()["height"] <= 121
    assert prompt.evaluate("el => el.scrollHeight > el.clientHeight && getComputedStyle(el).overflowY==='auto'")
    prompt.fill("")
    assert prompt.get_attribute("placeholder") == "Ask Relay..."
    click(page, "#composerToolsToggle")
    dock = page.locator("#box").bounding_box()
    assert 80 <= dock["height"] <= 98, dock
    controls = [page.locator("#"+key) for key in
                ("composerToolsToggle","composerMinimize","mic","send")]
    control_boxes = [item.bounding_box() for item in controls if item.is_visible()]
    assert all(min(rect["width"],rect["height"])>=40 for rect in control_boxes), control_boxes
    assert all(a["x"]+a["width"]+7.5<=b["x"] for a,b in zip(control_boxes,control_boxes[1:]))
    assert all(rect["y"]>=prompt.bounding_box()["y"]+prompt.bounding_box()["height"] for rect in control_boxes)
    assert page.locator("#page").bounding_box()["height"]/height>=.68
    click(page, "#composerMinimize")
    assert not prompt.is_visible()
    click(page, "#composerMinimize")
    # Desktop WebKit doesn't expose device-level Safari insets. Inject
    # representative CSS geometry and a visualViewport resize independently.
    page.evaluate("""() => {
      const style=document.documentElement.style;
      for(const [side,size] of [['top',47],['right',8],['bottom',34],['left',8]])
        style.setProperty('--edge-'+side,size+'px');
      Object.defineProperty(window.visualViewport,'height',{configurable:true,value:500});
      window.visualViewport.dispatchEvent(new Event('resize'));
    }""")
    wait_js(page, "document.documentElement.style.getPropertyValue('--relay-visible-height')==='500px'")
    shell = page.locator("#shell").bounding_box()
    assert shell["height"] == 500 and prompt.bounding_box()["y"] >= 47
    page.evaluate("""() => {
      for(const side of ['top','right','bottom','left'])
        document.documentElement.style.removeProperty('--edge-'+side);
      delete window.visualViewport.height;
      window.visualViewport.dispatchEvent(new Event('resize'));
    }""")
    wait_js(page, "document.documentElement.style.getPropertyValue('--relay-visible-height')!=='500px'")
    click(page, "#workspaceStatus")
    sample("Activity")
    click(page, '#dialog [data-do="memory"]')
    if evidence_expected:
        assert_visible_evidence(page)
    if not owner:
        assert page.locator("#evidenceLearningPanel").count() == 0
        assert not page.get_by_role("heading",name="Evidence checks",exact=True).is_visible()
    sample("Memory")
    click(page, '[data-shell-view="files"]')
    sample("Workspace")
    if owner:
        for action,label in (("library","Library"),("recurrences","Schedules")):
            page.evaluate("commandPalette()")
            click(page, '#dialog [data-id="'+action+'"]')
            sample(label)
    click(page, '[data-shell-view="settings"]')
    sample("Settings")
    if page.locator("#dialog").is_visible():
        click(page, '#dialog [data-do="close"]')
    page.evaluate("commandPalette()")
    page.locator("#commandSearch").wait_for()
    sample("Command palette")
    if not owner:
        assert page.locator('#dialog [data-id="seeScreen"],#dialog [data-id="library"],#dialog [data-id="recurrences"]').count()==0
    click(page, '#dialog [data-do="close"]')
    page.evaluate("document.querySelector('#foot [data-do=diagnose]').click()")
    page.get_by_text("Logical CPUs" if owner else "This paired browser is connected to Relay.", exact=True).wait_for()
    sample("PC status" if owner else "Connection status")
    click(page, '#dialog [data-do="close"]')
    page.evaluate("notify('Mobile audit toast')")
    sample("Toast")
    return measurements,dock["height"]


def exercise_connections(page, *, manage=False):
    from unittest.mock import Mock, patch
    import connections

    click(page, '[data-shell-view="chat"]')
    prompt = page.locator("#prompt")
    draft = "Keep this unfinished draft"
    prompt.fill(draft)
    click(page, '[data-shell-view="settings"]')
    click(page, '[data-do="deviceConnections"]')
    click(page, '[data-device-action="try"]')
    page.locator("#dialog").wait_for(state="hidden")
    assert prompt.input_value()==draft

    prompt.fill("")
    click(page, '[data-shell-view="settings"]')
    click(page, '[data-do="deviceConnections"]')
    click(page, '[data-device-action="try"]')
    wait_js(page, "document.querySelector('#prompt').value==='Show my device connection status.'")
    prompt.fill("")

    click(page, '[data-shell-view="settings"]')
    click(page, '[data-do="deviceConnections"]')
    panel = page.locator("#deviceConnections")
    panel.get_by_text("Bambu Lab P1S / X1 / A1",exact=True).wait_for()
    if not manage:
        panel.get_by_text("Manage credentials on PC",exact=True).wait_for()
        assert panel.get_by_role("button",name="Connect",exact=True).count()==0
        assert not page.evaluate(AUDIT)["violations"]
        click(page, '#dialog [data-do="close"]')
        return
    printer=connections.DEVICE_PROVIDERS["bambu"]
    with patch.dict(printer, discovery_probe=lambda:[{"label":"Test printer","values":{"ip":"192.168.1.44"}}],
                    test_connection=Mock(return_value={"Printer":"IDLE","Nozzle °C":22})):
        card=panel.locator('[data-provider="bambu"]')
        card.get_by_role("button",name="Connect",exact=True).click()
        panel.get_by_role("button",name="Test printer",exact=True).click()
        assert panel.get_by_label("Printer IP").input_value()=="192.168.1.44"
        panel.get_by_label("LAN access code").fill("12349265")
        panel.get_by_label("Serial number").fill("SYNTHETIC")
        panel.get_by_role("button",name="Show",exact=True).first.click()
        assert panel.get_by_label("LAN access code").get_attribute("type")=="text"
        assert not page.evaluate(AUDIT)["violations"]
        panel.get_by_role("button",name="Test connection",exact=True).click()
        panel.get_by_text("Connection verified.",exact=True).wait_for()
        assert panel.get_by_text("IDLE",exact=True).is_visible()
        assert panel.locator("input").count()==0
        panel.get_by_role("button",name="Save connection",exact=True).click()
        card.get_by_text("Connected",exact=True).wait_for()
        assert "12349265" not in panel.inner_html()
        card.get_by_role("button",name="Disconnect",exact=True).click()
        panel.get_by_role("button",name="Disconnect",exact=True).click()
        card.get_by_text("Needs setup",exact=True).wait_for()
    click(page, '#dialog [data-do="close"]')


def exercise_reflexes(page, core, *, owner):
    with core.lock:
        saved = core.pref("event_reflexes")
        core.reflexes.emit("Home device changed", "sensor.private_fixture reported a new state.",
                          "A watched home device reported a change.", "Run scene.fixture")
    try:
        page.evaluate("refresh(true)")
        click(page, "#workspaceStatus")
        panel = page.locator("#activityReflexes")
        panel.get_by_text("Home device changed", exact=True).wait_for()
        assert not page.evaluate(AUDIT)["violations"]
        if owner:
            assert panel.get_by_role("button", name="Approve", exact=True).count() == 1
            click(page, '#dialog [data-do="close"]')
            click(page, '#workspaceStatus')
            click(page, '#dialog [data-do="recurrences"]')
            click(page, '#page [data-do="reflexSettings"]')
            form = page.locator("#reflexForm")
            form.get_by_label("Home Assistant entity").fill("sensor.fixture")
            form.get_by_label("Scene after a home state change").fill("scene.fixture")
            with page.expect_response(lambda r:r.url.endswith("/api/event_reflexes") and r.ok):
                form.get_by_role("button", name="Save watches", exact=True).click()
            assert json.loads(core.pref("event_reflexes"))["home_scene"] == "scene.fixture"
            page.locator("#dialog").wait_for(state="hidden")
        else:
            assert panel.get_by_role("button").count() == 0
            assert "sensor.private_fixture" not in panel.inner_html()
            assert "scene.fixture" not in panel.inner_html()
            click(page, '#dialog [data-do="close"]')
    finally:
        with core.lock:
            core.persist("event_reflexes", saved)
            core.reflexes.reset()


def exercise_quick_share(pc_page, core, paired_actor):
    import project_spaces

    with core.lock:
        project = project_spaces._create(core, "Audit Quick Share")
    pc_page.evaluate("quickShareSettings()")
    panel = pc_page.locator("#shareSettings")
    panel.get_by_label("Paired browser").select_option(paired_actor)
    panel.get_by_label("Destination").select_option(project)
    panel.get_by_role("button", name="Allow this destination").click()
    panel.get_by_text("Destination allowed.").wait_for()
    assert not pc_page.evaluate(AUDIT)["violations"]
    click(pc_page, '#dialog [data-do="close"]')
    return project


def exercise_paired_share(page, core, project):
    click(page, "#quickDeck summary")
    click(page, "#mobileQuickShare")
    panel = page.locator("#shareForm")
    destinations=panel.get_by_label("Send to").locator("option")
    destinations.filter(has_text="Audit Quick Share").wait_for(state="attached")
    assert destinations.all_text_contents() == ["Audit Quick Share"]
    panel.get_by_label("Link").fill("https://example.org/quick-share")
    panel.get_by_role("button", name="Send to PC").click()
    panel.get_by_text("Saved Shared link.txt.").wait_for()
    assert not page.evaluate(AUDIT)["violations"]
    import space_files

    assert space_files.read(core, project, "Shared link.txt") == b"https://example.org/quick-share\n"
    click(page, '#dialog [data-do="close"]')
    click(page, "#quickDeck summary")


def exercise_3d_preview(page, base, auth):
    page.set_default_timeout(5000)
    from tests.test_visual_3d_studio import sample_3mf

    headers = auth | {"Content-Type": "application/octet-stream"}
    req = request.Request(base+"/api/upload?name=Preview%20plate.3mf", data=sample_3mf(), headers=headers)
    with OPENER.open(req, timeout=12) as response:
        assert response.status == 200
        filename = json.load(response)["name"]
    page.evaluate("refresh(true)")
    page.evaluate("navigate('files')")
    fixture = page.locator("#page .listrow").filter(has_text=filename)
    fixture.get_by_role("button",name="Inspect 3D").click()
    canvas = page.locator("#meshCanvas")
    canvas.wait_for()
    page.get_by_text("Fits the 256 mm P1S build volume.").wait_for()
    page.get_by_text("use the external spool for 95A TPU.", exact=False).wait_for()
    assert canvas.bounding_box()["width"] <= page.viewport_size["width"]
    canvas.evaluate("(c) => new Promise(resolve => requestAnimationFrame(() => resolve()))")
    rendered = canvas.evaluate("(c) => c.toDataURL()")
    canvas.press("ArrowRight")
    page.wait_for_function("(initial) => document.querySelector('#meshCanvas').toDataURL() !== initial", arg=rendered)
    page.get_by_label("View",exact=True).select_option("wire")
    page.locator("#meshSlot0").select_option("external")
    assert "use the external spool" not in page.locator("#meshWarnings").text_content()
    assert not page.evaluate(AUDIT)["violations"]
    click(page, '#dialog [data-do="close"]')


def exercise_spotlight_handoff(page, core, base):
    from noca_win.tray import Drafts
    from tests.test_spotlight_bar import jpeg

    core.tray_drafts = Drafts()
    key = core.tray_drafts.add("Review the captured fixture", jpeg())
    page.goto("about:blank")
    page.goto(base+"/#trayDraft="+key)
    page.locator("#shell").wait_for()
    wait_js(page, "() => document.getElementById('prompt').value === 'Review the captured fixture'&&files.includes('Spotlight-window.jpg')")
    assert "trayDraft" not in page.url
    assert not core.one("SELECT 1 FROM jobs WHERE prompt=?", "Review the captured fixture")
    core.tray_drafts = None


def exercise_watch_plan(page, core, headers, base):
    filename=core.upload("Watched fixture.txt",b"original fixture","owner")
    job=api(base,headers,"submit",{"mode":"chat","prompt":"Tell me when "+filename+" changes."})
    context=core.job(job["id"])["context"]
    context.update(toolResult="watch_draft",chatUtility={"tool":"watch_draft",
                   "arguments":{"event":"file_changed","target":filename,"repeat":False}})
    core.update(job["id"],state="done",answer="Watch draft",context=json.dumps(context))
    page.evaluate("(topic) => navigate('chat',topic)",job["topic"])
    page.get_by_role("button",name="Review watch").click()
    assert not core.one("SELECT 1 FROM recurrences WHERE json_extract(spec,'$.watch.source')=?",job["id"])
    page.get_by_label("Expires after days").fill("2")
    page.get_by_role("button",name="Enable watch").click()
    page.get_by_text("Watch enabled. Manage it in Schedules.",exact=True).wait_for()
    assert core.one("SELECT 1 FROM recurrences WHERE json_extract(spec,'$.watch.source')=?",job["id"])
    assert not page.evaluate(AUDIT)["violations"]
    click(page,'#dialog [data-do="close"]')
    print("Chat watch preview and explicit PC confirmation passed.",flush=True)


def exercise_goal_report(page, core, base, headers, filename):
    headers = dict(headers, **{"Content-Type": "application/octet-stream"})
    upload = request.Request(base+"/api/upload?name="+filename, headers=headers,
                             data=b"Part,Planned_g,Used_g\nTray,20,24\nHandle,40,39\n")
    with OPENER.open(upload, timeout=10) as response:
        name = json.load(response)["name"]
    page.evaluate("refresh(true)")
    click(page, '#primaryViews [data-do="today"]')
    page.get_by_role("button", name="Start print-log report").click()
    page.get_by_label("Workspace print log").select_option(name)
    with page.expect_response(lambda r: r.url.endswith("/api/goal-report") and r.ok) as result:
        page.get_by_role("button", name="Start report", exact=True).click()
    jid = result.value.json()["id"]
    assert core.job(jid)["state"] == "queued"
    assert core.process_one()
    assert core.job(jid)["state"] == "done"
    page.reload()
    click(page, '#primaryViews [data-do="today"]')
    page.get_by_text("3 of 3 steps verified · Done",exact=True).wait_for()
    assert not page.evaluate(AUDIT)["violations"]
    page.get_by_role("button",name="Print-log report",exact=True).click()
    page.get_by_text("Used 63 g minus planned 60 g equals 3 g.",exact=False).wait_for()
    assert len(core.many("SELECT id FROM report_goals WHERE id=?",jid)) == 1
    print("Verified print-log report reopened from Today without resubmission.",flush=True)


def assert_visible_evidence(page):
    panel = page.locator("#evidenceLearningPanel")
    page.wait_for_function("""() => {
        const node = document.getElementById('evidenceLearningPanel');
        const legacy = document.querySelectorAll('#learningPanel');
        if (!node || legacy.length !== 1 || node.closest('#learningPanel, .learning-card')) return false;
        const heading = Array.from(node.querySelectorAll('h1,h2,h3')).find(el => el.textContent.trim() === 'Evidence checks');
        return heading && heading.getBoundingClientRect().height > 0
            && getComputedStyle(heading).visibility === 'visible'
            && getComputedStyle(node).display !== 'none'
            && getComputedStyle(legacy[0]).display === 'none'
            && legacy[0].getClientRects().length === 0;
    }""", timeout=7000)
    return panel


def exercise_evidence_cards(page, core, base, headers):
    import evidence_learning
    import learning

    actor=core.auth("desktop",headers["Authorization"].removeprefix("Bearer "))
    for digit in ("1","2"):
        job=api(base,headers,"submit",{"mode":"chat","prompt":"Compare independent fixture findings "+digit})
        core.update(job["id"],answer="A single fixture citation [1].",state="done")
        with core.lock:
            state=learning._state(core,actor,"owner",0)
            evidence_learning.record(core,core.job(job["id"]),state,"citations","unresolved","unresolved",digit*64)
    with core.lock:
        core.evidence_pending["owner"]=(actor["id"],0)
    learning.idle(core)
    click(page,"#workspaceStatus")
    click(page,'#dialog [data-do="memory"]')
    panel = assert_visible_evidence(page)
    panel.get_by_text("Citation guidance · Active",exact=True).wait_for(state="visible")
    assert not page.evaluate(AUDIT)["violations"]
    panel.get_by_role("button",name="Undo citation guidance",exact=True).click()
    panel.get_by_role("button",name="Undo citation guidance",exact=True).click()
    panel.get_by_text("Citation guidance · Undone",exact=True).wait_for(state="visible")
    print("Evidence card showed holdout results and undid citation guidance.",flush=True)


def exercise_personal_identity(page, core, base, headers):
    page.evaluate("navigate('today')")
    page.get_by_role("button",name="Personalize",exact=True).click()
    page.get_by_label("Assistant name").fill("Aurora")
    page.get_by_role("button",name="Move Upcoming up").click()
    page.get_by_role("button",name="Save personalization").click()
    page.get_by_text("Personalization saved.",exact=True).wait_for(state="visible")
    click(page,'#dialog [data-do="close"]')
    page.locator(".today-grid").get_by_role("heading",name="Upcoming",exact=True).wait_for(state="visible")
    assert page.locator(".today-grid h2").first.inner_text()=="Upcoming"
    assert page.get_by_text("Aurora",exact=True).is_visible()
    page.evaluate("navigate('new')")
    page.locator("#prompt").fill("Keep this draft while changing appearance.")
    pending=api(base,headers,"submit",{"mode":"chat","prompt":"Synthetic running appearance check"})
    core.update(pending["id"],state="running")
    try:
        page.evaluate("settings()")
        click(page,'#dialog [data-do="settingsSimple"]')
        click(page,"#appearancePanel summary")
        theme=page.locator('#appearancePanel select[name="theme"]')
        theme.select_option("paper")
        wait_js(page,"document.documentElement.dataset.relayTheme==='paper'")
        assert page.locator("#prompt").input_value()=="Keep this draft while changing appearance."
        assert core.job(pending["id"])["state"]=="running"
        theme.select_option("midnight")
        click(page,'#dialog [data-do="close"]')
    finally:
        with core.lock:
            core.cancel_task(pending["id"])
        api(base,headers,"remove_topic",{"topic":pending["topic"]})
    print("Personalization reordered Today and preserved the draft during a theme change.",flush=True)


def exercise_paired_appearance(page,base,owner,device):
    api(base,owner,"personal-identity",{"op":"share","id":device,"theme":"paper","accent":"ocean"})
    try:
        page.reload()
        page.get_by_role("heading",name="Today",exact=True).wait_for(state="visible")
        page.get_by_text("Aurora",exact=True).wait_for(state="visible")
        assert page.locator(".today-grid h2").first.inner_text()=="Upcoming"
        wait_js(page,"document.documentElement.dataset.relayTheme==='paper' && document.documentElement.dataset.relayAccent==='ocean'")
        assert page.get_by_role("button",name="Personalize",exact=True).count()==0
    finally:
        api(base,owner,"personal-identity",{"op":"unshare","id":device})
    page.reload()
    page.get_by_role("heading",name="Today",exact=True).wait_for(state="visible")
    wait_js(page,"!document.documentElement.dataset.relayAccent")
    assert page.get_by_text("Aurora",exact=True).count()==0
    print("Paired WebKit applied and then cleared the separately shared appearance.",flush=True)


def exercise_performance_lab(page, core, base, headers):
    from tests.test_performance_lab import receipt

    page.evaluate("settings()")
    click(page,'#dialog [data-do="settingsSimple"]')
    click(page,'#dialog [data-do="performanceLab"]')
    region=page.locator("#performanceLabPanel")
    region.get_by_text("No completed measurement.",exact=True).wait_for(state="visible")
    core.performance_lab.save("complete","routes",receipt())
    region.get_by_role("button",name="Refresh",exact=True).click()
    region.get_by_text("28 of 28",exact=True).wait_for(state="visible")
    region.get_by_text("8 of 8",exact=True).wait_for(state="visible")
    assert "Unavailable" in region.inner_text()
    assert not page.evaluate(AUDIT)["violations"]
    click(page,'#dialog [data-do="close"]')
    print("Performance Lab distinguished no data, measured quality and unavailable counters.",flush=True)


def exercise_paired_performance(page,base,owner,device):
    api(base,owner,"performance-lab",{"op":"share","id":device})
    try:
        page.reload()
        click(page,"#workspaceStatus")
        click(page,'#dialog [data-do="performanceLab"]')
        panel=page.locator("#performanceLabPanel")
        panel.get_by_text("28 of 28",exact=True).wait_for(state="visible")
        assert panel.get_by_role("button",name="Run benchmark").count()==0
        assert not page.evaluate(AUDIT)["violations"]
    finally:
        api(base,owner,"performance-lab",{"op":"unshare","id":device})
    page.reload()
    page.locator("#shell").wait_for()
    click(page,"#workspaceStatus")
    assert page.locator('#dialog [data-do="performanceLab"]').count()==0
    click(page,'#dialog [data-do="close"]')
    print("Paired Performance Lab summary appeared only with its separate read-only grant.",flush=True)


def exercise_integration_desktop(page,core,base,headers):
    from tests.test_integration_conformance import fixture

    page.evaluate("openDeviceConnections()")
    click(page,'#deviceConnections [data-device-action="integration-studio"]')
    panel=page.locator("#integrationStudioPanel")
    panel.get_by_role("button",name="Add provider",exact=True).click()
    panel.get_by_role("button",name="Preview manifest",exact=True).click()
    panel.get_by_role("heading",name="Review Temperature fixture").wait_for()
    assert panel.get_by_text("read_temperature · read",exact=True).is_visible()
    panel.get_by_role("button",name="Save draft",exact=True).click()
    panel.get_by_role("spinbutton",name="Local port").wait_for()
    with fixture(lambda *_:{"celsius":22.4}) as port:
        panel.get_by_role("spinbutton",name="Local port").fill(str(port))
        panel.get_by_role("button",name="Save setup",exact=True).click()
        panel.get_by_text("Setup saved.",exact=False).wait_for()
        panel.get_by_role("button",name="Test",exact=True).click()
        panel.get_by_text("1 reviewed operation checks passed.",exact=True).wait_for()
    panel.get_by_role("button",name="Enable",exact=True).click()
    panel.get_by_text("Provider enabled.",exact=True).wait_for()
    assert any(name.startswith("mcp_studio.temperature.") for name in core.mcp.catalog())
    assert not page.evaluate(AUDIT)["violations"]
    panel.get_by_role("button",name="Disable",exact=True).click()
    panel.get_by_text("Disabled",exact=True).wait_for()
    assert not any(name.startswith("mcp_studio.temperature.") for name in core.mcp.catalog())
    click(page,'#dialog [data-do="close"]')
    print("Integration Studio displayed the exact manifest, passed a local canary and revoked its enabled catalog entry.",flush=True)


def exercise_integration_paired(page,base,owner,device):
    from integration_manifest import template
    from tests.test_integration_conformance import fixture

    def request(op,**fields):
        return api(base,owner,"integration-studio",{"op":op,**fields})

    raw=json.dumps(template("temperature"))
    preview=request("preview",raw=raw)
    draft=request("save",raw=raw,digest=preview["digest"],revision=None)
    with fixture(lambda *_:{"celsius":23.6}) as port:
        setup=request("setup",id=draft["id"],revision=draft["revision"],settings={"port":port})
        assert request("test",id=setup["id"],revision=setup["revision"])["status"]=="ready"
    enabled=request("state",id=setup["id"],revision=setup["revision"],enabled=True)
    fields={"id":enabled["id"],"revision":enabled["revision"]}
    request("share",**fields,device=device,enabled=True)
    try:
        page.evaluate("openDeviceConnections()")
        click(page,'#deviceConnections [data-device-action="integration-studio"]')
        panel=page.locator("#integrationStudioPanel")
        panel.get_by_role("heading",name="Temperature fixture",exact=True).wait_for()
        assert panel.get_by_text("Ready",exact=True).is_visible()
        assert panel.get_by_role("button",name="Setup",exact=True).count()==0
        assert panel.get_by_role("button",name="Test",exact=True).count()==0
        assert panel.get_by_role("button",name="Edit manifest",exact=True).count()==0
        assert not page.evaluate(AUDIT)["violations"]
        click(page,'#dialog [data-do="close"]')
    finally:
        request("share",**fields,device=device,enabled=False)
    page.evaluate("openDeviceConnections()")
    click(page,'#deviceConnections [data-device-action="integration-studio"]')
    page.get_by_text("No integration status is shared with this browser.",exact=True).wait_for()
    click(page,'#dialog [data-do="close"]')
    print("Paired Integration Studio exposed only a shared status and removed it after revocation.",flush=True)


def seed_report_skill(core,base,owner,name="Print totals"):
    source=core.desk.store("skill-example.csv",b"Part,Planned_g,Used_g\nStand,20,24\nClip,40,39\n")
    job=api(base,owner,"goal-report",{"name":source,"requestId":"c"*31+"a"})
    assert core.process_one()
    assert core.job(job["id"])["state"]=="done"
    result=api(base,owner,"skill-catalog",{"op":"capture","job":job["id"],"name":name,
        "description":"Read any supplied print log and verify consumed and planned grams."})
    fields={"id":result["id"],"revision":1}
    api(base,owner,"skill-catalog",{"op":"validate",**fields})
    api(base,owner,"skill-catalog",{"op":"state","enabled":True,**fields})
    return fields


def exercise_skills_desktop(page,core,base,owner):
    who=core.auth("desktop",owner["Authorization"].removeprefix("Bearer "))
    row=core.one("SELECT id FROM report_goals WHERE actor=? ORDER BY rowid DESC",who["id"])
    page.evaluate("(tid)=>navigate('chat',tid)",row["id"])
    page.get_by_role("button",name="Save as skill",exact=True).click()
    panel=page.locator("#relaySkillsPanel")
    panel.get_by_label("Skill name",exact=True).fill("Audit print verification")
    panel.get_by_role("textbox",name="Purpose",exact=True).fill("Check filament totals from a verified report.")
    panel.get_by_role("button",name="Save draft",exact=True).click()
    panel.get_by_role("heading",name="Audit print verification",exact=True).wait_for()
    assert panel.get_by_role("button",name="Run",exact=True).count()==0
    panel.get_by_role("button",name="Dry trial",exact=True).click()
    panel.get_by_text("checked its report totals",exact=False).wait_for()
    panel.get_by_role("button",name="Enable",exact=True).click()
    panel.get_by_role("button",name="Run",exact=True).wait_for()
    assert not page.evaluate(AUDIT)["violations"]
    panel.get_by_role("button",name="Disable",exact=True).click()
    panel.get_by_role("button",name="Run",exact=True).wait_for(state="hidden")
    click(page,'#dialog [data-do="close"]')
    print("Teach Relay saved a visible receipt-derived draft, passed its trial and disabled the enabled revision.",flush=True)


def exercise_skills_paired(page,core,base,owner,device):
    fields=seed_report_skill(core,base,owner)
    api(base,owner,"skill-catalog",{"op":"share","device":device,"enabled":True,**fields})
    try:
        click(page,"#workspaceStatus")
        click(page,'#dialog [data-do="skills"]')
        panel=page.locator("#relaySkillsPanel")
        panel.get_by_role("heading",name="Print totals",exact=True).wait_for(state="visible")
        assert panel.get_by_role("button",name="Edit description",exact=True).count()==0
        panel.get_by_role("button",name="Run",exact=True).click()
        form=panel.get_by_label("Workspace print log")
        assert not form.get_by_role("option",name="skill-example.csv").count()
        assert not page.evaluate(AUDIT)["violations"]
        click(page,'#dialog [data-do="close"]')
    finally:
        api(base,owner,"skill-catalog",{"op":"share","device":device,"enabled":False,**fields})
    click(page,"#workspaceStatus")
    click(page,'#dialog [data-do="skills"]')
    page.get_by_text("No enabled skills are shared with this browser.").wait_for(state="visible")
    click(page,'#dialog [data-do="close"]')
    print("Paired WebKit showed the shared skill and only the phone's files, then hid it after revocation.",flush=True)


def exercise_creative_studio(page,core,base,headers,paired=False):
    from unittest import mock
    from PIL import Image

    click(page,"#workspaceStatus")
    click(page,'#dialog [data-do="creativeStudio"]')
    panel=page.locator("#creativeStudioPanel")
    panel.get_by_label("Preset").select_option("wan-photo" if paired else "stock-image")
    if paired:
        png=BytesIO()
        Image.new("RGB",(32,24),"#263a55").save(png,"PNG")
        with page.expect_response(lambda response:"/api/upload?" in response.url and response.ok) as photo:
            panel.get_by_label("Upload a new photo").set_input_files(
                {"name":"audit-paper-boat.png","mimeType":"image/png","buffer":png.getvalue()})
        filename=photo.value.json()["name"]
        panel.get_by_text("Photo ready.",exact=True).wait_for(state="visible")
        assert panel.get_by_label("Photo from Workspace").input_value()==filename
    else:
        filename=None
    panel.get_by_role("textbox",name="Scene or storyboard").fill("A small paper boat beside a tiled pool")
    assert panel.get_by_role("button",name="Queue render").is_disabled()
    panel.get_by_text("I have permission to use the supplied material.").click()
    with mock.patch("creative_presets._preflight",return_value={"state":"ready","message":"Stock fixture ready."}):
        panel.get_by_role("button",name="Review render").click()
        panel.get_by_text("Stock fixture ready.",exact=True).wait_for()
    assert not page.evaluate(AUDIT)["violations"]
    with page.expect_response(lambda r:r.url.endswith("/api/creative-studio") and r.ok) as queued:
        panel.get_by_role("button",name="Queue render").click()
    jid=queued.value.json()["id"]
    row=core.job(jid)
    assert row["state"]=="queued" and row["origin"]==("paired" if paired else "desktop")
    assert row["files"]==([filename] if filename else [])
    assert row["context"]["creativeRender"]["seconds"]==(5 if paired else None)
    panel.get_by_role("button",name="Stop",exact=True).click()
    panel.get_by_text("cancelled",exact=False).first.wait_for(state="visible")
    panel.get_by_label("Preset").select_option("sound-effects")
    panel.get_by_text("No reviewed sound-effects worker",exact=False).wait_for()
    assert not panel.get_by_role("button",name="Queue render").is_visible()
    click(page,'#dialog [data-do="close"]')
    print("Creative Studio reviewed a scoped "+("paired photo" if paired else "desktop still")+" and stopped its queued job.",flush=True)


def seed_vault_entry(core, base, owner):
    name = core.desk.store("audit-vault-fixture.txt", b"Service interval: 37 days.")
    source = api(base,owner,"library",{"op":"index","name":name})
    entry = api(base,owner,"knowledge-vault",{"op":"save","subject":"Audit service interval",
        "value":"<img src=audit> 37 days","kind":"fact","status":"confirmed","id":None,"revision":None,
        "source":source["id"],"passage":1})
    return entry["id"]


def exercise_vault_desktop(page,core,base,owner):
    entry=seed_vault_entry(core,base,owner)
    page.evaluate("navigate('library')")
    panel=page.locator("#knowledgeVaultPanel")
    panel.get_by_text("What Relay knows",exact=True).click()
    panel.get_by_text("Audit service interval",exact=True).wait_for(state="visible")
    assert panel.get_by_text("<img src=audit> 37 days",exact=True).is_visible()
    assert panel.locator("img").count()==0
    assert not page.evaluate(AUDIT)["violations"]
    panel.get_by_role("button",name="Open source passage",exact=True).click()
    dialog=page.locator("#dialog")
    dialog.get_by_text("Service interval: 37 days.",exact=True).wait_for(state="visible")
    click(page,'#dialog [data-do="close"]')
    panel.get_by_role("button",name="Edit entry",exact=True).click()
    panel.get_by_role("textbox",name="Entry",exact=True).fill("38 days observed")
    panel.get_by_role("button",name="Save entry",exact=True).click()
    panel.get_by_text("38 days observed",exact=True).wait_for(state="visible")
    page.once("dialog",lambda confirmation:confirmation.accept())
    panel.get_by_role("button",name="Remove entry",exact=True).click()
    panel.get_by_text("Audit service interval",exact=True).wait_for(state="hidden")
    assert not core.one("SELECT id FROM vault_facts WHERE id=?",entry)
    print("Knowledge Vault showed a verified citation, escaped the entry and saved and removed a correction.",flush=True)


def exercise_vault_paired(page,core,base,owner,device):
    entry=seed_vault_entry(core,base,owner)
    page.evaluate("navigate('memory')")
    panel=page.locator("#pairedVaultPanel")
    panel.get_by_text("Shared project knowledge",exact=True).click()
    panel.get_by_text("No project knowledge is shared with this phone.").wait_for()
    api(base,owner,"knowledge-vault",{"op":"share","device":device,"enabled":True})
    try:
        panel.get_by_role("button",name="Refresh shared knowledge").click()
        panel.get_by_text("Audit service interval",exact=True).wait_for(state="visible")
        assert panel.get_by_role("button",name="Edit entry").count()==0
        assert not page.evaluate(AUDIT)["violations"]
        panel.get_by_role("button",name="Open source passage").click()
        page.locator("#dialog").get_by_text("Service interval: 37 days.",exact=True).wait_for()
        assert not page.evaluate(AUDIT)["violations"]
    finally:
        api(base,owner,"knowledge-vault",{"op":"share","device":device,"enabled":False})
    panel.get_by_text("Audit service interval",exact=True).wait_for(state="hidden",timeout=9000)
    assert not page.locator("#dialog").is_visible()
    api(base,owner,"knowledge-vault",{"op":"remove","id":entry,"revision":1})
    print("Paired Knowledge Vault opened the scoped citation and closed it when sharing was revoked.",flush=True)


def exercise_recovery_center(page, *, paired):
    click(page, '[data-shell-view="settings"]')
    button = page.locator("#dialog").get_by_role("button", name="Recovery", exact=True)
    if not paired and not button.first.is_visible():
        page.locator("#dialog").get_by_role("button", name="Simple", exact=True).click()
    page.locator("#dialog").get_by_role("button", name="Recovery", exact=True).filter(visible=True).click()
    panel = page.locator("#recoveryContent")
    if paired:
        panel.get_by_text("Relay on your PC is responding.", exact=False).wait_for(state="visible")
        assert panel.get_by_role("button", name="Create backup").count() == 0
    else:
        panel.get_by_role("button", name="Create backup").click()
        panel.get_by_text("Close the listener and copy", exact=False).wait_for(state="visible")
        assert panel.get_by_role("button", name="Confirm reviewed action").is_visible()
    assert not page.evaluate(AUDIT)["violations"]
    page.keyboard.press("Escape")
    print("Recovery panel visibility and device boundary passed.", flush=True)


def exercise_paired_talk_permission(page, core):
    from unittest import mock

    with mock.patch("relay.SPEECH_MODEL",mock.Mock(is_file=lambda:True)):
        page.add_init_script("""(() => {
          // Windows headless WebKit lacks native media capture and Web Audio.
          // Exercise the denial UI with a feature-present browser fixture.
          window.AudioContext ??= class {
            audioWorklet={addModule:async()=>{}};
            resume(){return Promise.resolve();}
            close(){return Promise.resolve();}
          };
          window.AudioWorkletNode ??= class {};
          const getUserMedia=async()=>{
            window.fixtureMicRequested=true;
            throw new DOMException('Fixture denied microphone','NotAllowedError');
          };
          if(navigator.mediaDevices)Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:getUserMedia});
          else Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia}});
        })()""")
        page.reload()
        page.locator("#shell").wait_for()
        click(page,"#workspaceStatus")
        talk = page.locator('#dialog [data-do="talk"]')
        talk.wait_for(state="visible")
        assert page.evaluate("!window.fixtureMicRequested")
        talk.click()
        wait_js(page,"window.fixtureMicRequested===true")
        page.get_by_text("Could not start voice controls.",exact=False).wait_for(state="visible")
        assert not page.locator("#talkWidget").is_visible()
        assert not core.voice_turns.sessions
    print("Paired WebKit requested the microphone only on Start Talk and handled denial.",flush=True)


def audio_fixture():
    data = BytesIO()
    with wave.open(data,"wb") as wav:
        wav.setparams((1,2,16000,0,"NONE",""))
        wav.writeframes(bytes(160000))
    return data.getvalue()


def exercise_phone(page, base, paired, core):
    from PIL import Image

    click(page, '[data-shell-view="chat"]')
    click(page, "#composerToolsToggle")
    jpg = BytesIO()
    Image.new("RGB",(24,24),"#243f32").save(jpg,"JPEG")
    with page.expect_file_chooser() as chooser:
        click(page, '[data-do="takePhoto"]')
    with page.expect_response(lambda res: "/api/upload?" in res.url and res.ok):
        chooser.value.set_files({"name":"audit-photo.jpg","mimeType":"image/jpeg","buffer":jpg.getvalue()})
    wait_js(page,"!isUploading")
    click(page, '[data-shell-view="files"]')
    sheet = Path(__file__).resolve().parents[1]/"docs/samples/print-log.xlsx"
    mesh = BytesIO()
    with ZipFile(mesh,"w") as archive:
        archive.writestr("3D/3dmodel.model",'<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"/>')
    expected = {
        "audit-part.stl": b"solid audit\nendsolid audit\n",
        "audit-plate.3mf": mesh.getvalue(),
        "audit-book.xlsx": sheet.read_bytes(),
        "audit-paper.pdf": b"%PDF-1.4\n%%EOF\n",
    }
    page.locator("#pick").set_input_files([
        {"name":name,"mimeType":"application/octet-stream","buffer":contents}
        for name,contents in expected.items()
    ])
    for name,contents in expected.items():
        target = '#page button[data-do="download"][data-id="'+name+'"]'
        button = page.locator(target)
        button.wait_for()
        box = button.bounding_box()
        assert min(box["width"],box["height"])>=40
        request_data = json.dumps({"name":name}).encode()
        req = request.Request(base+"/api/download",data=request_data,headers=paired)
        with OPENER.open(req,timeout=12) as download:
            assert download.read()==contents
    assert page.locator('#page [data-do="deleteMedia"]').count()==0

    # The Windows runner cannot exercise device playback. Force the
    # blocked Web Audio path and verify the real response and explicit control.
    if core:
        from unittest.mock import patch
        job = api(base,paired,"submit",{"prompt":"Mobile saved-answer audio fixture"})
        core.update(job["id"],state="done",answer="A brief sample reply for mobile playback.")
        page.evaluate("(topic)=>navigate('chat',topic)",job["topic"])
        page.evaluate("""() => {
          window.AudioContext = class {
            state = 'suspended';
            resume() {return Promise.reject(new DOMException('Playback blocked', 'NotAllowedError'));}
            close() {return Promise.resolve();}
          };
        }""")
        with patch("local_speech.synthesize",return_value=audio_fixture()):
            with page.expect_response(lambda res: res.url.endswith("/api/speak")) as response:
                page.get_by_role("button",name="Read aloud",exact=True).tap()
            assert response.value.status==200
            assert response.value.headers["content-type"]=="audio/wav"
            wav_bytes=response.value.body()
            assert wav_bytes[:4]==b"RIFF" and wav_bytes[8:12]==b"WAVE"
            with wave.open(BytesIO(wav_bytes),"rb") as wav:
                assert wav.getnframes()>0 and wav.getframerate()==16000 and wav.getnchannels()==1
                assert len(wav.readframes(wav.getnframes()))==wav.getnframes()*wav.getsampwidth()
            page.get_by_role("button",name="Tap to play audio",exact=True).wait_for()
        print("Paired Read aloud returned a valid WAV and offered Tap to play audio",flush=True)
        queued = api(base,paired,"submit",{"prompt":"Keep this accepted job across reconnects."})
        page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        row = api(base,paired,"progress",{"id":queued["id"]})
        assert row["state"]=="queued"
    print("Paired camera chooser and four file upload/download round trips passed",flush=True)


def exercise_jump_latest(page, topic):
    page.evaluate("(topic) => navigate('chat',topic)",topic)
    page.get_by_text("Jump fixture paragraph 60",exact=True).wait_for(state="attached")
    chat = page.locator("#page")
    jump = page.get_by_role("button",name="Jump to latest message",exact=True)
    at_bottom = """() => {
      const chat = document.getElementById('page');
      return Math.abs(chat.scrollHeight-chat.clientHeight-chat.scrollTop) <= 1;
    }"""
    wait_js(page,at_bottom)
    assert jump.is_hidden(), "Jump control is visible at the latest message"

    chat.evaluate("(chat) => chat.scrollTop=0")
    jump.wait_for(state="visible")
    chevron = jump.locator("svg path")
    assert chevron.count()==1 and chevron.get_attribute("d")=="m6 9 6 6 6-6"
    assert jump.locator("svg").is_visible()

    def check_position():
        button = jump.bounding_box()
        viewport = chat.bounding_box()
        composer = page.locator("#dock #box").bounding_box()
        bottom = button["y"]+button["height"]
        assert 44 <= button["width"] <= 48 and 44 <= button["height"] <= 48, button
        assert button["x"] >= viewport["x"] and button["y"] >= viewport["y"], button
        assert button["x"]+button["width"] <= viewport["x"]+viewport["width"], button
        assert bottom <= viewport["y"]+viewport["height"]-6, (button,viewport)
        assert bottom <= composer["y"]-6, (button,composer)
        assert jump.evaluate("""button => {
          const {x,y,width,height}=button.getBoundingClientRect();
          return button.contains(document.elementFromPoint(x+width/2,y+height/2));
        }"""), "Jump control is covered by another element"
        return composer

    composer = check_position()
    page.locator("#prompt").fill("\n".join(["Composer resize fixture"]*8))
    assert check_position()["y"] < composer["y"], "Composer did not expand"
    jump.tap()
    wait_js(page,at_bottom)
    assert jump.is_hidden(), "Jump control stayed visible after returning to the latest message"
    page.locator("#prompt").fill("")
    chat.evaluate("(chat) => chat.scrollTop=0")
    jump.wait_for(state="visible")
    page.evaluate("navigate('today')")
    assert jump.is_hidden(), "Jump control is visible outside Chat"


def run(options, base, pin, core):
    headers = {"Content-Type":"application/json","X-Relay":"1","Origin":base}
    headers["Authorization"] = "Bearer "+api(base, headers, "login", {"code":pin})["token"]
    home = api(base, headers, "home")
    origin = home["origin"] if not core else "https://relay-iphone.audit-example.ts.net"
    assert origin, "Configure a private Tailscale Serve origin before the installed audit."
    existing = {row["id"] for row in home["devices"]}
    paired = {**headers,"Origin":origin,"Tailscale-User-Login":"webkit-audit@example.test",
              "X-Forwarded-For":"100.64.0.42","User-Agent":IPHONE}
    code = api(base, headers, "pair", {"origin":origin})["code"]
    paired["Authorization"] = "Bearer "+api(base, paired, "login", {"code":code})["token"]
    created = {row["id"] for row in api(base, headers, "home")["devices"]}-existing
    assert len(created)==1
    problems = []
    checks = 0
    minimum = 21
    docks = []
    recovery = []
    try:
        with (sync_playwright() as playwright, playwright.webkit.launch() as browser,
              paired_proxy(base,paired) as phone_url):
            if core:
                with browser.new_context(viewport={"width":1440,"height":900},color_scheme="dark") as context:
                    page=context.new_page()
                    token=headers["Authorization"].removeprefix("Bearer ")
                    page.add_init_script(f"localStorage.setItem('relay.device',{json.dumps(token)});")
                    page.goto(base)
                    page.locator("#shell").wait_for()
                    exercise_reflexes(page,core,owner=True)
                    share_project = exercise_quick_share(page,core,next(iter(created)))
                    exercise_3d_preview(page,base,headers)
                    exercise_spotlight_handoff(page,core,base)
                    exercise_watch_plan(page,core,headers,base)
                    exercise_personal_identity(page,core,base,headers)
                    exercise_evidence_cards(page,core,base,headers)
                    exercise_performance_lab(page,core,base,headers)
            if core:
                job = api(base,paired,"submit",{"mode":"chat","prompt":"Jump control fixture"})
                core.update(job["id"],state="done",answer="\n\n".join(
                    f"Jump fixture paragraph {i}" for i in range(1,61)))
            for owner,auth in ((True,headers),(False,paired)):
                for scheme in ("light","dark"):
                    for width,height in SIZES:
                        if options.width and options.width!=width:
                            continue
                        with browser.new_context(viewport={"width":width,"height":height},
                                is_mobile=True,has_touch=True,device_scale_factor=3,
                                user_agent=IPHONE,color_scheme=scheme) as context:
                            page=context.new_page()
                            page.set_default_timeout(5000)
                            page.on("pageerror",lambda exc: problems.append(f"JavaScript: {exc}"))
                            token = auth["Authorization"].removeprefix("Bearer ")
                            page.add_init_script(f"localStorage.setItem('relay.device',{json.dumps(token)});")
                            page.goto(base if owner else phone_url)
                            page.locator("#shell").wait_for()
                            if owner and scheme=="light":
                                page.evaluate("""() => {
                                  localStorage.setItem('relay.appearance.v1.'+data.draftScope,
                                    JSON.stringify({theme:'paper'}));
                                }""")
                                page.reload()
                            measurements,dock=layout(page,width,height,owner,scheme,
                                                     evidence_expected=bool(core and owner and width==402))
                            docks.append(dock)
                            for surface,entry in measurements:
                                checks+=entry["checked"]
                                minimum=min(minimum,entry["minimum"] or 21)
                                problems.extend(f"{width} {scheme} {'PC' if owner else 'paired'} {surface}: {issue}"
                                                for issue in entry["violations"])
                            with (page.expect_response(lambda r:r.url.endswith("/api/events") and r.ok) as event,
                                  page.expect_response(lambda r:r.url.endswith("/api/status") and r.ok)):
                                # Dispatch after registering the watcher.
                                page.evaluate("""() => {
                                  window.auditStarted=performance.now();
                                  dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
                                }""")
                            event.value
                            ms=page.evaluate("performance.now()-window.auditStarted")
                            recovery.append(ms)
                            assert ms<1000, f"SSE reconnect took {ms:.0f} ms"
                            print(f"{width}x{height} {scheme} {'PC' if owner else 'paired'} "
                                  f"{len(measurements)} surfaces, dock {dock:.0f}px, reconnect {ms:.0f}ms",flush=True)
                            if core and not owner:
                                exercise_jump_latest(page,job["topic"])
                            if core and width in (390,402):
                                exercise_connections(page,manage=owner)
                            if core and width==402 and not owner and scheme=="dark":
                                exercise_reflexes(page,core,owner=False)
                                exercise_paired_share(page,core,share_project)
                                exercise_goal_report(page,core,base,auth,"Paired-report.csv")
                                exercise_paired_appearance(page,base,headers,next(iter(created)))
                                exercise_paired_performance(page,base,headers,next(iter(created)))
                                exercise_vault_paired(page,core,base,headers,next(iter(created)))
                                exercise_creative_studio(page,core,base,auth,paired=True)
                                exercise_skills_paired(page,core,base,headers,next(iter(created)))
                                exercise_integration_paired(page,base,headers,next(iter(created)))
                                exercise_recovery_center(page,paired=True)
                                exercise_paired_talk_permission(page,core)
                            if core and not owner and scheme=="dark" and width in (390,402):
                                exercise_3d_preview(page,base,auth)
                            if not owner and scheme=="dark" and width==(options.width or 402):
                                exercise_phone(page,base,paired,core)
    finally:
        api(base, headers, "revoke", {"id":next(iter(created))})
        api(base, headers, "end_pair")
        api(base, headers, "logout")
    print(f"{checks} text checks, minimum {minimum:.2f}:1, dock {min(docks):.0f}–{max(docks):.0f}px, "
          f"SSE reconnect max {max(recovery):.0f} ms")
    assert not problems, "\n"+"\n".join(dict.fromkeys(problems))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8765")
    parser.add_argument("--installed",action="store_true",help="Prompt privately for the installed PC unlock code")
    parser.add_argument("--width",type=int,choices=[width for width,_ in SIZES])
    parser.add_argument("--today-edge",action="store_true",help="Check Today on a desktop Microsoft Edge channel")
    args=parser.parse_args()
    with target(args) as (url,pin,core):
        if args.today_edge:
            with sync_playwright() as playwright, playwright.chromium.launch(channel="msedge") as edge:
                ctx=edge.new_context(viewport={"width":1440,"height":900},color_scheme="dark")
                page=ctx.new_page()
                token=api(url,{"Origin":url,"Content-Type":"application/json","X-Relay":"1"},"login",{"code":pin})["token"]
                page.add_init_script(f"localStorage.setItem('relay.device',{json.dumps(token)});")
                page.goto(url)
                click(page, '#primaryViews [data-do="today"]')
                page.get_by_role("heading",name="Today",exact=True).wait_for()
                page.get_by_text("Loading Today…",exact=True).wait_for(state="hidden")
                assert not page.evaluate(AUDIT)["violations"]
                for width,height in ((1440,900),(1280,800)):
                    page.set_viewport_size({"width":width,"height":height})
                    page.locator("#primaryRail #primaryViews").wait_for()
                    geometry=shell_geometry(page,mobile=False)
                    assert geometry["composer"] and geometry["minTarget"]>=44 and not geometry["overflow"],geometry
                    assert page.locator('#primaryViews button[aria-current="page"]').get_attribute("data-shell-view")=="today"
                    assert page.locator("#primaryViews button.active").count()==0
                page.set_viewport_size({"width":1440,"height":900})
                page.locator("#prompt").fill("Draft stays when the palette opens")
                page.keyboard.press("Control+k")
                page.locator("#commandSearch").wait_for(state="visible")
                assert page.locator("#commandSearch").evaluate("(element) => element === document.activeElement")
                page.keyboard.press("Escape")
                assert page.locator("#prompt").input_value()=="Draft stays when the palette opens"
                assert page.locator("#prompt").evaluate("(element) => element === document.activeElement")
                page.emulate_media(forced_colors="active",reduced_motion="reduce")
                assert page.locator('#primaryViews [aria-current="page"]').evaluate(
                    "el => getComputedStyle(el).outlineStyle==='solid' && getComputedStyle(el).outlineWidth==='2px'")
                page.emulate_media(forced_colors="none",reduced_motion="no-preference")
                click(page, '[data-shell-view="settings"]')
                page.locator("#appearancePanel summary").click()
                page.locator('#appearancePanel select[name="size"]').select_option("20")
                assert page.locator("#prompt").evaluate("el => getComputedStyle(el).fontSize==='20px'")
                legacy=page.get_by_label("Use previous layout",exact=True)
                legacy.check()
                page.locator(".top #primaryViews").wait_for()
                assert page.locator("#prompt").input_value()=="Draft stays when the palette opens"
                legacy.uncheck()
                page.locator("#primaryRail #primaryViews").wait_for()
                page.locator('#appearancePanel select[name="size"]').select_option("16")
                page.keyboard.press("Escape")
                if core:
                    page.route("**/api/submit",lambda route: route.fulfill(status=400,json={"error":"Fixture submission stopped."}))
                    with page.expect_request("**/api/submit") as sent:
                        page.locator("#send").click()
                    assert sent.value.post_data_json["prompt"]=="Draft stays when the palette opens"
                    assert page.locator('#primaryViews [aria-current="page"]').get_attribute("data-shell-view")=="chat"
                    page.unroute("**/api/submit")
                click(page, '#primaryViews [data-do="new"]')
                assert page.locator("#prompt").is_visible()
                print("Microsoft Edge 1440×900 and 1280×800 rail, Today composer and keyboard focus passed.")
                if core:
                    exercise_watch_plan(page,core,{"Origin":url,"Content-Type":"application/json",
                                                  "X-Relay":"1","Authorization":"Bearer "+token},url)
                    edge_headers={"Origin":url,"Content-Type":"application/json","X-Relay":"1",
                                  "Authorization":"Bearer "+token}
                    exercise_goal_report(page,core,url,edge_headers,"PC-report.csv")
                    exercise_personal_identity(page,core,url,edge_headers)
                    exercise_evidence_cards(page,core,url,edge_headers)
                    exercise_performance_lab(page,core,url,edge_headers)
                    exercise_vault_desktop(page,core,url,edge_headers)
                    exercise_creative_studio(page,core,url,edge_headers)
                    exercise_skills_desktop(page,core,url,edge_headers)
                    exercise_integration_desktop(page,core,url,edge_headers)
                    exercise_recovery_center(page,paired=False)
        else:
            run(args,url,pin,core)
