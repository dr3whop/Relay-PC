"""Build stock ComfyUI prompts from a local /object_info snapshot. No I/O."""
import re


# Exact stock filenames from the Wan 2.2 14B T2V and I2V workflow templates.
FILES = {
    "t2v_high": "wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors",
    "t2v_low": "wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors",
    "i2v_high": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
    "i2v_low": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
    "vae": "wan_2.1_vae.safetensors",
    "text": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
}
_KJ = ("Wan2_2-T2V-A14B_HIGH_fp8_e4m3fn_scaled_KJ.safetensors",
       "Wan2_2-T2V-A14B-LOW_fp8_e4m3fn_scaled_KJ.safetensors")
_STILLS = {
    "sd_xl_base_1.0.safetensors": 1024,
    "sd_xl_base_1.0_0.9vae.safetensors": 1024,
    "v1-5-pruned-emaonly.safetensors": 512,
    "v1-5-pruned-emaonly-fp16.safetensors": 512,
}
_EXTRAS = {
    "ModelSamplingSD3": "comfy_extras.nodes_model_advanced",
    "EmptyHunyuanLatentVideo": "comfy_extras.nodes_hunyuan",
    "WanImageToVideo": "comfy_extras.nodes_wan",
    "ImageFromBatch": "comfy_extras.nodes_images",
    "CreateVideo": "comfy_extras.nodes_video",
    "SaveVideo": "comfy_extras.nodes_video",
    "LTXAVTextEncoderLoader": "comfy_extras.nodes_lt_audio",
}
_DYNAMIC = "COMFY_DYNAMICCOMBO_V3"
_BAD_SCHEMA = "Check the installed stock ComfyUI node and its available inputs. "
_NEGATIVE = "blur, compression artifacts, text, watermark, distorted shapes, poor anatomy, flicker"
VIDEO_NEGATIVE = "flicker, frame jitter, temporal warping, compression artifacts, watermark"
_CINEMATIC_DEFAULTS = (
    (r"camera|shot|lens|framing|tracking|dolly|zoom|pan|tilt|orbit|handheld|static|locked[- ]off|pov",
     "Camera motion: slow, steady movement."),
    (r"light\w*|backlit|sunlit|candlelit|shadow\w*|silhouette|neon|overcast|golden hour|blue hour",
     "Lighting: natural light consistent with the scene."),
    (r"detail\w*|sharp\w*|grain\w*|blur\w*|soft focus|low[- ]fi|pixel\w*|\d+k|quality",
     "Image quality: coherent detail and stable frames."),
)
_FPS = 16


def enrich_video_prompt(prompt):
    """Append missing direction to brief, unstructured video ideas."""
    if len(prompt.split()) > 20 or re.search(r"[:\r\n]", prompt):
        return prompt
    additions = [direction for cues, direction in _CINEMATIC_DEFAULTS
                 if not re.search(r"\b(?:" + cues + r")\b", prompt, re.IGNORECASE)]
    if not additions:
        return prompt
    enriched = "\n".join([prompt, *additions])
    return enriched if len(enriched) <= 4000 else prompt


def validate_video_seconds(kind, seconds):
    """Reject unsupported durations before any worker startup, upload or model setup."""
    if seconds is not None and (kind not in ("video","animate") or type(seconds) is not int
                                or seconds not in (1,5,10)):
        raise ValueError("Choose a preview, 5 seconds or 10 seconds for video or image-to-video.")
    return seconds


class MissingModels(ValueError):
    """Roles that can be satisfied by the standard files in FILES."""
    def __init__(self, roles):
        self.roles = tuple(roles)
        super().__init__("Missing local ComfyUI models. " + ", ".join(FILES[r] for r in self.roles))


def _schema(info, name):
    node = info.get(name)
    stock = _EXTRAS.get(name, "nodes")
    if (not isinstance(node, dict) or node.get("python_module", stock) != stock
            or not isinstance(node.get("input"), dict)
            or not isinstance(node["input"].get("required"), dict)):
        raise ValueError(_BAD_SCHEMA + name)
    return node["input"]


