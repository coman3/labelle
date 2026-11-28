from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image

import labelle.resources.fonts
from labelle.lib.devices import finishing as finishing_module
from labelle.lib.devices import tsc_labeler as tsc_module
from labelle.lib.devices.finishing import (
    CutMode,
    CutterError,
    Finishing,
    SerialCutter,
    SerialCutterConfig,
    TscCutterModule,
    cutter_from_dict,
    decode_escapes,
)
from labelle.lib.devices.labeler import PrintCancelledError
from labelle.lib.devices.tsc_labeler import (
    TSC_MEDIA_SIZES,
    Orientation,
    TscConnection,
    TscLabeler,
    TscLabelerPrintError,
    TscMedia,
    find_media_size,
)
from labelle.lib.render_engines import (
    PrintPayloadRenderEngine,
    RenderContext,
    TextRenderEngine,
)

FONT_FILE_NAME = str(
    Path(labelle.resources.fonts.__file__).parent / "Carlito-Regular.ttf"
)
SIZE_4X6 = find_media_size("4x6in")
ROLL_4IN = find_media_size("roll-4in")
RIBBON_25 = find_media_size("ribbon-25mm")


def _labeler(orientation: Orientation = Orientation.LANDSCAPE, **kwargs) -> TscLabeler:
    return TscLabeler(media=TscMedia(SIZE_4X6, orientation), **kwargs)


def _parse_job(job: bytes) -> tuple[list[str], tuple[int, ...], bytes, bytes]:
    match = re.search(rb"BITMAP (\d+),(\d+),(\d+),(\d+),0,", job)
    assert match is not None
    x, y, width_bytes, height = (int(v) for v in match.groups())
    header = job[: match.start()].decode().split("\r\n")
    data_end = match.end() + width_bytes * height
    return (
        header,
        (x, y, width_bytes, height),
        job[match.end() : data_end],
        job[data_end:],
    )


# --- Geometry and media ---


def test_classic_geometry_landscape():
    labeler = _labeler(Orientation.LANDSCAPE)
    # 4x6" at 203 dpi is 812x1218 dots, with a 3mm (23 dot) edge margin
    assert labeler.fixed_length_px == 1218
    assert labeler.height_px == 812 - 2 * 23
    assert labeler.labeler_margin_px == (0, 23)
    assert labeler.shrink_to_fit


def test_classic_geometry_portrait():
    labeler = _labeler(Orientation.PORTRAIT)
    assert labeler.fixed_length_px == 812
    assert labeler.height_px == 1218 - 2 * 23


def test_page_setup_die_cut():
    setup = _labeler(Orientation.PORTRAIT).page_setup()
    assert (setup.width_px, setup.height_px, setup.feed_along_x) == (812, 1218, False)
    setup = _labeler(Orientation.LANDSCAPE).page_setup()
    assert (setup.width_px, setup.height_px, setup.feed_along_x) == (1218, 812, True)


def test_page_setup_roll_media():
    labeler = TscLabeler(media=TscMedia(RIBBON_25))
    setup = labeler.page_setup()
    assert setup.is_roll
    assert setup.height_px == 199  # 25 mm at 8 dots/mm
    assert labeler.fixed_length_px is None
    assert not labeler.shrink_to_fit


def test_roll_media_is_always_landscape():
    labeler = TscLabeler(media=TscMedia(ROLL_4IN, Orientation.PORTRAIT))
    assert labeler.media.orientation == Orientation.LANDSCAPE


def test_media_options():
    options = _labeler().media_options
    die_cut = [s for s in TSC_MEDIA_SIZES if not s.is_continuous]
    rolls = [s for s in TSC_MEDIA_SIZES if s.is_continuous]
    assert len(options) == 2 * len(die_cut) + len(rolls)
    assert ("4x6 in shipping - landscape", TscMedia(SIZE_4X6)) in options
    assert ("Satin ribbon 25 mm", TscMedia(RIBBON_25)) in options


def test_find_media_size_rejects_unknown():
    with pytest.raises(ValueError, match="Valid sizes"):
        find_media_size("9x9in")


