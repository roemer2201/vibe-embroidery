"""Reduce a picture to a few clearly separated colours.

The result is a map with one colour number per pixel. Two properties matter for
embroidery: no speckles, and no thin stripes in blended colours along the edges, which
smoothed or compressed pictures would otherwise produce.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageFilter
from scipy import ndimage

from vibe_embroidery.core.threads import RGB, srgb_to_lab
from vibe_embroidery.imaging.loader import MARGIN_TOLERANCE, RGBA, Picture

TRANSPARENT = -1
MAX_COLOURS = 16

_WORK_SIDE = 1200  # pixels along the longer side while processing
_MAX_RESOLUTION = 12.0  # pixels per mm
_AUTO_LIMIT = 12  # most colours the automatic mode proposes
_SAME_COLOUR = 9.0  # Lab distance below which two shades count as one colour
_SIMILAR_COLOUR = 13.0  # the same for the automatic number of colours
# Stripes of one or two source pixels are never surrounded by their own colour, just like
# the blends that compression leaves at edges. Only the amount tells them apart: such a
# blend covers up to 0.12 % of a picture.
_RARE = 0.0015


@dataclass(frozen=True, eq=False)
class Segmentation:
    """Colour numbers per pixel."""

    labels: np.ndarray  # (height, width) int16, TRANSPARENT where there is nothing
    palette: tuple[RGB, ...]
    resolution: float  # pixels per millimetre
    background: int | None  # the colour that most likely is the background


def working_image(picture: Picture, width_mm: float) -> tuple[np.ndarray, float]:
    """Resample the picture; returns RGBA pixels and the resolution in pixels per mm."""
    height_mm = width_mm * picture.height / picture.width
    resolution = min(_WORK_SIDE / max(width_mm, height_mm), _MAX_RESOLUTION)
    size = (max(4, round(width_mm * resolution)), max(4, round(height_mm * resolution)))
    # With premultiplied alpha, transparent pixels do not bleed into the edges.
    pixels = picture.pixels.astype(np.float32)
    alpha = pixels[..., 3:] / 255.0
    pixels[..., :3] *= alpha
    shrinking = size[0] < picture.width
    method = Image.Resampling.BOX if shrinking else Image.Resampling.BICUBIC
    channels = [np.asarray(Image.fromarray(pixels[..., i]).resize(size, method)) for i in range(4)]
    result = np.stack(channels, axis=-1)
    alpha = np.clip(result[..., 3:] / 255.0, 0.0, 1.0)
    result[..., :3] /= np.maximum(alpha, 1.0 / 255.0)
    return np.clip(np.rint(result), 0, 255).astype(np.uint8), size[0] / width_mm


def segment(
    picture: Picture,
    width_mm: float,
    colours: int = 0,
    smoothing: int = 1,
    min_area: float = 1.5,
) -> Segmentation:
    """Separate the colours of a picture that will be ``width_mm`` wide.

    ``colours`` = 0 chooses the number automatically. ``smoothing`` (0 to 3) removes
    noise. Patches smaller than ``min_area`` square millimetres disappear.
    """
    pixels, resolution = working_image(picture, width_mm)
    opaque = pixels[..., 3] >= 128
    # Size of one pixel of the original picture, in pixels of the working image
    grain = max(1.0, resolution * width_mm / picture.width)
    image = Image.fromarray(pixels[..., :3], "RGB")
    # Compression artefacts have the size of original pixels, not of enlarged ones.
    radius = min(4, round(0.9 * smoothing * grain))
    if radius > 0:
        image = image.filter(ImageFilter.MedianFilter(2 * radius + 1))
    rgb = np.asarray(image)
    minimum = max(1.0, min_area * resolution**2)
    palette_lab, palette_rgb = _find_palette(rgb, opaque, colours, grain, minimum)
    if len(palette_lab) == 0:
        labels = np.full(opaque.shape, TRANSPARENT, dtype=np.int16)
        return Segmentation(labels, (), resolution, None)
    labels = _nearest(rgb, palette_lab)
    labels[~opaque] = TRANSPARENT
    labels = _dissolve_blends(labels, rgb, palette_lab, grain)
    labels = remove_small(labels, minimum)
    background = _find_background(labels, palette_rgb, picture.margin)
    if background is not None:
        labels, palette_rgb = _separate_background(labels, palette_rgb, background)

    # Drop colours that did not survive.
    used = [i for i in range(len(palette_rgb)) if np.any(labels == i)]
    renumber = np.full(len(palette_rgb) + 1, TRANSPARENT, dtype=np.int16)
    renumber[used] = np.arange(len(used))
    palette = tuple(palette_rgb[i] for i in used)
    if background is not None:
        background = used.index(background)
    return Segmentation(renumber[labels], palette, resolution, background)


# Palette -----------------------------------------------------------------------


def _find_palette(
    rgb: np.ndarray, opaque: np.ndarray, colours: int, grain: float, minimum: float
) -> tuple[np.ndarray, list[RGB]]:
    """Cluster the colours of the even areas; edges would only contribute blends."""
    step = max(1, round(max(rgb.shape[:2]) / 700))
    small, mask = rgb[::step, ::step], opaque[::step, ::step]
    if not mask.any():
        return np.zeros((0, 3)), []
    lab = srgb_to_lab(small)

    def surrounded(radius: int) -> np.ndarray:
        """Samples whose neighbourhood has the same colour."""
        # Require a full neighbourhood. The outermost pixel may be a mix of paper
        # and motif after cropping and resampling.
        window = (2 * radius + 1, 2 * radius + 1, 1)
        high = ndimage.maximum_filter(lab, size=window, mode="constant", cval=np.inf)
        low = ndimage.minimum_filter(lab, size=window)
        return mask & (((high - low) ** 2).sum(axis=-1) < 5.0**2)

    even = surrounded(1)
    # Look one source pixel around each sample to recognise blends on enlarged JPEG
    # edges. Limit the window to the size of the smallest requested square detail.
    half_side = math.sqrt(minimum) / (2 * step)
    radius = max(1, int(min(math.ceil(grain / step), half_side)))
    clean = surrounded(radius) if radius > 1 else even
    # Drawings with thin lines only have few even spots; then every pixel counts.
    chosen = even if even.sum() > 0.05 * mask.sum() else mask
    values = small[chosen]

    # Collect similar pixels in bins, then merge the bins.
    keys = (values >> 3).astype(np.int32) @ np.array([1024, 32, 1])
    _, inverse, counts = np.unique(keys, return_inverse=True, return_counts=True)
    means = np.column_stack(
        [np.bincount(inverse, values[:, i].astype(float)) / counts for i in range(3)]
    )
    certain = np.bincount(inverse, clean[chosen]) > 0
    order = np.argsort(-counts)[:400]
    weights, means, certain = counts[order].astype(float), means[order], certain[order]
    clusters = _merge(means, weights, certain, _RARE * len(values), colours)
    lab_clusters = srgb_to_lab(clusters)
    return lab_clusters, [
        (int(r), int(g), int(b)) for r, g, b in np.clip(np.rint(clusters), 0, 255)
    ]


def _merge(
    means: np.ndarray, weights: np.ndarray, certain: np.ndarray, rare: float, colours: int
) -> np.ndarray:
    """Agglomerative clustering of weighted colours.

    Colours that are not ``certain`` need at least the weight ``rare``.
    """
    means, weights, certain = means.copy(), weights.copy(), certain.copy()
    lab = srgb_to_lab(means)
    alive = np.ones(len(weights), dtype=bool)
    squared = ((lab[:, None, :] - lab[None, :, :]) ** 2).sum(axis=-1)
    np.fill_diagonal(squared, np.inf)

    def join(i: int, j: int) -> None:
        """Merge cluster j into cluster i."""
        share = weights[j] / (weights[i] + weights[j])
        means[i] += share * (means[j] - means[i])
        weights[i] += weights[j]
        certain[i] |= certain[j]
        lab[i] = srgb_to_lab(means[i])
        alive[j] = False
        distances = np.where(alive, ((lab - lab[i]) ** 2).sum(axis=1), np.inf)
        distances[i] = np.inf
        squared[i, :] = squared[:, i] = distances
        squared[j, :] = squared[:, j] = np.inf

    def closest(ward: bool) -> tuple[float, int, int]:
        cost = squared
        if ward:
            cost = squared * (weights[:, None] * weights) / (weights[:, None] + weights)
        i, j = divmod(int(np.argmin(cost)), len(weights))
        if weights[i] < weights[j]:
            i, j = j, i
        return float(np.sqrt(squared[i, j])), i, j

    limit = _SAME_COLOUR if colours else _SIMILAR_COLOUR
    while alive.sum() > 1:
        distance, i, j = closest(ward=False)
        if distance >= limit:
            break
        join(i, j)
    # A rare colour may be a single, sewable accent. Let remove_small decide by
    # connected area in the full label map, unless the colour may be a mere blend.
    while alive.sum() > 1 and (doubtful := alive & ~certain & (weights < rare)).any():
        j = int(np.argmin(np.where(doubtful, weights, np.inf)))
        join(int(np.argmin(squared[j])), j)
    wanted = min(colours, MAX_COLOURS) if colours else _AUTO_LIMIT
    while alive.sum() > max(1, wanted):
        _, i, j = closest(ward=True)
        join(i, j)
    chosen = np.flatnonzero(alive)
    return means[chosen[np.argsort(-weights[chosen])]]


def _nearest(rgb: np.ndarray, palette: np.ndarray) -> np.ndarray:
    """Number of the closest palette colour for every pixel, through a lookup table."""
    levels = np.arange(64) * 4 + 1.5
    grid = np.stack(np.meshgrid(levels, levels, levels, indexing="ij"), axis=-1).reshape(-1, 3)
    lab = srgb_to_lab(grid).astype(np.float32)
    distances = [((lab - colour) ** 2).sum(axis=1) for colour in palette.astype(np.float32)]
    table = np.argmin(np.stack(distances), axis=0).astype(np.int16)
    index = (rgb >> 2).astype(np.int32) @ np.array([4096, 64, 1], dtype=np.int32)
    return table[index]


# Cleaning ----------------------------------------------------------------------


def _dissolve_blends(
    labels: np.ndarray, rgb: np.ndarray, palette: np.ndarray, grain: float
) -> np.ndarray:
    """Remove thin stripes whose colour is a blend of the colours on both sides."""
    if len(palette) < 3:
        return labels
    size = 2 * max(1, round(1.7 * grain)) + 1
    thin = np.zeros(labels.shape, dtype=bool)
    for number in range(len(palette)):
        mask = labels == number
        if mask.any():
            opened = ndimage.minimum_filter(mask, size=size)
            opened = ndimage.maximum_filter(opened, size=size)
            thin |= mask & ~opened
    if not thin.any():
        return labels
    # Number the thin patches, separately per colour.
    patches = np.zeros(labels.shape, dtype=np.int32)
    colour_of = [TRANSPARENT]
    count = 0
    for number in range(len(palette)):
        found, amount = ndimage.label(thin & (labels == number))
        patches[found > 0] = found[found > 0] + count
        colour_of.extend([number] * amount)
        count += amount
    contact = np.zeros((count + 1, len(palette)), dtype=np.int64)
    for axis in (0, 1):
        front = tuple(slice(None, -1) if i == axis else slice(None) for i in (0, 1))
        back = tuple(slice(1, None) if i == axis else slice(None) for i in (0, 1))
        for here, there in ((front, back), (back, front)):
            other = labels[there]
            usable = (patches[here] > 0) & (labels[here] != other) & (other >= 0)
            np.add.at(contact, (patches[here][usable], other[usable]), 1)
    # Average colour of each patch: the palette only holds the closest known colour.
    members_of = patches[thin]
    lab = srgb_to_lab(rgb[thin])
    sizes = np.maximum(np.bincount(members_of, minlength=count + 1), 1)
    actual = np.column_stack(
        [np.bincount(members_of, lab[:, i], count + 1) / sizes for i in range(3)]
    )
    result = labels.copy()
    blends: dict[tuple[int, int], list[int]] = {}
    for patch in range(1, count + 1):
        ranking = np.argsort(-contact[patch])
        first, second = int(ranking[0]), int(ranking[1])
        if contact[patch, second] < 0.15 * contact[patch, first] or contact[patch, second] == 0:
            continue  # the same colour on both sides: a genuine line
        colour, a, b = actual[patch], palette[first], palette[second]
        axis_ab = b - a
        t = float((colour - a) @ axis_ab / max(float(axis_ab @ axis_ab), 1e-9))
        gap = float(np.linalg.norm(colour - (a + np.clip(t, 0.0, 1.0) * axis_ab)))
        # Mixing in the picture is not linear in Lab, hence the generous limit. A patch
        # that matches its own palette colour well is more likely to be a real line.
        own = float(np.linalg.norm(colour - palette[colour_of[patch]]))
        if 0.03 < t < 0.97 and gap < min(32.0, 9.0 + 2.5 * own):
            blends.setdefault((first, second), []).append(patch)
    for (first, second), members in blends.items():
        wanted = np.zeros(count + 1, dtype=bool)
        wanted[members] = True
        chosen = wanted[members_of]
        to_first = ((lab[chosen] - palette[first]) ** 2).sum(axis=-1)
        to_second = ((lab[chosen] - palette[second]) ** 2).sum(axis=-1)
        rows, columns = (axis[chosen] for axis in np.nonzero(thin))
        result[rows, columns] = np.where(to_first <= to_second, first, second)
    return result


def remove_small(labels: np.ndarray, minimum: float) -> np.ndarray:
    """Replace patches of fewer than ``minimum`` pixels by the colour around them."""
    result = labels.copy()
    small = np.zeros(labels.shape, dtype=bool)
    for number in range(TRANSPARENT, int(labels.max()) + 1):
        found, amount = ndimage.label(labels == number)
        if amount == 0:
            continue
        sizes = np.bincount(found.ravel())
        sizes[0] = 0
        small |= (sizes < minimum)[found] & (found > 0)
    if small.all():
        # There is no surviving neighbour to take over these pixels.
        result.fill(TRANSPARENT)
    elif small.any():
        index = ndimage.distance_transform_edt(small, return_distances=False, return_indices=True)
        result[small] = labels[tuple(i[small] for i in index)]
    return result


def _find_background(labels: np.ndarray, palette: list[RGB], margin: RGBA | None) -> int | None:
    """Find the original paper on the edge, guessing by majority only without a crop."""
    border = np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]])
    if not palette or (border == TRANSPARENT).mean() > 0.4:
        return None
    share = np.bincount(border[border >= 0], minlength=len(palette)) / len(border)
    if margin is not None:
        if margin[3] == 0:
            return None
        distance = np.abs(np.asarray(palette) - margin[:3]).max(axis=1)
        closest = int(np.argmin(np.where(share > 0, distance, np.inf)))
        return closest if distance[closest] <= MARGIN_TOLERANCE else None
    best = int(np.argmax(share))
    return best if share[best] > 0.5 else None


def _separate_background(
    labels: np.ndarray, palette: list[RGB], background: int
) -> tuple[np.ndarray, list[RGB]]:
    """Give areas inside the motif a number of their own.

    White eyes on white paper are part of the picture, although their colour equals the
    background.
    """
    found, amount = ndimage.label(labels == background)
    if amount < 2:
        return labels, palette
    border = np.concatenate([found[0], found[-1], found[:, 0], found[:, -1]])
    outside = np.zeros(amount + 1, dtype=bool)
    outside[border] = True
    outside[0] = True
    inside = ~outside[found]
    if not inside.any():
        return labels, palette
    result = labels.copy()
    result[inside] = len(palette)
    return result, [*palette, palette[background]]
