"""Record docs/liveledger.gif from the demo data: uv run --with pillow python docs/make_gif.py"""

import sys
import tempfile
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, Qt
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from liveledger.data.lineups import Lineups  # noqa: E402
from liveledger.data.store import Store  # noqa: E402
from liveledger.demo_data import load_demo  # noqa: E402
from liveledger.ui.main_window import MainWindow  # noqa: E402

app = QApplication([])
frames: list[tuple[Image.Image, int]] = []


def shot(window: MainWindow, milliseconds: int) -> None:
    for _ in range(3):  # a new scroll bar needs a second layout round
        app.processEvents()
    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.ReadWrite)
    window.grab().scaledToWidth(1100, Qt.TransformationMode.SmoothTransformation).save(buffer, "PNG")
    frames.append((Image.open(BytesIO(bytes(buffer.data()))).convert("RGB"), milliseconds))


with tempfile.TemporaryDirectory() as folder:
    store = Store(Path(folder))
    load_demo(store)
    window = MainWindow(store)
    window.resize(1240, 760)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)  # lays out as if visible
    window.show()
    lineup = Lineups(store).running()

    window.tabs.setCurrentWidget(window.inventory)
    shot(window, 2200)
    window.tabs.setCurrentWidget(window.live)
    shot(window, 1800)
    for price in ("41", "19.50", None):
        if price is None:
            window.live.no_sale()
        else:
            for end in range(1, len(price) + 1):
                window.live.price.setText(price[:end])
                shot(window, 180)
            Lineups(store).sell(lineup, Lineups(store).state(lineup).current.card_id, Decimal(price))
            window.live.price.clear()
            window.refresh()
        shot(window, 1400)
    window.tabs.setCurrentWidget(window.sales)
    window.sales.table.selectRow(3)
    shot(window, 2400)
    window.tabs.setCurrentWidget(window.report)
    shot(window, 2600)
    window.report.show_box.setCurrentIndex(window.report.show_box.count() - 1)
    shot(window, 3200)
    window.close()
    store.close()

# One palette for all frames, so colours do not flicker.
sheet = Image.new("RGB", (frames[0][0].width, sum(image.height for image, _ in frames)))
top = 0
for image, _ in frames:
    sheet.paste(image, (0, top))
    top += image.height
palette = sheet.quantize(64)
images = [image.quantize(palette=palette, dither=Image.Dither.NONE) for image, _ in frames]
target = ROOT / "docs" / "liveledger.gif"
images[0].save(target, save_all=True, append_images=images[1:], duration=[ms for _, ms in frames], loop=0, optimize=True)
print(f"{target}: {len(images)} frames, {target.stat().st_size // 1024} kB")
