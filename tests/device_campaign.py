"""Run a seeded browser and mixed-session campaign against an isolated Relay profile."""
from concurrent.futures import ThreadPoolExecutor
import json
import random
from types import SimpleNamespace
from urllib import error, request
from urllib.parse import quote

from mobile_webkit_audit import AUDIT, IPHONE, OPENER, api, click, paired_proxy, target, wait_js
from playwright.sync_api import sync_playwright


def authenticate(base, pin):
    pc = {"Origin":base,"Content-Type":"application/json","X-Relay":"1"}
    pc["Authorization"] = "Bearer "+api(base,pc,"login",{"code":pin})["token"]
    origin = "https://relay-campaign.fixture.ts.net"
    phone = pc | {"Origin":origin,"Tailscale-User-Login":"campaign@example.test",
                  "X-Forwarded-For":"100.64.0.45","User-Agent":IPHONE}
    offer = api(base,pc,"pair",{"origin":origin})
    phone["Authorization"] = "Bearer "+api(base,phone,"login",{"code":offer["code"]})["token"]
    return pc,phone


def submit_burst(base, pc, phone):
    def submit(entry):
        index, headers = entry
        return headers, api(base,headers,"submit",{"prompt":f"Campaign concurrency fixture {index}"})
    with ThreadPoolExecutor(max_workers=5) as pool:
        replies = tuple(pool.map(submit,enumerate((pc,phone,pc,phone,pc))))
    assert len({item["id"] for _,item in replies})==5
    for headers,item in replies:
        assert api(base,headers,"progress",{"id":item["id"]})["state"]=="queued"
        try:
            api(base,phone if headers is pc else pc,"progress",{"id":item["id"]})
        except RuntimeError as exc:
            assert "400" in str(exc) or "403" in str(exc), str(exc)
        else:
            raise AssertionError("A different scope read the job.")
        api(base,headers,"action",{"id":item["id"],"action":"cancel"})
        assert api(base,headers,"progress",{"id":item["id"]})["state"]=="cancelled"


def uploads(base, phone):
    rejected, accepted = 0,0
    for name, raw in (
        ("zero.pdf",b""),
        ("truncated.xlsx",b"PK\x03\x04"),
        ("truncated.pdf",b"%PDF-"),
        ("truncated.stl",bytes(35)),
        ("truncated.3mf",b"PK\x03\x04"),
        ("truncated.png",b"\x89PNG\r\n\x1a\n"),
        ('price "quote".txt',b"synthetic"),
        ("two words ⚙.txt",b"synthetic"),
        ("numbers.csv",b"Value\nNaN\nInfinity\n"),
    ):
        req = request.Request(base+"/api/upload?name="+quote(name),data=raw,
                              headers=phone|{"Content-Type":"application/octet-stream"})
        try:
            with OPENER.open(req,timeout=10) as response:
                assert response.status==200 and json.load(response)["name"]
                accepted+=1
        except error.HTTPError as exc:
            message = json.load(exc)["error"]
            assert exc.code in (400,413) and message and "Traceback" not in message
            rejected+=1
    return rejected,accepted


def stateful_checks(page):
    owner = page.evaluate("data.pc")
    click(page, "[data-shell-view=chat]")
    if owner:
        page.evaluate("chooseMode(plainChatChoice)")
    page.locator("#prompt").fill("Queue this disposable draft while the connection changes.")
    with page.expect_response(lambda r:r.url.endswith("/api/submit") and r.ok) as request:
        click(page, "#send")
    task = request.value.json()
    stop = page.locator('[data-do="cancel"][data-id="'+task["id"]+'"]').filter(visible=True).first
    stop.wait_for()

    # Drop the transport with the chat still open. Only the status stream
    # reconnects. A queued submission must never be sent again.
    page.context.set_offline(True)
    page.evaluate("dispatchEvent(new Event('offline'))")
    if not owner:
        wait_js(page, "document.querySelector('#relayConnection').dataset.state==='reconnecting'")
    page.context.set_offline(False)
    with page.expect_response(lambda r:r.url.endswith("/api/status") and r.ok):
        page.evaluate("""() => {
          document.dispatchEvent(new Event('visibilitychange'));
          dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}));
        }""")
    with page.expect_response(lambda r:r.url.endswith("/api/action") and r.ok):
        stop.click()
    packet = page.evaluate("(id)=>api('progress',{id})",task["id"])
    assert packet["state"]=="cancelled"

    page.evaluate("document.querySelector('#foot [data-do=diagnose]').click()")
    page.get_by_text("Logical CPUs" if owner else "This paired browser is connected to Relay.",exact=True).wait_for()
    assert not page.evaluate(AUDIT)["violations"]
    click(page, "#dialog [data-do=close]")

    if owner:
        click(page, '[data-do=spacePicker]')
        click(page, '[data-do=spaceNew]')
        page.locator("#spaceName").fill("Campaign isolated project")
        with page.expect_navigation(wait_until="load"):
            click(page, '[data-do=spaceCreate]')
        wait_js(page, "Boolean(data?.workspace?.project&&data.workspace.project!=='owner')")
        assert not page.evaluate("(topic)=>data.topics.some(row=>row.topic===topic)",task["topic"])
        click(page, '[data-do=spacePicker]')
        page.locator("#spaceChoice").select_option("owner")
        with page.expect_navigation(wait_until="load"):
            click(page, '[data-do=spaceSelect]')
        wait_js(page, "data?.workspace?.project==='owner'")
    print("Send, reconnect, Stop and status checks passed"+("; project scopes stayed isolated" if owner else ""),flush=True)


