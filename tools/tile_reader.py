"""Read a 4 by 4 board from the selected client image. No screen access here."""
from io import BytesIO

import numpy as np
from PIL import Image


# Reference surface colors, with a small tolerance for JPEG compression.
_VALUES = (0, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048)
_RGB = np.array([(189,172,152), (238,228,218), (235,216,183), (242,177,121),
                 (246,145,95), (246,124,95), (246,94,59), (242,208,95),
                 (244,207,84), (246,205,73), (248,203,62), (250,201,51)],dtype=np.int16)


class Unclear(ValueError):
    """Never guess an empty square or send a key from an unrecognized view."""


def _lines(counts):
    indexes = np.flatnonzero(counts >= max(90, counts.max()*.68))
    if not len(indexes):
        return
    strips = np.split(indexes, np.where(np.diff(indexes)>1)[0]+1)
    centers = [(int(g[0])+int(g[-1]))/2 for g in strips if len(g)>=2]
    for i in range(len(centers)-4):
        five = centers[i:i+5]
        pitch = (five[-1]-five[0])/4
        if 32 <= pitch <= 260 and all(abs(v-pitch)<max(2,pitch*.035) for v in np.diff(five)):
            yield five[0],pitch


def _find(rgb):
    # A square has five continuous, evenly spaced horizontal and vertical dividers.
    pixels = rgb[::2,::2,:].astype(np.int16)
    mask = (np.max(abs(pixels-(155,138,121)),axis=2)<13)
    candidates = [(x*2,y*2,dx*2,dy*2) for x,dx in _lines(mask.sum(axis=0))
                  for y,dy in _lines(mask.sum(axis=1)) if abs(dx-dy) < max(1, dx*.025)]
    if len(candidates)!=1:
        raise Unclear("Cannot isolate one full 2048 grid. Keep the whole board visible.")
    return candidates[0]


def read(frame, grid=None):
    """Match divider lines, tile surfaces and contrasting numbers independently."""
    with Image.open(BytesIO(frame.jpeg)) as image:
        rgb = np.asarray(image.convert("RGB"))
    if grid is None:
        grid = _find(rgb)
    x,y,dx,dy = grid
    if min(x,y)<0 or x+4*dx>=rgb.shape[1] or y+4*dy>=rgb.shape[0]:
        raise Unclear("The board moved or changed size.")
    cross = rgb[np.ix_(np.rint(y+dy*np.arange(5)).astype(int),
                       np.rint(x+dx*np.arange(5)).astype(int))].astype(np.int16)
    if np.count_nonzero(np.max(abs(cross-(155,138,121)),axis=-1)<22)<21:
        raise Unclear("The board is obscured or has moved.")
    # Inspect eight patches per tile outside its center numeral.
    row,col = np.indices((4,4))
    xs = np.rint(x+dx*(col[:,:,None]+np.array([.2,.4,.6,.8]*2))).astype(int)
    ys = np.rint(y+dy*(row[:,:,None]+np.array([.19]*4+[.81]*4))).astype(int)
    samples = rgb[ys,xs].astype(np.int16)
    surface = np.median(samples,axis=2)
    if (np.max(abs(samples-surface[:,:,None,:]),axis=3)<13).sum(axis=2).min()<7:
        raise Unclear("A tile is moving or partly covered.")
    diff = np.linalg.norm(surface[:,:,None,:]-_RGB,axis=-1)
    indexes = diff.argmin(axis=-1)
    if diff.min(axis=-1).max()>12 or np.diff(np.partition(diff,1,axis=-1)[:,:,:2],axis=-1).min()<3:
        raise Unclear("A tile color is not clear enough to identify.")
    board = []
    for r,c in np.ndindex(4,4):
        center = rgb[round(y+dy*(r+.3)):round(y+dy*(r+.7)),
                     round(x+dx*(c+.17)):round(x+dx*(c+.83))]
        ink = np.mean(np.max(abs(center-surface[r,c]),axis=-1)>53)
        value = _VALUES[indexes[r,c]]
        if (value and ink<.02) or (not value and ink>.005):
            raise Unclear("The tile markings do not match the board.")
        board.append(value)
    if sum(bool(v) for v in board)<2:
        raise Unclear("Wait for the first tiles to appear.")
    return tuple(board), grid


def consistent(predicted, observed):
    """Only one newly occupied square may differ from the predicted slide."""
    if len(predicted)!=16 or len(observed)!=16:
        return False
    changes = [(a,b) for a,b in zip(predicted,observed) if a!=b]
    return len(changes)==1 and changes[0] in ((0,2),(0,4))
