"""Synthetic stock ComfyUI metadata. No worker, files, model or GPU."""
from copy import deepcopy
from unittest import TestCase

from ltx_auto import CHECKPOINT, ENCODER, build
from tests.test_comfy_auto import _IMAGE, _info, _inputs, _node


def _stock(module, outputs, **fields):
    return dict(_node(outputs, **fields), python_module="comfy_extras.nodes_" + module)


def _ltx():
    info = _info()
    info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"] = [[CHECKPOINT]]
    info.update(
        LTXAVTextEncoderLoader=_stock("lt_audio", ["CLIP"], text_encoder=[ENCODER],
                                      ckpt_name=[CHECKPOINT], device=["default", "cpu"]),
        LTXVConditioning=_stock("lt", ["CONDITIONING", "CONDITIONING"], positive="CONDITIONING",
                                negative="CONDITIONING", frame_rate="FLOAT"),
        ImageScale=_node(["IMAGE"], image="IMAGE", width="INT", height="INT", crop=["center"],
                         upscale_method=["lanczos"]),
        LTXVPreprocess=_stock("lt", ["IMAGE"], image="IMAGE", img_compression="INT"),
        EmptyLTXVLatentVideo=_stock("lt", ["LATENT"], width="INT", height="INT",
                                    length="INT", batch_size="INT"),
        LTXVImgToVideoInplace=_stock("lt", ["LATENT"], image="IMAGE", vae="VAE", latent="LATENT",
                                     strength="FLOAT", bypass="BOOLEAN"),
        RandomNoise=_stock("custom_sampler", ["NOISE"], noise_seed="INT"),
        CFGGuider=_stock("custom_sampler", ["GUIDER"], model="MODEL", positive="CONDITIONING",
                         negative="CONDITIONING", cfg="FLOAT"),
        KSamplerSelect=_stock("custom_sampler", ["SAMPLER"], sampler_name=["euler"]),
        ManualSigmas=_stock("custom_sampler", ["SIGMAS"], sigmas="STRING"),
        SamplerCustomAdvanced=_stock("custom_sampler", ["LATENT", "LATENT"], noise="NOISE",
                                     guider="GUIDER", sampler="SAMPLER", sigmas="SIGMAS", latent_image="LATENT"),
    )
    return info


