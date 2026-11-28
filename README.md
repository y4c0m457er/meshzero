# ZeroMesh

Off-grid [Meshtastic](https://meshtastic.org) messenger for the **M5Stack CardputerZero** with the **Cap LoRa-1262**. It runs full screen on the Zero's 320×170 display, uses its keyboard, and talks to `meshtasticd` on the device. No phone and no internet needed.

| Chats | Conversation | Nodes | Status |
|---|---|---|---|
| ![](screenshots/chats.png) | ![](screenshots/conversation.png) | ![](screenshots/nodes.png) | ![](screenshots/status.png) |

## Features
- Channel chats and direct messages with delivery status: sending, relayed (✓), delivered (✓✓) or failed (✗)
- Node list with last heard, SNR, hops, distance (GPS) and battery
- Status page: node, region and preset, battery, GPS, channel use
- Quick replies (TAB inside a chat)
- Rename your node from the device
- Create a private channel and share it as a QR code for the Meshtastic phone app
- Message sound and automatic screen-off, waking on a key press or a new message
- Message history kept between sessions

The package also ships a one-time setup script for running `meshtasticd` with the Cap LoRa-1262 on the CardputerZero: SX1262 pins (BUSY 22, IRQ 23, RESET 26, `spidev0.1`, TCXO 3.0 V), the cap's 5 V and RF-switch power-up, and the GNSS on `/dev/ttyS0`. It does not touch `/etc` until you run it.

## Requirements
- M5Stack CardputerZero (Debian 13) with the Cap LoRa-1262 and an 868/915 MHz antenna fitted **before** power-on
- `meshtasticd` from the official Meshtastic repository for Debian 13
- Internet during installation (the Python `meshtastic` library is installed into the app's own environment)

## Install
```sh
sudo apt install -y ./zeromesh_0.4.0-1_all.deb
sudo /usr/share/APPLaunch/apps/zeromesh/cap-lora/setup-cap-lora.sh   # once, for the Cap LoRa-1262
sudo reboot
```
Open **ZeroMesh** from the launcher. Set your LoRa region once (EU_868, US…) from the Meshtastic phone app over Wi-Fi (TCP 4403) or with the Meshtastic CLI.

## Keys
| Key | Action |
|---|---|
| TAB | Next tab · quick replies inside a chat |
| F / X (lists) · Fn+F / Fn+X | Up / down |
| OK | Open / send |
| ESC | Back / exit |
| Status page: N · P · S · T | Rename · private channel · sound · screen timeout |

Keyboard test: `/usr/share/APPLaunch/bin/zeromesh --keys`

## Build
```sh
bash packaging/pack-deb.sh . --output-dir dist
```

## Notes
- The Cap CC1101 uses some of the same pins. Stop `meshtasticd` before fitting it, and never hot-swap caps.
- Transmit only on your region's legal band and settings.

## License
MIT © yacomaster
