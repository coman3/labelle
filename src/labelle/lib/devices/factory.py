from __future__ import annotations

from labelle.lib.devices.dymo_labeler import DymoLabeler
from labelle.lib.devices.labeler import Labeler
from labelle.lib.devices.tsc_labeler import TscLabeler
from labelle.lib.devices.usb_device import LabelerKind, UsbDevice

LABELER_CLASSES: dict[LabelerKind, type[Labeler]] = {
    LabelerKind.DYMO: DymoLabeler,
    LabelerKind.TSC: TscLabeler,
}


def labeler_class_for_device(device: UsbDevice) -> type[Labeler]:
    return LABELER_CLASSES[device.kind]
