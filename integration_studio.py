"""PC-reviewed integration grants over existing transports and local adapters."""
import importlib.util
import json
import re
from time import time

from desk import check
import integration_conformance as conformance
import integration_manifest as manifests
import mcp_bridge
import project_spaces
import projects
import tool_provisioner

_ALIAS = re.compile(r"mcp_studio\.([a-z][a-z0-9-]{1,22})\.([1-9][0-9]*)\.([A-Za-z][A-Za-z0-9_-]{0,29})")
CHANGED = "Review and test the current Integration Studio provider again."


def migrate(db):
    db.execute("""CREATE TABLE IF NOT EXISTS integration_studio (
        id TEXT PRIMARY KEY, revision INTEGER NOT NULL, manifest TEXT NOT NULL,
        settings TEXT NOT NULL DEFAULT '{}', pin TEXT, state TEXT NOT NULL DEFAULT 'needs_setup',
        checked REAL, enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)))""")
    db.execute("""CREATE TABLE IF NOT EXISTS integration_status_shares (
        provider TEXT NOT NULL REFERENCES integration_studio(id) ON DELETE CASCADE, revision INTEGER NOT NULL,
        device TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, PRIMARY KEY(provider,device))""")


def is_alias(value):
    return isinstance(value,str) and _ALIAS.fullmatch(value) is not None


def scoped(pc,session,project,core):
    check(session is not None,"Sign in to Relay to view this connection.")
    if pc:
        project_spaces.require_current(core,session,projects.OWNER,session.get("_version",0))
        check(project==projects.OWNER,"Open Connections in Personal.")
    else:
        from access import active_paired_session

        check(active_paired_session(core,session["id"]) and project==projects.workspace(False,session),
              "Unlock the paired workspace again.")


def _pack(core,manifest):
    enabled=tool_provisioner.enabled(core)
    return ("desktop" in enabled and ("mcp" not in manifest["dependencies"] or importlib.util.find_spec("mcp") is not None))


def _row(core,identifier):
    check(type(identifier) is str and manifests.ID.fullmatch(identifier),CHANGED)
    row=core.one("SELECT * FROM integration_studio WHERE id=?",identifier)
    check(row,CHANGED)
    return row


def _data(row):
    return json.loads(row["manifest"]),json.loads(row["settings"])


def _needs_review(core,row):
    manifest,settings=_data(row)
    if row["pin"]:
        try:
            return row["pin"] != conformance.binding(core,manifest,settings)
        except (OSError,ValueError):
            return True
    return False


def _public(core,row,pc):
    manifest,settings=_data(row)
    state=row["state"]
    if _needs_review(core,row):
        state="changed_schema"
    elif core.offline:
        state="offline"
    elif not _pack(core,manifest):
        state="needs_setup"
    elif state=="ready" and not row["enabled"]:
        state="tested"
    result={k:manifest[k] for k in ("id","name","description")}
    result.update(state=state,checked=row["checked"])
    if pc:
        result.update(revision=row["revision"],enabled=bool(row["enabled"]),configured=bool(settings) or
                      manifest["protocol"]=="builtin",permissions=manifest["permissions"],zone=manifest["zone"],
                      protocol=manifest["protocol"],shared=[item["device"] for item in core.many(
                      "SELECT device FROM integration_status_shares WHERE provider=? AND revision=?",row["id"],row["revision"])],
                      tools=[dict(id=tool["id"],effect=tool["effect"],
                      description=tool["description"],input=tool["input"],result=tool["result"]) for tool in manifest["tools"]])
    return result


def _alias(row,name):
    return f"mcp_studio.{row['id']}.{row['revision']}.{name}"