# --- Print jobs ---


@pytest.mark.parametrize("orientation", list(Orientation))
def test_classic_print_job_layout(orientation):
    labeler = _labeler(orientation)
    assert labeler.fixed_length_px is not None
    bitmap = Image.new("1", (labeler.fixed_length_px, labeler.height_px))
    header, (x, y, width_bytes, height), _, trailer = _parse_job(
        labeler.build_print_job(bitmap)
    )
    assert header == ["SIZE 101.60 mm,152.40 mm", "GAP 3.00 mm,0 mm", "CLS", ""]
    assert trailer == b"\r\nPRINT 1,1\r\n"
    # The full label is sent, with rows spanning the print head
    assert (x, y, width_bytes, height) == (0, 0, 102, 1218)


def test_landscape_page_left_edge_prints_first():
    labeler = _labeler(Orientation.LANDSCAPE)
    page = Image.new("1", (1218, 812))
    page.putpixel((0, 0), 1)  # top-left corner of the page
    raster = labeler.page_to_raster(page)
    assert raster.size == (812, 1218)
    assert raster.getbbox() == (811, 0, 812, 1)


def test_print_job_polarity():
    """Burned pixels (1) must be sent as 0 bits, which TSPL prints black."""
    labeler = _labeler()
    raster = Image.new("1", (16, 2))
    raster.putpixel((0, 0), 1)
    _, (_, _, width_bytes, height), data, _ = _parse_job(
        labeler.build_raster_job(raster)
    )
    assert (width_bytes, height) == (2, 2)
    assert data == bytes([0x7F, 0xFF, 0xFF, 0xFF])


def test_print_job_settings():
    labeler = _labeler(speed=2, density=9, thermal_transfer=False)
    raster = Image.new("1", (812, 1218))
    header, _, _, trailer = _parse_job(labeler.build_raster_job(raster, copies=3))
    assert header[2:6] == ["SPEED 2", "DENSITY 9", "SET RIBBON OFF", "CLS"]
    assert trailer == b"\r\nPRINT 3,1\r\n"


def test_roll_job_uses_content_length_and_no_gap():
    labeler = TscLabeler(media=TscMedia(RIBBON_25))
    page = Image.new("1", (800, labeler.page_setup().height_px))  # ~100 mm long
    header, (_, _, _, height), _, _ = _parse_job(
        labeler.build_raster_job(labeler.page_to_raster(page))
    )
    assert height == 800
    assert header[:3] == ["SIZE 25.00 mm,100.10 mm", "GAP 0 mm,0 mm", "SET RIBBON ON"]


def test_roll_job_too_long():
    labeler = TscLabeler(media=TscMedia(ROLL_4IN))
    raster = Image.new("1", (812, 8 * 2300))
    with pytest.raises(TscLabelerPrintError, match="maximum"):
        labeler.build_raster_job(raster)


def test_density_out_of_range():
    with pytest.raises(ValueError, match="Density"):
        TscLabeler(density=16)


def test_shrink_to_fit_long_text():
    """Long content shrinks to fit the fixed label length instead of failing."""
    labeler = _labeler()
    engine = PrintPayloadRenderEngine(
        render_engine=TextRenderEngine(
            ["A very long line of text " * 4], font_file_name=FONT_FILE_NAME
        ),
        visible_horizontal_margin_px=24,
        labeler_margin_px=labeler.labeler_margin_px,
        max_width_px=labeler.fixed_length_px,
        min_width_px=labeler.fixed_length_px,
        shrink_to_fit=True,
    )
    bitmap, _ = engine.render_with_meta(
        RenderContext(height_px=labeler.height_px, dpi=labeler.dpi)
    )
    assert bitmap.size == (labeler.fixed_length_px, labeler.height_px)
    bbox = bitmap.getbbox()
    assert bbox is not None
    assert bbox[1] > 0
    assert bbox[3] < labeler.height_px


# --- Printing over a mocked USB connection ---


