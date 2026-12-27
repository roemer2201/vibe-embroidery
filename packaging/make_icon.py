"""Create the icon file for Windows from the drawing of the application icon."""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "vibe_embroidery" / "ui" / "data" / "icon.svg"
TARGET = ROOT / "build" / "icon.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def draw(renderer: QSvgRenderer, size: int) -> Image.Image:
    """Draw every size separately, which is sharper than reducing a large picture."""
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(buffer.data().data())).convert("RGBA")


def main() -> int:
    application = QGuiApplication(sys.argv[:1])
    renderer = QSvgRenderer(str(SOURCE))
    pictures = [draw(renderer, size) for size in SIZES]
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    pictures[-1].save(
        TARGET, sizes=[(s, s) for s in SIZES], append_images=pictures[:-1], format="ICO"
    )
    print(TARGET)
    del application
    return 0


if __name__ == "__main__":
    sys.exit(main())
