# === LICENSE STATEMENT ===
# Copyright (c) 2011 Sebastian J. Bronner <waschtl@sbronner.com>
#
# Copying and distribution of this file, with or without modification, are
# permitted in any medium without royalty provided the copyright notice and
# this notice are preserved.
# === END LICENSE STATEMENT ===
import logging
import sys
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from labelle import __version__
from labelle.lib.constants import (
    DEFAULT_BARCODE_TYPE,
    DEFAULT_MARGIN_PX,
    USE_QR,
    BarcodeType,
    Direction,
    Output,
    e_qrcode,
)
from labelle.lib.devices.device_manager import DeviceManager, DeviceManagerNoDevices
from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.devices.labeler import Labeler
from labelle.lib.devices.tsc_labeler import (
    TSC_MEDIA_SIZES,
    Orientation,
    TscLabeler,
    TscMedia,
    find_media_size,
)
from labelle.lib.devices.usb_device import LabelerKind
from labelle.lib.document import DocumentError, LabelDocument
from labelle.lib.document_render import (
    bitmap_to_preview,
    mm_to_dots,
    render_document,
)
from labelle.lib.env_config import is_verbose_env_vars
from labelle.lib.font_config import (
    DefaultFontStyle,
    FontStyle,
    NoFontFound,
    get_available_fonts,
    get_font_path,
)
from labelle.lib.logger import configure_logging, set_not_verbose
from labelle.lib.outputs import output_bitmap
from labelle.lib.render_engines import (
    BarcodeRenderEngine,
    BarcodeWithTextRenderEngine,
    HorizontallyCombinedRenderEngine,
    PictureRenderEngine,
    PrintPayloadRenderEngine,
    PrintPreviewRenderEngine,
    QrRenderEngine,
    RenderContext,
    RenderEngine,
    SamplePatternRenderEngine,
    TextRenderEngine,
)
from labelle.lib.utils import mm_to_px

LOG = logging.getLogger(__name__)


def mm_to_payload_px(mm: float, margin: float, dpi: float) -> float:
    """Convert a length in mm to a number of pixels of payload.

    The margin is subtracted from each side.
    """
    return max(0, (mm_to_px(mm, dpi)) - margin * 2)


def media_size_callback(value: str | None) -> str | None:
    if value is not None:
        try:
            find_media_size(value)
        except ValueError as e:
            raise typer.BadParameter(str(e)) from None
    return value


def version_callback(value: bool) -> None:
    if value:
        typer.echo(f"Labelle: {__version__}")
        raise typer.Exit()


def qr_callback(qr_content: str) -> str:
    # check if barcode, qrcode or text should be printed, use frames only on text
    if qr_content and not USE_QR:
        raise typer.BadParameter(
            "QR code cannot be used without QR support installed"
        ) from e_qrcode
    return qr_content


def get_device_manager() -> DeviceManager:
    device_manager = DeviceManager()
    try:
        device_manager.scan()
    except DeviceManagerNoDevices as e:
        err_console = Console(stderr=True)
        err_console.print(f"Error: {e}")
        raise typer.Exit() from e
    return device_manager


app = typer.Typer()


@app.command(hidden=True)
def list_devices() -> NoReturn:
    device_manager = get_device_manager()
    console = Console()
    headers = ["Manufacturer", "Product", "Serial Number", "USB"]
    table = Table(*headers, show_header=True)
    for device in device_manager.devices:
        table.add_row(
            device.manufacturer,
            device.display_name,
            device.serial_number,
            device.usb_id,
        )
    console.print(table)
    raise typer.Exit()


