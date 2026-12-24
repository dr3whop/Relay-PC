"""Synthetic color swatches with simple ink bars. No browser or live input."""
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
from PIL import Image

from tile_advisor import forecast
import tile_reader as reader


_SURFACES = dict(zip(reader._VALUES,reader._RGB))
_DIVIDER = (155,138,121)
_X, _Y = 58, 42
_VALUES = (2,0,4,8, 16,32,64,0, 128,256,512,1024, 0,2048,0,2)


def _swatches(values=_VALUES, pitch=96):
    pixels = np.full((_Y+4*pitch+36, _X+4*pitch+70, 3), 248, dtype=np.uint8)
    half = max(4, round(pitch*.05))
    pixels[_Y-half:_Y+4*pitch+half+1, _X-half:_X+4*pitch+half+1] = _DIVIDER
    for i,value in enumerate(values):
        row,col = divmod(i,4)
        x,y = _X+col*pitch, _Y+row*pitch
        pixels[y+half+1:y+pitch-half,x+half+1:x+pitch-half] = _SURFACES[value]
        if value:
            pixels[y+pitch*2//5:y+pitch*3//5,x+pitch*2//5:x+pitch*3//5] = 12
    return pixels


def _frame(pixels):
    data = BytesIO()
    with Image.fromarray(pixels) as image:
        image.save(data, "JPEG", quality=93, subsampling=0)
    return SimpleNamespace(jpeg=data.getvalue())


class TileReaderTests(TestCase):
    def test_rectangular_marks_decode_every_value_at_several_scales(self):
        for pitch in (72, 96, 125, 144):
            with self.subTest(pitch=pitch):
                actual, grid = reader.read(_frame(_swatches(pitch=pitch)))
                self.assertEqual(actual, _VALUES)
                for position, expected in zip(grid, (_X,_Y,pitch,pitch)):
                    self.assertAlmostEqual(position, expected, delta=1)

    def test_angled_gradient_distinguishes_128_from_256(self):
        # Independent readings from the upper and lower parts of each swatch.
        # The lower edge of 128 closely resembles the average surface of 256.
        colors = {128: ((241,209,106), (243,207,84)),
                  256: ((243,210,95), (244,204,73))}
        pitch = 96
        rows, cols = np.mgrid[6:91,6:91]/pitch
        grid = None
        for pair in ((128,256), (256,128)):
            values = pair + (0,)*14
            pixels = _swatches(values,pitch)
            for i,value in enumerate(pair):
                top, bottom = np.array(colors[value])
                mix = np.clip((rows-.19)/.62 + (cols-.5)*.08,0,1)
                x = _X+i*pitch
                pixels[_Y+6:_Y+91,x+6:x+91] = np.rint(top + mix[:,:,None]*(bottom-top))
                pixels[_Y+38:_Y+58,x+38:x+58] = 255
            actual, grid = reader.read(_frame(pixels),grid)
            self.assertEqual(actual,values)

    def test_cached_geometry_reads_changed_cells_and_proves_one_spawn(self):
        before = (0,2,2,0, 0,4,0,0, 0,8,8,16, 0,0,0,0)
        read, grid = reader.read(_frame(_swatches(before)))
        predicted, gain = forecast(read, "left")
        self.assertEqual(gain, 20)
        for added in (2,4):
            observed = (4,0,0,0, 4,0,0,0, 16,16,0,0, 0,0,added,0)
            actual, same = reader.read(_frame(_swatches(observed)),grid)
            self.assertEqual(actual,observed)
            self.assertEqual(same,grid)
            self.assertTrue(reader.consistent(predicted,actual))

    def test_empty_single_tile_and_incomplete_patterns_are_unclear(self):
        samples = (_swatches((0,)*16), _swatches((2,)+(0,)*15),
                   _swatches()[:-85], np.zeros((240,240,3),dtype=np.uint8))
        for i,pixels in enumerate(samples):
            with self.subTest(index=i), self.assertRaises(reader.Unclear):
                reader.read(_frame(pixels))

    def test_two_possible_grids_never_pick_the_first(self):
        pixels = _swatches()
        with self.assertRaises(reader.Unclear):
            reader.read(_frame(np.concatenate([pixels,pixels], axis=1)))

    def test_cached_geometry_rejects_resize_movement_or_obstruction(self):
        pixels = _swatches()
        _,grid = reader.read(_frame(pixels))
        covered = pixels.copy()
        covered[_Y-8:_Y+110,_X-8:_X+210] = 0
        for other in (_swatches(pitch=72),np.roll(pixels,30,axis=1),covered):
            with self.assertRaises(reader.Unclear):
                reader.read(_frame(other),grid)

    def test_missing_ink_or_ink_in_an_empty_cell_does_not_decode(self):
        for col, color in ((0,_SURFACES[2]),(1,0)):
            pixels = _swatches()
            x = _X+96*col
            pixels[_Y+30:_Y+66,x+30:x+66] = color
            with self.subTest(column=col),self.assertRaises(reader.Unclear):
                reader.read(_frame(pixels))

    def test_unknown_indistinct_or_occluded_colors_do_not_decode(self):
        midpoint = (_SURFACES[2]+_SURFACES[4])//2
        for stop, color in ((85,(0,0,255)), (85,midpoint), (28,(0,0,255))):
            pixels = _swatches()
            pixels[_Y+10:_Y+stop,_X+10:_X+85] = color
            pixels[_Y+40:_Y+55,_X+40:_X+55] = 0
            with self.subTest(stop=stop,color=str(color)),self.assertRaises(reader.Unclear):
                reader.read(_frame(pixels))

    def test_changed_occupied_cell_missing_extra_or_wrong_spawn_fails(self):
        predicted = (4,8,0,0)+(0,)*12
        for prefix in ((4,8,0,0), (4,8,2,4), (4,8,8,0), (4,4,0,0), (4,0,0,0), (2,8,0,2)):
            with self.subTest(prefix=prefix):
                self.assertFalse(reader.consistent(predicted,prefix+(0,)*12))

    def test_missing_or_extra_observation_cells_fail_even_with_one_valid_spawn(self):
        predicted = (4,8)+(0,)*14
        observed = (4,8,2)+(0,)*13
        for extra in (predicted[:-1],predicted+(0,)):
            self.assertFalse(reader.consistent(extra,observed))
        for extra in (observed[:-1],observed+(0,)):
            self.assertFalse(reader.consistent(predicted,extra))