def _choices(info, name, field):
    spec = _schema(info, name)["required"].get(field)
    if isinstance(spec, (tuple, list)) and spec:
        if isinstance(spec[0], (tuple, list)):
            return spec[0]
        if spec[0] == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
            options = spec[1].get("options")
            if isinstance(options, list):
                return options
    raise ValueError(_BAD_SCHEMA + name + "." + field)


def _check_inputs(schema, inputs, name, prefix=""):
    """Check required fields, choices and number bounds, including v3 nested combos."""
    required = schema.get("required", {})
    optional = schema.get("optional", {})
    if not isinstance(required, dict) or not isinstance(optional, dict):
        raise ValueError(_BAD_SCHEMA + name)
    fields = {**optional, **required}
    if any(not isinstance(k,str) or prefix + k not in inputs for k in required):
        raise ValueError(_BAD_SCHEMA + name)
    for key, value in inputs.items():
        if not key.startswith(prefix) or "." in key[len(prefix):]:
            continue
        spec = fields.get(key[len(prefix):])
        error = _BAD_SCHEMA + name + "." + key
        if not isinstance(spec, (tuple, list)) or not spec:
            raise ValueError(error)
        kind = spec[0]
        limits = spec[1] if len(spec) > 1 and isinstance(spec[1], dict) else {}
        if isinstance(kind, (list, tuple)) or kind == "COMBO":
            options = limits.get("options") if kind == "COMBO" else kind
            if not isinstance(options, (list, tuple)) or value not in options:
                raise ValueError(error)
        elif kind == _DYNAMIC:
            options = limits.get("options")
            if not isinstance(options, list):
                raise ValueError(error)
            selected = next((o for o in options if isinstance(o, dict) and o.get("key")==value),None)
            if not selected or not isinstance(selected.get("inputs"),dict):
                raise ValueError(error)
            _check_inputs(selected["inputs"],inputs,name,key+".")
        elif kind in ("INT","FLOAT"):
            if (type(value) not in (int,float) or (kind=="INT" and type(value) is not int)
                    or any(type(limits[k]) not in (int,float) for k in ("min","max") if k in limits)
                    or not limits.get("min",value) <= value <= limits.get("max",value)):
                raise ValueError(error)
        elif (kind=="STRING") != isinstance(value,str):
            raise ValueError(error)


def _listed(choices, filename):
    """Use ComfyUI's exact option, preferring the root over a unique nested file."""
    if filename in choices:
        return filename
    matches = set()
    for choice in choices:
        if not isinstance(choice,str) or not choice.endswith(("/"+filename,"\\"+filename)):
            continue
        folders = choice.replace("\\","/").split("/")[:-1]
        if all(part and part==part.rstrip(". ") and not re.search(r'[\x00-\x1f:*?"<>|]',part)
               for part in folders):
            matches.add(choice)
    if len(matches)>1:
        raise ValueError("Multiple ComfyUI folders contain "+filename+". Keep a single copy or use the model root.")
    return next(iter(matches),None)


def _models(info, kind, source):
    still = None
    if kind in ("image","animate") and not source and "CheckpointLoaderSimple" in info:
        ckpts = _choices(info,"CheckpointLoaderSimple","ckpt_name")
        still = next((path for name in _STILLS if (path:=_listed(ckpts,name))),None)
    if kind == "image" and still:
        return still, {}
    names = _choices(info,"UNETLoader","unet_name")
    models = {}
    missing = []
    for family,needed in (("t2v",not still and not source), ("i2v",kind=="animate")):
        if not needed:
            continue
        roles = (family+"_high",family+"_low")
        pair = tuple(_listed(names,FILES[r]) for r in roles)
        if all(pair):
            models[family] = pair
        elif family=="t2v" and all(kj:=tuple(_listed(names,n) for n in _KJ)):
            models[family] = kj
        else:
            # Never combine halves from different quantizations.
            missing.extend(r for r,path in zip(roles,pair) if not path)
    for role,node,key in (("vae","VAELoader","vae_name"),("text","CLIPLoader","clip_name")):
        models[role] = _listed(_choices(info,node,key),FILES[role])
        if not models[role]:
            missing.append(role)
    if missing:
        raise MissingModels(missing)
    return still, models


