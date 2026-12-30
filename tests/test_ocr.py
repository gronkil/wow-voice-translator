import numpy as np
import pytest

from wvt import ocr


@pytest.mark.parametrize(
    "line, prefix, body",
    [
        ("[Party] [Thrallgar]: pull after drink", "[Party] [Thrallgar]:", "pull after drink"),
        ("[2. Trade] [Aeli]: WTS mats", "[2. Trade] [Aeli]:", "WTS mats"),
        ("[Raid Warning] [Mo]: SPREAD OUT", "[Raid Warning] [Mo]:", "SPREAD OUT"),
        ("Velrin says: You will never take this keep!", "Velrin says:", "You will never take this keep!"),
        ("[Mo] whispers: inv pls", "[Mo] whispers:", "inv pls"),
        ("[Partyl [Thrallgarr watch the patrol", "[Party] [Thrallgar]", "watch the patrol"),
        ("[Pany] [Thrallgarl: watch out", "[Pany] [Thrallgar]:", "watch out"),
        ("[Real Name] [Bob]: hi", "[Real Name] [Bob]:", "hi"),
        ("I need [Linen Cloth] for this", "", "I need [Linen Cloth] for this"),
        ("just a message: with a colon", "", "just a message: with a colon"),
        ("  [Party]   [Ann]:   hi  ", "[Party] [Ann]:", "hi"),
        ("[Party] [Ann]:", "", "[Party] [Ann]:"),
        ("", "", ""),
    ],
)
def test_split_prefix(line, prefix, body):
    assert ocr.split_prefix(line) == (prefix, body)


def test_scale_for_keeps_letters_readable():
    assert ocr.scale_for(10) == 4
    assert ocr.scale_for(14) == 3
    assert ocr.scale_for(20) == 2
    assert ocr.scale_for(40) == 2
    assert ocr.scale_for(0) == 3


def test_preprocess_dark_text_on_white_and_upscaled():
    rgb = np.full((10, 20, 3), 20, np.uint8)
    rgb[3:7, 5:15] = (255, 128, 0)  # orange "text" on a dark background
    out = ocr.preprocess(rgb, 14)
    assert out.shape == (30, 60)
    assert out.dtype == np.uint8
    assert out[0, 0] > 200  # background -> white
    assert out[15, 30] < 50  # text -> dark


def test_unavailable_engine_reports_instead_of_crashing(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("winrt"):
            raise ImportError("no winrt")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    engine = ocr.LineOcr()
    assert not engine.available
    assert "winrt" in engine.error
    with pytest.raises(RuntimeError):
        engine.read_line(np.zeros((5, 5, 3), np.uint8), 14)


def _render_line(text: str, color: tuple[int, int, int], px: int) -> np.ndarray:
    QtGui = pytest.importorskip("PySide6.QtGui")
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication([])  # noqa: F841 - needed for fonts
    img = QtGui.QImage(640, px + 6, QtGui.QImage.Format.Format_RGB32)
    img.fill(QtGui.QColor(18, 18, 22))
    painter = QtGui.QPainter(img)
    font = QtGui.QFont("Arial")
    font.setPixelSize(px)
    painter.setFont(font)
    painter.setPen(QtGui.QColor(*color))
    painter.drawText(2, px, text)
    painter.end()
    w, h = img.width(), img.height()
    arr = np.frombuffer(img.constBits(), np.uint8).reshape(h, img.bytesPerLine() // 4, 4)
    return arr[:, :w, 2::-1].copy()


def test_reads_rendered_chat_line_with_windows_ocr():
    engine = ocr.LineOcr()
    if not engine.available:
        pytest.skip(f"Windows OCR unavailable: {engine.error}")
    line = "[Party] [Thrallgar]: watch the patrol on the left side"
    got = engine.read_line(_render_line(line, (170, 170, 255), 14), 14)
    prefix, body = ocr.split_prefix(got)
    assert prefix.startswith("[P")  # OCR may misread "Party", but the prefix is split off
    words = set(body.lower().split())
    assert {"watch", "the", "patrol", "side"} <= words