def _mock_device(status: int = 0x00) -> MagicMock:
    device = MagicMock()

    def read(size, timeout):
        # Draining stale input (short timeouts) finds nothing; queries get status
        return b"" if timeout <= 50 else bytes([status])

    device.devin.read.side_effect = read
    return device


def _writes(device: MagicMock) -> list[bytes]:
    return [call.args[0] for call in device.devout.write.call_args_list]


def _jobs(device: MagicMock) -> list[bytes]:
    return [w for w in _writes(device) if w.startswith(b"SIZE")]


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(tsc_module.time, "sleep", lambda _: None)
    monkeypatch.setattr(finishing_module.time, "sleep", lambda _: None)


def test_print_sends_one_job_with_copies():
    labeler = _labeler()
    device = _mock_device()
    labeler._device = device
    page = Image.new("1", (1218, 812))
    labeler.print_page(page, copies=2)
    writes = _writes(device)
    assert writes[0] == b"\x1b!?"
    assert writes[1] == labeler.build_raster_job(labeler.page_to_raster(page), 2)
    device.dispose.assert_called_once()
    device.reattach_kernel_driver.assert_called_once()


def test_print_refuses_when_out_of_paper():
    labeler = _labeler()
    device = _mock_device(status=0x04)
    labeler._device = device
    with pytest.raises(TscLabelerPrintError, match="out of paper"):
        labeler.print_page(Image.new("1", (1218, 812)))
    assert len(_writes(device)) == 1
    device.reattach_kernel_driver.assert_called_once()


def test_cut_requires_cutter():
    labeler = _labeler()
    labeler._device = _mock_device()
    with pytest.raises(TscLabelerPrintError, match="no cutter"):
        labeler.print_page(
            Image.new("1", (1218, 812)), finishing=Finishing(CutMode.END_OF_JOB)
        )


def test_tsc_cutter_module_is_configured_on_the_printer():
    labeler = _labeler(cutter=TscCutterModule())
    device = _mock_device()
    labeler._device = device
    labeler.print_page(
        Image.new("1", (1218, 812)),
        copies=6,
        finishing=Finishing(CutMode.EVERY_N_LABELS, every_n=3),
    )
    jobs = _jobs(device)
    assert len(jobs) == 1
    assert b"SET CUTTER 3\r\nCLS\r\n" in jobs[0]
    assert jobs[0].endswith(b"PRINT 6,1\r\n")


class FakeSerial:
    def __init__(self, ack: bytes = b""):
        self.written: list[bytes] = []
        self._ack = ack

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.written.append(data)

    def flush(self):
        pass

    def read(self, size):
        return self._ack

    def close(self):
        pass


def test_serial_cutter_cuts_each_label(monkeypatch, no_sleep):
    port = FakeSerial(ack=b"OK\r\n")
    cutter = SerialCutter(
        SerialCutterConfig(cut_command=r"CUT\n", ack="OK", offset_mm=10)
    )
    monkeypatch.setattr(cutter, "_open", lambda: port)
    labeler = _labeler(cutter=cutter)
    device = _mock_device()
    labeler._device = device
    progress = []
    labeler.print_page(
        Image.new("1", (1218, 812)),
        copies=2,
        finishing=Finishing(CutMode.EVERY_N_LABELS, every_n=1),
        progress=lambda done, total, msg: progress.append((done, total)),
    )
    feeds = [w for w in _writes(device) if w.startswith((b"FEED", b"BACKFEED"))]
    jobs = _jobs(device)
    assert len(jobs) == 2
    assert all(job.endswith(b"PRINT 1,1\r\n") for job in jobs)
    assert feeds == [b"FEED 80\r\n", b"BACKFEED 80\r\n"] * 2
    assert port.written == [b"CUT\n", b"CUT\n"]
    assert progress[-1] == (2, 2)


def test_serial_cutter_without_ack_times_out(monkeypatch, no_sleep):
    cutter = SerialCutter(SerialCutterConfig(ack="OK", ack_timeout_s=0))
    monkeypatch.setattr(cutter, "_open", lambda: FakeSerial(ack=b""))
    with pytest.raises(CutterError, match="acknowledge"):
        cutter.test_cut()


