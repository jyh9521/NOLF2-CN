#!/usr/bin/env python3
"""Redraw the text inside game images in Chinese.

  python tools/images.py --game <game folder> --output <folder>            standard set
  python tools/images.py --game <game folder> --hd --output <folder>       set for the HD texture pack

The three Upscale.PART*.REZ files are looked for in --pack, by default Custom/Mods/Modernizer.

translations/images.txt lists every image with the place of each text, the original and the Chinese.
For each text the letters are masked, the background below them is rebuilt from the surrounding
texture, and the Chinese is drawn with the colours, outline, shadow and wear of the original.
See translations/README.md for the format.
"""

from __future__ import annotations

import hashlib
import os
import argparse
import io
import math
import struct
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).parent))
import rez  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets/image-fonts"
GAME = ("GAME.REZ", "GAME2.REZ", "MapPack001.rez", "MapPack002.rez", "Update_v1x3.rez")
HD = ("Upscale.PART1.REZ", "Upscale.PART2.REZ", "Upscale.PART3.REZ")
FACES = {name: f"{name.upper()}.ttf" for name in
         ("sans", "serif", "groovy", "fun", "deco", "brush", "hand", "marker", "slant")}


# --- DTX ---------------------------------------------------------------------------------------

def dtx_read(data: bytes) -> np.ndarray:
    width, height = struct.unpack_from("<2H", data, 8)
    bpp = data[26] or 3
    if bpp == 3:
        image = Image.frombytes("RGBA", (width, height), data[164:164 + width * height * 4], "raw", "BGRA")
    else:
        size = ((width + 3) // 4) * ((height + 3) // 4) * (8 if bpp == 4 else 16)
        image = Image.frombytes("RGBA", (width, height), data[164:164 + size], "bcn", bpp - 3)
    return np.asarray(image, np.float32)


def bc_colour(blocks: np.ndarray) -> np.ndarray:
    """Encode N x 16 x 3 colours as four-colour BC1 blocks."""
    mean = blocks.mean(1, keepdims=True)
    centred = blocks - mean
    cov = np.einsum("nij,nik->njk", centred, centred)
    axis = np.ones((len(blocks), 3), np.float32)
    for _ in range(6):
        axis = np.einsum("njk,nk->nj", cov, axis) + 1e-6
        axis /= np.linalg.norm(axis, axis=1, keepdims=True)
    t = np.einsum("nij,nj->ni", centred, axis)
    ends = [mean[:, 0] + axis * t.max(1, keepdims=True), mean[:, 0] + axis * t.min(1, keepdims=True)]
    scale = np.array([31, 63, 31], np.float32)
    weights = np.array([1, 0, 2 / 3, 1 / 3], np.float32)

    def quantise(pair):
        q = [np.clip(np.rint(e * scale / 255), 0, scale).astype(np.int64) for e in pair]
        c = [(e[:, 0] << 11) | (e[:, 1] << 5) | e[:, 2] for e in q]
        swap = c[0] < c[1]
        a, b = np.where(swap, c[1], c[0]), np.where(swap, c[0], c[1])
        qa, qb = np.where(swap[:, None], q[1], q[0]), np.where(swap[:, None], q[0], q[1])
        pal = (qa[:, None] * weights[:, None] + qb[:, None] * (1 - weights[:, None])) * 255 / scale
        d = ((blocks[:, :, None] - pal[:, None]) ** 2).sum(-1)
        index = d.argmin(-1)
        index[a == b] = 0
        return a, b, index, d.min(-1).sum(-1)

    best = quantise(ends)
    w = weights[best[2]]
    aa, bb, ab = (w * w).sum(1), ((1 - w) ** 2).sum(1), (w * (1 - w)).sum(1)
    det = aa * bb - ab * ab
    ok = np.abs(det) > 1e-3
    det = np.where(ok, det, 1)[:, None]
    ax, bx = np.einsum("ni,nij->nj", w, blocks), np.einsum("ni,nij->nj", 1 - w, blocks)
    refined = [np.where(ok[:, None], (ax * bb[:, None] - bx * ab[:, None]) / det, ends[0]),
               np.where(ok[:, None], (bx * aa[:, None] - ax * ab[:, None]) / det, ends[1])]
    other = quantise([np.clip(e, 0, 255) for e in refined])
    use = other[3] < best[3]
    a, b = np.where(use, other[0], best[0]), np.where(use, other[1], best[1])
    index = np.where(use[:, None], other[2], best[2])
    bits = (index.astype(np.uint64) << (np.arange(16, dtype=np.uint64) * np.uint64(2))).sum(1)
    out = np.zeros(len(blocks), [("a", "<u2"), ("b", "<u2"), ("i", "<u4")])
    out["a"], out["b"], out["i"] = a, b, bits
    return out.view("u1").reshape(-1, 8)


def bc3_alpha(alpha: np.ndarray) -> np.ndarray:
    high, low = np.rint(alpha.max(1)).astype(np.int64), np.rint(alpha.min(1)).astype(np.int64)
    k = np.array([7, 0, 6, 5, 4, 3, 2, 1]) / 7
    pal = high[:, None] * k + low[:, None] * (1 - k)
    index = np.abs(alpha[:, :, None] - pal[:, None]).argmin(-1).astype(np.uint64)
    index[high == low] = 0
    bits = (index << (np.arange(16, dtype=np.uint64) * np.uint64(3))).sum(1) << np.uint64(16)
    return (bits | (low.astype(np.uint64) << np.uint64(8)) | high.astype(np.uint64)).astype("<u8").view("u1").reshape(-1, 8)


def dtx_write(header: bytes, image: np.ndarray, compress: bool) -> bytes:
    """Write an image with the flags, command string and mip count of an existing texture."""
    height, width = image.shape[:2]
    mips = struct.unpack_from("<H", header, 12)[0]
    opaque = image[..., 3].min() > 254
    bpp = (4 if opaque else 6) if compress else 3
    out = bytearray(header[:164])
    struct.pack_into("<2H", out, 8, width, height)
    out[26] = bpp
    level = image
    for index in range(mips):
        if index:
            level = cv2.resize(level, (max(1, level.shape[1] // 2), max(1, level.shape[0] // 2)), interpolation=cv2.INTER_AREA)
        pixels = np.clip(level, 0, 255)
        if bpp == 3:
            out += np.rint(pixels[..., [2, 1, 0, 3]]).astype(np.uint8).tobytes()
            continue
        h, w = pixels.shape[:2]
        pixels = np.pad(pixels, ((0, -h % 4), (0, -w % 4), (0, 0)), "edge")
        h, w = pixels.shape[:2]
        blocks = pixels.reshape(h // 4, 4, w // 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(-1, 16, 4)
        colour = bc_colour(blocks[..., :3])
        out += (colour if bpp == 4 else np.concatenate([bc3_alpha(blocks[..., 3]), colour], 1)).tobytes()
    return bytes(out)


# --- recipe --------------------------------------------------------------------------------------

def read_recipe(path: Path) -> dict[str, list[dict]]:
    images: dict[str, list[dict]] = {}
    current: list[dict] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            current = []  # "NAME@standard" replaces the entry in the standard set, for pictures that differ there
            for name in line.strip("[]").split(","):
                images[name.strip()] = current
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) not in (3, 4):
            raise ValueError(f"{path.name}:{number}: expected 'place | original | Chinese | style'")
        style: dict[str, str] = {}
        for word in (parts[3].split() if len(parts) == 4 else []):
            key, _, value = word.partition(":")
            style[key] = value
        place = [float(value) for value in parts[0].split(",")]
        if len(place) not in (4, 8):
            raise ValueError(f"{path.name}:{number}: a place has 4 or 8 numbers")
        current.append({"place": place, "text": parts[2], "style": style, "line": number})
    return images


# --- geometry ------------------------------------------------------------------------------------

def corners(region: dict, width: int, height: int) -> np.ndarray:
    """Corners of the text in image pixels: top left, top right, bottom right, bottom left as read."""
    p, style = region["place"], region["style"]
    sx, sy = width / 100, height / 100
    if len(p) == 8:
        return np.float32(p).reshape(4, 2) * [sx, sy]
    if "r" in style:  # centre and size, turned counterclockwise
        cx, cy, w, h = p[0] * sx, p[1] * sy, p[2] * sx / 2, p[3] * sy / 2
        a = math.radians(float(style["r"]))
        points = np.float32([[-w, -h], [w, -h], [w, h], [-w, h]])
        return points @ np.float32([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]]) + [cx, cy]
    x0, y0, x1, y1 = p[0] * sx, p[1] * sy, p[2] * sx, p[3] * sy
    box = np.float32([[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
    turn = int(style.get("t", 0)) // 90  # 90: reads upwards, 270: reads downwards
    box = np.roll(box, turn, axis=0)
    if "m" in style:
        box = box[[1, 0, 3, 2]]
    if "v" in style:
        box = box[[3, 2, 1, 0]]
    return box


class Patch:
    """An upright copy of the surroundings of one text."""

    def __init__(self, region: dict, width: int, height: int):
        quad = corners(region, width, height).astype(np.float32)
        self.w = max(4, int(round((np.linalg.norm(quad[1] - quad[0]) + np.linalg.norm(quad[2] - quad[3])) / 2)))
        self.h = max(4, int(round((np.linalg.norm(quad[3] - quad[0]) + np.linalg.norm(quad[2] - quad[1])) / 2)))
        self.pad = int(max(6, min(self.h * 1.5, max(width, height) * 0.3)))
        p, w, h = self.pad, self.w, self.h
        flat = np.float32([[p, p], [p + w, p], [p + w, p + h], [p, p + h]])
        self.matrix = cv2.getPerspectiveTransform(quad, flat)
        self.size = (w + 2 * p, h + 2 * p)
        self.image_size = (width, height)
        aligned = all(abs(quad[i][0] - quad[(i + 1) % 4][0]) < 1e-3 or abs(quad[i][1] - quad[(i + 1) % 4][1]) < 1e-3 for i in range(4))
        self.mode = cv2.INTER_LINEAR if aligned else cv2.INTER_CUBIC

    def cut(self, image, border=cv2.BORDER_REFLECT_101, value=0):
        return cv2.warpPerspective(image, self.matrix, self.size, flags=self.mode, borderMode=border, borderValue=value)

    def paste(self, image, change):
        """Add a change made in the upright copy back to the image."""
        return image + cv2.warpPerspective(change.astype(np.float32), self.matrix, self.image_size,
                                           flags=self.mode | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_CONSTANT)

    def replace(self, image, new, mask):
        """Put the masked part of the upright copy in the place of the image, without a trace of the old edges."""
        weight = self.paste(np.zeros(image.shape[:2], np.float32), mask.astype(np.float32))[..., None]
        back = cv2.warpPerspective(new.astype(np.float32), self.matrix, self.image_size,
                                   flags=self.mode | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE).reshape(image.shape)
        return image * (1 - weight) + back * weight

    def zone(self, grow_x: float, grow_y: float) -> np.ndarray:
        mask = np.zeros((self.size[1], self.size[0]), bool)
        p = self.pad
        mask[max(0, int(p - grow_y)):int(math.ceil(p + self.h + grow_y)), max(0, int(p - grow_x)):int(math.ceil(p + self.w + grow_x))] = True
        return mask


# --- removing the original letters -----------------------------------------------------------------

def smooth(values: np.ndarray, weight: np.ndarray, sigma: float) -> np.ndarray:
    """Spread the weighted values over the places without weight, near ones first."""
    weight = weight.astype(np.float32)
    total = values * weight[..., None]
    result, filled = np.zeros_like(values), np.zeros_like(weight)
    for factor in (1, 3, 9, 27):
        s = sigma * factor
        shrink = max(1, int(s / 3))
        size = (max(1, values.shape[1] // shrink), max(1, values.shape[0] // shrink))
        t = cv2.GaussianBlur(cv2.resize(total, size, interpolation=cv2.INTER_AREA), (0, 0), s / shrink)
        n = cv2.GaussianBlur(cv2.resize(weight, size, interpolation=cv2.INTER_AREA), (0, 0), s / shrink)
        full = (values.shape[1], values.shape[0])
        t, n = cv2.resize(t, full), cv2.resize(n, full)
        share = np.clip(n * 20, 0, 1) * (1 - filled)
        result += (t / np.maximum(n, 1e-6)[..., None]) * share[..., None]
        filled += share
    left = 1 - filled
    mean = total.sum((0, 1)) / max(weight.sum(), 1e-6)
    return result + left[..., None] * mean


def otsu(values: np.ndarray) -> float:
    top = max(float(np.percentile(values, 99.5)), 1.0)
    level, _ = cv2.threshold(np.clip(values / top * 255, 0, 255).astype(np.uint8).reshape(-1, 1), 0, 255, cv2.THRESH_OTSU)
    return level / 255 * top


def letter_mask(patch: np.ndarray, box: np.ndarray, zone: np.ndarray, blocked: np.ndarray, style: dict, height: float):
    """Find the letters as everything in the box that differs from the background around them."""
    k = np.ones((3, 3), np.uint8)
    ring = zone & ~box & ~blocked
    if ring.sum() < 20:
        ring = zone & ~blocked
    if "bg" in style:
        middle = np.float32(colour(style["bg"]))
    else:  # the colour that is common both between the letters and around them
        inside, outside = patch[box & ~blocked] if (box & ~blocked).any() else patch[box], patch[ring]
        sample = np.concatenate([inside, outside])
        cells = (sample // 24).astype(np.int64)
        keys = cells[:, 0] * 256 + cells[:, 1] * 16 + cells[:, 2]
        values, counts = np.unique(keys, return_counts=True)
        best, middle = -1.0, np.median(patch.reshape(-1, 3), 0)
        for value in values[counts.argsort()[::-1][:12]]:
            candidate = np.median(sample[keys == value], 0)
            score = 1.6 * (np.abs(inside - candidate).max(-1) < 36).mean() + (np.abs(outside - candidate).max(-1) < 36).mean()
            if score > best:
                best, middle = score, candidate
    away = np.abs(patch - middle).max(-1)
    spread = np.median(away[ring & (away < 60)]) + 1
    near = away < np.clip(3 * spread, 16, float(style.get("vary", 60)))
    known = cv2.erode((zone & near).astype(np.uint8), k).astype(bool)
    known = known if known.sum() > 20 else zone & near if (zone & near).any() else zone
    sigma = max(2.0, height * 0.35)
    soft = cv2.GaussianBlur(patch, (0, 0), 0.6)
    for step in range(4):
        field = smooth(patch, known, sigma * (1 if step == 0 else 0.6))
        distance = np.linalg.norm(soft - field, axis=-1)
        noise = float(np.percentile(distance[known], 80))
        limit = float(style["th"]) if "th" in style else max(14.0, 0.6 * otsu(distance[box]), min(40, 1.7 * noise))
        grown = cv2.dilate((distance > limit).astype(np.uint8), k, iterations=max(1, int(height * 0.04))).astype(bool)
        inside = zone & ~grown
        if inside.sum() > zone.sum() * 0.05:
            known = inside
    mask = distance > limit
    if "ink" in style:  # letters of known colours on a busy background
        reach = float(style.get("it", 70))
        inks = [np.linalg.norm(patch - np.float32(colour(value)), axis=-1) for value in style["ink"].split(",")]
        gap = np.min(inks, 0)
        mask, distance = gap < reach, np.where(gap < reach, 255 - gap, 0)
        limit, noise = 1.0, 20.0
        if "halo" in style or ("net" in style and "sharp" not in style):  # the thin and soft parts: what lies between the surface and the ink, next to solid ink
            level, far = (float(value) for value in (style.get("halo") or "0.3,0.25").split(","))
            wide = cv2.dilate(mask.astype(np.uint8), k, iterations=max(1, int(height * far))).astype(bool)
            calm = zone & ~wide & ~blocked
            calm = calm if calm.sum() > 50 else ~cv2.dilate(mask.astype(np.uint8), k, iterations=2).astype(bool)
            calm = calm if calm.sum() > 50 else ~mask
            mean = patch[calm].mean(0)
            # Measured along the direction that tells ink from the changes the surface has anyway
            inverse = np.linalg.inv(np.cov((patch[calm] - mean).T) + 36 * np.eye(3))
            best = np.zeros(mask.shape, np.float32)
            for value in style["ink"].split(","):
                towards = inverse @ (np.float32(colour(value)) - mean)
                best = np.maximum(best, (patch - mean) @ towards / float((np.float32(colour(value)) - mean) @ towards))
            mask |= wide & (best > level)
    if "all" in style:
        mask &= zone
    else:  # frames, pictures and other things that reach into the box stay
        count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=4)
        within = np.bincount(labels[box], minlength=count)
        ys, xs = np.flatnonzero(box.any(1)), np.flatnonzero(box.any(0))
        far, side = (height * 0.08, height * 0.08) if "tight" in style else (height * 0.4, height * 0.9)
        fits = ((stats[:, 0] > xs[0] - side) & (stats[:, 0] + stats[:, 2] < xs[-1] + side)
                & (stats[:, 1] > ys[0] - far) & (stats[:, 1] + stats[:, 3] < ys[-1] + far))
        good = (within > stats[:, 4] * 0.4) | (fits & (within > 0))
        good[0] = False
        found = mask
        mask = good[labels] & zone
        if "fit" in style:  # the box holds nothing but letters: those joined to something outside go too
            mask |= found & box
    # The soft edges belong to the letters too
    low = max(6.0, min(1.5 * noise, limit * 0.7))
    reach = cv2.dilate(mask.astype(np.uint8), k, iterations=max(2, int(height * 0.12))).astype(bool)
    if "ink" in style:
        edge = cv2.dilate(mask.astype(np.uint8), k, iterations=max(1, int(height * 0.04))).astype(bool) & zone
        return mask, edge, distance, np.ones_like(mask), noise, np.zeros_like(mask)
    whole = mask | (reach & zone & (distance > low))
    plain = distance < max(18.0, 3 * noise)
    # Borders, pictures and other signs next to the letters
    count, labels, stats, _ = cv2.connectedComponentsWithStats(((distance > max(limit, 26.0)) & ~whole).astype(np.uint8), connectivity=8)
    large = stats[:, 4] > max(12.0, (0.12 * height) ** 2)
    large[0] = False
    frame = cv2.dilate(large[labels].astype(np.uint8), k, iterations=max(1, int(height * 0.03))).astype(bool) & (distance > low) & ~whole
    return mask, whole, distance, plain, noise, frame


def patches(image: np.ndarray, radius: int) -> np.ndarray:
    """Every pixel with its square neighbourhood as one row of numbers."""
    side = 2 * radius + 1
    padded = np.pad(image, ((radius, radius), (radius, radius), (0, 0)), "reflect")
    view = np.lib.stride_tricks.sliding_window_view(padded, (side, side), (0, 1))
    return view.reshape(image.shape[0] * image.shape[1], -1)


def continue_texture(patch: np.ndarray, mask: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """Fill the mask so that every small piece of the result looks like a piece of the surroundings.

    Works from coarse to fine: for each piece find the most similar undamaged one, then rebuild
    the picture from the pieces found (Wexler et al., with the PatchMatch search).
    """
    h, w = mask.shape
    top = min(1.0, 300 / max(h, w))
    scales = [top * 0.6 ** k for k in range(6) if min(h, w) * top * 0.6 ** k >= 14][::-1] or [top]
    generator = np.random.default_rng(3)
    radius, current, found = 3, None, None
    for scale in scales:
        size = (max(8, round(w * scale)), max(8, round(h * scale)))
        small = cv2.resize(patch, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        hole = cv2.resize(mask.astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0.02
        free = cv2.resize(usable.astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0.98
        sw, sh = size
        ring = np.ones((2 * radius + 1,) * 2, np.uint8)
        good = cv2.erode(free.astype(np.uint8), ring, borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
        if good.sum() < 40:
            continue
        source = np.flatnonzero(good)
        target = np.flatnonzero(cv2.dilate(hole.astype(np.uint8), ring))
        ty, tx = np.divmod(target, sw)
        place = np.full(sh * sw, -1)
        place[target] = np.arange(len(target))
        if found is None:
            current = np.where(hole[..., None], smooth(small, free & ~hole, 2.0), small)
            match = generator.choice(source, len(target))
        else:
            old, field = found
            oh, ow = field.shape[:2]
            oy, ox = np.minimum((ty * oh / sh).astype(int), oh - 1), np.minimum((tx * ow / sw).astype(int), ow - 1)
            my = np.clip(np.rint(ty + field[oy, ox, 0] * sh / oh).astype(int), 0, sh - 1)
            mx = np.clip(np.rint(tx + field[oy, ox, 1] * sw / ow).astype(int), 0, sw - 1)
            match = my * sw + mx
            bad = ~good.flat[match]
            match[bad] = generator.choice(source, bad.sum())
            current = np.where(hole[..., None], cv2.resize(old, size, interpolation=cv2.INTER_LINEAR), small)
        known = patches(small, radius)
        for turn in range(6):
            wanted = patches(current, radius)[target]
            error = ((known[match] - wanted) ** 2).mean(1)

            def offer(candidate, rows):
                ok = good.flat[candidate]
                candidate, rows = candidate[ok], rows[ok]
                other = ((known[candidate] - wanted[rows]) ** 2).mean(1)
                better = other < error[rows]
                match[rows[better]], error[rows[better]] = candidate[better], other[better]

            for jump in (8, 4, 2, 1, 1):
                for dy, dx in ((0, jump), (0, -jump), (jump, 0), (-jump, 0)):
                    ny, nx = ty + dy, tx + dx
                    rows = np.flatnonzero((ny >= 0) & (ny < sh) & (nx >= 0) & (nx < sw))
                    near = place[ny[rows] * sw + nx[rows]]
                    rows, near = rows[near >= 0], near[near >= 0]
                    my, mx = np.divmod(match[near], sw)
                    my, mx = my - dy, mx - dx
                    ok = (my >= 0) & (my < sh) & (mx >= 0) & (mx < sw)
                    offer(my[ok] * sw + mx[ok], rows[ok])
            reach = max(sh, sw)
            while reach >= 1:
                my, mx = np.divmod(match, sw)
                my = np.clip(my + generator.integers(-reach, reach + 1, len(match)), 0, sh - 1)
                mx = np.clip(mx + generator.integers(-reach, reach + 1, len(match)), 0, sw - 1)
                offer(my * sw + mx, np.arange(len(match)))
                reach //= 2
            # Each pixel becomes the mean of what the pieces over it say, the best matches first
            weight = np.exp(-error / (2 * max(np.percentile(error, 60), 1.0)))
            total, share = np.zeros((sh, sw, 3), np.float32), np.zeros((sh, sw), np.float32)
            my, mx = np.divmod(match, sw)
            for dy in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    y, x = ty + dy, tx + dx
                    ok = (y >= 0) & (y < sh) & (x >= 0) & (x < sw)
                    fy, fx = np.clip(my + dy, 0, sh - 1), np.clip(mx + dx, 0, sw - 1)
                    np.add.at(share, (y[ok], x[ok]), weight[ok])
                    np.add.at(total, (y[ok], x[ok]), (small[fy, fx] * weight[:, None])[ok])
            current = np.where(hole[..., None], total / np.maximum(share, 1e-9)[..., None], small)
        field = np.zeros((sh, sw, 2), np.float32)
        my, mx = np.divmod(match, sw)
        field[ty, tx, 0], field[ty, tx, 1] = my - ty, mx - tx
        found = (current, field)
    if found is None:
        return np.where(mask[..., None], smooth(patch, usable, 3.0), patch)
    # Take the pixels in full size from the places found, with the shading of the small result
    current, field = found
    sh, sw = field.shape[:2]
    ys, xs = np.nonzero(mask)
    zy, zx = h / sh, w / sw
    total, share = np.zeros((len(ys), 3), np.float32), np.zeros(len(ys), np.float32)
    v, u = (ys + 0.5) / zy - 0.5, (xs + 0.5) / zx - 0.5
    for ay in (0, 1):
        for ax in (0, 1):
            cy, cx = np.clip(np.floor(v).astype(int) + ay, 0, sh - 1), np.clip(np.floor(u).astype(int) + ax, 0, sw - 1)
            part = (1 - np.abs(v - np.floor(v) - ay)) * (1 - np.abs(u - np.floor(u) - ax)) + 1e-4
            fy = np.clip(np.rint(ys + field[cy, cx, 0] * zy).astype(int), 0, h - 1)
            fx = np.clip(np.rint(xs + field[cy, cx, 1] * zx).astype(int), 0, w - 1)
            part = np.where(usable[fy, fx], part, 1e-6)
            total += patch[fy, fx] * part[:, None]
            share += part
    result = patch.copy()
    result[mask] = total / share[:, None]
    base = cv2.resize(current, (w, h), interpolation=cv2.INTER_LINEAR)
    sigma = 2.5 / top
    correction = cv2.GaussianBlur(np.where(mask[..., None], base - result, 0).astype(np.float32), (0, 0), sigma)
    share = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), sigma)[..., None]
    return np.where(mask[..., None], result + correction / np.maximum(share, 0.05), patch)


def other_surface(patch: np.ndarray, mask: np.ndarray, zone: np.ndarray, height: float) -> np.ndarray:
    """What lies outside the sign the letters stand on: colours that do not occur next to them."""
    size = max(1, int(height * 0.2))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * size + 1,) * 2)
    ring = cv2.dilate(mask.astype(np.uint8), kernel).astype(bool) & ~mask & zone
    if ring.sum() < 50:
        return np.zeros_like(mask)
    r, g, b = (np.clip(patch, 0, 255) // 16).astype(int).transpose(2, 0, 1)
    count = np.zeros((18, 18, 18), np.float32)
    np.add.at(count, (r[ring] + 1, g[ring] + 1, b[ring] + 1), 1)
    count = np.lib.stride_tricks.sliding_window_view(count, (3, 3, 3)).sum((3, 4, 5))
    seen = (count >= ring.sum() * 0.03)[r, g, b].astype(np.float32)
    seen[mask] = 0
    share = cv2.blur(seen, (2 * size + 1,) * 2) / np.maximum(cv2.blur((~mask).astype(np.float32), (2 * size + 1,) * 2), 0.01)
    return share < 0.75


def along_rows(patch: np.ndarray, mask: np.ndarray, usable: np.ndarray) -> np.ndarray:
    """Fill the mask along each row, for pipes and bands whose colour only changes across the text."""
    result, rows = patch.copy(), smooth(patch, usable, 2.0)
    columns = np.arange(mask.shape[1])
    grain = patch - cv2.GaussianBlur(patch, (0, 0), 2.0)
    for y in np.flatnonzero(mask.any(1)):
        known, todo = np.flatnonzero(usable[y]), np.flatnonzero(mask[y])
        if len(known) < 4:
            continue
        ends = known[np.searchsorted(known, todo).clip(0, len(known) - 1)]
        for channel in range(3):
            result[y, todo, channel] = np.interp(columns[todo], known, rows[y, known, channel])
        result[y, todo] += grain[y, known[(ends + todo) % len(known)]] * 0.7
    return result


def rebuild(patch: np.ndarray, mask: np.ndarray, blocked: np.ndarray, height: float, noise: float) -> np.ndarray:
    """Fill the mask with the surface below the letters."""
    result = patch.copy()
    usable = ~(mask | blocked)
    if not mask.any():
        return result
    if usable.sum() < 30:
        return smooth(patch, ~mask, max(1.5, height * 0.1))
    if noise >= 7:
        return np.clip(continue_texture(patch, mask, usable), 0, 255)
    # An even surface: its shading, with the grain of the pixels nearby
    h, w = mask.shape
    generator = np.random.default_rng(7)
    shading = smooth(patch, usable, max(1.5, height * 0.12))
    shading = np.where(mask[..., None], cv2.GaussianBlur(shading, (0, 0), max(1.0, height * 0.06)), shading)
    grain = patch - cv2.GaussianBlur(np.where(usable[..., None], patch, shading), (0, 0), 1.5)
    good = usable & (np.abs(grain).max(-1) < 12)
    todo, extra = mask.copy(), np.zeros_like(patch)
    for _ in range(60):
        move = (int(generator.uniform(-h, h) * 0.5), int(generator.uniform(-w, w) * 0.5))
        take = todo & np.roll(good, move, (0, 1))
        extra[take] = np.roll(grain, move, (0, 1))[take]
        todo &= ~take
    result[mask] = (shading + extra)[mask]
    return np.clip(result, 0, 255)


# --- filling with the inpainting model --------------------------------------------------------------

MODEL: Path | None = None
_net = None
DEBUG: dict | None = None
TILE = 512
THREADS = 5


def model_tile(tile: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """Run LaMa on one 512 x 512 RGB tile. The results are kept: loading the model takes a minute, a tile ten seconds."""
    global _net
    key = hashlib.sha1(np.rint(tile).astype(np.uint8).tobytes() + np.packbits(hole).tobytes()).hexdigest()
    kept = MODEL and MODEL.parent / "tiles" / f"{key}.npz"
    if kept and kept.is_file():
        return np.load(kept)["out"].astype(np.float32)
    cv2.setNumThreads(THREADS)
    if _net is None:
        if MODEL is None or not MODEL.is_file():
            raise FileNotFoundError("some images need the LaMa model: pass --model lama_fp32.onnx")
        _net = cv2.dnn.readNetFromONNX(str(MODEL))
    tile = np.where(hole[..., None], 0, tile)  # this export does not hide the hole from the model itself
    _net.setInput(np.ascontiguousarray(tile.transpose(2, 0, 1)[None], np.float32) / 255, "image")
    _net.setInput(hole[None, None].astype(np.float32), "mask")
    out = _net.forward()[0].transpose(1, 2, 0)
    cv2.setNumThreads(1)
    out = np.clip(out * 255 if out.max() <= 1.5 else out, 0, 255)
    kept.parent.mkdir(exist_ok=True)
    part = kept.with_suffix(f".{os.getpid()}.npz")
    np.savez_compressed(part, out=np.rint(out).astype(np.uint8))
    part.replace(kept)
    return out


def inpaint(image: np.ndarray, hole: np.ndarray, scale: float | None = None) -> np.ndarray:
    """Fill the hole. The model sees the picture in tiles, at a scale where the strokes are thin enough for it."""
    h, w = hole.shape
    if scale is None:
        thick = 2 * float(cv2.distanceTransform(hole.astype(np.uint8), cv2.DIST_L2, 3).max())
        scale = min(90 / max(thick, 1), max(1.0, TILE / max(h, w)))
    size = (max(8, round(w * scale)), max(8, round(h * scale)))
    big = cv2.resize(image, size, interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA) if scale != 1 else image
    mask = cv2.resize(hole.astype(np.float32), size, interpolation=cv2.INTER_LINEAR) > 0.02 if scale != 1 else hole
    bw, bh = size
    pad_x, pad_y = max(0, TILE - bw), max(0, TILE - bh)
    if pad_x or pad_y:  # the model sees the surface, not black, beyond the edge
        big = cv2.copyMakeBorder(big, 0, pad_y, 0, pad_x, cv2.BORDER_REFLECT)
        mask = cv2.copyMakeBorder(mask.astype(np.uint8), 0, pad_y, 0, pad_x, cv2.BORDER_REFLECT).astype(bool)
    ph, pw = mask.shape
    overlap = 128
    step = TILE - overlap

    def starts(length):
        values = list(range(0, length - TILE + 1, step))
        return values if values[-1] + TILE >= length else values + [length - TILE]

    ramp = np.minimum(np.minimum(np.arange(TILE) + 1, TILE - np.arange(TILE)) / (overlap / 2), 1).astype(np.float32)
    window = np.outer(ramp, ramp)
    total, share = np.zeros((ph, pw, 3), np.float32), np.zeros((ph, pw), np.float32)
    for y in starts(ph):
        for x in starts(pw):
            part = mask[y:y + TILE, x:x + TILE]
            if not part.any():
                continue
            out = model_tile(np.clip(big[y:y + TILE, x:x + TILE], 0, 255), part)
            total[y:y + TILE, x:x + TILE] += out * window[..., None]
            share[y:y + TILE, x:x + TILE] += window
    filled = np.where(share[..., None] > 0, total / np.maximum(share, 1e-6)[..., None], big)[:bh, :bw]
    if scale != 1:
        filled = cv2.resize(filled, (w, h), interpolation=cv2.INTER_AREA if scale > 1 else cv2.INTER_CUBIC)
    soft = cv2.GaussianBlur(hole.astype(np.float32), (0, 0), 0.7)
    soft = np.maximum(soft, hole)[..., None]
    return np.clip(image * (1 - soft) + filled * soft, 0, 255)


# --- drawing the Chinese ----------------------------------------------------------------------------

def retexture(image: np.ndarray, hole: np.ndarray, blocked: np.ndarray, block: int, limit: float = 700, relief: float = 0) -> np.ndarray:
    """Give the smooth filling of a hole the grain, scratches and weave of the surface around it.

    The filling only supplies the broad tones. The fine detail is quilted from real pieces of the
    picture that have the same tone, each chosen to continue the pieces next to it."""
    height, width = hole.shape
    block = int(min(block, height // 3, width // 3))
    if block < 6:
        return image
    hole = cv2.dilate(hole.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    sigma = block / 4
    weight = cv2.GaussianBlur((~hole).astype(np.float32), (0, 0), sigma)
    low = cv2.GaussianBlur(image, (0, 0), sigma)
    # around the hole the broad tones of a piece must not include the filling
    known = cv2.GaussianBlur(image * ~hole[..., None], (0, 0), sigma) / np.maximum(weight, 1e-3)[..., None]
    source_low = np.where(weight[..., None] > 0.35, known, low)
    detail = image - source_low
    banned = cv2.dilate((hole | blocked).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(np.float32)
    usable = cv2.boxFilter(banned, -1, (block, block), normalize=False, anchor=(0, 0), borderType=cv2.BORDER_CONSTANT)[:height - block + 1, :width - block + 1] < 0.5
    if relief:  # leave out pieces with print or lines in them
        marks = (np.abs(detail).max(-1) > relief).astype(np.float32)
        usable &= cv2.boxFilter(marks, -1, (block, block), normalize=False, anchor=(0, 0), borderType=cv2.BORDER_CONSTANT)[:height - block + 1, :width - block + 1] < 0.5
    result, done = image - low, ~hole
    reach, step = block * 9, max(2, block * 2 // 3)
    feather = max(1, block // 6)
    ramp = np.clip((np.arange(block) + 1) / (feather + 1), 0, 1)
    window = np.outer(np.minimum(ramp, 1), np.minimum(ramp, 1)).astype(np.float32)
    out = image.copy()
    ys = sorted({min(y, height - block) for y in range(0, height, step)})
    xs = sorted({min(x, width - block) for x in range(0, width, step)})
    rng = np.random.default_rng(1)
    everywhere, offsets = np.argwhere(usable), np.arange(block)
    for y in ys:
        for x in xs:
            part = (slice(y, y + block), slice(x, x + block))
            if not hole[part].any():
                continue
            top, left = max(0, y - reach), max(0, x - reach)
            bottom, right = min(height, y + block + reach), min(width, x + block + reach)
            near = np.argwhere(usable[top:bottom - block + 1, left:right - block + 1]) + (top, left)
            near = near if len(near) >= 20 else everywhere
            if not len(near):
                return image
            near = near[rng.choice(len(near), min(len(near), 1500), replace=False)]
            rows, columns = near[:, 0][:, None, None] + offsets[None, :, None], near[:, 1][:, None, None] + offsets[None, None, :]
            tone = source_low[rows[:, ::3], columns[:, :, ::3]] - low[part][::3, ::3]
            cost = (tone ** 2).sum(-1).mean((1, 2)) * 1.5
            same = cost < limit
            if same.sum() < 5:  # no other piece of this surface: better smooth than strange
                continue
            near, rows, columns, cost = near[same], rows[same], columns[same], cost[same]
            seam = done[part]
            if seam.any():
                there = np.argwhere(seam)
                there = there[:: max(1, len(there) // 150)]
                gap = out[near[:, :1] + there[:, 0], near[:, 1:] + there[:, 1]] - out[part][there[:, 0], there[:, 1]]
                cost = cost + (gap ** 2).sum(-1).mean(1)
            lively = (detail[rows[:, ::2], columns[:, :, ::2]] ** 2).sum(-1).mean((1, 2))
            cost = np.where(lively > np.percentile(lively, 85), np.inf, cost)  # no lone cracks or borders in new places
            best = np.argsort(cost)[:5]
            cy, cx = near[int(rng.choice(best[cost[best] <= cost.min() * 1.15 + 1]))]
            piece = low[part] + detail[cy:cy + block, cx:cx + block]
            share = np.where(seam & hole[part], window, 1.0)[..., None]
            fresh = out[part] * (1 - share) + piece * share
            out[part] = np.where(hole[part][..., None], fresh, out[part])
            done[part] = True
    edge = cv2.GaussianBlur(hole.astype(np.float32), (0, 0), 0.8)[..., None]
    return np.clip(np.where(hole[..., None], image * (1 - edge) + out * edge, image), 0, 255)


def outline(points: str, width: int, height: int) -> np.ndarray:
    """Share of every pixel inside the outlines given in percent of the image: "x,y,x,y,...;x,y,...", with "!" before a hole."""
    result = np.zeros((height, width), np.float32)
    for part in points.split(";"):
        corner = np.float32(part.lstrip("!").split(",")).reshape(-1, 2) * (width / 100, height / 100)
        result = cv2.fillPoly(result, [np.int32(np.rint(corner * 16))], 0.0 if part[0] == "!" else 1.0, cv2.LINE_AA, 4)
    return result


def membrane(values: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """Stretch a skin over the inside that meets the values around it without an edge."""
    result = values.astype(np.float32).copy()
    result[inside] = values[~inside].mean()
    for scale in (16, 8, 4, 2, 1):
        size = (max(4, values.shape[1] // scale), max(4, values.shape[0] // scale))
        free = cv2.resize(inside.astype(np.float32), size, interpolation=cv2.INTER_AREA) > 0
        fixed = cv2.resize(np.where(inside, 0, values).astype(np.float32), size, interpolation=cv2.INTER_AREA)
        layer = np.where(free, cv2.resize(result, size, interpolation=cv2.INTER_AREA), fixed)
        for _ in range(400):
            layer = np.where(free, cv2.blur(layer, (3, 3), borderType=cv2.BORDER_REPLICATE), layer)
        result = np.where(inside, cv2.resize(layer, (values.shape[1], values.shape[0]), interpolation=cv2.INTER_LINEAR), values)
    return result


def colour(text: str) -> tuple[int, int, int]:
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def face(name: str, weight: int, size: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(FONTS / FACES[name]), size)
    if name in ("sans", "serif"):
        font.set_variation_by_axes([weight])
    return font


def line_shape(text: str, track: float, name: str, weight: int) -> np.ndarray:
    """Coverage of one line of text, cut to its ink, 400 pixels per em."""
    em = 400
    font = face(name, weight, em)
    track *= em
    spare = face("sans", 800, em)  # several of the fonts have no dot for foreign names
    advance = [(spare if ch == "·" else font).getlength(ch) + track for ch in text]
    canvas = Image.new("L", (int(sum(advance)) + 2 * em, 2 * em))
    draw = ImageDraw.Draw(canvas)
    x = float(em)
    if track or "·" in text:
        for ch, step in zip(text, advance):
            if ch == "·":  # the dot of the other font goes to the middle of these characters
                dot, height = spare.getbbox(ch), sum(face_extent(name, weight)) / 2
                draw.text((x, em / 2 + height - (dot[1] + dot[3]) / 2), ch, 255, spare)
            else:
                draw.text((x, em / 2), ch, 255, font)
            x += step
    else:
        draw.text((x, em / 2), text, 255, font)
    shape = np.asarray(canvas, np.float32) / 255
    columns = np.flatnonzero(shape.any(0))
    # The height is that of a full character, so that every line keeps the same scale
    top, bottom = face_extent(name, weight)
    return shape[top + em // 2:bottom + em // 2, columns[0]:columns[-1] + 1]


def face_extent(name: str, weight: int) -> tuple[int, int]:
    box = face(name, weight, 400).getbbox("国警圈")
    return int(box[1]) - 8, int(box[3]) + 8


def text_shape(region: dict, patch: Patch, detail: int) -> np.ndarray:
    """Coverage of the whole text in the upright copy, enlarged by detail."""
    style = region["style"]
    lines = region["text"].split("/")
    name = style.get("f", "sans")
    weight = int(style.get("w", 700))
    height, width = patch.size[1] * detail, patch.size[0] * detail
    result = np.zeros((height, width), np.float32)
    pitch = patch.h / len(lines)
    size = float(style.get("z", 1.08 if len(lines) == 1 else 0.94))
    track = float(style.get("track", 0))
    if "track" not in style:  # short Chinese words spread a little over the place of long ones
        longest = max(len(line) for line in lines)
        room = 0.72 * patch.w / (pitch * size) - longest
        track = min(0.12 if "l" in style else 0.3, max(0.0, room / max(1, longest - 1)))
    shapes = [line_shape(line, track, name, weight) if line.strip() else None for line in lines]
    limit = patch.w * float(style.get("max", 1.03))
    glyph = pitch * size
    narrow = float(style.get("narrow", 0.84))
    widest = max(s.shape[1] / s.shape[0] for s in shapes if s is not None)
    squeeze = min(1.0, limit / (widest * glyph))
    if squeeze < narrow:
        glyph *= squeeze / narrow
        squeeze = narrow
    stretch = min(float(style.get("wide", 1.0)), max(1.0, limit / (widest * glyph)))
    for index, shape in enumerate(shapes):
        if shape is None:
            continue
        w = max(1, int(round(shape.shape[1] / shape.shape[0] * glyph * squeeze * stretch * detail)))
        h = max(1, int(round(glyph * detail)))
        small = cv2.resize(shape, (w, h), interpolation=cv2.INTER_AREA)
        if "slant" in style:
            lean = float(style["slant"]) * h
            matrix = np.float32([[1, -lean / h, max(lean, 0)], [0, 1, 0]])
            small = cv2.warpAffine(small, matrix, (w + int(abs(lean)) + 1, h))
            w = small.shape[1]
        cy = (patch.pad + pitch * (index + 0.5)) * detail
        if "l" in style:
            x = patch.pad * detail
        elif "right" in style:
            x = (patch.pad + patch.w) * detail - w
        else:
            x = (patch.pad + patch.w / 2) * detail - w / 2
        x += float(style.get("dx", 0)) * glyph * detail
        cy += float(style.get("dy", 0)) * glyph * detail
        x, y = int(round(x)), int(round(cy - h / 2))
        sx, sy = max(0, -x), max(0, -y)
        ex, ey = min(w, width - x), min(h, height - y)
        if ex > sx and ey > sy:
            view = result[y + sy:y + ey, x + sx:x + ex]
            np.maximum(view, small[sy:ey, sx:ex], out=view)
    if "arc" in style:
        bend = float(style["arc"]) * patch.h * detail
        xs, ys = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
        u = (xs - width / 2) / (patch.w * detail / 2)
        result = cv2.remap(result, xs, ys - bend * (u * u - 0.5), cv2.INTER_LINEAR)
    if "bulge" in style:  # tall in the middle and low at both ends, like a lens
        less, tall = (list(map(float, style["bulge"].split(","))) + [1.0])[:2]
        xs, ys = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
        u = np.clip((xs - width / 2) / (patch.w * detail / 2), -1, 1)
        result = cv2.remap(result, xs, height / 2 + (ys - height / 2) / (tall * (1 - less * u * u)), cv2.INTER_LINEAR)
    region["glyph"] = glyph
    return result


def measure(old: np.ndarray, below: np.ndarray, ink: np.ndarray, mask: np.ndarray):
    """How the original letters lie on the surface: edge softness, opacity, wear, colour and the relief at their edges."""
    towards = ink - below
    cover = np.clip(((old - below) * towards).sum(-1) / np.maximum((towards ** 2).sum(-1), 900), 0, 1.3) * mask
    core = cover > 0.5
    if core.sum() < 20:
        return None
    k = np.ones((3, 3), np.uint8)
    edge = core & ~cv2.erode(core.astype(np.uint8), k).astype(bool)
    sigma = float(((cover > 0.2) & (cover < 0.8)).sum() / max(edge.sum(), 1) / 1.68)
    level = float(min(1.0, np.percentile(cover[core], 85)))
    # the letters, closed over their worn spots, are where paint once was
    span = max(1, int(round(0.6 * core.sum() / max(edge.sum(), 1))))  # cracks thinner than a stroke, not the gaps inside letters
    body = cv2.morphologyEx((cover > 0.3).astype(np.uint8), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (span * 2 + 1,) * 2)).astype(bool)
    body &= cv2.dilate(core.astype(np.uint8), k, iterations=span).astype(bool)
    _, labels = cv2.distanceTransformWithLabels((~body).astype(np.uint8), cv2.DIST_L2, 3, labelType=cv2.DIST_LABEL_PIXEL)
    values = np.zeros(labels.max() + 1, np.float32)
    reach = max(1, int(round(sigma + 0.5)))  # the soft rim of a letter is not wear
    peak = cv2.dilate(cover.astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach * 2 + 1,) * 2))
    values[labels[body]] = np.clip(peak[body] / level, 0, 1.2)
    wear = cv2.GaussianBlur(values[labels], (0, 0), 0.6)
    wear = np.clip((wear - 0.15) / 0.65, 0, 1)  # thin or soft strokes are not wear
    deep = cover > 0.85 * level
    tint = np.zeros(old.shape, np.float32)
    if deep.sum() > 20:
        _, near = cv2.distanceTransformWithLabels((~deep).astype(np.uint8), cv2.DIST_L2, 3, labelType=cv2.DIST_LABEL_PIXEL)
        spare = np.zeros((near.max() + 1, 3), np.float32)
        spare[near[deep]] = (old - ink)[deep]
        tint = cv2.GaussianBlur(np.clip(spare[near], -50, 50), (0, 0), 1.5)
    # relief: light left over at the edges once flat paint is taken away
    flat = below + towards * cover[..., None]
    rest = cv2.cvtColor((old - flat).astype(np.float32), cv2.COLOR_RGB2GRAY)
    soft = cv2.GaussianBlur(np.clip(cover, 0, 1).astype(np.float32), (0, 0), max(0.8, sigma))
    gx, gy = cv2.Sobel(soft, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(soft, cv2.CV_32F, 0, 1, ksize=3)
    band = (np.abs(gx) + np.abs(gy) > 0.05) & (mask > 0)
    relief = (0.0, 0.0)
    if band.sum() > 40:
        system = np.stack([gx[band], gy[band]], 1)
        answer, *_ = np.linalg.lstsq(system, rest[band], rcond=None)
        relief = (float(np.clip(answer[0], -120, 120)), float(np.clip(answer[1], -120, 120)))
    return sigma, level, wear, tint, relief, max(0.8, sigma)


def draw_text(region: dict, patch: Patch, below: np.ndarray, ink: np.ndarray, like=None, paint=None) -> tuple[np.ndarray, np.ndarray]:
    """Return the patch with the text on it and the coverage of everything drawn."""
    style = region["style"]
    detail = 4 if patch.h < 160 else 2
    shape = text_shape(region, patch, detail)
    glyph = region["glyph"]
    size = patch.size
    result = below.copy()
    covered = np.zeros(result.shape[:2], np.float32)
    strength = float(style.get("a", 1))

    def shrink(layer, blur=0.0):
        layer = cv2.resize(layer, size, interpolation=cv2.INTER_AREA)
        return cv2.GaussianBlur(layer, (0, 0), blur) if blur > 0.25 else layer

    def put(layer, value):
        nonlocal result, covered
        layer = np.clip(layer, 0, 1)
        result = result * (1 - layer[..., None]) + value * layer[..., None]
        covered = np.maximum(covered, layer)

    def grow(layer, amount):
        radius = amount * glyph * detail
        if radius < 0.5:
            return layer
        far = cv2.distanceTransform((layer < 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        return np.clip(radius - far + 0.5, 0, 1).astype(np.float32)

    soft = float(style["soft"]) * glyph if "soft" in style else min(0.9, 0.012 * glyph)
    if like and "soft" not in style:
        soft = max(soft, min(like[0], (0.009 if "fit" in style else 0.03) * glyph + 0.3))
    if "glow" in style:
        value = np.float32(colour(style["glow"]))
        wide = shrink(grow(shape, 0.05), glyph * 0.16)
        add = np.clip(wide * 1.1, 0, 1)[..., None] * value * float(style.get("gs", 0.6))
        result = 255 - (255 - result) * (1 - add / 255)
        covered = np.maximum(covered, np.clip(wide, 0, 1))
    full = grow(shape, float(style.get("bold", 0))).copy()
    if "drip" in style:  # wet paint that ran down from the strokes
        solid = shape > 0.5
        ends = np.argwhere(solid[:-1] & ~solid[1:])
        rng, taken = np.random.default_rng(3), []
        for y, x in ends[rng.permutation(len(ends))]:
            if len(taken) >= float(style["drip"] or 2) * len(region["text"].replace("/", "")) or any(abs(x - other) < glyph * detail * 0.16 for other in taken):
                continue
            taken.append(x)
            length, wide = rng.uniform(0.15, 0.55) * glyph * detail, rng.uniform(0.018, 0.032) * glyph * detail
            down = np.arange(min(int(length), full.shape[0] - y - 1))
            fade = (1 - down / max(1, length)) ** 0.7 * 0.8
            left, right = max(0, int(x - wide * 2)), min(full.shape[1], int(x + wide * 2) + 1)
            side = np.clip(1.5 - np.abs(np.arange(left, right) - x) / wide, 0, 1)
            area = full[y:y + len(down), left:right]
            np.maximum(area, fade[:, None] * side[None], out=area)
    if "s" in style:  # colour,dx,dy,blur,opacity relative to the character size
        value, dx, dy, blur, opacity = (style["s"].split(",") + ["0.05", "0.05", "0.03", "0.7"][len(style["s"].split(",")) - 1:])[:5]
        base = grow(full, float(style["o"].split(",")[1]) if "o" in style else 0)
        move = np.float32([[1, 0, float(dx) * glyph * detail], [0, 1, float(dy) * glyph * detail]])
        shade = cv2.warpAffine(base, move, (base.shape[1], base.shape[0]))
        put(shrink(shade, float(blur) * glyph) * float(opacity), np.float32(colour(value)))
    if "o2" in style:
        value, width = style["o2"].split(",")
        put(shrink(grow(full, float(width)), soft), np.float32(colour(value)))
    if "o" in style:
        value, width = style["o"].split(",")
        put(shrink(grow(full, float(width)), soft), np.float32(colour(value)))
    if "e" in style:  # cut into or raised from the surface: a light and a dark edge
        depth = float(style["e"] or 0.035) * glyph * detail
        for sign, value in ((1, 255.0), (-1, 0.0)):
            move = np.float32([[1, 0, sign * depth], [0, 1, sign * depth]])
            shade = cv2.warpAffine(full, move, (full.shape[1], full.shape[0])) * (1 - full)
            put(shrink(shade, glyph * 0.012) * 0.45, np.full(3, value, np.float32))
    if "raise" in style:  # letters that stand up from the surface: depth,blur,shadow,light. Soft shadow on one side, soft light on the other
        depth, blur, dark, light = ([float(value) for value in style["raise"].split(",") if value] + [0.04, 0.03, 0.55, 0.35][len([value for value in style["raise"].split(",") if value]):])[:4]
        for sign, value, amount in ((-1, 255.0, light), (1, 0.0, dark)):
            move = np.float32([[1, 0, sign * depth * glyph * detail], [0, 1, sign * depth * glyph * detail]])
            shade = cv2.warpAffine(full, move, (full.shape[1], full.shape[0]))
            put(shrink(shade, blur * glyph) * amount, below * 0.25 + value * 0.75 if value else below * 0.3)
    if "inline" in style:  # engraved letters: a thin line of the surface inside the thick strokes
        far = cv2.distanceTransform((full > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        depth = float(style["inline"] or 0.035) * glyph * detail
        core = np.clip(far - depth + 0.5, 0, 1).astype(np.float32)
        move = np.float32([[1, 0, 0.02 * glyph * detail], [0, 1, 0]])
        full = full * (1 - np.clip(core - cv2.warpAffine(core, move, (core.shape[1], core.shape[0])), 0, 1))
    if "old" in style:  # weathered paint: ragged edges, nicks and thin cracks, the same in every size
        amount = float(style["old"].split(",")[0] or 0.5)
        rng, (tall, broad) = np.random.default_rng(11), full.shape
        cells = (round(broad / (glyph * detail) * 40), round(tall / (glyph * detail) * 40))

        def noise(sigma):
            values = cv2.GaussianBlur(rng.random((cells[1], cells[0])).astype(np.float32), (0, 0), sigma)
            return cv2.resize((values - values.mean()) / values.std(), (broad, tall), interpolation=cv2.INTER_CUBIC)

        far = cv2.distanceTransform((full > 0.5).astype(np.uint8), cv2.DIST_L2, 5) - cv2.distanceTransform((full <= 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        far /= glyph * detail  # how deep inside the stroke, as a share of the character size
        rough, spots, places, lines, where = noise(0.9), noise(0.8), noise(5), noise(4), noise(7)
        edge = far - amount * (0.012 * rough + 0.03 * np.clip(rough + places - 1.6, 0, 1.5))
        full = np.clip(edge * glyph * detail + 0.5, 0, 1).astype(np.float32)
        full *= 1 - np.clip((spots + 0.8 * places - 3.1 + amount) * 3, 0, 1) * 0.9
        slope = np.hypot(cv2.Sobel(lines, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(lines, cv2.CV_32F, 0, 1, ksize=3)) / 8 + 1e-6
        crack = np.clip(1.2 - np.abs(lines + 0.12 * rough) / slope / (0.012 * glyph * detail), 0, 1)
        full *= 1 - crack * np.clip(where * 1.5 + 0.3, 0, 1) * min(1, amount * 1.1)
    if paint is not None:  # the blotches of the old letters
        ink = paint
    layer = shrink(full, soft)
    if "wear" in style:  # let the grain of the surface show through like worn paint
        grain = cv2.cvtColor(below.astype(np.float32), cv2.COLOR_RGB2GRAY)
        grain -= cv2.GaussianBlur(grain, (0, 0), max(1.5, glyph * 0.08))
        grain /= grain.std() + 1.5
        layer = layer * np.clip(1 - float(style["wear"]) * np.clip(np.abs(grain) - 0.6, 0, 2), 0, 1)
    if "chip" in style:  # paint flaked off in patches, the same every build
        noise = np.random.default_rng(layer.shape[0] * 7919 + layer.shape[1]).random(layer.shape).astype(np.float32)
        amount, scale = (style["chip"].split(",") + [""])[:2]
        broad = cv2.GaussianBlur(noise, (0, 0), glyph * 0.15)
        noise = cv2.GaussianBlur(noise, (0, 0), max(0.6 if scale else 1.0, glyph * float(scale or 0.06)))
        noise = (noise - noise.mean()) / (noise.std() + 1e-6)
        if scale:  # rubbed off in fine grains, more in some places than in others
            noise = noise + 0.6 * (broad - broad.mean()) / (broad.std() + 1e-6)
        layer = layer * np.clip((1.9 - float(amount or 0.5) * 1.3 - noise) * 4 + 0.5, 0, 1)
    if like:  # opacity, wear and colour of the original letters
        amount = float(style["like"] or 1)
        layer = layer * min(max(like[1], 0.95 if "fit" in style else 0.7), 1.0)
        layer = layer * np.clip(1 + min(amount, 1) * (0.5 if "fit" in style else 1) * (like[2] - 1), 0, 1)
        if "c2" not in style and "even" not in style:
            ink = np.clip(ink + min(amount, 1) * like[3], 0, 255)
    if "c2" in style:  # vertical gradient from c to c2
        ramp = np.clip((np.arange(size[1]) - patch.pad) / patch.h, 0, 1)[:, None, None]
        ink = np.float32(colour(style["c"])) * (1 - ramp) + np.float32(colour(style["c2"])) * ramp
    put(layer * strength, ink)
    if like and "e" not in style and max(abs(like[4][0]), abs(like[4][1])) > 4:  # the same light and dark edges
        edge = cv2.GaussianBlur(np.clip(layer, 0, 1).astype(np.float32), (0, 0), like[5])
        light = like[4][0] * cv2.Sobel(edge, cv2.CV_32F, 1, 0, ksize=3) + like[4][1] * cv2.Sobel(edge, cv2.CV_32F, 0, 1, ksize=3)
        result = np.clip(result + float(style["like"] or 1) * light[..., None], 0, 255)
    if "strike" in style:  # a pen stroke through the word
        ys, xs = np.nonzero(shape > 0.5)
        if len(xs):
            line = np.zeros_like(shape)
            wide, middle = xs.max() - xs.min(), (ys.min() + ys.max()) // 2
            cv2.line(line, (int(xs.min() - wide * 0.08), int(middle + wide * 0.03)), (int(xs.max() + wide * 0.08), int(middle - wide * 0.03)),
                     1.0, max(1, int(0.07 * glyph * detail)), cv2.LINE_AA)
            put(shrink(line, soft), np.float32(colour(style["strike"])))
    if "ul" in style:  # a rule under the word, as wide as the word
        ys, xs = np.nonzero(shape > 0.5)
        if len(xs):
            line = np.zeros_like(shape)
            y = int(ys.max() + 0.14 * glyph * detail)
            cv2.line(line, (int(xs.min()), y), (int(xs.max()), y), 1.0, max(1, int(0.05 * glyph * detail)), cv2.LINE_AA)
            put(shrink(line, soft), ink if not style["ul"] else np.float32(colour(style["ul"])))
    if "hollow" in style:
        inner = np.clip(shape - (grow(1 - np.clip(shape, 0, 1), float(style["hollow"]))), 0, 1)
        layer = shrink(inner, soft)[..., None]
        result = result * (1 - layer) + below * layer
    if "core" in style:  # bright middle of a neon tube
        inside = cv2.distanceTransform((shape > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        put(shrink(np.clip(inside / (0.035 * glyph * detail), 0, 1).astype(np.float32) * 0.8), np.float32(colour(style["core"])))
    return result, covered


# --- one image ----------------------------------------------------------------------------------------

def redraw(image: np.ndarray, regions: list[dict], guide: list | None = None, clean: np.ndarray | None = None, find: bool = False):
    """Replace the texts. With find, only say where the letters are; that is the guide for a smaller version."""
    height, width = image.shape[:2]
    rgb = image[..., :3].copy()
    for region in regions:
        if "level" in region["style"]:  # a photographed sheet with shadows on it: take the light away and leave the paper and the print
            patch = Patch(region, width, height)
            old, inside = patch.cut(rgb), patch.zone(0, 0)
            reach = max(5, int(patch.h * 0.022)) | 1
            light = cv2.morphologyEx(cv2.medianBlur(np.clip(old, 0, 255).astype(np.uint8), 3), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))
            light = cv2.GaussianBlur(np.float32(light), (0, 0), reach / 4)
            paper = np.float32(colour(region["style"]["level"]))
            rgb = np.clip(patch.replace(rgb, np.clip(old / np.maximum(light, 20) * paper, 0, 255), inside), 0, 255)
    regions = [region for region in regions if "level" not in region["style"]]
    source = rgb.copy()
    work = []
    boxes = []
    for region in regions:
        patch = Patch(region, width, height)
        lines = int(region["style"].get("lines", max(1, region["text"].count("/") + 1)))
        grow = float(region["style"].get("grow", 0.1)) * patch.h / max(1, lines * 0.8)
        zone = patch.zone(grow * 4 + 1, grow + 1)
        back = cv2.warpPerspective(zone.astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        boxes.append(back * ("keep" not in region["style"]))
        work.append((region, patch, zone, patch.h / lines))
    inks, places = [], []
    hole = np.zeros((height, width), np.float32)
    calm = np.zeros((height, width), bool)
    grainy, size, limit, relief = calm.copy(), 0, 700.0, 0.0
    holes: list = [None] * len(work)
    borrow = find and any("hd" in region["style"] or "net" in region["style"] for region in regions)
    for index, (region, patch, zone, line) in enumerate(work):
        style = region["style"]
        others = np.zeros((height, width), np.float32)
        for other, box in enumerate(boxes):
            if other != index:
                others = np.maximum(others, box)
        blocked = patch.cut(others, cv2.BORDER_CONSTANT) > 0.4
        blocked |= patch.cut(np.ones((height, width), np.float32), cv2.BORDER_CONSTANT) < 0.5
        old = patch.cut(source)
        if "keep" in style:  # only draw
            inks.append(np.float32(colour(style.get("c", "000000"))))
            places.append(None)
            continue
        if guide and "bg" not in style:  # the colour between the letters
            between = patch.zone(0, 0) & ~blocked & (patch.cut(guide[index][1]) < 0.05)
            if between.sum() > 30:
                style = dict(style, bg="".join(f"{int(value):02x}" for value in np.median(old[between], 0)))
        mask, whole, distance, plain, noise, frame = letter_mask(old, patch.zone(0, 0), zone, blocked, style, line)
        letters = mask
        if guide:
            seen = patch.cut(guide[index][0]) > 0.5
            mask = seen & zone if (seen & zone).any() else mask
        # Colour of the original letters, with its changes across the text
        if "c" in style:
            ink = np.float32(colour(style["c"]))
        else:
            strong = mask & (distance >= np.percentile(distance[mask], 90 if "fit" in style else 60)) if mask.any() else zone
            deep = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & strong
            deep = deep if deep.sum() > 20 else strong
            middle = np.median(old[deep], 0)
            near = deep & (np.abs(old - middle).max(-1) < 60)
            ink = smooth(old, near, max(2, line * 0.25)) * 0.6 + middle * 0.4 if near.sum() > 20 else middle
        inks.append(ink)
        grow = 0.17 if noise < 5 else 0.13 if noise < 7 else 0.1 if noise < 10 else 0.07
        extra = max(1, int(round(line * float(style.get("d", grow)))))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * extra + 1,) * 2)
        mask = cv2.dilate(whole.astype(np.uint8), kernel).astype(bool) & cv2.dilate(zone.astype(np.uint8), kernel).astype(bool) & ~frame
        if "solid" in style:
            mask = zone
        holes[index] = mask
        if find:
            places.append([cv2.warpPerspective(part.astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP) for part in (letters, mask)])
            if not borrow:
                continue
        if guide:
            mask |= patch.cut(guide[index][1]) > 0.3
            if "net" in style and clean is not None:  # exactly what was taken out of the large version
                mask = patch.cut(guide[index][1]) > 0.2
            if "hd" in style:  # too little is left of the small surface: take the repaired one of the larger version
                rgb = np.clip(patch.replace(rgb, patch.cut(clean), mask), 0, 255)
                continue
        if "flip" in style:  # a symmetrical picture: take what the other half shows
            covered = cv2.warpPerspective(mask.astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            move = np.float32([[-1, 0, 2 * float(style["flip"]) * width / 100 - 1], [0, 1, 0]])
            other = cv2.warpAffine(source, move, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
            share = np.where(cv2.warpAffine(covered, move, (width, height)) > 0.02, 0, covered)
            rgb = rgb * (1 - share[..., None]) + other * share[..., None]
            left = np.where(share > 0, 0, covered)
            mask &= patch.cut(left) > 0.1
            mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)).astype(bool)
        current = patch.cut(rgb)
        rough = float(style.get("flat", noise))
        if rough >= 7:
            outside = blocked.copy()
            if "any" not in style:
                outside |= other_surface(current, mask, patch.zone(0.1, 0.25) & ~blocked, line)
            if "in" in style:  # the surface ends with the text
                outside |= ~patch.zone(0, 0)
            if "not" in style:  # lines or pictures that must not be continued through the text
                for value in style["not"].split(","):
                    strange = (np.abs(current - np.float32(colour(value))).max(-1) < 45).astype(np.uint8)
                    outside |= cv2.dilate(strange, np.ones((5, 5), np.uint8)).astype(bool)
        else:
            outside = blocked | ~plain
        if "from" in style:  # clone another part of the picture and match its light
            values = [float(value) for value in style["from"].split(",")]
            dx, dy, light = values[0] * width / 100, values[1] * height / 100, values[2] if len(values) > 2 else 1
            move = np.float32([[1, 0, -dx], [0, 1, -dy]])
            clone = patch.cut(cv2.warpAffine(rgb, move, (width, height), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101))
            near = patch.zone(line * 0.3, line * 0.3) & ~mask & ~blocked
            near = near if near.sum() > 50 else ~mask
            shift = np.clip(smooth(current, near, line) - smooth(clone, near, line), -35, 35)
            filled = np.clip(clone + shift * light, 0, 255)
        elif "rows" in style:
            filled = np.clip(along_rows(current, mask, ~cv2.dilate(mask.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool) & ~blocked), 0, 255)
        elif "fill" in style:  # light on black: nothing is behind it
            mask = zone
            filled = np.broadcast_to(np.float32(colour(style["bg"])), current.shape)
            if "ink" in style:  # two flat colours on black: take the share of the ink out of every pixel
                pair = np.float32([colour(style["bg"]), colour(style["ink"])])
                share = np.clip(current.reshape(-1, 3) @ np.linalg.pinv(pair), 0, 1)
                mask = patch.zone(0, 0)
                filled = np.clip(share.sum(1) * 1.08, 0, 1).reshape(*current.shape[:2], 1) * filled
            if "cols" in style:  # a printed panel with fine upright streaks: each column keeps its own colour
                mask = patch.zone(0, 0)
                near = mask & (np.abs(current - filled).max(-1) < float(style.get("vary", 25)))
                near = cv2.erode(near.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
                known = [x for x in range(near.shape[1]) if near[:, x].sum() >= 4]
                tones = np.array([np.median(current[near[:, x], x], 0) for x in known])
                line = np.stack([np.interp(np.arange(near.shape[1]), known, tones[:, channel]) for channel in range(3)], -1)
                filled = np.broadcast_to(line[None].astype(np.float32), current.shape)
        elif "net" in style:  # left to the inpainting model, for all texts of the image at once
            part = cv2.warpPerspective(mask.astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
            hole = np.maximum(hole, part)
            if "grain" in style:
                grainy |= part > 0.3
                values = [float(v) for v in style["grain"].split(",")] if style["grain"] else [0.0]
                size = max(size, int(values[0] or np.clip(line * 0.6, 12, 32)))
                limit = max(limit, *values[1:2], 0)
                relief = max(relief, *values[2:3], 0)
            if "plain" in style:  # a calm surface among other print: carried in from the edge instead
                calm |= part > 0.3
            continue
        else:
            filled = rebuild(current, mask, outside & ~mask, line, rough)
        rgb = np.clip(patch.replace(rgb, filled, mask), 0, 255)
    if hole.any():
        wide = hole > 0.3
        if clean is None:
            if (wide & ~calm).any():
                rgb = inpaint(rgb, wide & ~calm)
            if calm.any():
                flat = cv2.inpaint(np.clip(rgb, 0, 255).astype(np.uint8), calm.astype(np.uint8), 5, cv2.INPAINT_TELEA)
                rgb = np.where(calm[..., None], flat.astype(np.float32), rgb)
        else:  # the small version: what the model made for the large one, brought to the colours around the hole
            k = np.ones((3, 3), np.uint8)
            ring = cv2.dilate(wide.astype(np.uint8), k, iterations=3).astype(bool) & ~wide
            fill = clean + np.clip(smooth(rgb - clean, ring, 2.0), -40, 40)
            share = cv2.GaussianBlur(cv2.dilate(wide.astype(np.uint8), k).astype(np.float32), (0, 0), 0.7)[..., None]
            rgb = np.clip(rgb * (1 - share) + fill * share, 0, 255)
        for region, patch, zone, line in work:
            if "split" not in region["style"] and "tone" not in region["style"]:
                continue
            # one surface, or two that meet behind the text: each side of the outline gets the tone of its own surface
            side = outline(region["style"]["split"], width, height) if "split" in region["style"] else np.ones((height, width), np.float32)
            back = cv2.warpPerspective(zone.astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP) > 0.5
            open_, close = wide & back, cv2.dilate(back.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=max(4, int(line * 0.3))).astype(bool)
            tones = []
            wishes = (region["style"].get("tone") or "").split(";")  # inside the outline;outside
            for part, wish in zip((side > 0.98, side < 0.02), (wishes[0], wishes[-1])):
                if not part.any():
                    tones.append(rgb)
                    continue
                known = close & part & ~cv2.dilate(wide.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
                wanted = wish.split(",")
                middle = np.float32(colour(wanted[0])) if wanted[0] else np.median(rgb[known], 0)
                known &= np.abs(rgb - middle).max(-1) < (float(wanted[1]) if len(wanted) > 1 else 32)
                tones.append(smooth(np.float32(rgb), known, max(3, line * 0.15)) if known.sum() > 10 else np.broadcast_to(np.float32(middle), rgb.shape))
            made = tones[0] * side[..., None] + tones[1] * (1 - side[..., None])
            share = cv2.GaussianBlur(open_.astype(np.float32), (0, 0), 0.7)[..., None]
            rgb = np.where(open_[..., None], rgb * (1 - share) + made * share, rgb)
        if grainy.any():
            rgb = retexture(np.float32(rgb), grainy, wide & ~grainy, size, limit, relief)
        if DEBUG is not None:
            DEBUG.update(hole=hole > 0.3)
    if find:
        return places, rgb
    for region, patch, _, _ in work:
        if "orig" in region["style"]:  # a line or picture next to the text that the filling took along: put it back
            if region["style"]["orig"]:  # pixel for pixel, for hairlines that must not get softer
                back = cv2.warpPerspective(patch.zone(0, 0).astype(np.float32), patch.matrix, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP) > 0.5
                rgb = np.where(back[..., None], source, rgb)
            else:
                rgb = patch.replace(rgb, patch.cut(source), patch.zone(0, 0))
        if "disc" in region["style"]:  # a round badge that fills the box: every ring of it gets its own colour back, and the gloss on top stays
            current = patch.cut(rgb)
            ys, xs = np.mgrid[0:current.shape[0], 0:current.shape[1]].astype(np.float32)
            far = np.hypot((xs - patch.pad - patch.w / 2) / (patch.w / 2), (ys - patch.pad - patch.h / 2) / (patch.h / 2)) * max(patch.w, patch.h) / 2
            inside = far <= max(patch.w, patch.h) / 2
            rings = np.round(far).astype(int)
            flat = current.copy()
            for ring in range(rings[inside].max() + 1):
                where = inside & (rings == ring)
                if where.any():
                    flat[where] = np.median(current[where], 0)
            same = inside & (np.abs(current - flat).max(-1) < 28)
            gloss = smooth(current - flat, same, max(2.0, max(patch.w, patch.h) * 0.03))
            rgb = np.clip(patch.replace(rgb, flat + gloss, inside), 0, 255)
        if "shape" in region["style"]:  # two surfaces meet behind the text: the outline of one of them. That one is continued along its grain, the other keeps its colours
            points = np.float32(region["style"]["shape"].split(",")).reshape(-1, 2) * (width / 100, height / 100)
            side = cv2.fillPoly(np.zeros((height, width), np.float32), [np.int32(np.rint(points * 8))], 1.0, cv2.LINE_AA, 3)
            side = cv2.GaussianBlur(side, (0, 0), height * 0.006) > 0.5
            wide = hole > 0.3
            clean = ~cv2.dilate(wide.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool)
            made = rgb.copy()
            for x in np.unique(np.nonzero(wide & side)[1]):  # down every column, mirrored at the clean part of the same surface
                rows = np.nonzero(wide[:, x] & side[:, x])[0]
                free = np.nonzero(clean[:, x] & side[:, x])[0]
                if len(free) < 4:
                    continue
                below = free[free > rows.max()]
                run = below if len(below) >= 4 else free
                run = run[: np.argmax(np.diff(run) > 1) + 1] if (np.diff(run) > 1).any() else run
                step = (rows.max() - rows) % (2 * len(run))
                made[rows, x] = rgb[run[np.where(step < len(run), step, 2 * len(run) - 1 - step)], x]
            current, inside = patch.cut(rgb), patch.cut(wide.astype(np.float32)) > 0.5
            part = ~patch.cut(side.astype(np.float32), cv2.BORDER_CONSTANT).astype(bool)
            near = cv2.dilate(inside.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool) & ~inside & part
            if (inside & part).any() and near.sum() > 50:
                around = current[near]
                around = around[np.abs(around - np.median(around, 0)).max(-1) < 50]
                light, tone = around.mean(-1), current.mean(-1)
                fit = [np.polyfit(light, around[:, channel], 1) for channel in range(3)]
                mine = tone[inside & part]
                level = (tone - mine.mean()) / max(1.0, mine.std()) * light.std() + light.mean()
                other = current[cv2.dilate(inside.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool) & ~inside & ~part]
                if len(other) > 50:  # only where the filling took the colour of the outlined surface
                    axis = np.median(other, 0) - np.median(around, 0)
                    wrong = ((current - np.median(around, 0)) @ axis) / max(1.0, float(axis @ axis))
                    wrong = cv2.GaussianBlur(np.clip((wrong - 0.12) / 0.2, 0, 1).astype(np.float32), (0, 0), 1.5)[..., None]
                    odd = inside & part & (wrong[..., 0] > 0.5)
                    if odd.sum() > 20:  # these were filled lighter or darker than their own surface as well
                        level = (tone - tone[odd].mean()) / max(1.0, tone[odd].std()) * light.std() + light.mean()
                    made_other = np.dstack([np.polyval(fit[channel], level) for channel in range(3)])
                    rgb = patch.replace(rgb, current * (1 - wrong) + made_other * wrong, inside & part)
            share = (cv2.GaussianBlur(side.astype(np.float32), (0, 0), 0.8) * wide)[..., None]
            rgb = np.clip(rgb * (1 - share) + made * share, 0, 255)
        if "palette" in region["style"]:  # the filled part may only use the colours of the surface around it
            current, inside = patch.cut(rgb), patch.cut(hole) > 0.3
            around = current[~inside]
            if inside.any() and len(around) > 50:
                light = around.mean(-1)
                fit = [np.polyfit(light, around[:, channel], 1) for channel in range(3)]
                tone = current.mean(-1)
                rgb = np.clip(patch.replace(rgb, np.dstack([np.polyval(fit[channel], tone) for channel in range(3)]), inside), 0, 255)
    alpha = image[..., 3].copy()
    if any("window" in region["style"] for region, _, _, _ in work):
        alpha[:] = 255  # the letters are holes that show what the game draws behind the image: close the old ones
    levels = {}
    for number, (region, patch, _, _) in enumerate(work):
        if "cut" not in region["style"]:
            continue
        if region["style"]["cut"]:  # only draw, up to this opacity
            levels[number] = float(region["style"]["cut"])
            continue
        inside, seen = patch.zone(0, 0), patch.cut(alpha)
        levels[number] = float(seen[inside].max())
        low = float(np.percentile(seen[inside], 5))
        flat = np.full((*seen.shape, 1), low, np.float32)
        ys, xs = np.nonzero(inside)
        area = cv2.GaussianBlur(seen, (0, 0), 2)[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        rim = np.concatenate([area[0], area[-1], area[:, 0], area[:, -1]])
        if "slope" in region["style"]:  # an uneven surface
            flat[..., 0] = membrane(seen, inside)
        alpha = patch.replace(alpha[..., None], flat, inside)[..., 0]
    for number, ((region, patch, _, _), ink) in enumerate(zip(work, inks)):
        if not region["text"].strip():
            continue
        below = patch.cut(rgb)
        before = rgb
        like = None
        if "like" in region["style"] and "o" not in region["style"]:
            where = holes[number] if holes[number] is not None else patch.cut(hole) > 0.3  # a text drawn over several erased ones
            if where.any():
                like = measure(patch.cut(source), below, ink, where)
        paint = None
        if "old" in region["style"] and "," in region["style"]["old"]:  # the colours of the old paint, spread over the gaps between the old letters
            old = patch.cut(source)
            near = np.abs(old - ink).max(-1) < float(region["style"]["old"].split(",")[1])
            near &= patch.zone(0, 0)
            paint = smooth(old, cv2.erode(near.astype(np.uint8), np.ones((3, 3), np.uint8)), max(0.6, patch.h * 0.02))
        drawn, covered = draw_text(region, patch, below, ink, like, paint)
        rgb = np.clip(patch.paste(rgb, drawn - below), 0, 255)
        if "under" in region["style"]:  # something lies over the text between two columns, like a strip of tape
            left, right, amount = (list(map(float, region["style"]["under"].split(","))) + [0.8])[:3]
            xs = np.arange(rgb.shape[1], dtype=np.float32) * 100 / rgb.shape[1]
            band = np.clip(np.minimum(xs - left, right - xs) * rgb.shape[1] / 200 + 0.5, 0, 1)[None, :, None] * amount
            rgb = rgb * (1 - band) + before * band
        if "clip" in region["style"]:  # the text ends where its surface ends
            share = outline(region["style"]["clip"], width, height)[..., None]
            rgb = rgb * share + before * (1 - share)
        if "over" in region["style"]:  # the first colour lies over the text, the second one carries it: paint that has come off
            top, ground = (np.float32(colour(value)) for value in region["style"]["over"].split(","))
            axis = ground - top
            share = np.clip((((cv2.GaussianBlur(np.float32(before), (0, 0), 0.8) - top) @ axis) / float(axis @ axis) - 0.35) / 0.25, 0, 1)[..., None]
            rgb = rgb * share + before * (1 - share)
        if number in levels:  # the letters are cut out by the alpha channel
            share = np.clip(patch.paste(np.zeros_like(alpha), covered), 0, 1)
            alpha = alpha * (1 - share) + levels[number] * share
        if "alpha" in region["style"]:
            alpha = np.maximum(alpha, patch.paste(np.zeros_like(alpha), covered * 255))
        if "window" in region["style"]:
            alpha = np.clip(alpha - patch.paste(np.zeros_like(alpha), covered * 255), 0, 255)
    return np.dstack([rgb, alpha])


def sources(folder: Path, hd: bool, also: list[Path] = []) -> dict[str, tuple[Path, int, int]]:
    """The file the game would load for each name."""
    files = {}
    for path in ([folder / name for name in HD] if hd else [*(folder / name for name in GAME), *also]):
        for name, offset, size in rez.entries(path):
            files[name.upper()] = (path, offset, size)
    return files


def read(place: tuple[Path, int, int]) -> bytes:
    path, offset, size = place
    with path.open("rb") as handle:
        handle.seek(offset)
        return handle.read(size)


def make(name: str, regions: list[dict], place: tuple[Path, int, int], hd: bool, output: Path, larger: tuple[Path, int, int] | None = None) -> str:
    cv2.setNumThreads(1)
    data = read(place)
    target = output / name
    target.parent.mkdir(parents=True, exist_ok=True)
    if name.endswith(".PCX"):
        original = Image.open(io.BytesIO(data))
        result = redraw(np.asarray(original.convert("RGBA"), np.float32), regions)
        picture = Image.fromarray(np.rint(result[..., :3]).astype(np.uint8))
        if original.mode == "P":
            picture = picture.quantize(256, dither=Image.Dither.FLOYDSTEINBERG)
        picture.save(target, "PCX")
        return name
    image = dtx_read(data)
    # Small originals are doubled, otherwise the Chinese could not be read. Screen graphics are
    # drawn pixel by pixel and keep their size.
    screen = name.startswith("INTERFACE/")
    if not hd and not screen:
        image = np.clip(cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC), 0, 255)
    guide = clean = None
    if larger:  # the letters are much easier to find in the high resolution version
        size = (image.shape[1], image.shape[0])
        places, clean = redraw(dtx_read(read(larger)), regions, find=True)
        clean = cv2.resize(clean, size, interpolation=cv2.INTER_AREA)
        guide = [part and [cv2.resize(layer, size, interpolation=cv2.INTER_AREA) for layer in part] for part in places]
    target.write_bytes(dtx_write(data[:164], redraw(image, regions, guide, clean), not screen))
    return name


def use_model(path: Path) -> None:
    global MODEL
    MODEL = path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hd", action="store_true")
    parser.add_argument("--pack", type=Path, help="folder of the HD texture pack")
    parser.add_argument("--also", type=Path, action="append", default=[], help="another REZ with images for the standard set")
    parser.add_argument("--recipe", type=Path, default=ROOT / "translations/images.txt")
    parser.add_argument("--only", help="part of the image names to make")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--model", type=Path, default=ROOT / "build/models/lama_fp32.onnx", help="LaMa model for the texts with the net style")
    args = parser.parse_args()
    pack = args.pack or args.game / "Custom/Mods/Modernizer"
    files = sources(pack if args.hd else args.game, args.hd, args.also)
    packs = all((pack / name).is_file() for name in HD)
    larger = sources(pack, True) if packs and not args.hd else {}
    images = read_recipe(args.recipe)
    jobs, missing = [], []
    for name, regions in images.items():
        if "@" in name:
            continue
        if not args.hd and f"{name}@standard" in images:
            regions = images[f"{name}@standard"]
            larger.pop(name, None)
        if args.only and not any(part in name for part in args.only.upper().split(",")):
            continue
        (jobs if name in files else missing).append((name, regions))
    failed = 0
    with ProcessPoolExecutor(args.jobs, initializer=use_model, initargs=(args.model,)) as pool:
        running = [(name, pool.submit(make, name, regions, files[name], args.hd, args.output, None if name.endswith(".PCX") else larger.get(name))) for name, regions in jobs]
        for name, job in running:
            try:
                job.result()
            except Exception as exc:  # report every image that fails, then stop the build
                print(f"ERROR: {name}: {exc!r}", file=sys.stderr)
                failed += 1
    lost = [name for name, _ in missing if not args.hd and name not in larger]
    if lost:  # a few names exist only in the high resolution pack
        print("ERROR: not in the game: " + ", ".join(lost), file=sys.stderr)
        failed += 1
    print(f"{len(jobs) - failed} images")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
