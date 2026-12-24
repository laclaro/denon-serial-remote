# denon-serial-remote

Control older Denon AV receivers that only have a serial port (RS-232) from a
web page, with `curl`, or from software made for network-enabled receivers.

![Web remote on a phone](docs/remote.png)

```
Browser ───────────┐
                   ├─ HTTP ─► denon_serial_remote.server ─ RS-232 ─► receiver
curl, home         │
automation ────────┘
```

- Web remote for phone, tablet and computer; buttons and layout come from a
  config file
- HTTP API modelled on newer Denon receivers
- Shows changes made with the normal remote or on the front panel
- systemd services to start the server and switch the receiver with the computer

## Supported receivers

Receivers that use Denon's serial protocol from about 2004 to 2006. Commands are
sent exactly as written in the config file, so another model usually only needs
[another config file](#adding-a-receiver-model).

| Model | Config file | Status |
|---|---|---|
| AVR-3806 | `examples/avr-3806.toml` | tested with a simulated receiver |
| AVR-3805 | `examples/avr-3805.toml` | from Denon's document, not tested on a receiver |
| AVR-4306 | `examples/avr-4306.toml` | from Denon's document, not tested on a receiver |

Differences between these models, according to their protocol documents:

| | AVR-3805 | AVR-3806 | AVR-4306 |
|---|---|---|---|
| Zone 3 | `Z1` | `Z3` | `Z3` |
| Satellite and tape input | `DBS/SAT`, `CDR/TAPE1` | `DBS`, `CDR/TAPE` | `DBS`, `CDR/TAPE` |
| Extra inputs | – | – | `AUXNET`, `AUXIPOD` |
| Pro Logic II mode | `PSMODE : MUSIC` | `PSMODE:MUSIC` | `PSMODE:MUSIC` |
| User modes | – | `MSUSER1` to `3` | `MSUSER1` to `3` |
| Mute in zones 2 and 3 | – | `Z2MUON`, `Z3MUON` | `Z2MUON`, `Z3MUON` |

Protocol documents:
[AVR-3805](https://assets.denon.com/documentmaster/uk/139_avr-3805_rs232.pdf),
[AVR-3806](https://www.manualslib.com/manual/228343/Denon-Avr-3806.html),
[AVR-4306](https://assets.denon.com/documentmaster/us/avr-4306_c4320_serialprotocol_ver46a.pdf)

## Hardware

- Connect the receiver's RS-232C socket (9 pins) with a **straight-through**
  cable, not a null-modem cable. For a computer without a serial port, use a USB
  serial adapter; it usually appears as `/dev/ttyUSB0`.
- Your user needs access to the port. On Debian-based systems:
  `sudo usermod -aG dialout $USER`, then log out and back in.
- The adapter's name can change when several are connected. Names in
  `/dev/serial/by-id/` stay the same.

## Installation

Requires Linux and Python 3.9 or newer.

```
python3 -m venv venv
venv/bin/pip install -r requirements.txt
venv/bin/python -m denon_serial_remote.server --serial /dev/ttyUSB0 --config examples/avr-3806.toml
```

Use the config file for your receiver from `examples/`. Open
`http://<address of this computer>:8080/`.

| Option | Meaning |
|---|---|
| `-s`, `--serial DEVICE` | serial port (default `/dev/ttyUSB0`) |
| `-c`, `--config FILE` | config file (required) |
| `-p`, `--port PORT` | HTTP port, repeatable (default 8080 and 60006) |
| `--host ADDRESS` | address to listen on (default: all) |
| `-v`, `--verbose` | log the serial traffic |

Port 60006 is only needed by software that identifies the receiver through its
UPnP description.

### Trying it without a receiver

```
venv/bin/python -m tests.fake_receiver
# in a second terminal, with the port printed by the first:
venv/bin/python -m denon_serial_remote.server --serial /dev/pts/N --config examples/avr-3806.toml
```

## Web remote

Everything on the page is defined in a [TOML](https://toml.io) file. Open pages
update a few seconds after you save it. If there is a mistake, the page shows it
and keeps the old layout. To make your own layout, copy
a file from `examples/` and pass it with `--config`.

```toml
title = "Living room"
color = "#e0a030"          # highlight color

[[section]]
title = "Input"
columns = 2

[[section.button]]
label = "DVD"
commands = ["SIDVD"]
active = { source = "DVD" }
```

**Section** (`[[section]]`)

| Setting | Meaning |
|---|---|
| `title` | heading (optional) |
| `columns` | buttons per row (default 3) |
| `type = "volume"` | shows a volume slider instead of buttons |
| `min`, `max`, `step` | slider only: limits in dB, dB per press of − and + (default -70, -15, 1) |

The slider can't go above `max`. The limit doesn't apply to `MV` commands on
buttons or to the HTTP API.

**Button** (`[[section.button]]`)

| Setting | Meaning |
|---|---|
| `label` | text |
| `commands` | list of commands, sent in order |
| `active` | highlight the button while the receiver is in this state |
| `commands_active` | sent instead of `commands` while highlighted (toggle button) |
| `icon` | emoji above the text |
| `color` | highlight color, any CSS color |
| `span` | width in columns |
| `confirm` | `true` = ask before sending |

**State** (`active`). All conditions must match; `*` stands for any text and `?`
for one character.

| Key | Values |
|---|---|
| `power` | `on`, `standby` |
| `mute` | `on`, `off` |
| `source` | as reported by the receiver, e.g. `CD` |
| `surround` | as reported by the receiver, e.g. `DOLBY PL2 C` |
| `user` | `1`, `2`, `3`; known after the first change since the server connected |

**Receiver** (`[receiver]`), only used by the HTTP API:

| Setting | Meaning |
|---|---|
| `model` | model name reported to clients |
| `inputs` | list of inputs reported to clients |
| `zone3` | serial prefix of zone 3, `Z3` or `Z1` |

### Commands

Commands are sent unchanged. The full list is in the protocol document of your
receiver; these are the common ones:

| Command | Effect |
|---|---|
| `PWON`, `PWSTANDBY` | power |
| `MUON`, `MUOFF` | mute |
| `MVUP`, `MVDOWN`, `MV45` | volume; 80 is 0 dB, so 45 is -35 dB |
| `SICD`, `SIDVD`, `SITUNER`, … | input |
| `MSSTEREO`, `MSDIRECT`, `MS7CH STEREO`, … | surround mode |
| `MSDOLBY PL2`, then `PSMODE:CINEMA` or `PSMODE:MUSIC` | Pro Logic II |
| `MSUSER1`, `MSUSER1 MEMORY` | recall or store a user mode |
| `Z2ON`, `Z2OFF`, `Z2TUNER`, `Z240` | zone 2: power, input, volume |

### Examples

```toml
# Toggle
[[section.button]]
label = "Mute"
commands = ["MUON"]
active = { mute = "on" }
commands_active = ["MUOFF"]

# Several commands
[[section.button]]
label = "Movie night"
commands = ["PWON", "SIDVD", "MSDOLBY PL2", "PSMODE:CINEMA", "MV45"]

# Store the current input and surround mode in user mode 1
[[section.button]]
label = "Store 1"
commands = ["MSUSER1 MEMORY"]
confirm = true
```

## HTTP API

```
B=http://localhost:8080/goform
curl "$B/formiPhoneAppDirect.xml?PWON"               # any serial command
curl "$B/formiPhoneAppDirect.xml?MS7CH%20STEREO"     # %20 = space
curl "$B/formiPhoneAppDirect.xml?MV?"                # query, prints the reply
curl "$B/formiPhoneAppVolume.xml?1+-35.0"            # zone 1, dB
curl "$B/formiPhoneAppMute.xml?1+MuteOn"
curl "$B/formMainZone_MainZoneXmlStatus.xml"         # status
curl "$B/formiPhoneAppPower.xml?1+PowerStandby"
```

| Path | Purpose |
|---|---|
| `/goform/formiPhoneAppDirect.xml?COMMAND` | send a serial command unchanged |
| `/goform/formiPhoneApp{Power,Volume,Mute}.xml?ZONE+VALUE` | control zone 1, 2 or 3 |
| `/goform/formMainZone_MainZoneXmlStatus.xml` | status of the main zone |
| `/goform/formZone2_Zone2XmlStatus.xml`, `…Zone3…` | status of the other zones |
| `/goform/AppCommand.xml` (POST) | status queries of newer receivers |
| `/goform/Deviceinfo.xml` | model and inputs |
| `/MainZone/index.put.asp?cmd0=…` | commands of the old Denon web page |
| `/api/state`, `/api/config`, `/api/press`, `/api/volume` | used by the web remote |

`PowerStandby` for zone 1 puts the whole receiver into standby, unless another
zone is on; then only the main zone is turned off.

| Status | Meaning |
|---|---|
| 200 | sent. The receiver silently ignores commands it doesn't know; for inputs and surround modes the server then logs a warning |
| 400 | malformed request, or the receiver is in standby |
| 404 | unknown path |
| 503 | serial port not available, or no reply from the receiver |

### Home automation

The Python library [denonavr](https://github.com/ol-iver/denonavr), which Home
Assistant uses, recognises the server as a receiver. Power, volume, mute, inputs
and zone 2 work. Surround modes work where the library uses the same name as the
receiver, such as `STEREO`, `DOLBY DIGITAL` or `PURE DIRECT`. Its `MOVIE`,
`MUSIC` and `MCH STEREO` are commands of newer receivers and have no effect.
Home Assistant itself has not been tested.

There is no telnet interface and no automatic discovery (SSDP). Denon's own app
is not supported.

## Running as a service

| Unit | Purpose |
|---|---|
| `denon-serial-remote.service` | runs the server |
| `denon-serial-remote-power.service` | turns the receiver on at boot, off at shutdown and reboot |

Both expect the project in `/opt/denon-serial-remote` with a `venv` in it, and
the user `osmc`. Adjust them if necessary. The second unit needs `curl`.

The service uses port 8090, because Kodi often occupies 8080. The web remote is
then at `http://<address of this computer>:8090/`. To change the port, edit both
units.

The service reads its layout from `/etc/denon-serial-remote.toml`, so updating the program
doesn't overwrite it. Start with a copy of the config file for your receiver:

```
cd /opt/denon-serial-remote
sudo cp examples/avr-3806.toml /etc/denon-serial-remote.toml
sudo cp denon-serial-remote.service denon-serial-remote-power.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now denon-serial-remote denon-serial-remote-power
```

`denon-serial-remote-power` sends its commands through the server. Restarting `denon-serial-remote`
doesn't switch the receiver; stopping `denon-serial-remote-power` turns it off.

### Behind nginx

To reach the server at `http://<address of this computer>/denon/`, add this to
the `server { }` block of your nginx site:

```nginx
location = /denon {
    return 301 /denon/;
}

location /denon/ {
    proxy_pass http://127.0.0.1:8090/;
}
```

Both slashes at the end matter: with them, nginx removes `/denon` before it
passes the request on. Then run `sudo nginx -t && sudo systemctl reload nginx`.

The HTTP API is then also available below `/denon/goform/`. Port 8090 stays
reachable directly, unless you add `--host 127.0.0.1` to `ExecStart` in
`denon-serial-remote.service`.

## Security

There is no password, as on the original receivers. Everyone in your network can
control the receiver. Don't make the server reachable from the internet. With
`--host 127.0.0.1` only the computer itself has access.

## Troubleshooting

| Problem | Solution |
|---|---|
| `cannot listen on port 8080` | Another program, often Kodi, uses the port. Use `--port 8090` |
| `Permission denied` on the serial port | See [Hardware](#hardware) |
| `no reply from receiver` | Check the cable type and the port |
| A button does nothing | Run with `-v` and compare the command with the protocol document. Lines with `>` are sent, with `<` received |
| Replies are missing or mixed up | Another program is using the serial port. Only the server may use it |

Log of the services: `journalctl -u denon-serial-remote -u denon-serial-remote-power -f`

## Design

| File | Task |
|---|---|
| `receiver.py` | serial connection, commands, current state |
| `web.py` | reads the config file, handles button presses |
| `remote.html` | the web page, without external dependencies |
| `server.py` | HTTP server and Denon-style API |

- **One process owns the serial port.** The protocol has no way to assign a reply
  to a request, so two programs would take each other's replies. Requests are
  processed one at a time.
- **State comes from events and queries.** The receiver reports changes by
  itself. A background thread reads everything it sends into one state. If that
  state is older than 10 seconds, the server also queries it again.
- **Commands are not translated.** The server knows how to read the state, but
  not which inputs or modes a model has. This keeps models out of the code. After
  a command it queries the affected values, because the receiver doesn't confirm
  commands.
- **The page only sends button numbers.** The commands stay on the server.
- **Toggles use what you saw.** The page reports whether the button was
  highlighted when you pressed it. A double tap or an outdated display therefore
  can't do the opposite of what you wanted.
- **Power on takes two seconds.** The receiver ignores commands while it wakes
  up, so the server waits before it sends the next one.

## Adding a receiver model

1. Get the serial protocol document for the model from Denon. The server expects
   9600 baud, 8N1 and commands such as `PWON`, `SICD` and `MV45`.
2. Copy the most similar config file and adjust the commands, `active` values and
   `[receiver]`.
3. Start with `--config yourfile.toml -v` and test each button. The log shows
   which names the receiver reports; use those for `active`.

A change to the code is only needed if the model reports its state differently.

## Development

```
venv/bin/python -m unittest
```

The tests use a simulated receiver (`tests/fake_receiver.py`) and need no
hardware. Dependencies are listed in `requirements.txt` and `pyproject.toml`; keep both
in sync.

## Credits

Inspired by [denonavr_serial](https://github.com/auchter/denonavr_serial) by Michael Auchter.

## License

Copyright (C) 2026 laclaro

This program is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It comes without any warranty. See [LICENSE](LICENSE) for details.
