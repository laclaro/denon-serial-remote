#!/usr/bin/env python

import denonavr_serial

SERIAL_PORT = '/dev/ttyUSB0'
d = denonavr_serial.Avr3805(SERIAL_PORT)
d.power_off()
