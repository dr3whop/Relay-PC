"""Discover local image models and prepare Relay's known low-VRAM configuration."""
import json
from pathlib import Path
import subprocess
import sys


_GEMMA = "gemma-4-e4b-it-ultra-uncensored-heretic"


def _records(studio, route, field):
    if getattr(studio, "offline", False) is True:
        return studio.offline_catalog() if route == "/api/v1/models" else []
    try:
        conn, response = studio.http(route)
    except ValueError as exc:
        # Older servers may expose only one of these metadata endpoints.
        if "token" in str(exc).lower():
            raise
        return []
    try:
        data = json.loads(response.read(2_000_000))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return []
    finally:
        conn.close()
    rows = data.get(field) if isinstance(data, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _catalog(studio, rows=None):
    """Map stable model keys to their currently loaded API identifiers."""
    models = {}
    supports_vision_flag = False
    if rows is None:
        rows=_records(studio, "/api/v1/models", "models")
    for row in rows:
        key, caps = row.get("key"), row.get("capabilities")
        if not isinstance(key, str) or not key or not isinstance(caps, dict):
            continue
        if isinstance(caps.get("vision"), bool):
            supports_vision_flag = True
        if caps.get("vision") is not True:
            continue
        loaded = row.get("loaded_instances")
        ids = models.setdefault(key, [])
        if isinstance(loaded, list):
            for instance in loaded:
                name = instance.get("id") if isinstance(instance, dict) else None
                if isinstance(name, str) and name:
                    ids.append(name)
    if not supports_vision_flag:
        for row in _records(studio, "/api/v0/models", "data"):
            key = row.get("id")
            if row.get("type") == "vlm" and isinstance(key, str) and key:
                models[key] = [key] if row.get("state") == "loaded" else []
    return models


def vision_models(studio) -> list[str]:
    return list(_catalog(studio))


def model_guide(studio, models, *, observe=None):
    """Relative fit estimates for the installed models, never a benchmark score."""
    rows=_records(studio, "/api/v1/models", "models")
    vision=_catalog(studio,rows)
    if observe:
        observe(rows)
    guide={}
    scores={"model":{}, "agent_model":{}, "vision_model":{}}
    for row in rows:
        key=row.get("key")
        if not isinstance(key,str) or row.get("type")=="embedding":
            continue
        caps=row.get("capabilities") or {}
        if not isinstance(caps,dict):
            continue
        instances={s["id"]:s.get("config") or {} for s in (row.get("loaded_instances") or [])
                   if isinstance(s,dict) and isinstance(s.get("id"),str)}
        size=row.get("size_bytes")
        size=size if isinstance(size,int) and size>0 else 0
        tools=caps.get("trained_for_tool_use") is True
        images=key in vision
        badges=[]
        if instances:
            badges.append("Loaded")
        if tools:
            badges.append("Tools")
        if images:
            badges.append("Images")
        if caps.get("reasoning"):
            badges.append("Reasoning")
        if images:
            desc="Read screenshots, compare images and extract visible text or numbers."
            if tools:
                desc+=" Can use Agent tools with the results."
            scores["vision_model"][key]=(tools,size)
        elif size and size<=4_000_000_000:
            if caps.get("reasoning"):
                desc="Compact option for drafting and rewriting. Extended reasoning may add time."
            else:
                desc="Lightweight choice for quick questions, short summaries and straightforward instructions."
            if tools:
                desc+=" Also supports simple Agent tasks."
        else:
            desc="Try for detailed writing, longer document drafts and complex questions."
            if not tools:
                desc+=" LM Studio does not flag this model as tool-trained."
        for name in {key,*instances}:
            info=[]
            if size:
                info.append(f"{size/1e9:.1f} GB on disk")
            config=instances.get(name,next(iter(instances.values()),{}))
            context=config.get("context_length") if isinstance(config,dict) else None
            if isinstance(context,int) and context:
                info.append(f"{context:,} tokens loaded")
            elif isinstance(row.get("max_context_length"),int):
                info.append(f"{row['max_context_length']:,} tokens max")
            guide[name]=dict(description=desc,badges=badges,detail=" · ".join(info))
            if name in models:
                if size:
                    scores["model"][name]=size
                if tools:
                    scores["agent_model"][name]=size
    sizes=scores["model"]
    if len(set(sizes.values()))>1:
        for name,size in sizes.items():
            if size==max(sizes.values()):
                guide[name]["badges"].append("Largest on disk")
            elif size==min(sizes.values()):
                guide[name]["badges"].append("Smallest on disk")
    return dict(vision_models=list(vision),guide=guide,
                recommended={k:max(v,key=v.get) if v else "" for k,v in scores.items()})


def _load_gemma():
    # Only the executable location is derived at runtime. No user or model text
    # is passed to the CLI, and nothing else is unloaded to make space.
    cli = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    try:
        subprocess.run(
            [str(cli), "load", _GEMMA, "--context-length", "16384", "--parallel", "1",
             "--gpu", "0.22", "--ttl", "1200", "--yes"],
            cwd=str(cli.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=120, check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Gemma took too long to load. Check LM Studio before trying the image again.") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not load Gemma for images. Check available memory and load it in LM Studio, "
                         "or choose another vision model in Settings.") from exc


def select_vision(studio, current, preferred, stage) -> str:
    stage("Checking local vision models")
    models = _catalog(studio)

    def resolve(value):
        if value in models:
            return value
        return next((key for key, aliases in models.items() if value in aliases), None)

    if preferred:
        choice = resolve(preferred)
        if not choice:
            raise ValueError("The selected vision model is unavailable. Refresh Settings and choose another image model.")
    else:
        choice = resolve(current) or next((key for key, ids in models.items() if ids), None)
        if not choice:
            choice = next(iter(models), None)
        if not choice:
            raise ValueError("No vision model found. Load an image-capable model in LM Studio and refresh Settings.")

    ids = models[choice]
    if not ids:
        stage("Loading local vision model · " + choice)
        if choice == _GEMMA and sys.platform == "win32" and studio.port == 1234:
            _load_gemma()
            ids = _catalog(studio).get(choice, [])
    for identifier in (preferred, current, choice):
        if identifier in ids:
            return identifier
    # Ordinary unloaded models use LM Studio's normal just-in-time loading.
    return ids[0] if ids else choice
