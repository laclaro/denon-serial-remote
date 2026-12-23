denonavr_serial: python library for Denon AVR Receivers
=========================================================


Control an AVR-3806 like a network receiver
-------------------------------------------

The AVR-3806 only has a serial port. ``denonavr_serial.server`` offers the HTTP
API of newer Denon receivers and translates it to the serial protocol::

    pip install -r requirements.txt
    python3 -m denonavr_serial.server --serial /dev/ttyUSB0

    B=http://localhost:8080/goform
    curl "$B/formiPhoneAppPower.xml?1+PowerOn"
    curl "$B/formiPhoneAppPower.xml?1+PowerStandby"
    curl "$B/formiPhoneAppDirect.xml?MSMOVIE"         # Pro Logic II Cinema
    curl "$B/formiPhoneAppDirect.xml?MSMUSIC"         # Pro Logic II Music
    curl "$B/formiPhoneAppDirect.xml?MS7CH%20STEREO"
    curl "$B/formiPhoneAppDirect.xml?MSUSER1"         # USER MODE 1 (to 3)
    curl "$B/formiPhoneAppDirect.xml?MSUSER1%20MEMORY"  # store in USER MODE 1
    curl "$B/formiPhoneAppVolume.xml?1+-35.0"         # dB
    curl "$B/formiPhoneAppMute.xml?1+MuteOn"
    curl "$B/formiPhoneAppDirect.xml?SIDVD"
    curl "$B/formMainZone_MainZoneXmlStatus.xml"      # status

Also available: ``AppCommand.xml`` (status queries), ``Deviceinfo.xml``,
``formZone2_Zone2XmlStatus.xml``, ``formZone3_Zone3XmlStatus.xml`` and
``/MainZone/index.put.asp``.

Web remote
~~~~~~~~~~

Open ``http://<server>:8080/`` on a phone, tablet or computer. The buttons are
defined in ``denonavr_serial/remote.toml``, which explains all settings. To keep
your layout elsewhere, copy that file and pass it with ``--config my.toml``.
Requires Python 3.9 or newer.

Start at boot
~~~~~~~~~~~~~

``denonavr.service`` runs the server. ``denonavr-power.service`` turns the
receiver on at boot and off at shutdown or reboot. Both expect the project in
``/opt/denonavr_serial`` with a ``venv`` in it; the second one needs ``curl``::

    sudo cp denonavr.service denonavr-power.service /etc/systemd/system/
    sudo systemctl daemon-reload
    sudo systemctl enable --now denonavr denonavr-power
    journalctl -u denonavr -u denonavr-power -f     # log

Differences from a real network receiver:

* Commands the AVR-3806 doesn't have (streaming, HDMI, ...) return
  400. If the receiver doesn't answer, the server returns 503.
* ``formiPhoneAppDirect.xml`` returns the reply to queries such as ``MV?``.
* No telnet interface and no automatic discovery (SSDP).
* Like on the original, there is no password. Use it on a trusted network only,
  or limit it to this machine with ``--host 127.0.0.1``.

Tests run without hardware: ``python3 -m unittest``. To try the server without a
receiver, run ``python3 -m tests.fake_receiver`` and pass the port it prints to
``--serial``.