def test_roll_is_split_when_cutting_every_x_mm(monkeypatch, no_sleep):
    port = FakeSerial()
    cutter = SerialCutter(SerialCutterConfig(cut_command="X"))
    monkeypatch.setattr(cutter, "_open", lambda: port)
    labeler = TscLabeler(media=TscMedia(ROLL_4IN), cutter=cutter)
    device = _mock_device()
    labeler._device = device
    page = Image.new("1", (2000, 812))  # 250 mm long
    labeler.print_page(page, finishing=Finishing(CutMode.EVERY_X_MM, every_mm=100))
    lengths = [
        re.findall(rb"SIZE [\d.]+ mm,([\d.]+) mm", job)[0] for job in _jobs(device)
    ]
    assert lengths == [b"99.97", b"99.97", b"50.30"]
    assert port.written == [b"X"] * 3


def test_cancel_stops_before_the_next_label(no_sleep):
    labeler = TscLabeler(media=TscMedia(ROLL_4IN), cutter=TscCutterModule())
    device = _mock_device()
    labeler._device = device
    with pytest.raises(PrintCancelledError):
        labeler.print_page(
            Image.new("1", (2000, 812)),
            finishing=Finishing(CutMode.EVERY_X_MM, every_mm=100),
            cancelled=lambda: True,
        )
    assert _jobs(device) == []
    device.reattach_kernel_driver.assert_called_once()


# --- Finishing ---


def test_cut_after():
    every_2 = Finishing(CutMode.EVERY_N_LABELS, every_n=2)
    assert [every_2.cut_after(i, 5) for i in range(5)] == [
        False,
        True,
        False,
        True,
        True,
    ]
    end = Finishing(CutMode.END_OF_JOB)
    assert [end.cut_after(i, 3) for i in range(3)] == [False, False, True]
    assert not Finishing().cut_after(0, 1)


def test_decode_escapes():
    assert decode_escapes(r"CUT\r\n") == b"CUT\r\n"
    assert decode_escapes(r"\x1bC") == b"\x1bC"


def test_cutter_round_trip():
    cutter = SerialCutter(SerialCutterConfig(port="/dev/ttyACM0", baudrate=115200))
    restored = cutter_from_dict(cutter.to_dict())
    assert isinstance(restored, SerialCutter)
    assert restored.config == cutter.config
    assert isinstance(cutter_from_dict({"kind": "tsc"}), TscCutterModule)
    assert cutter_from_dict(None) is None


# --- Media detection ---


def _connection(settings: dict[str, str]) -> MagicMock:
    connection = MagicMock(spec=TscConnection)
    connection.get_setting.side_effect = settings.get
    return connection


def test_detect_loaded_media_selects_matching_preset():
    labeler = _labeler()
    labeler.media = TscMedia(find_media_size("2x1in"))
    labeler._detect_loaded_media_from(
        _connection({"PAPER WIDTH": "812", "PAPER SIZE": "1219", "GAP SIZE": "24"})
    )
    assert labeler.media.size == SIZE_4X6


def test_detect_loaded_media_keeps_printer_gap():
    labeler = _labeler()
    labeler._detect_loaded_media_from(
        _connection({"PAPER WIDTH": "812", "PAPER SIZE": "1219", "GAP SIZE": "16"})
    )
    assert labeler.media.size.key == "4x6in"
    assert labeler.media.size.gap_mm == pytest.approx(2.0, abs=0.01)


def test_detect_loaded_media_adds_custom_size():
    labeler = _labeler()
    labeler._detect_loaded_media_from(
        _connection({"PAPER WIDTH": "464", "PAPER SIZE": "240", "GAP SIZE": "24"})
    )
    assert re.match(r"58x30 mm \(loaded\)", labeler.media.size.name)
    assert labeler.media_options[0][1] == labeler.media


def test_detect_continuous_media():
    labeler = _labeler()
    labeler._detect_loaded_media_from(
        _connection({"PAPER WIDTH": "608", "PAPER SIZE": "800", "GAP SIZE": "0"})
    )
    assert labeler.media.size.key == "roll-3in"