class IntegrationStudio:
    def __init__(self,core):
        self.core=core

    def catalog(self):
        core=self.core
        if core.offline:
            return {}
        result={}
        with core.lock:
            rows=core.many("SELECT * FROM integration_studio WHERE enabled=1 AND state='ready' ORDER BY id")
            for row in rows:
                manifest,_=_data(row)
                if not _pack(core,manifest) or _needs_review(core,row):
                    continue
                for tool in manifest["tools"]:
                    result[_alias(row,tool["id"])]={
                        "purpose":tool["description"],"parameters":tool["input"],"outputSchema":tool["result"],
                        "output":"Validated structured read result.",
                        "scope":"Reviewed read-only connector in Personal on the PC.",
                        "downstream":tuple(_alias(row,name) for name in tool["next"]),
                    }
        return result

    def call(self,alias,args,cancelled):
        core=self.core
        match=_ALIAS.fullmatch(alias)
        check(match,CHANGED)
        provider,revision,remote=match[1],int(match[2]),match[3]

        def authorize():
            conformance._guard(cancelled)
            row=_row(core,provider)
            manifest,configuration=_data(row)
            check(not core.offline and _pack(core,manifest) and row["revision"]==revision
                  and row["enabled"] and row["state"]=="ready" and not _needs_review(core,row),CHANGED)
            spec=next((item for item in manifest["tools"] if item["id"]==remote),None)
            check(spec and spec["effect"]=="read",CHANGED)
            check(manifests.value_matches(spec["input"],args),"The input did not match the reviewed tool schema.")
            return manifest,configuration,spec,row["pin"]

        with core.lock:
            manifest,config,spec,pin=authorize()
        try:
            result,=conformance.checked_call(core,manifest,config,[(spec,args)],cancelled,expected_binding=pin)
        except conformance.ChangedSchema:
            with core.lock:
                core.sql("""UPDATE integration_studio SET state='changed_schema',enabled=0,revision=revision+1
                            WHERE id=? AND revision=?""",provider,revision)
            raise
        with core.lock:
            authorize()
            return result

    def _test(self,session,project,identifier,revision):
        core=self.core

        def authorize():
            scoped(True,session,project,core)
            row=_row(core,identifier)
            check(not core.offline and not core.stopping.is_set() and row["revision"]==revision,CHANGED)
            return row

        with core.lock:
            row=authorize()
            manifest,settings=_data(row)
            config=conformance.settings(core,manifest,settings)
            check(_pack(core,manifest),"Enable the Desktop and required local connection packages first.")
            check(manifest["permissions"]==["read"],"Only read-only providers can be enabled in Studio.")
            pin=conformance.binding(core,manifest,config)
        try:
            canaries=[(spec,spec["fixture"]["arguments"]) for spec in manifest["tools"]]
            replies=conformance.checked_call(core,manifest,config,canaries,
                                             lambda:core.stopping.is_set() or not core.desktop_session(session["id"]),
                                             expected_binding=pin)
            check(len(replies)==len(canaries),"The integration did not complete every test.")
            state="ready"
        except conformance.ChangedSchema:
            state="changed_schema"
        except ValueError:
            state="offline"
        with core.lock:
            actual=authorize()
            check(pin==conformance.binding(core,manifest,config),CHANGED)
            preserve=bool(actual["enabled"] and state=="ready" and actual["pin"]==pin)
            core.sql("""UPDATE integration_studio SET state=?,pin=?,checked=?,enabled=?,
                        revision=revision+? WHERE id=? AND revision=?""",state,pin if state=="ready" else None,
                     time(),int(preserve),int(bool(actual["enabled"]) and not preserve),identifier,revision)
            guidance={"ready":"The read-only checks passed.","changed_schema":"Review the changed tool contract before enabling.",
                      "offline":"Check the local service, credentials and response schema, then test again."}
            return {"status":state,"tested":len(replies) if state=="ready" else 0,"message":guidance[state]}

    def dispatch(self,session,pc,project,data):
        core=self.core
        op=data.get("op")
        if op=="test" and data.keys()=={"op","id","revision"}:
            check(pc and type(data["revision"]) is int,"Test integrations on the PC.")
            return self._test(session,project,data["id"],data["revision"])
        with core.lock:
            scoped(pc,session,project,core)
            if data=={"op":"list"}:
                rows=(core.many("SELECT * FROM integration_studio ORDER BY rowid DESC") if pc else core.many(
                    """SELECT i.* FROM integration_studio i JOIN integration_status_shares s ON s.provider=i.id
                    AND s.revision=i.revision WHERE i.enabled=1 AND s.device=?""",session["id"]))
                result={"manage":pc and not core.offline,"providers":[_public(core,row,pc) for row in rows]}
                if result["manage"]:
                    try: configs,_=mcp_bridge._configuration(core.mcp.path)
                    except (OSError,ValueError): configs={}
                    result["servers"]=[dict(id=name,transport=entry["transport"]) for name,entry in configs.items()]
                    result["devices"]=core.many("SELECT id,created FROM sessions WHERE scope!='desktop' AND expires>? ORDER BY created",time())
                return result
            check(pc and not core.offline and not core.stopping.is_set(),"Manage integration providers on the online PC.")
            if op=="template" and data.keys()=={"op","kind"}:
                return {"manifest":manifests.template(data["kind"])}
            if op=="preview" and data.keys()=={"op","raw"}:
                manifest=manifests.parse(data["raw"])
                return {"manifest":manifest,"digest":manifests.digest(manifest)}
            if op=="save" and data.keys()=={"op","raw","digest","revision"}:
                manifest=manifests.parse(data["raw"])
                identifier=manifest["id"]
                check(manifests.digest(manifest)==data["digest"],"Preview this exact manifest before saving.")
                old=core.one("SELECT revision FROM integration_studio WHERE id=?",identifier)
                encoded=json.dumps(manifest)
                if not old:
                    check(data["revision"] is None and core.one("SELECT count(*) n FROM integration_studio")["n"]<16,
                          "Review an existing provider or use a unique ID.")
                    core.sql("INSERT INTO integration_studio(id,revision,manifest) VALUES(?,1,?)",identifier,encoded)
                else:
                    check(type(data["revision"]) is int and old["revision"]==data["revision"],CHANGED)
                    core.sql("""UPDATE integration_studio SET manifest=?,revision=revision+1,
                              settings='{}',pin=NULL,enabled=0,state='needs_setup',checked=NULL
                              WHERE id=?""",encoded,identifier)
                return _public(core,_row(core,identifier),True)
            row=_row(core,data.get("id"))
            identifier,revision=row["id"],row["revision"]
            check(type(data.get("revision")) is int and revision==data["revision"],CHANGED)
            manifest,_=_data(row)
            if op=="export" and data.keys()=={"op","id","revision"}:
                return {"manifest":manifest}
            if op=="share" and data.keys()=={"op","id","revision","device","enabled"}:
                from access import active_paired_session

                device=data["device"]
                check(type(device) is str and type(data["enabled"]) is bool and active_paired_session(core,device)
                      and row["enabled"] and row["state"]=="ready",CHANGED)
                if data["enabled"]:
                    core.sql("INSERT OR REPLACE INTO integration_status_shares VALUES(?,?,?)",identifier,revision,device)
                else:
                    core.sql("DELETE FROM integration_status_shares WHERE provider=? AND device=?",identifier,device)
                return _public(core,row,True)
            if op=="setup" and data.keys()=={"op","id","revision","settings"}:
                config=conformance.settings(core,manifest,data["settings"])
                core.sql("""UPDATE integration_studio SET settings=?,pin=NULL,enabled=0,
                         state='needs_setup',checked=NULL,revision=revision+1 WHERE id=?""",
                         json.dumps(config),identifier)
            elif op=="state" and data.keys()=={"op","id","revision","enabled"}:
                enabled=data["enabled"]
                check(type(enabled) is bool,"Choose whether to expose the provider's reviewed tools.")
                if enabled:
                    check(row["state"] in ("ready","disabled") and row["pin"] and manifest["permissions"]==["read"]
                          and _pack(core,manifest) and not _needs_review(core,row),CHANGED)
                    count=core.one("SELECT count(*) n FROM integration_studio WHERE enabled=1 AND id!=?",identifier)["n"]
                    check(count<4,"Disable another provider before enabling this one.")
                core.sql("UPDATE integration_studio SET enabled=?,state=?,revision=revision+1 WHERE id=?",
                         int(enabled),"ready" if enabled else "disabled",identifier)
            else:
                raise ValueError("Choose an available Integration Studio action.")
            return _public(core,_row(core,identifier),True)