class LtxGraphTests(TestCase):
    def test_compact_graph_reduces_latent_and_preserves_export_size(self):
        graph = build(_ltx(),"A paper boat crosses a puddle.",128,_IMAGE,compact=True)
        latent = next(node["inputs"] for node in graph.values() if node["class_type"]=="EmptyLTXVLatentVideo")
        scales = [node["inputs"] for node in graph.values() if node["class_type"]=="ImageScale"]
        self.assertEqual((latent["width"],latent["height"]),(960,544))
        self.assertEqual((scales[-1]["width"],scales[-1]["height"]),(1280,704))

    def test_distilled_eight_step_video_only_path_to_one_five_second_file(self):
        info = _ltx()
        before = deepcopy(info)
        prompt = 'The river bends. "class_type": "Other"'
        graph = build(info, prompt, 128, _IMAGE)
        self.assertEqual(info, before)
        self.assertEqual(len(graph), 19)
        self.assertEqual(_inputs(graph, "LoadImage"), [dict(image=_IMAGE)])
        self.assertEqual(_inputs(graph, "CheckpointLoaderSimple"), [dict(ckpt_name=CHECKPOINT)])
        self.assertEqual(_inputs(graph, "LTXAVTextEncoderLoader"),
                         [dict(text_encoder=ENCODER, ckpt_name=CHECKPOINT, device="default")])
        self.assertEqual([n["text"] for n in _inputs(graph, "CLIPTextEncode")],
                         [prompt, "flicker, frame jitter, temporal warping, compression artifacts, watermark"])
        self.assertEqual(_inputs(graph, "LTXVConditioning")[0]["frame_rate"], 24)
        self.assertEqual(_inputs(graph, "EmptyLTXVLatentVideo"),
                         [dict(width=1280, height=704, length=121, batch_size=1)])
        self.assertEqual(_inputs(graph, "LTXVImgToVideoInplace")[0]["strength"], 0.7)
        self.assertEqual(_inputs(graph, "KSamplerSelect"), [dict(sampler_name="euler")])
        self.assertEqual(_inputs(graph, "CFGGuider")[0]["cfg"], 1)
        sigmas = _inputs(graph, "ManualSigmas")[0]["sigmas"]
        self.assertEqual([float(v) for v in sigmas.split(",")],
                         [1, .99375, .9875, .98125, .975, .909375, .725, .421875, 0])
        self.assertFalse(any("Audio" in n["class_type"] or "Lora" in n["class_type"] for n in graph.values()))
        node = graph["90"]
        self.assertEqual(node["inputs"]["codec"], "h264")
        self.assertEqual(node["inputs"]["format"], "mp4")
        for kind, key in (("SaveVideo", "video"), ("CreateVideo", "images"), ("ImageFromBatch", "image"),
                          ("VAEDecodeTiled", "samples"), ("SamplerCustomAdvanced", "noise")):
            self.assertEqual(node["class_type"], kind)
            index, slot = node["inputs"][key]
            self.assertEqual(slot, 0)
            node = graph[index]
        self.assertEqual(node, dict(class_type="RandomNoise", inputs=dict(noise_seed=128)))
        trim, = _inputs(graph, "ImageFromBatch")
        self.assertEqual((trim["batch_index"], trim["length"]), (0, 120))
        video, = _inputs(graph, "CreateVideo")
        self.assertEqual(video["fps"], 24)
        self.assertNotIn("audio", video)

    def test_enriches_brief_ideas_without_overriding_explicit_camera_direction(self):
        idea = "The camera pans across a lake at sunset"
        graph = build(_ltx(), idea, 8, _IMAGE)
        positive = _inputs(graph, "CLIPTextEncode")[0]["text"]
        self.assertEqual(positive.splitlines(), [
            idea, "Lighting: natural light consistent with the scene.",
            "Image quality: coherent detail and stable frames.",
        ])
        rebuilt = build(_ltx(), positive, 8, _IMAGE)
        self.assertEqual(rebuilt, graph)

    def test_current_nested_codec_and_combo_input(self):
        info = _ltx()
        info["LTXAVTextEncoderLoader"]["input"]["required"]["text_encoder"] = ["COMBO", {"options": [ENCODER]}]
        fields = info["SaveVideo"]["input"]["required"]
        del fields["codec"]
        codec = {"key": "h264", "inputs": {"required": {}}}
        mp4 = {"key": "mp4", "inputs": {"required": {"codec": ["COMFY_DYNAMICCOMBO_V3", {"options": [codec]}]}}}
        fields["format"] = ["COMFY_DYNAMICCOMBO_V3", {"options": [mp4]}]
        self.assertEqual(build(info, "Bridge", 0, _IMAGE)["90"]["inputs"]["format.codec"], "h264")
        codec["key"] = "av1"
        with self.assertRaisesRegex(ValueError, "format.codec"):
            build(info, "Bridge", 0, _IMAGE)

    def test_rejects_invalid_source_seed_and_script(self):
        info = _ltx()
        for source in (None, "../" + _IMAGE, _IMAGE + " [output]", "Relay_" + "0"*32 + ".png"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                build(info, "Bridge", 0, source)
        for seed in (True, -1, 2**64, 42.0):
            with self.subTest(seed=seed), self.assertRaises(ValueError):
                build(info, "Bridge", seed, _IMAGE)
        for prompt in (" ", "a" * 4001, "\0", None):
            with self.assertRaises(ValueError):
                build(info, prompt, 0, _IMAGE)

    def test_rejects_substitute_weights_custom_nodes_and_broken_links(self):
        for name, field in (("CheckpointLoaderSimple", "ckpt_name"), ("LTXAVTextEncoderLoader", "ckpt_name"),
                            ("LTXAVTextEncoderLoader", "text_encoder")):
            info = _ltx()
            info[name]["input"]["required"][field] = [["other.safetensors"]]
            with self.subTest(name=name, field=field), self.assertRaises(ValueError):
                build(info, "Bridge", 0, _IMAGE)
        for name, update in (("ManualSigmas", dict(python_module="custom_nodes.unrelated")),
                             ("LTXVConditioning", dict(output=["CONDITIONING"])),
                             ("RandomNoise", dict(output=["IMAGE"])),
                             ("LTXVImgToVideoInplace", dict(output_node=True)),
                             ("CFGGuider", dict(input=None)), ("LoadImage", dict(python_module="custom"))):
            info = _ltx()
            info[name].update(update)
            with self.subTest(name=name), self.assertRaises(ValueError):
                build(info, "Bridge", 0, _IMAGE)