@app.callback(invoke_without_command=True)
def default(
    ctx: typer.Context,
    version: Annotated[
        bool | None,
        typer.Option(
            "--version",
            callback=version_callback,
            is_eager=True,
            help="Show application version",
        ),
    ] = None,
    device_pattern: Annotated[
        list[str] | None,
        typer.Option(
            "--device",
            help=(
                "Select a particular device by filtering for a given substring "
                "in the device's manufacturer, product or serial number"
            ),
            rich_help_panel="Device Configuration",
        ),
    ] = None,
    text: Annotated[
        list[str] | None,
        typer.Argument(
            help="Text, each parameter gives a new line",
            rich_help_panel="Elements",
        ),
    ] = None,
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Increase logging verbosity")
    ] = False,
    style: Annotated[
        FontStyle, typer.Option(help="Set fonts style", rich_help_panel="Design")
    ] = DefaultFontStyle,
    frame_width_px: Annotated[
        int,
        typer.Option(
            help="Draw frame of given width [px] around text",
            rich_help_panel="Design",
        ),
    ] = 0,
    align: Annotated[
        Direction, typer.Option(help="Align multiline text", rich_help_panel="Design")
    ] = Direction.LEFT,
    justify: Annotated[
        Direction,
        typer.Option(
            help="Justify content of label if label content is less than the minimum or"
            " fixed length",
            rich_help_panel="Design",
        ),
    ] = Direction.LEFT,
    sample_pattern: Annotated[
        int | None,
        typer.Option(help="Prints test pattern of a desired dot height [px]"),
    ] = None,
    min_length: Annotated[
        float | None,
        typer.Option(
            help="Minimum label length [mm], add whitespace if smaller",
            rich_help_panel="Label Dimensions",
        ),
    ] = None,
    max_length: Annotated[
        float | None,
        typer.Option(
            help="Maximum label length [mm], error if the label won't fit",
            rich_help_panel="Label Dimensions",
        ),
    ] = None,
    fixed_length: Annotated[
        float | None,
        typer.Option(
            help="Fixed label length [mm], set both minimum and maximum length",
            rich_help_panel="Label Dimensions",
        ),
    ] = None,
    output: Annotated[
        Output,
        typer.Option(help="Destination of the label render"),
    ] = Output.PRINTER,
    font: Annotated[
        str | None,
        typer.Option(
            help="User font. Overrides --style parameter", rich_help_panel="Design"
        ),
    ] = None,
    qr_content: Annotated[
        str | None,
        typer.Option(
            "--qr", callback=qr_callback, help="QR code", rich_help_panel="Elements"
        ),
    ] = None,
    batch: Annotated[
        bool,
        typer.Option(help="Read batch commands from stdin", rich_help_panel="Elements"),
    ] = False,
    barcode_content: Annotated[
        str | None,
        typer.Option("--barcode", help="Barcode", rich_help_panel="Elements"),
    ] = None,
    barcode_type: Annotated[
        BarcodeType,
        typer.Option(
            help="Barcode type",
            rich_help_panel="Elements",
        ),
    ] = DEFAULT_BARCODE_TYPE,
    barcode_with_text_content: Annotated[
        str | None,
        typer.Option(
            "--barcode-with-text", help="Barcode with text", rich_help_panel="Elements"
        ),
    ] = None,
    picture: Annotated[
        Path | None, typer.Option(help="Picture", rich_help_panel="Elements")
    ] = None,
    margin_px: Annotated[
        float,
        typer.Option(
            help="Horizontal margins [px]", rich_help_panel="Label Dimensions"
        ),
    ] = DEFAULT_MARGIN_PX,
    font_scale: Annotated[
        float,
        typer.Option(help="Scaling font factor, [0,100] [%]", rich_help_panel="Design"),
    ] = 90,
    tape_size_mm: Annotated[
        int | None,
        typer.Option(help="Tape size [mm]", rich_help_panel="Device Configuration"),
    ] = None,
    media: Annotated[
        str | None,
        typer.Option(
            callback=media_size_callback,
            help=(
                "Label size for page printers (TSC). One of: "
                + ", ".join(size.key for size in TSC_MEDIA_SIZES)
                + ". Defaults to the size the printer is configured for."
            ),
            rich_help_panel="Device Configuration",
        ),
    ] = None,
    orientation: Annotated[
        Orientation,
        typer.Option(
            help=(
                "Page printers (TSC): run the content along the label's length "
                "(landscape) or across its width (portrait)"
            ),
            rich_help_panel="Device Configuration",
        ),
    ] = Orientation.LANDSCAPE,
    speed: Annotated[
        float | None,
        typer.Option(
            help=(
                "Page printers (TSC): print speed [inches/s]. Slower is sharper. "
                "The printer remembers this setting"
            ),
            rich_help_panel="Device Configuration",
        ),
    ] = None,
    density: Annotated[
        int | None,
        typer.Option(
            min=0,
            max=15,
            help=(
                "Page printers (TSC): print darkness, 0-15. "
                "The printer remembers this setting"
            ),
            rich_help_panel="Device Configuration",
        ),
    ] = None,
    template: Annotated[
        Path | None,
        typer.Option(
            help="Print a label designed in labelle-gui (*.labelle.json)",
            rich_help_panel="Elements",
        ),
    ] = None,
    copies: Annotated[
        int,
        typer.Option(min=1, help="Number of copies to print"),
    ] = 1,
    # Old dymoprint arguments
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            "-n",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = False,
    preview_inverted: Annotated[
        bool,
        typer.Option(
            "--preview-inverted",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = False,
    imagemagick: Annotated[
        bool,
        typer.Option(
            "--imagemagick",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = False,
    old_help: Annotated[
        bool,
        typer.Option(
            "-h",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = False,
    old_frame: Annotated[
        bool,
        typer.Option(
            "-f",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = False,
    old_style: Annotated[
        str | None,
        typer.Option(
            "-s",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_align: Annotated[
        str | None,
        typer.Option(
            "-a",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_font: Annotated[
        str | None,
        typer.Option(
            "-u",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_barcode: Annotated[
        str | None,
        typer.Option(
            "-c",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    barcode_text: Annotated[
        str | None,
        typer.Option(
            "--barcode-text",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_picture: Annotated[
        str | None,
        typer.Option(
            "-p",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_margin: Annotated[
        int | None,
        typer.Option(
            "-m",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    scale: Annotated[
        float | None,
        typer.Option(
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_tape_size: Annotated[
        int | None,
        typer.Option(
            "-t",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_min_length: Annotated[
        float | None,
        typer.Option(
            "-l",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    old_justify: Annotated[
        str | None,
        typer.Option(
            "-j",
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
    test_pattern: Annotated[
        int | None,
        typer.Option(
            help="DEPRECATED",
            hidden=True,
        ),
    ] = None,
) -> None:
    if ctx.invoked_subcommand is not None:
        return
    if text == ["list-devices"]:
        # The positional text argument swallows the subcommand name; without
        # this, "labelle list-devices" would print a label saying "list-devices".
        list_devices()

    if (not verbose) and (not is_verbose_env_vars()):
        # Neither --verbose flag nor the environment variable is set.
        set_not_verbose()

    # Raise informative errors with old dymoprint arguments
    if preview:
        raise typer.BadParameter(
            "The --preview / -n flag is deprecated. Use --output=console instead."
        )
    if preview_inverted:
        raise typer.BadParameter(
            "The --preview-inverted flag is deprecated. Use "
            "--output=console-inverted instead."
        )
    if imagemagick:
        raise typer.BadParameter(
            "The --imagemagick flag is deprecated. Use --output=imagemagick instead."
        )
    if old_help:
        raise typer.BadParameter("The -h flag is deprecated. Use --help instead.")
    if old_frame:
        raise typer.BadParameter(
            "The -f flag is deprecated. Use --frame-width-px instead."
        )
    if old_style is not None:
        raise typer.BadParameter("The -s flag is deprecated. Use --style instead.")
    if old_align is not None:
        raise typer.BadParameter("The -a flag is deprecated. Use --align instead.")
    if old_font is not None:
        raise typer.BadParameter("The -u flag is deprecated. Use --font instead.")
    if old_barcode is not None:
        raise typer.BadParameter("The -c flag is deprecated. Use --barcode instead.")
    if barcode_text is not None:
        raise typer.BadParameter(
            "The --barcode-text flag is deprecated. Use --barcode-with-text instead."
        )
    if old_picture is not None:
        raise typer.BadParameter("The -p flag is deprecated. Use --picture instead.")
    if old_margin is not None:
        raise typer.BadParameter("The -m flag is deprecated. Use --margin-px instead.")
    if scale is not None:
        raise typer.BadParameter(
            "The --scale flag is deprecated. Use --font-scale instead."
        )
    if old_tape_size is not None:
        raise typer.BadParameter(
            "The -t flag is deprecated. Use --tape-size-mm instead."
        )
    if old_min_length is not None:
        raise typer.BadParameter("The -l flag is deprecated. Use --min-length instead.")
    if old_justify is not None:
        raise typer.BadParameter("The -j flag is deprecated. Use --justify instead.")
    if test_pattern is not None:
        raise typer.BadParameter(
            "The --test-pattern flag is deprecated. Use --sample-pattern instead."
        )

    # read config file
    try:
        font_path = get_font_path(font=font, style=style)
    except NoFontFound as e:
        valid_font_names = [f.stem for f in get_available_fonts()]
        msg = f"{e}. Valid fonts are: {', '.join(valid_font_names)}"
        raise typer.BadParameter(msg) from None

    if barcode_with_text_content and barcode_content:
        raise typer.BadParameter(
            "Cannot specify both barcode with text and regular barcode"
        )

    if fixed_length is not None and (min_length is not None or max_length is not None):
        raise typer.BadParameter(
            "Cannot specify min/max and fixed length at the same time"
        )

    if min_length is None:
        min_length = 0.0
    if min_length < 0:
        raise typer.BadParameter("Minimum length must be non-negative number")
    if max_length is not None:
        if max_length <= 0:
            raise typer.BadParameter("Maximum length must be positive number")
        if max_length < min_length:
            raise typer.BadParameter("Maximum length is less than minimum length")

    render_engines: list[RenderEngine] = []

    if sample_pattern:
        render_engines.append(SamplePatternRenderEngine(sample_pattern))

    if qr_content:
        render_engines.append(QrRenderEngine(qr_content))

    if barcode_with_text_content:
        render_engines.append(
            BarcodeWithTextRenderEngine(
                content=barcode_with_text_content,
                barcode_type=barcode_type,
                font_file_name=font_path,
                frame_width_px=frame_width_px,
            )
        )

    if barcode_content:
        render_engines.append(
            BarcodeRenderEngine(content=barcode_content, barcode_type=barcode_type)
        )

    def render_text(lines):
        render_engines.append(
            TextRenderEngine(
                text_lines=lines,
                font_file_name=font_path,
                frame_width_px=frame_width_px,
                font_size_ratio=int(font_scale) / 100.0,
                align=align,
            )
        )

    if text:
        render_text(text)

    if picture:
        render_engines.append(PictureRenderEngine(picture))

    if batch:
        accumulator: list[str] = []
        accumulator_type: str = "empty"
        accumulator_options: list[str] = []

        def flush_all():
            nonlocal accumulator
            nonlocal accumulator_type
            nonlocal accumulator_options
            if accumulator_type == "text":
                render_text(accumulator)
            elif accumulator_type == "qr":
                render_engines.append(
                    QrRenderEngine(qr_callback("\n".join(accumulator)))
                )
            elif accumulator_type == "barcode":
                barcode_type = (
                    BarcodeType(accumulator_options[0].lower())
                    if accumulator_options
                    else DEFAULT_BARCODE_TYPE
                )
                render_engines.append(
                    BarcodeRenderEngine("\n".join(accumulator), barcode_type)
                )

            accumulator = []
            accumulator_type = "empty"
            accumulator_options = []

        # Verify version
        line: str = sys.stdin.readline().strip()
        parts = line.split(":", 1)
        if not (parts[0] == "LABELLE-LABEL-SPEC-VERSION" and parts[1] == "1"):
            err_console = Console(stderr=True)
            err_console.print(
                "Error: Batch doesn't begin with LABELLE-LABEL-SPEC-VERSION:1"
            )
            raise typer.Exit()

        for line in sys.stdin:
            line = line.rstrip("\r\n")
            settings, value = line.split(":", 1)
            setting, *options = settings.split("#", 1)

            if setting == "TEXT":
                flush_all()
                accumulator_type = "text"
                accumulator.append(value)
            elif setting == "QR":
                flush_all()
                accumulator_type = "qr"
                accumulator.append(value)
            elif setting == "BARCODE":
                flush_all()
                accumulator_type = "barcode"
                accumulator_options = options
                accumulator.append(value)
            elif setting == "NEWLINE":
                accumulator.append(value)
            else:
                print("WARNING: invalid command", line)
        flush_all()

    if fixed_length is None:
        min_label_mm_len = min_length
        max_label_mm_len = max_length
    else:
        min_label_mm_len = fixed_length
        max_label_mm_len = fixed_length

    if output == Output.PRINTER:
        device_manager = get_device_manager()
        device = device_manager.find_and_select_device(patterns=device_pattern)
        kind = device.kind
    else:
        device = None
        # Without a printer, render for a page printer if a page size was given
        kind = LabelerKind.TSC if media is not None else LabelerKind.DYMO

    labeler: Labeler
    min_payload_len_px: float
    max_payload_len_px: float | None
    if kind == LabelerKind.TSC:
        if tape_size_mm is not None:
            raise typer.BadParameter("--tape-size-mm only applies to Dymo printers")
        if min_length or max_length is not None or fixed_length is not None:
            raise typer.BadParameter(
                "The label length of page printers is set by --media"
            )
        tsc_labeler = TscLabeler(
            media=TscMedia(find_media_size("4x6in"), orientation),
            speed=speed,
            density=density,
        )
        # Selecting the device reads the media size the printer is configured for
        tsc_labeler.device = device
        if device is not None and tsc_labeler.device is None:
            raise typer.Exit(1)
        if media is not None:
            tsc_labeler.media = TscMedia(find_media_size(media), orientation)
        else:
            tsc_labeler.media = TscMedia(tsc_labeler.media.size, orientation)
        labeler = tsc_labeler
        max_payload_len_px = tsc_labeler.fixed_length_px
        min_payload_len_px = max_payload_len_px or 0.0
    else:
        if media is not None or speed is not None or density is not None:
            raise typer.BadParameter(
                "--media, --speed and --density only apply to page printers (TSC)"
            )
        if device is not None:
            device.setup()
        labeler = DymoLabeler(tape_size_mm=tape_size_mm, device=device)
        min_payload_len_px = mm_to_payload_px(min_label_mm_len, margin_px, labeler.dpi)
        max_payload_len_px = (
            mm_to_payload_px(max_label_mm_len, margin_px, labeler.dpi)
            if max_label_mm_len is not None
            else None
        )

    if template is not None:
        if render_engines:
            raise typer.BadParameter("--template can't be combined with other elements")
        _output_template(template, labeler, output, copies)
        return

    if not render_engines:
        raise typer.BadParameter("No elements to print")
    render_engine = HorizontallyCombinedRenderEngine(render_engines)
    render_context = RenderContext(
        background_color="white",
        foreground_color="black",
        height_px=labeler.height_px,
        preview_show_margins=False,
        dpi=labeler.dpi,
    )

    # print or show the label
    render: RenderEngine
    if output == Output.PRINTER:
        render = PrintPayloadRenderEngine(
            render_engine=render_engine,
            justify=justify,
            visible_horizontal_margin_px=margin_px,
            labeler_margin_px=labeler.labeler_margin_px,
            max_width_px=max_payload_len_px,
            min_width_px=min_payload_len_px,
            shrink_to_fit=labeler.shrink_to_fit,
        )
        bitmap, _ = render.render_with_meta(render_context)
        for _ in range(copies):
            labeler.print(bitmap)
    else:
        render = PrintPreviewRenderEngine(
            render_engine=render_engine,
            justify=justify,
            visible_horizontal_margin_px=margin_px,
            labeler_margin_px=labeler.labeler_margin_px,
            max_width_px=max_payload_len_px,
            min_width_px=min_payload_len_px,
            shrink_to_fit=labeler.shrink_to_fit,
        )
        bitmap = render.render(render_context)
        output_bitmap(bitmap, output)


def _output_template(path: Path, labeler: Labeler, output: Output, copies: int) -> None:
    """Render a canvas-editor document for the labeler, then print or show it."""
    try:
        document = LabelDocument.load(path)
    except (OSError, DocumentError, KeyError, ValueError) as e:
        raise typer.BadParameter(f"Cannot read {path}: {e}") from None
    setup = labeler.page_setup()
    width_px = setup.width_px or mm_to_dots(document.effective_width_mm(), setup.dpi)
    result = render_document(document, setup.dpi, (width_px, setup.height_px))
    err_console = Console(stderr=True)
    if abs(document.height_mm - setup.height_mm) > 0.5:
        err_console.print(
            f"Warning: the label is {document.height_mm:.1f} mm high but the media "
            f"({setup.description}) is {setup.height_mm:.1f} mm; content may be cut off"
        )
    for element_id, error in result.errors.items():
        err_console.print(f"Warning: element {element_id} is blank: {error}")
    if output == Output.PRINTER:
        labeler.print_page(result.image, copies=copies)
    elif output == Output.PNG:
        bitmap_to_preview(result.image).save("output.png", dpi=(setup.dpi, setup.dpi))
        typer.echo("Saved output.png")
    elif output == Output.BROWSER:
        output_bitmap(bitmap_to_preview(result.image), output)
    elif output == Output.IMAGEMAGICK:
        bitmap_to_preview(result.image).show()
    else:
        raise typer.BadParameter("Templates can be output to a printer, png or browser")


def main() -> None:
    configure_logging()
    app()


if __name__ == "__main__":
    main()
