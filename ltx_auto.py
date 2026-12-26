"""Build a single silent, five-second shot with the stock LTX-2.3 distilled model."""
import re

import comfy_auto


CHECKPOINT = "ltx-2.3-22b-distilled-fp8.safetensors"
ENCODER = "gemma_3_12B_it_fp4_mixed.safetensors"
# Allow the render worker room for the video latent, VAE and transient buffers.
LEASE_MIB = 12288
# Byte counts of the two pinned downloads in the build guide. The UI only
# inspects metadata. The render worker still checks the live node inventory.
DEFAULT_FILES = (("checkpoints", CHECKPOINT, 29_531_884_062),
                 ("text_encoders", ENCODER, 9_447_702_218))
_SIGMAS = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
_MODULES = {
    "LTXAVTextEncoderLoader": "comfy_extras.nodes_lt_audio",
    **dict.fromkeys(("EmptyLTXVLatentVideo", "LTXVImgToVideoInplace", "LTXVPreprocess",
                     "LTXVConditioning"), "comfy_extras.nodes_lt"),
    **dict.fromkeys(("KSamplerSelect", "ManualSigmas", "CFGGuider", "RandomNoise",
                     "SamplerCustomAdvanced"), "comfy_extras.nodes_custom_sampler"),
}


def build(info, prompt, seed, source, *, compact=False):
    """Compile a fixed video-only graph. The caller supplies the confirmed PNG upload name."""
    if type(prompt) is not str or not prompt.strip() or len(prompt) > 4000 or "\0" in prompt:
        raise ValueError("Enter a description of up to 4,000 characters.")
    if type(seed) is not int or not 0 <= seed < 2**64:
        raise ValueError("Choose a whole-number seed within the supported range.")
    if (not isinstance(info, dict) or type(source) is not str
            or not re.fullmatch(r"Relay_[0-9a-f]{32}\.png", source)
            or source not in comfy_auto._choices(info, "LoadImage", "image")):
        raise ValueError("The prepared animation image is not available in ComfyUI.")

    graph = {}

    def add(name, **values):
        spec = info.get(name)
        error = comfy_auto._BAD_SCHEMA + name
        if name in _MODULES:
            if not isinstance(spec, dict) or spec.get("python_module") != _MODULES[name]:
                raise ValueError(error)
            schema = spec.get("input")
            if not isinstance(schema, dict) or not isinstance(schema.get("required"), dict):
                raise ValueError(error)
        else:
            schema = comfy_auto._schema(info, name)
        final = name == "SaveVideo"
        if spec.get("output_node", final) is not final:
            raise ValueError(error)
        comfy_auto._check_inputs(schema, values, name)
        for key, link in values.items():
            if isinstance(link, list):
                node, index = link
                outputs = info[graph[node]["class_type"]].get("output")
                target = schema["required"].get(key) or schema["optional"][key]
                if not isinstance(outputs, (list, tuple)) or index >= len(outputs) or outputs[index] != target[0]:
                    raise ValueError(error + "." + key)
        node_id = "90" if final else str(len(graph) + 1)
        graph[node_id] = dict(class_type=name, inputs=values)
        return [node_id, 0]

    model = add("CheckpointLoaderSimple", ckpt_name=CHECKPOINT)
    vae = [model[0], 2]
    clip = add("LTXAVTextEncoderLoader", text_encoder=ENCODER, ckpt_name=CHECKPOINT, device="default")
    positive = add("CLIPTextEncode", clip=clip, text=comfy_auto.enrich_video_prompt(prompt))
    negative = add("CLIPTextEncode", clip=clip, text=comfy_auto.VIDEO_NEGATIVE)
    cond = add("LTXVConditioning", positive=positive, negative=negative, frame_rate=24.0)
    width, height = (960,544) if compact else (1280,704)
    image = add("LoadImage", image=source)
    image = add("ImageScale", image=image, width=width, height=height, crop="center", upscale_method="lanczos")
    image = add("LTXVPreprocess", image=image, img_compression=18)
    latent = add("EmptyLTXVLatentVideo", width=width, height=height, length=121, batch_size=1)
    latent = add("LTXVImgToVideoInplace", latent=latent, vae=vae, image=image, strength=0.7, bypass=False)
    guider = add("CFGGuider", model=model, positive=cond, negative=[cond[0], 1], cfg=1.0)
    noise = add("RandomNoise", noise_seed=seed)
    sampler = add("KSamplerSelect", sampler_name="euler")
    sigmas = add("ManualSigmas", sigmas=_SIGMAS)
    samples = add("SamplerCustomAdvanced", noise=noise, guider=guider, sampler=sampler,
                  sigmas=sigmas, latent_image=latent)
    images = add("VAEDecodeTiled", samples=samples, vae=vae, tile_size=512, overlap=64,
                 temporal_size=32, temporal_overlap=8)
    # LTX decodes 8n+1 frames. Keep exactly five seconds at the conditioning rate.
    images = add("ImageFromBatch", image=images, batch_index=0, length=120)
    if compact:
        images = add("ImageScale", image=images, width=1280, height=704, crop="center", upscale_method="lanczos")
    video = add("CreateVideo", images=images, fps=24.0)
    fmt = comfy_auto._schema(info, "SaveVideo")["required"].get("format")
    dynamic = isinstance(fmt, (tuple, list)) and fmt and fmt[0] == comfy_auto._DYNAMIC
    add("SaveVideo", video=video, filename_prefix="Relay", format="mp4",
        **{"format.codec" if dynamic else "codec": "h264"})
    return graph
