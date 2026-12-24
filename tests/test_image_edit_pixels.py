"""No providers or model calls. Compare pixels, geometry and failure behavior."""
from io import BytesIO
from unittest import TestCase, mock

from PIL import Image, ImageChops, ImageDraw, ImageFont

import image_edit_pixels as pixels
from model import Stopped


def png(image, **options):
    stream = BytesIO()
    image.save(stream, "PNG", **options)
    return stream.getvalue()


def edit(image, *actions, refs=None):
    raw = pixels.render(png(image), ".png", list(actions), refs or {}, lambda: False)
    with Image.open(BytesIO(raw)) as result:
        return result.copy()


class PixelEdits(TestCase):
    def test_disc_replacement_refines_rough_bounds_and_trims_reference_margin(self):
        scene = Image.new("RGB", (600, 300), "black")
        pen = ImageDraw.Draw(scene)
        pen.rectangle((40, 110, 260, 119), "white")
        pen.ellipse((350, 50, 549, 249), "orange")
        source = Image.new("RGB", (300, 300), "black")
        self.assertFalse(pixels.is_disc(png(source), ".png"))
        ImageDraw.Draw(source).ellipse((45, 45, 254, 254), "blue")
        self.assertTrue(pixels.is_disc(png(source), ".png"))
        output = edit(scene, dict(op="paste", shape="auto", box=[590, 220, 930, 835]),
                      refs={0: (png(source), ".png")})
        self.assertEqual(output.size, scene.size)
        for point in [(450, 150), (352, 150), (450, 247)]:
            self.assertEqual(output.getpixel(point), (0, 0, 255))
        self.assertEqual(output.getpixel((351, 51)), (0, 0, 0))
        self.assertLess(output.crop((320, 0, 600, 300)).getextrema()[0][1], 80)
        self.assertIsNone(ImageChops.difference(output, scene).crop((0, 0, 320, 300)).getbbox())
        self.assertEqual(scene.getpixel((450, 150)), (255, 165, 0))

    def test_shaded_disc_has_no_old_rim_on_uniform_background(self):
        scene = Image.new("RGB", (400, 220), "black")
        pen = ImageDraw.Draw(scene)
        pen.ellipse((200, 10, 399, 209), fill=(17, 8, 5))
        pen.ellipse((200, 10, 399, 193), fill="orange")
        source = Image.new("RGB", (220, 220), "blue")
        output = edit(scene, dict(op="paste", shape="ellipse", box=[490, 50, 990, 920]),
                      refs={0: (png(source), ".png")})
        self.assertEqual(output.getpixel((300, 205)), (0, 0, 255))

    def test_disc_and_lettering_recover_a_compressed_vertical_scale(self):
        scene = Image.new("RGB", (600, 300), "black")
        pen = ImageDraw.Draw(scene)
        pen.ellipse((330, 20, 589, 279), fill="orange")
        pen.rectangle((20, 65, 115, 81), fill="white")
        pen.rectangle((20, 138, 115, 158), fill="red")
        output = edit(scene, dict(op="paste", shape="ellipse", box=[550, 33, 983, 467]),
                      dict(op="text", box=[30, 220, 200, 275], text="Next", background="auto"),
                      refs={0: (png(Image.new("RGB", (200, 200), "blue")), ".png")})
        self.assertEqual(output.getpixel((450, 230)), (0, 0, 255))
        self.assertIsNone(ImageChops.difference(output, scene).crop((0, 0, 300, 120)).getbbox())
        self.assertFalse(any(color == (255, 0, 0) for _, color in output.crop((0, 120, 300, 200)).getcolors(1024)))

    def test_tall_reference_keeps_top_and_base_inside_circular_frame(self):
        scene = Image.new("RGB", (160, 160), "black")
        picture = Image.new("RGB", (80, 240), "#aaccff")
        pen = ImageDraw.Draw(picture)
        pen.rectangle((35, 10, 45, 25), "red")
        pen.rectangle((20, 215, 60, 230), "green")
        output = edit(scene, dict(op="paste", shape="ellipse", box=[0, 0, 1000, 1000]),
                      refs={0: (png(picture), ".png")})
        self.assertGreater(output.getpixel((80, 10))[0], 250)
        self.assertEqual(output.getpixel((80, 147)), (0, 128, 0))
        self.assertEqual(output.getpixel((0, 0)), (0, 0, 0))
        self.assertTrue(0 < output.getpixel((20, 80))[2] < 255)

    def test_alpha_and_reference_index_and_ellipse_mask(self):
        scene = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
        source = Image.new("RGBA", scene.size, (0, 0, 255, 128))
        output = edit(scene, dict(op="fill", color="red", box=[0, 0, 500, 1000]),
                      dict(op="paste", shape="ellipse", box=[0, 0, 1000, 1000]),
                      refs={1: (png(source), ".png")})
        self.assertEqual(output.getpixel((35, 50)), (127, 0, 128, 255))
        self.assertEqual(output.getpixel((70, 50)), (0, 0, 255, 128))
        self.assertEqual(output.getpixel((0, 0)), (255, 0, 0, 255))
        self.assertEqual(output.getpixel((99, 0)), (0, 0, 0, 0))

    def test_crop_rotate_flip_and_aspect_scaled_resize_use_current_dimensions(self):
        base = Image.new("RGB", (100, 40), "white")
        output = edit(base, dict(op="crop", box=[500, 0, 1000, 1000]),
                      dict(op="fill", color="#0000ff", box=[0, 0, 500, 500]),
                      dict(op="rotate", degrees=90), dict(op="flip", axis="horizontal"),
                      dict(op="resize", width=80))
        self.assertEqual(output.size, (80, 100))
        self.assertEqual(output.getpixel((10, 10)), (0, 0, 255))
        self.assertEqual(output.getpixel((60, 10)), (255, 255, 255))
        self.assertEqual(output.getpixel((10, 70)), (255, 255, 255))

    def test_text_replacement_and_erase_use_surround_and_keep_outside_pixels(self):
        scene = Image.new("RGB", (300, 100), "#102030")
        pen = ImageDraw.Draw(scene)
        pen.rectangle((40, 30, 119, 68), "red")
        pen.rectangle((190, 30, 265, 68), "blue")
        output = edit(scene, dict(op="text", box=[100, 200, 450, 800], background="auto", text="Hello"),
                      dict(op="erase", box=[600, 200, 900, 800]))
        self.assertEqual(output.getpixel((190, 30)), (16, 32, 48))
        self.assertEqual(output.getpixel((290, 85)), (16, 32, 48))
        self.assertTrue(output.crop((30, 20, 135, 80)).getextrema()[0][1] > 200)
        self.assertFalse(any(rgb == (255, 0, 0) for _, rgb in output.getcolors(maxcolors=1000)))

    def test_partial_word_box_clears_only_the_intersected_line_and_word(self):
        scene = Image.new("RGB", (600, 320), "black")
        draw = ImageDraw.Draw(scene)
        draw.rectangle((35, 125, 190, 155), "white")
        draw.rectangle((37, 174, 67, 201), "yellow")
        draw.rectangle((72, 178, 132, 201), "yellow")
        draw.rectangle((145, 174, 196, 201), "yellow")
        output = edit(scene, dict(op="text", text="Next", box=[65, 540, 215, 650], background="auto"))
        for region in ((0, 0, 600, 170), (140, 170, 600, 320)):
            self.assertIsNone(ImageChops.difference(output, scene).crop(region).getbbox())
        self.assertEqual(output.crop((20, 170, 140, 215)).getextrema()[2][1], 255)
        self.assertFalse(any(pixel == (255, 255, 0) for _, pixel in
                             output.crop((20, 170, 140, 215)).getcolors(maxcolors=1000)))

    def test_selected_word_is_replaced_even_when_box_cuts_its_left_edge(self):
        scene = Image.new("RGB", (1200, 640), "black")
        try:
            font = ImageFont.truetype("segoeuib.ttf", 80)
        except OSError:
            font = ImageFont.load_default(size=80)
        ImageDraw.Draw(scene).text((70, 225), "Future of\nMars", fill="white", font=font)
        output = edit(scene, dict(op="text", text="Earth", box=[65, 540, 215, 650],
                                  color="red", background="auto"))
        self.assertIsNone(ImageChops.difference(output, scene).crop((0, 0, 1200, 315)).getbbox())
        self.assertEqual(output.crop((0, 325, 1200, 430)).getextrema()[1][1], 0)

    def test_flat_background_and_selective_recolor(self):
        scene = Image.new("RGB", (100, 100), "white")
        pen = ImageDraw.Draw(scene)
        pen.rectangle((20, 20, 49, 79), "red")
        pen.rectangle((50, 20, 79, 79), "green")
        output = edit(scene, {"op": "recolor", "from": "#ff0000", "color": "blue"}, dict(op="background"))
        self.assertEqual(output.getpixel((0, 0))[3], 0)
        self.assertEqual(output.getpixel((35, 35)), (0, 0, 255, 255))
        self.assertEqual(output.getpixel((65, 35)), (0, 128, 0, 255))
        solid = edit(scene, dict(op="background", color="yellow"))
        self.assertEqual(solid.getpixel((0, 0)), (255, 255, 0))
        pen.rectangle((0, 0, 49, 99), "black")
        with self.assertRaisesRegex(ValueError, "too complex"):
            edit(scene, dict(op="background"))

    def test_effects_are_local_and_opaque_content_stays_opaque(self):
        base = Image.new("RGB", (80, 40), (180, 120, 20))
        ImageDraw.Draw(base).rectangle((11, 11, 25, 24), (10, 45, 20))
        for op in ("blur", "pixelate", "grayscale", "invert", "brightness", "contrast", "saturation",
                   "sharpness", "autocontrast", "tint"):
            with self.subTest(op=op):
                output = edit(base, dict(op=op, factor=.6, color="red", box=[0, 0, 500, 1000]))
                changed = ImageChops.difference(base, output).getbbox()
                self.assertIsNotNone(changed)
                self.assertLessEqual(changed[2], 40)

    def test_orientation_applied_and_exif_stripped(self):
        exif = Image.Exif()
        exif[274], exif[315] = 6, "Private"
        raw = png(Image.new("RGB", (30, 10), "green"), exif=exif)
        output = pixels.render(raw, ".png", [dict(op="invert")], {}, lambda: False)
        with Image.open(BytesIO(output)) as result:
            self.assertEqual(result.size, (10, 30))
            self.assertEqual(result.format, "PNG")
            self.assertFalse(result.getexif())

    def test_bad_steps_empty_result_and_limits_reject_the_entire_edit(self):
        base = Image.new("RGB", (64, 64), "white")
        for step in (None, [], {}, {"op": []}, {"op": "exec"}, {"op": "paste", "box": [0, 0, 500, 500]},
                     {"op": "crop", "box": [0, 500, 500, 0]}, {"op": "fill", "color": "red"},
                     {"op": "blur", "box": [False, 1, 500, 500]}, {"op": "rotate", "degrees": 91},
                     {"op": "flip", "axis": "diagonal"}, {"op": "resize", "height": 0},
                     {"op": "resize", "width": 8192, "height": 8192},
                     {"op": "brightness", "factor": float("nan")}, {"op": "sharpness", "factor": True},
                     {"op": "text", "text": "X"*181, "box": [0, 0, 500, 500]},
                     {"op": "fill", "color": "url(unsafe)", "box": [0, 0, 1000, 1000]}):
            with self.subTest(step=step), self.assertRaises(ValueError):
                edit(base, dict(op="invert"), step)
        with self.assertRaisesRegex(ValueError, "No pixels changed"):
            edit(base, dict(op="invert"), dict(op="invert"))
        with self.assertRaises(ValueError):
            edit(base, *([dict(op="invert")] * 13))
        with mock.patch.object(pixels, "SIZES", 20), self.assertRaisesRegex(ValueError, "8 MB"):
            edit(base, dict(op="invert"))
        with self.assertRaises(ValueError):
            pixels.render(b"bad", ".png", [dict(op="invert")], {}, lambda: False)

    def test_cancel_during_sequence_and_before_return(self):
        raw = png(Image.new("RGB", (64, 64), "white"))
        for point in (0, 1, 2, 3):
            stop = mock.Mock(side_effect=[False] * point + [True])
            with self.subTest(point=point), self.assertRaises(Stopped):
                pixels.render(raw, ".png", [dict(op="invert")], {}, stop)
