"""The ST7789 screen, 240 x 240. Sends only the parts of the picture that changed."""
import time

import numpy as np

from . import pins

SIZE = 240
BAND = 8                                   # rows that are compared together


class Screen:
    def __init__(self, settings):
        import spidev
        from gpiozero import OutputDevice
        self.dc = OutputDevice(pins.SCREEN_DC)
        self.reset = OutputDevice(pins.SCREEN_RESET, initial_value=True)
        self.spi = spidev.SpiDev()
        self.spi.open(0, 0)
        self.spi.max_speed_hz = settings.spi_hz
        self.spi.mode = settings.spi_mode
        self.shown = None

        time.sleep(0.05)
        self.reset.off()
        time.sleep(0.05)
        self.reset.on()
        time.sleep(0.15)
        self._command(0x01)                # software reset
        time.sleep(0.15)
        self._command(0x11)                # wake up
        time.sleep(0.15)
        self._command(0x3A, [0x55])        # 16-bit colour
        self._command(0x36, [0x00])        # normal direction, RGB
        self._command(0x21 if settings.invert_colours else 0x20)
        self._command(0x13)                # normal mode
        self.show(np.zeros((SIZE, SIZE, 3), dtype=np.uint8))
        self._command(0x29)                # display on

    def _command(self, code, data=()):
        self.dc.off()
        self.spi.writebytes([code])
        if data:
            self.dc.on()
            self.spi.writebytes(list(data))

    def show(self, picture):
        """Show a 240 x 240 RGB array (uint8)."""
        for top, bottom, left, right in changed_areas(self.shown, picture):
            part = picture[top:bottom, left:right].astype(np.uint16)
            value = (((part[..., 0] & 0xF8) << 8) | ((part[..., 1] & 0xFC) << 3)
                     | (part[..., 2] >> 3))
            self._command(0x2A, [0, left, 0, right - 1])
            self._command(0x2B, [0, top, 0, bottom - 1])
            self._command(0x2C)
            self.dc.on()
            self.spi.writebytes2(value.astype(">u2").tobytes())
        self.shown = picture.copy()

    def close(self):
        self._command(0x28)                # display off
        self.spi.close()
        self.dc.close()
        self.reset.close()


def changed_areas(old, new):
    """Rectangles (top, bottom, left, right) that differ between two pictures."""
    if old is None:
        return [(0, SIZE, 0, SIZE)]
    different = (old != new).any(axis=2).reshape(SIZE // BAND, BAND, SIZE).any(axis=1)
    areas = []
    for band in range(SIZE // BAND):
        columns = np.flatnonzero(different[band])
        if not len(columns):
            continue
        top, left, right = band * BAND, int(columns[0]), int(columns[-1]) + 1
        if areas and areas[-1][1] == top:  # join it to the area just above
            areas[-1] = (areas[-1][0], top + BAND, min(left, areas[-1][2]),
                         max(right, areas[-1][3]))
        else:
            areas.append((top, top + BAND, left, right))
    return areas
