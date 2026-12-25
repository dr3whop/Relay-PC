"""Synthetic ComfyUI stock node schemas only. No server, GPU or model files."""
import copy
from unittest import TestCase

from comfy_auto import FILES, MissingModels, build


_IMAGE = "Relay_" + "ab"*16 + ".png"
_KJ = ["Wan2_2-T2V-A14B_HIGH_fp8_e4m3fn_scaled_KJ.safetensors",
       "Wan2_2-T2V-A14B-LOW_fp8_e4m3fn_scaled_KJ.safetensors"]
_ADAPTERS = [f"wan2.2_i2v_lightx2v_4steps_lora_v1_{level}_noise.safetensors"
             for level in ("high","low")]
_PROMPT = 'A little blue sailboat, "90": {"class_type": "Other"}'


def _node(outputs, **fields):
    return dict(input={"required":{k:[v] for k,v in fields.items()}},output=outputs)


def _info():
    common = dict(model="MODEL",latent_image="LATENT",positive="CONDITIONING",negative="CONDITIONING",
                  sampler_name=["euler"],scheduler=["normal","simple"],steps="INT",cfg="FLOAT")
    size = dict(width="INT",height="INT",batch_size="INT")
    image_to_video = _node(["CONDITIONING","CONDITIONING","LATENT"],**size,length="INT",
                           positive="CONDITIONING",negative="CONDITIONING",vae="VAE")
    image_to_video["input"]["optional"] = {"start_image":["IMAGE"]}
    return {
        "UNETLoader": _node(["MODEL"],unet_name=[FILES[k] for k in FILES if "2v_" in k],weight_dtype=["default"]),
        "CLIPLoader": _node(["CLIP"],clip_name=[FILES["text"]],type=["wan"]),
        "VAELoader": _node(["VAE"],vae_name=[FILES["vae"]]),
        "LoraLoaderModelOnly": _node(["MODEL"],model="MODEL",lora_name=_ADAPTERS.copy(),strength_model="FLOAT"),
        "CLIPTextEncode": _node(["CONDITIONING"],clip="CLIP",text="STRING"),
        "ModelSamplingSD3": _node(["MODEL"],model="MODEL",shift="FLOAT"),
        "EmptyHunyuanLatentVideo": _node(["LATENT"],**size,length="INT"),
        "WanImageToVideo": image_to_video,
        "KSamplerAdvanced": _node(["LATENT"],**common,noise_seed="INT",start_at_step="INT",end_at_step="INT",
                                  add_noise=["enable","disable"],return_with_leftover_noise=["enable","disable"]),
        "VAEDecode": _node(["IMAGE"],samples="LATENT",vae="VAE"),
        "VAEDecodeTiled": _node(["IMAGE"],samples="LATENT",vae="VAE",tile_size="INT",overlap="INT",
                                temporal_size="INT",temporal_overlap="INT"),
        "ImageFromBatch": _node(["IMAGE"],image="IMAGE",batch_index="INT",length="INT"),
        "LoadImage": _node(["IMAGE","MASK"],image=[_IMAGE]),
        "SaveImage": _node([],images="IMAGE",filename_prefix="STRING"),
        "CreateVideo": _node(["VIDEO"],images="IMAGE",fps="FLOAT"),
        "SaveVideo": _node(["VIDEO"],video="VIDEO",filename_prefix="STRING",format=["mp4"],codec=["h264"]),
        "CheckpointLoaderSimple": _node(["MODEL","CLIP","VAE"],ckpt_name=["unrelated.safetensors"]),
        "EmptyLatentImage": _node(["LATENT"],**size),
        "KSampler": _node(["LATENT"],**common,seed="INT",denoise="FLOAT"),
    }


def _inputs(graph, name):
    return [n["inputs"] for n in graph.values() if n["class_type"] == name]


