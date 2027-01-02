"""Read pictures from files."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from vibe_embroidery.core.errors import AppError

RASTER_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff")
VECTOR_EXTENSIONS = (".svg", ".svgz")
EXTENSIONS = RASTER_EXTENSIONS + VECTOR_EXTENSIONS
RGBA = tuple[int, int, int, int]
MARGIN_TOLERANCE = 40  # maximum difference in any RGB channel

# Vector graphics are drawn at this size; pictures beyond _MAX_SIDE are reduced.
_VECTOR_SIDE = 2400
_MAX_SIDE = 4000


class PictureError(AppError):
    """The picture cannot be read."""


@dataclass(frozen=True, eq=False)
class Picture:
    """A picture with transparency: (height, width, 4) bytes in RGBA order."""

    pixels: np.ndarray
    name: str = ""
    margin: RGBA | None = None  # original paper colour or transparency before cropping

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])

    @staticmethod
    def from_image(image: Image.Image, name: str = "") -> Picture:
        return Picture(np.asarray(image.convert("RGBA")), name)

    def image(self) -> Image.Image:
        return Image.fromarray(self.pixels, "RGBA")


def load_picture(path: str | os.PathLike[str]) -> Picture:
    """Read a raster or SVG file."""
    source = Path(path)
    if source.suffix.lower() in VECTOR_EXTENSIONS:
        return _load_svg(source)
    try:
        with Image.open(source) as opened:
            opened.draft("RGB", (_MAX_SIDE, _MAX_SIDE))
            image = ImageOps.exif_transpose(opened).convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise PictureError("cannot read the picture: {error}", error=error) from error
    except Image.DecompressionBombError as error:
        raise PictureError("the picture is too large") from error
    if max(image.size) > _MAX_SIDE:
        image.thumbnail((_MAX_SIDE, _MAX_SIDE), Image.Resampling.LANCZOS)
    return Picture.from_image(image, source.stem)


def crop_margins(picture: Picture) -> Picture:
    """Remove an empty border, so that the size of the picture is the size of the motif."""
    pixels = picture.pixels.astype(np.int16)
    opaque = pixels[..., 3] >= 128
    corners = pixels[[0, 0, -1, -1], [0, -1, 0, -1]]
    if (corners[:, 3] >= 128).all():
        colour = np.median(corners[:, :3], axis=0)
        if np.abs(corners[:, :3] - colour).max() > 24:
            return picture  # the corners differ: there is no uniform background
        filled = opaque & (np.abs(pixels[..., :3] - colour).max(axis=-1) > MARGIN_TOLERANCE)
        margin = (int(colour[0]), int(colour[1]), int(colour[2]), 255)
    else:
        filled = opaque
        margin = (0, 0, 0, 0)
    rows, columns = np.flatnonzero(filled.any(axis=1)), np.flatnonzero(filled.any(axis=0))
    if len(rows) < 2 or len(columns) < 2:
        return picture
    if rows[0] == columns[0] == 0 and (rows[-1] + 1, columns[-1] + 1) == opaque.shape:
        return picture  # no full row or column of background
    # Keep one pixel around the motif. It may disappear when the picture is resampled,
    # so remember which colour (if any) can still be the background.
    top, bottom = max(0, rows[0] - 1), rows[-1] + 2
    left, right = max(0, columns[0] - 1), columns[-1] + 2
    return Picture(picture.pixels[top:bottom, left:right], picture.name, margin)


def _load_svg(source: Path) -> Picture:
    # Qt is only needed for vector graphics; everything else works without it.
    from PySide6.QtCore import QRectF, Qt  # noqa: PLC0415
    from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: PLC0415
    from PySide6.QtSvg import QSvgRenderer  # noqa: PLC0415

    application = QGuiApplication.instance()
    if application is None:  # text in the drawing needs a font database
        application = QGuiApplication(["vibe-embroidery", "-platform", "offscreen"])
    renderer = QSvgRenderer(str(source))
    size = renderer.viewBoxF().size()
    if not renderer.isValid() or size.isEmpty():
        size = renderer.defaultSize().toSizeF()
    if not renderer.isValid() or size.isEmpty():
        raise PictureError("cannot read the drawing")
    scale = _VECTOR_SIDE / max(size.width(), size.height())
    width, height = max(1, round(size.width() * scale)), max(1, round(size.height() * scale))
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, width, height))
    painter.end()
    rows = np.frombuffer(image.constBits(), dtype=np.uint8)
    pixels = rows.reshape(height, image.bytesPerLine())[:, : width * 4].reshape(height, width, 4)
    return Picture(pixels.copy(), source.stem)