def crawl(page, seed, count):
    rng = random.Random(seed)
    failures = []
    page.on("pageerror",lambda exc: failures.append(str(exc)))
    stateful_checks(page)
    selectors = ["[data-shell-view=chat]","[data-shell-view=files]","#workspaceStatus",
                 "[data-shell-view=settings]","connections","theme","restore","compose"]
    # Verify visible Quick Actions even when it is not selected by the seed.
    if page.locator("#quickDeck").is_visible():
        click(page,"#quickDeck summary")
        assert not page.evaluate(AUDIT)["violations"]
    for index in range(count):
        page.evaluate("if(document.querySelector('dialog[open]'))closePop()")
        choice = rng.choice(selectors)
        if choice=="connections":
            click(page,"[data-shell-view=settings]")
            click(page,"[data-do=deviceConnections]")
            page.locator(".device-card").first.wait_for()
        elif choice=="theme":
            theme = rng.choice(("paper","midnight"))
            page.evaluate("(theme)=>document.documentElement.dataset.relayTheme=theme",theme)
            page.wait_for_timeout(200)
        elif choice=="restore":
            with page.expect_response(lambda r:r.url.endswith("/api/status") and r.ok):
                page.evaluate("dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))")
        elif choice=="compose":
            click(page,"[data-shell-view=chat]")
            page.locator("#prompt").fill("yo 3 files?? actually just tell me what this part does")
            assert page.locator("#prompt").evaluate("el => el.scrollWidth<=el.clientWidth")
            page.locator("#prompt").fill("")
        else:
            click(page,choice)
        # Sample alternate actions throughout the sweep, including dialogs
        # with populated provider cards and both theme states.
        if index%2==0:
            measured = page.evaluate(AUDIT)
            assert not measured["violations"], (index,choice,measured["violations"])
        assert not failures, (index,choice,failures)
    wait_js(page,"document.querySelector('#relayConnection').dataset.state==='connected'")


def run(seed):
    with target(SimpleNamespace(pin_file=None)) as (base,pin,_):
        pc,phone=authenticate(base,pin)
        submit_burst(base,pc,phone)
        print("Five simultaneous submissions retained job and session boundaries",flush=True)
        rejected,accepted=uploads(base,phone)
        print(f"Nine upload fixtures returned valid receipts or friendly errors ({rejected} rejected, {accepted} stored)",flush=True)
        with (paired_proxy(base,phone) as proxy, sync_playwright() as kit, kit.webkit.launch() as browser):
            for owner,bind,url,size in ((True,pc,base,(1440,900)),(False,phone,proxy,(402,874))):
                with browser.new_context(viewport=dict(zip(("width","height"),size)),is_mobile=not owner,
                                         has_touch=not owner,device_scale_factor=1 if owner else 3,
                                         user_agent=None if owner else IPHONE) as context:
                    page=context.new_page()
                    page.set_default_timeout(6000)
                    page.add_init_script("localStorage.setItem('relay.device',"+
                                         json.dumps(bind["Authorization"].removeprefix("Bearer "))+");")
                    page.goto(url)
                    page.locator("#shell").wait_for()
                    crawl(page,seed,100)
                    print(f"100 WebKit actions passed at {size[0]}×{size[1]} (seed {seed})",flush=True)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--seed",type=int,default=303)
    run(parser.parse_args().seed)