def _adapters(info, family):
    if "LoraLoaderModelOnly" not in info:
        return None
    names = _choices(info,"LoraLoaderModelOnly","lora_name")
    version = "v1.1" if family=="t2v" else "v1"
    pair = tuple(_listed(names,f"wan2.2_{family}_lightx2v_4steps_lora_{version}_{level}_noise.safetensors")
                 for level in ("high","low"))
    return pair if all(pair) else None


def studio_size(width, height, settings):
    if not settings or settings["aspect"] == "landscape":
        return width,height
    if settings["aspect"] == "portrait":
        return height,width
    return min(width,height),min(width,height)


def build(info, kind, prompt, seed, source=None, *, video_seconds=None, cinema=None, studio=None):
    """Return one connected API graph with a single flat output at node 90."""
    if not isinstance(info,dict) or kind not in ("image","video","animate","keyframe"):
        raise ValueError("Choose an image, video or animation and connect to local ComfyUI.")
    if type(prompt) is not str or not prompt.strip() or len(prompt)>4000 or "\0" in prompt:
        raise ValueError("Enter a description of up to 4,000 characters.")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("Choose a whole-number seed within the supported range.")
    validate_video_seconds(kind,video_seconds)
    if cinema is not None and (cinema not in ("wan","wan-full") or
            not (kind=="keyframe" or kind in ("video","animate") and video_seconds==5)):
        raise ValueError("Select a quality for a five-second cinematic shot.")
    production = kind=="keyframe" or video_seconds in (5, 10)
    # Wan needs 4n+1 frames. Keep the original 17-frame preview intact.
    frames = (video_seconds or 1)*_FPS + 1
    if frames>17:
        _schema(info,"VAEDecodeTiled")
        _schema(info,"ImageFromBatch")
    if source is not None:
        if (kind!="animate" or type(source) is not str
                or not re.fullmatch(r"Relay_[0-9a-f]{32}\.png",source)
                or source not in _choices(info,"LoadImage","image")):
            raise ValueError("The prepared animation image is not available in ComfyUI.")
    still, models = _models(info, kind, source)
    video = kind in ("video", "animate")
    positive_text = enrich_video_prompt(prompt) if video else prompt
    negative_text = VIDEO_NEGATIVE if video else _NEGATIVE
    graph = {}

    def add(name, **values):
        schema = _schema(info,name)
        _check_inputs(schema,values,name)
        final = name in ("SaveVideo","SaveImage")
        if info[name].get("output_node",final) is not final:
            raise ValueError(_BAD_SCHEMA + name)
        for field,link in values.items():
            if isinstance(link,list):
                upstream,index = link
                outputs = info[graph[upstream]["class_type"]].get("output")
                spec = schema["required"].get(field) or schema["optional"][field]
                if outputs is not None and (not isinstance(outputs,(list,tuple))
                        or index >= len(outputs) or spec[0]!=outputs[index]):
                    raise ValueError(_BAD_SCHEMA + name + "." + field)
        node_id = "90" if final else str(len(graph)+1)
        graph[node_id] = {"class_type":name,"inputs":values}
        return [node_id,0]

    def encode(clip):
        return (add("CLIPTextEncode",text=positive_text,clip=clip),
                add("CLIPTextEncode",text=negative_text,clip=clip))

    if models:
        vae = add("VAELoader",vae_name=models["vae"])
        clip = add("CLIPLoader",clip_name=models["text"],type="wan")
        positive,negative = encode(clip)

    def wan(family, frames, start=None):
        # A single frame uses the same 16-channel latent as a Wan T2V clip.
        width,height = (512,512) if kind=="image" else ((832,480) if production else (416,240))
        if cinema:
            width,height = 1280,720
        if studio and kind=="image" and studio["aspect"]!="square":
            height=384
        if studio and production and kind in ("video","animate") and studio["quality"]=="standard":
            width,height=960,544
        width,height=studio_size(width,height,studio)
        size = dict(width=width,height=height,length=frames,batch_size=1)
        pos,neg = positive,negative
        if start:
            node,_ = add("WanImageToVideo",positive=pos,negative=neg,vae=vae,start_image=start,**size)
            pos,neg,latent = [node,0],[node,1],[node,2]
        else:
            latent = add("EmptyHunyuanLatentVideo",**size)
        # Render the movie's reference at full quality even with fast video adapters.
        adapters = None if kind=="keyframe" or cinema=="wan-full" else _adapters(info,family)
        strength = 1.0
        if studio is not None:
            strength = studio["adapter"]
            if strength and not adapters:
                raise ValueError("Install both compatible stock LoRA files or choose no adapter.")
            if not strength:
                adapters = None
        steps,cfg = (4,1.0) if adapters else (20 if production or studio and studio["quality"]=="standard" else 12,3.5)
        for i,unet in enumerate(models[family]):
            model = add("UNETLoader",unet_name=unet,weight_dtype="default")
            if adapters:
                model = add("LoraLoaderModelOnly",model=model,lora_name=adapters[i],strength_model=strength)
            model = add("ModelSamplingSD3",model=model,shift=5.0)
            latent = add("KSamplerAdvanced",model=model,positive=pos,negative=neg,latent_image=latent,
                         noise_seed=seed,steps=steps,cfg=cfg,sampler_name="euler",scheduler="simple",
                         start_at_step=i*steps//2,end_at_step=(i+1)*steps//2,
                         add_noise="disable" if i else "enable",
                         return_with_leftover_noise="disable" if i else "enable")
        if frames>17:
            # Bound memory across time and space for full-size shots.
            return add("VAEDecodeTiled",samples=latent,vae=vae,tile_size=512,overlap=64,
                       temporal_size=32,temporal_overlap=8)
        return add("VAEDecode",samples=latent,vae=vae)

    if still:
        side = _STILLS[still.replace("\\","/").split("/")[-1]]
        node,_ = add("CheckpointLoaderSimple",ckpt_name=still)
        pos,neg = encode([node,1])
        width,height=side,side
        if studio:
            height=side if studio["aspect"]=="square" else (side*3//4)
            width,height=studio_size(width,height,studio)
            if studio["adapter"]:
                raise ValueError("The installed still checkpoint does not use the stock Wan adapter.")
        latent = add("EmptyLatentImage",width=width,height=height,batch_size=1)
        samples = add("KSampler",model=[node,0],positive=pos,negative=neg,latent_image=latent,
                      sampler_name="euler",scheduler="normal",steps=14 if studio and studio["quality"]=="draft" else 20,
                      cfg=7.0,seed=seed,denoise=1.0)
        images = add("VAEDecode",samples=samples,vae=[node,2])
    elif source:
        images = add("LoadImage",image=source)
    else:
        images = wan("t2v",frames if kind=="video" else 1)
    if kind in ("image","keyframe"):
        add("SaveImage",images=images,filename_prefix="Relay")
    else:
        if kind=="animate":
            images = wan("i2v",frames,images)
        if frames>17:
            images = add("ImageFromBatch",image=images,batch_index=0,length=frames-1)
        video = add("CreateVideo",images=images,fps=float(_FPS))
        spec = _schema(info,"SaveVideo")["required"].get("format")
        codec = "format.codec" if isinstance(spec,(tuple,list)) and spec and spec[0]==_DYNAMIC else "codec"
        add("SaveVideo",video=video,filename_prefix="Relay",format="mp4",**{codec:"h264"})
    return graph
