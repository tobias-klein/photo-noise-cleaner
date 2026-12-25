"""Generate a multi-resolution Windows icon from the shared SVG artwork."""

import io
from pathlib import Path
import sys

from PIL import Image
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def create_icon(source, destination):
    renderer = QSvgRenderer(str(source))
    if not renderer.isValid():
        raise ValueError(f"Cannot load SVG icon: {source}")
    image = QImage(256, 256, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()
    buffer = QBuffer()
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
        raise RuntimeError("Cannot render Windows icon.")
    with Image.open(io.BytesIO(bytes(buffer.data()))) as rendered:
        rendered.save(destination, format="ICO", sizes=[
            (16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256),
        ])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: create_icon.py OUTPUT.ico")
    root = Path(__file__).resolve().parents[3]
    create_icon(root / "packaging/flatpak/io.github.tobias_klein.PhotoNoiseCleaner.svg", Path(sys.argv[1]))