class AutomaticGraphsTests(TestCase):
    def setUp(self):
        self.info = _info()
        self.unets = self.info["UNETLoader"]["input"]["required"]["unet_name"][0]
        self.checkpoints = self.info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]

    def build(self, kind="image", source=None, seconds=None):
        before = copy.deepcopy(self.info)
        graph = build(self.info,kind,_PROMPT,141,source,video_seconds=seconds)
        self.assertEqual(self.info,before)
        sink = "SaveImage" if kind in ("image","keyframe") else "SaveVideo"
        self.assertEqual(graph["90"]["class_type"],sink)
        self.assertEqual(graph["90"]["inputs"]["filename_prefix"],"Relay")
        self.assertEqual([i for i,n in graph.items() if n["class_type"].startswith("Save")],["90"])
        seen = set()
        def walk(nid):
            if nid in seen:
                return
            seen.add(nid)
            for link in graph[nid]["inputs"].values():
                if isinstance(link,list):
                    self.assertLess(int(link[0]),int(nid))
                    walk(link[0])
        walk("90")
        self.assertEqual(set(graph),seen)
        self.assertEqual(_inputs(graph,"CLIPTextEncode")[0]["text"],_PROMPT)
        return graph

    def test_wan_enriches_brief_video_ideas_with_artifact_only_negatives(self):
        idea = "  sunset over a lake  "
        for kind, source in (("video", None), ("animate", _IMAGE)):
            with self.subTest(kind=kind):
                positive, negative = _inputs(build(self.info, kind, idea, 17, source), "CLIPTextEncode")
                self.assertEqual(positive["text"].splitlines(), [
                    idea, "Camera motion: slow, steady movement.",
                    "Lighting: natural light consistent with the scene.",
                    "Image quality: coherent detail and stable frames.",
                ])
                self.assertEqual(negative["text"],
                                 "flicker, frame jitter, temporal warping, compression artifacts, watermark")
        self.assertEqual(_inputs(build(self.info, "image", idea, 17), "CLIPTextEncode")[0]["text"], idea)

    def test_wan_keeps_explicit_direction_and_detailed_prompts(self):
        idea = "Locked-off shot of a candlelit lake"
        positive = _inputs(build(self.info, "video", idea, 17), "CLIPTextEncode")[0]["text"]
        self.assertEqual(positive.splitlines(), [idea, "Image quality: coherent detail and stable frames."])
        for idea in ("Camera: fixed\nLighting: neon", "lake " * 21, "lake" + " " * 3996):
            self.assertEqual(_inputs(build(self.info, "video", idea, 17), "CLIPTextEncode")[0]["text"], idea)

    def test_one_frame_still_prefers_exact_checkpoint_and_never_uses_unknown_weights(self):
        graph = self.build()
        self.assertEqual(_inputs(graph,"EmptyHunyuanLatentVideo")[0]["length"],1)
        self.assertEqual(_inputs(graph,"CheckpointLoaderSimple"),[])
        self.checkpoints.append("sd_xl_base_1.0.safetensors")
        self.unets.clear()
        del self.info["CLIPLoader"],self.info["VAELoader"]
        graph = self.build()
        self.assertEqual(_inputs(graph,"CheckpointLoaderSimple"),[{"ckpt_name":self.checkpoints[-1]}])
        self.assertEqual(_inputs(graph,"KSampler")[0]["seed"],141)
        self.assertFalse(_inputs(graph,"UNETLoader"))

    def test_local_kj_t2v_pair_and_matching_halfway_sampler(self):
        self.unets[:] = _KJ
        graph = self.build("video")
        self.assertEqual([n["unet_name"] for n in _inputs(graph,"UNETLoader")],_KJ)
        high,low = _inputs(graph,"KSamplerAdvanced")
        self.assertEqual((high["start_at_step"],high["end_at_step"],low["start_at_step"],low["end_at_step"]),
                         (0,6,6,12))
        self.assertEqual((high["add_noise"],low["add_noise"]),("enable","disable"))
        self.assertEqual((high["return_with_leftover_noise"],low["return_with_leftover_noise"]),("enable","disable"))
        self.assertEqual(_inputs(graph,"EmptyHunyuanLatentVideo")[0]["length"],17)
        self.assertEqual(set(_inputs(graph,"CreateVideo")[0]),{"images","fps"})
        self.assertEqual(graph["90"]["inputs"]["format"],"mp4")
        self.assertEqual(graph["90"]["inputs"]["codec"],"h264")

    def test_cinematic_reference_uses_one_full_size_wan_frame_without_video_adapters(self):
        self.checkpoints.append("sd_xl_base_1.0.safetensors")
        self.unets[:] = _KJ
        self.info["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0].extend(
            f"wan2.2_t2v_lightx2v_4steps_lora_v1.1_{level}_noise.safetensors" for level in ("high","low"))
        del self.info["SaveVideo"],self.info["VAEDecodeTiled"],self.info["ImageFromBatch"]
        graph = self.build("keyframe")
        self.assertEqual(_inputs(graph,"EmptyHunyuanLatentVideo"),
                         [dict(width=832,height=480,length=1,batch_size=1)])
        self.assertEqual([n["unet_name"] for n in _inputs(graph,"UNETLoader")],_KJ)
        self.assertEqual([n["steps"] for n in _inputs(graph,"KSamplerAdvanced")],[20,20])
        self.assertFalse(_inputs(graph,"LoraLoaderModelOnly"))
        with self.assertRaises(ValueError):
            self.build("keyframe",_IMAGE)
        with self.assertRaises(ValueError):
            self.build("keyframe",seconds=5)

    def test_cinematic_wan_profiles_use_native_720p_and_explicit_adapter_policy(self):
        for mode, steps in (("wan",4),("wan-full",20)):
            graph = build(self.info,"animate",_PROMPT,141,_IMAGE,video_seconds=5,cinema=mode)
            latent, = _inputs(graph,"WanImageToVideo")
            self.assertEqual((latent["width"],latent["height"],latent["length"]),(1280,720,81))
            self.assertEqual(len(_inputs(graph,"LoraLoaderModelOnly")), 2 if steps==4 else 0)
            self.assertEqual([n["steps"] for n in _inputs(graph,"KSamplerAdvanced")],[steps,steps])
        graph = build(self.info,"keyframe",_PROMPT,141,cinema="wan")
        self.assertEqual(_inputs(graph,"EmptyHunyuanLatentVideo")[0],
                         dict(width=1280,height=720,length=1,batch_size=1))
        for kind,seconds,mode in (("image",None,"wan"),("video",1,"wan"),("video",10,"wan-full"),
                                  ("video",5,"ltx"),("keyframe",None,"../file")):
            with self.assertRaises(ValueError):
                build(self.info,kind,_PROMPT,141,video_seconds=seconds,cinema=mode)

    def test_dynamic_mp4_codec_follows_comfy_v3_nested_choice(self):
        fields = self.info["SaveVideo"]["input"]["required"]
        del fields["codec"]
        codec = {"key":"h264","inputs":{"required":{}}}
        mp4 = {"key":"mp4","inputs":{"required":{"codec":["COMFY_DYNAMICCOMBO_V3",{"options":[codec]}]}}}
        fields["format"] = ["COMFY_DYNAMICCOMBO_V3",{"options":[mp4]}]
        self.assertEqual(self.build("video")["90"]["inputs"]["format.codec"],"h264")
        codec["key"] = "av1"
        with self.assertRaisesRegex(ValueError,"format.codec"):
            self.build("video")

    def test_preview_keeps_17_frames_and_needs_no_tiled_decode_or_trim(self):
        del self.info["VAEDecodeTiled"],self.info["ImageFromBatch"]
        for kind in ("video","animate"):
            graph = self.build(kind)
            self.assertEqual(graph,self.build(kind,seconds=1))
            generated = "WanImageToVideo" if kind=="animate" else "EmptyHunyuanLatentVideo"
            latent = _inputs(graph,generated)[0]
            self.assertEqual((latent["length"],latent["width"],latent["height"]), (17,416,240))
            self.assertEqual(_inputs(graph,"CreateVideo")[0]["fps"],16)

    def test_long_clips_decode_in_windows_and_trim_only_the_last_wan_frame(self):
        for kind,source in (("video",None),("animate",None),("animate",_IMAGE)):
            for seconds in (5,10):
                with self.subTest(kind=kind,source=source,seconds=seconds):
                    graph = self.build(kind,source,seconds)
                    generated = "WanImageToVideo" if kind=="animate" else "EmptyHunyuanLatentVideo"
                    latent = _inputs(graph,generated)[0]
                    self.assertEqual((latent["length"], latent["width"], latent["height"]), (16*seconds+1,832,480))
                    if kind=="video":
                        self.assertEqual([n["steps"] for n in _inputs(graph,"KSamplerAdvanced")], [20,20])
                    if kind=="animate" and not source:
                        self.assertEqual(_inputs(graph,"EmptyHunyuanLatentVideo")[0]["length"],1)
                        self.assertEqual(len(_inputs(graph,"VAEDecode")),1)
                    create, = _inputs(graph,"CreateVideo")
                    trim, = _inputs(graph,"ImageFromBatch")
                    decode, = _inputs(graph,"VAEDecodeTiled")
                    self.assertEqual(graph[create["images"][0]]["inputs"],trim)
                    self.assertEqual(graph[trim["image"][0]]["inputs"],decode)
                    self.assertEqual((trim["batch_index"],trim["length"],create["fps"]),(0,16*seconds,16))
                    self.assertEqual(trim["length"]/create["fps"],seconds)
                    self.assertTrue(0<decode["temporal_overlap"]<decode["temporal_size"]<trim["length"])
                    self.assertNotIn("audio",create)

    def test_invalid_duration_or_incompatible_stock_nodes_fail_before_model_setup(self):
        self.unets.clear()
        for seconds in (True,False,0,-1,2,4,5.0,"10",11,[],{}):
            with self.subTest(seconds=seconds), self.assertRaisesRegex(ValueError,"seconds"):
                self.build("video",seconds=seconds)
        with self.assertRaisesRegex(ValueError,"seconds"):
            self.build("image",seconds=5)
        self.info["ImageFromBatch"]["python_module"] = "custom_nodes.other"
        with self.assertRaisesRegex(ValueError,"ImageFromBatch"):
            self.build("animate",seconds=10)
        self.info["ImageFromBatch"]["python_module"] = "comfy_extras.nodes_images"
        del self.info["VAEDecodeTiled"]
        with self.assertRaisesRegex(ValueError,"VAEDecodeTiled"):
            self.build("video",seconds=5)

    def test_long_clip_respects_installed_stock_length_limits(self):
        self.info["WanImageToVideo"]["input"]["required"]["length"].append({"max":81})
        self.build("animate",seconds=5)
        with self.assertRaisesRegex(ValueError,"WanImageToVideo.length"):
            self.build("animate",seconds=10)
        self.info["ImageFromBatch"]["input"]["required"]["length"].append({"max":80})
        with self.assertRaisesRegex(ValueError,"ImageFromBatch.length"):
            self.build("video",seconds=10)

    def test_animate_without_source_wires_internal_decode_straight_into_i2v(self):
        graph = self.build("animate")
        self.assertFalse(_inputs(graph,"LoadImage"))
        self.assertEqual(len(_inputs(graph,"VAEDecode")),2)
        start = _inputs(graph,"WanImageToVideo")[0]["start_image"]
        self.assertEqual(graph[start[0]]["class_type"],"VAEDecode")
        self.assertEqual([n["steps"] for n in _inputs(graph,"KSamplerAdvanced")],[12,12,4,4])
        self.assertEqual([n["lora_name"] for n in _inputs(graph,"LoraLoaderModelOnly")],_ADAPTERS)

    def test_uploaded_png_needs_only_i2v_and_disables_incomplete_lora_pair(self):
        self.unets[:] = [FILES["i2v_high"],FILES["i2v_low"]]
        self.info["LoraLoaderModelOnly"]["input"]["required"]["lora_name"][0].pop()
        self.checkpoints.append("v1-5-pruned-emaonly.safetensors")
        graph = self.build("animate",_IMAGE)
        self.assertEqual(_inputs(graph,"LoadImage"),[{"image":_IMAGE}])
        self.assertFalse(_inputs(graph,"CheckpointLoaderSimple"))
        self.assertFalse(_inputs(graph,"LoraLoaderModelOnly"))
        self.assertEqual([n["steps"] for n in _inputs(graph,"KSamplerAdvanced")],[12,12])

    def test_standard_checkpoint_can_seed_an_animation_without_t2v(self):
        self.checkpoints.append("v1-5-pruned-emaonly.safetensors")
        self.unets[:] = [FILES["i2v_high"],FILES["i2v_low"]]
        graph = self.build("animate")
        self.assertEqual(len(_inputs(graph,"KSampler")),1)
        self.assertEqual(len(_inputs(graph,"KSamplerAdvanced")),2)

    def test_missing_roles_never_combine_mismatched_or_unrelated_weights(self):
        self.unets[:] = [_KJ[0],FILES["t2v_low"],"../"+FILES["i2v_high"],"other.gguf"]
        self.info["CLIPLoader"]["input"]["required"]["clip_name"] = ["COMBO",{"options":[]}]
        self.info["VAELoader"]["input"]["required"]["vae_name"][0].clear()
        with self.assertRaises(MissingModels) as failure:
            self.build("animate")
        self.assertEqual(failure.exception.roles,("t2v_high","i2v_high","i2v_low","vae","text"))
        with self.assertRaises(MissingModels) as failure:
            self.build("animate",_IMAGE)
        self.assertEqual(failure.exception.roles,("i2v_high","i2v_low","vae","text"))

    def test_nested_models_keep_exact_stock_options_in_all_loaders(self):
        self.unets[:] = ["Wan\\2.2\\"+n for n in self.unets]
        clip = "text/wan/"+FILES["text"]
        vae = "Wan 2.1\\"+FILES["vae"]
        loras = ["Local/Wan/"+n for n in _ADAPTERS]
        self.info["CLIPLoader"]["input"]["required"]["clip_name"] = ["COMBO",{"options":[clip]}]
        self.info["VAELoader"]["input"]["required"]["vae_name"] = [[vae]]
        self.info["LoraLoaderModelOnly"]["input"]["required"]["lora_name"] = [loras]
        graph = self.build("animate")
        self.assertEqual([n["unet_name"] for n in _inputs(graph,"UNETLoader")],self.unets)
        self.assertEqual(_inputs(graph,"CLIPLoader")[0]["clip_name"],clip)
        self.assertEqual(_inputs(graph,"VAELoader")[0]["vae_name"],vae)
        self.assertEqual([n["lora_name"] for n in _inputs(graph,"LoraLoaderModelOnly")],loras)
        self.checkpoints.append("Stills\\sd_xl_base_1.0.safetensors")
        still = self.build()
        self.assertEqual(_inputs(still,"CheckpointLoaderSimple")[0]["ckpt_name"],self.checkpoints[-1])
        self.assertEqual(_inputs(still,"EmptyLatentImage")[0]["width"],1024)
        self.unets[:] = ["kj/"+n for n in _KJ]
        self.assertEqual([n["unet_name"] for n in _inputs(self.build("video"),"UNETLoader")],self.unets)

    def test_prefer_root_over_duplicates_and_reject_ambiguous_or_nonlocal_models(self):
        high = FILES["t2v_high"]
        self.unets.extend(["One/"+high,"Two\\"+high])
        self.assertEqual(_inputs(self.build("video"),"UNETLoader")[0]["unet_name"],high)
        self.unets.remove(high)
        with self.assertRaisesRegex(ValueError,"Multiple ComfyUI folders"):
            self.build("video")
        for prefix in ("../","C:\\","\\\\server\\","/","a//","./","a\\..\\","a\0/",".. /"):
            self.unets[:] = [FILES["t2v_low"],prefix+high]
            with self.subTest(prefix=prefix), self.assertRaises(MissingModels) as failure:
                self.build("video")
            self.assertEqual(failure.exception.roles,("t2v_high",))

    def test_malformed_schemas_fail_without_a_model_download_request(self):
        for name,update in (("SaveImage",dict(python_module="custom_nodes.unknown")),
                            ("VAEDecode",dict(output=["VIDEO"])),
                            ("KSamplerAdvanced",dict(output_node=True)),
                            ("CLIPLoader",dict(input={"required":{"clip_name":["STRING"]}}))):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError,"stock ComfyUI"):
                build({**self.info,name:{**self.info[name],**update}},"image","Test",7)
        self.info["EmptyHunyuanLatentVideo"]["input"]["required"]["length"].append({"min":5})
        with self.assertRaisesRegex(ValueError,"length"):
            self.build()

    def test_reject_unlisted_sources_paths_and_invalid_prompt_or_seed(self):
        for source in (_IMAGE.upper(),"../"+_IMAGE,"C:\\"+_IMAGE,"Relay_"+"0"*32+".png",_IMAGE+" [output]",7):
            with self.assertRaises(ValueError):
                self.build("animate",source)
        with self.assertRaises(ValueError):
            self.build("video",_IMAGE)
        for value in (True,-1,2**64,"12"):
            with self.assertRaises(ValueError):
                build(self.info,"image",_PROMPT,value)
        for text in (" ","a\0b","a"*4001,False):
            with self.assertRaises(ValueError):
                build(self.info,"image",text,0)
