# Labelle

[![GitHub Actions (Tests)](https://github.com/labelle-org/labelle/workflows/Tests/badge.svg)](https://github.com/labelle-org/labelle)
[![PyPI version](https://img.shields.io/pypi/v/labelle.svg)](https://pypi.org/project/labelle/)
[![pre-commit.ci status](https://results.pre-commit.ci/badge/github/labelle-org/labelle/main.svg)](https://results.pre-commit.ci/latest/github/labelle-org/labelle/main)

<!-- markdownlint-disable MD033 -->

<p align="center">
  <img src="labelle.png" alt="logo" width="400"></img>
</p>

<!-- markdownlint-enable MD033 -->

## Open-source label printing software

* First version from Sebastian Bronner: <https://sbronner.com/dymoprint.html>
* Cloned to Github and maintained by
  [@computerlyrik](https://github.com/computerlyrik) and later
  [@maresb](https://github.com/maresb): <https://github.com/computerlyrik/dymoprint>
* Migrated to `labelle-org` and maintained by
  [@tomers](https://github.com/tomers), [@maresb](https://github.com/maresb),
  and [@tomek-szczesny](https://github.com/tomek-szczesny):
  <https://github.com/labelle-org/labelle>

> **About this fork:** the `tsc-tspl-support` branch adds TSC thermal label
> printers (tested on the TSC TA210), a canvas label editor, roll and ribbon
> media, and pluggable cutters. See [What's new](#whats-new-in-this-fork).

Prefer a browser to the command line or desktop GUI?
[**Labelle Web**](https://github.com/labelle-org/labelle-web) is a sibling
`labelle-org` project that wraps this library in a web interface, so you can
design and print labels from any device on your network. See
[Web interface](#web-interface) below.

## Features

* Text printing
* QR code printing
* Barcode printing
* Image printing
* Combinations of the above
* Canvas label editor (PyQt6) with templates, undo/redo and light/dark themes
* TSC thermal label printers (TSPL), including 4x6 in shipping labels
* Die-cut labels, continuous rolls and fabric/satin ribbon
* Optional cutters: TSC cutter module or a generic serial cutter
* Classic node-list GUI still available with `labelle-gui --classic`
* Windows support by setting the driver to WinUSB using [Zadig](https://zadig.akeo.ie/)

### Supported devices

* DYMO LabelManager PC
* DYMO LabelPoint 350
* DYMO LabelManager 280
* DYMO LabelManager 420P
* DYMO LabelManager Wireless PnP
* TSC TA210 (203 dpi, TSPL over USB). Other TSPL printers will probably work
  once their USB id is added to `TSC_PRODUCTS` in
  [constants.py](src/labelle/lib/constants.py).

Labelle is not affiliated with DYMO or TSC. Please see the [disclaimer](#disclaimers) below.

For more information about experimental device support, see [#4](https://github.com/labelle-org/labelle/issues/4).

If you have a device or tape size that we do not yet support, the first step is
to try and get it to print. In some cases this is as simple as
[adding the device id](src/labelle/lib/constants.py). Once you can print,
you can help us determine the print head size and margins for your tape sizes
by following [these instructions](doc/margin-calibration-howto.md).

## Installation

It is recommended to install Labelle with
[pipx](https://pypa.github.io/pipx/) so that it runs in an isolated virtual
environment:

```bash
pipx install labelle
```

In case pipx is not already installed, it can be installed on Ubuntu/Debian with

```bash
sudo apt-get install pipx
```

or on Arch with

```bash
sudo pacman -S python-pipx
```

In case the USB development libraries are not already installed, you may see an
error like

```python
DeviceManagerError: Failed scanning devices: No backend available
```

To fix this, on Ubuntu/Debian, install with

```bash
sudo apt-get  --no-install-recommends install libusb-1.0-0
```

By default, users don't have permission to access generic USB devices, so you will
need to add a rule. The first time you run `labelle`, it will give instructions
about how to do this:

<!-- markdownlint-disable MD013 -->

```bash
$ labelle "Hello world"
...
You do not have sufficient access to the device. You probably want to add the a udev rule in /etc/udev/rules.d with the following command:

  echo 'ACTION=="add", SUBSYSTEMS=="usb", ATTRS{idVendor}=="0922", ATTRS{idProduct}=="1001", MODE="0666"' | sudo tee /etc/udev/rules.d/91-labelle-1001.rules
...
```

For the TSC TA210 the rule is:

```bash
echo 'ACTION=="add", SUBSYSTEMS=="usb", ATTRS{idVendor}=="1203", ATTRS{idProduct}=="0136", MODE="0666"' | sudo tee /etc/udev/rules.d/91-labelle-1203-0136.rules
sudo udevadm control --reload && sudo udevadm trigger
```

<!-- markdownlint-enable MD013 -->

To install this fork's branch:

```bash
pipx install --force git+https://github.com/coman3/labelle@tsc-tspl-support
```

## What's new in this fork

### Canvas editor

`labelle-gui` now opens a WYSIWYG editor laid out in millimetres at the
printer's real resolution.

![Editor with a shipping label](doc/editor-shipping-label.png)

* Elements: text (fit-to-box or fixed size), QR code, barcode, image (dithered
  or thresholded), rectangle, ellipse and line. Any element can be white on
  black, rotated or locked.
* Drag to move, handles to resize, snapping to a grid and smart guides (hold
  `Alt` to turn snapping off), arrow keys to nudge (`Shift` for 5 mm).
* Undo/redo, copy/paste, duplicate, layers, align and distribute.
* Templates: shipping label (portrait and landscape), address, asset tag,
  price tag, ribbon banner and tape label. They scale to the loaded media.
* Designs save as `*.labelle.json`, and can be exported to PNG or printed
  from the command line with `labelle --template`.
* Light and dark themes (View menu).

The **Printer** tab picks the printer, media, print method, speed, darkness,
copies and cutter. Without a printer attached you can still design for a TSC
or Dymo and export a PNG.

![Ribbon design with the printer panel, dark theme](doc/editor-ribbon-dark.png)

### Media

| Kind | Presets | Notes |
|------|---------|-------|
| Die-cut labels | `4x6in`, `100x150mm`, `4x4in`, `4x3in`, `4x2in`, `3x2in`, `2x1in` | Uses the gap sensor |
| Continuous roll | `roll-4in`, `roll-3in`, `roll-2in` | Length follows the design |
| Fabric/satin ribbon | `ribbon-100mm` to `ribbon-15mm` | Thermal transfer, needs an ink ribbon |

When a printer is connected, the size and gap it is configured for are offered
as the "loaded" media. Long roll jobs are split into pages the printer can
handle and printed seamlessly.

> **Note:** TSC printers remember the print method. After printing on ribbon,
> set Method to "Direct thermal" before going back to direct-thermal labels.

### Cutters

Cutting is pluggable and set up in the Printer tab:

* **TSC cutter module:** cut after every N labels or at the end of the job.
* **External serial cutter:** any cutter that takes a command over a serial
  port. The printer feeds the cut point to the blade, labelle sends the cut
  command (default `CUT\n`), optionally waits for an acknowledgement, then
  backfeeds. Cut every N labels, at the end of the job, or every X mm along a
  roll. Port, baud rate, command, acknowledgement, blade offset and timings
  are all configurable, and a **Test cut** button checks the wiring.

### Command line

```bash
# 4x6 in shipping label with a QR code
labelle --media 4x6in --qr "https://example.com/track/1" "SHIP TO" "Jane Citizen"

# Portrait orientation, slower and darker for sharper output
labelle --media 4x6in --orientation portrait --speed 2 --density 10 "Fragile"

# Print a design from the editor, three copies
labelle --template shipping.labelle.json --copies 3

# Preview without printing
labelle --media ribbon-50mm --output png "Happy Birthday!"
```

`--speed`, `--density` and the print method are stored by the printer.
`labelle list-devices` lists connected printers.

The TSC driver talks raw TSPL over USB, so anything the printer supports can
be added in [tsc_labeler.py](src/labelle/lib/devices/tsc_labeler.py).

## Testing experimental features

To install a test branch, by GitHub user `ghuser` for the branch `branchname`, run

```bash
pipx install --force git+https://github.com/ghuser/labelle@branchname
```

To revert back to the release version, run

```bash
pipx install --force labelle
```

To install a particular release version, specify `labelle==x.y.z` in place of
`labelle` in the above command.

## Development and code style

To install for development, fork and clone this repository, and run (ideally
within a venv):

```bash
pip install --editable .
```

This project uses [pre-commit](https://pre-commit.com/) to run some checks
before committing.
After installing the `pre-commit` executable, please run

```bash
pre-commit install
```

## Font management

Default fonts are managed via [labelle.ini](labelle.ini).
This should be placed in your config folder (normally `~/.config`).
An example file is provided here.

For my Arch-Linux System, fonts are located at e.g.

```bash
/usr/share/fonts/TTF/DejaVuSerif.ttf
```

It is also possible to Download a font from
<http://font.ubuntu.com/> and use it.

For font discovery, Labelle contains code excerpts from
[`matplotlib`](https://github.com/matplotlib/matplotlib/).
See the [corresponding README](vendoring/README.md) for more information and the
[LICENSE](src/labelle/_vendor/matplotlib/LICENSE).

Labelle includes the Carlito font, licensed under the
[SIL Open Font License](src/labelle/resources/fonts/LICENSE).

## Modes

### Print text

```labelle MyText```

Multilines will be generated on whitespace

```labelle MyLine MySecondLine # Will print two Lines```

If you want whitespaces just enclose in " "

```labelle "prints a single line"```

### Print QRCodes and Barcodes

```labelle --help```

### Print Codes and Text

Just add a text after your qr or barcode text

```labelle --qr "QR Content" "Cleartext printed"```

### Picture printing

Any picture with JPEG standard may be printed. Beware it will be downsized to tape.

```labelle -p mypic.jpg ""```

Take care of the trailing "" - you may enter text here which gets printed in
front of the image

### More control with batch mode

When run with `--batch`, labelle gives you more control over the output.  As the
UI does, this mode allows multiple blocks of each type.  `--batch` reads from
stdin.  Each line must begin with a command, a colon, and then details.  The
commands are:

* `LABELLE-LABEL-SPEC-VERSION:1` must be the first line.
* `TEXT`: Starts a new text block.  Any previous text lines will be printed
  first.
* `NEWLINE`: Adds an additional line to the current block of text or QR. Used to
  create multiline blocks.
* `QR`: Creates a QR code block
* `BARCODE`: Creates a barcode block. Optional: Can be preceded by #`TYPE`,
  to generate a different barcode; default is CODE128, . e.g. `BARCODE#EAN:123456789012`

For instance, this input:

```text
LABELLE-LABEL-SPEC-VERSION:1
TEXT:FD12
NEWLINE:2013
BARCODE:1234
TEXT:BIG
TEXT:LINE1
NEWLINE:LINE2
QR:12345
```

Creates a label with:

* A 2-line text block (first line `FD12`, second line `2013`)
* Then, a barcode code for 1234
* Then, a line-line text block with the text `BIG`
* Then, another 2-line text block
* Finally, a QR code

Which looks like this:

![Batch mode example](doc/batch-example.png)

## GUI

### Run Labelle GUI

```labelle-gui```

This opens the canvas editor described [above](#canvas-editor). You can pass
a `*.labelle.json` file to open it. The original node-list GUI below is still
available with `labelle-gui --classic`.

### GUI App Features

* Live preview
* margin settings
* type size selector
* visualization of tape color schema
* the ability to freely arrange the content using the "Node" list
  * Text Node:
    * payload text - can be multi-line
    * font selector
    * font scaling - the percentage of line-height
    * frame border width steering
  * Qr Node:
    * payload text
  * BarCode Node:
    * payload text
    * codding selector
  * Image Node:
    * path to file

Nodes can be freely arranged, simply drag&drop rows on the list.
To add or delete the node from the label - right-click on the list and select
the action from the context menu. To print - click the print button.

### Example

Example 1: multiple text + QR code

![alt](doc/Labelle_example_1.png)

Example 2: two images + text with frame, white on red

![alt](doc/Labelle_example_2.png)

Example 3: barcode with text, text, image

![alt](doc/Labelle_example_3.png)

## Web interface

[**Labelle Web**](https://github.com/labelle-org/labelle-web) is an officially
adopted `labelle-org` project that provides a browser-based interface on top of
this library. It runs a small web server (e.g. on a Raspberry Pi connected to
the printer) so you can design and print labels from your phone or computer
without installing the CLI or desktop GUI.

See the [labelle-web repository](https://github.com/labelle-org/labelle-web)
for screenshots, features, and setup instructions.

## About the name

The name "Labelle" is a multilingual pun by [@claui](https://github.com/computerlyrik/dymoprint/issues/114#issuecomment-1978982019).

<!-- markdownlint-disable MD013 -->

| Language | Word/Interpretation   | Meaning           | Pronunciation (IPA) | Simplified Phonetic Spelling |
|----------|-----------------------|-------------------|---------------------|------------------------------|
| English  | Label                 | A printed sticker | /ˈleɪbəl/           | LAY-buhl                     |
| French   | La belle              | The beautiful     | /la bɛl/            | lah BEL                      |
| German   | Libelle (sounds like) | Dragonfly         | /liˈbɛlə/           | lee-BELL-uh                  |

<!-- markdownlint-enable MD013 -->

## Disclaimers

* This software is provided as-is, without any warranty. Please see [LICENSE](LICENSE)
  for details.
* Labelle is not affiliated, associated, authorized, endorsed by, or in any way
  officially connected with DYMO, or any of its subsidiaries or its affiliates.
  The official DYMO website can be found at [www.dymo.com](https://www.dymo.com).
  The name DYMO®, as well as related names, marks, emblems, and images, are registered
  trademarks of their respective owners. Currently, Labelle software is designed
  to support certain devices manufactured by DYMO; however, no endorsement or
  partnership is implied.
