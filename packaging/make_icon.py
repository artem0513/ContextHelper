import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PNG = ROOT / "packaging" / "icon.png"
NAME = "ContextHelper"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def draw(path: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from PySide6.QtGui import QGuiApplication

    from contexthelper.ui.icon import CANVAS, icon_image

    app = QGuiApplication.instance() or QGuiApplication(["make_icon", "-platform", "offscreen"])
    if not icon_image(CANVAS).save(str(path)):
        raise SystemExit(f"cannot write {path}")
    print(path)


def convert(source: Path, folder: Path) -> tuple[Path, Path]:
    from PIL import Image

    folder.mkdir(parents=True, exist_ok=True)
    ico, icns = folder / f"{NAME}.ico", folder / f"{NAME}.icns"
    with Image.open(source) as image:
        image = image.convert("RGBA")
        image.save(ico, sizes=ICO_SIZES)
        image.save(icns)
    return ico, icns


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draw the app icon into packaging/icon.png (1024 px), or convert "
                                     "that PNG to .ico and .icns.")
    parser.add_argument("--convert", type=Path, metavar="FOLDER",
                        help=f"write {NAME}.ico and {NAME}.icns from packaging/icon.png into FOLDER")
    args = parser.parse_args(argv)
    if args.convert:
        for path in convert(PNG, args.convert):
            print(path)
    else:
        draw(PNG)
    return 0


if __name__ == "__main__":
    sys.exit(main())
