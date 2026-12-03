# Stagg Kettle for Mac

A small macOS app that controls a **Fellow Stagg EKG+** electric kettle over Bluetooth: turn it on and off, set the temperature, and watch the water heat up, from a control panel on my desktop.

<!-- DEMO: replace this comment with your demo video or GIF.
     Easiest: drag a short screen recording (.mp4 or .mov, under 10 MB) into this README
     while editing it on GitHub, and GitHub embeds it here automatically. -->

<p align="center"><img src="docs/panel.png" alt="Stagg Kettle control panel" width="420"></p>

> Unofficial project. Not made, endorsed or supported by Fellow.

## What it does

- **Live temperature:** shows the current water temperature and whether the kettle is lifted off its base.
- **Set the temperature:** −/+ buttons, or one-tap presets for common brew temperatures.
- **On/off:** heat the kettle from across the room.
- **Timers:** start the kettle at a set time and temperature, once or on repeating days (for example weekdays at 7:00).
- **Ready chime:** when the water reaches the set temperature, the Mac plays a chime and shows a notification. It works even with the browser in the background.
- **Clock and date:** shown above the controls, so the panel doubles as a desk display.
- **Stays connected:** finds the kettle automatically and reconnects if the Bluetooth link drops.

## How it works

The EKG+ speaks Bluetooth Low Energy. The app:

1. Scans for nearby Bluetooth devices and **checks each candidate for the EKG+ control channel** (service `0x1820`, characteristic `0x2A80`) before using it.
2. Sends an unlock sequence, then subscribes to the kettle's status messages (power, hold, target temperature, current temperature, units, on/off base).
3. Sends commands in the kettle's format: `EF DD 0A <seq> <type> <value> <checksum> <type>`, written without waiting for a reply, which is the only way this kettle accepts them.
4. Serves a small control panel at `http://127.0.0.1:8765` and opens it in the browser.

It's written in Python with [bleak](https://github.com/hbldh/bleak) for Bluetooth, and wrapped in a self-contained `.app` that sets up its own Python environment on first launch.

## How it was built

I built this with **Claude** (Anthropic's AI assistant) in a single afternoon. Claude wrote the code. My part was the hardware testing, diagnosing what went wrong and deciding what to do next. The debugging turned out to be the interesting part:

1. **The first version couldn't connect.** I didn't know why, so we built a diagnostic tool that lists every Bluetooth device the Mac can see and reports what each one supports.
2. **It had connected to the wrong kettle.** I own both an EKG+ and a newer **Stagg EKG Pro**. The Pro advertises as `EKG-a8-2e-30`, and the first version grabbed it because its name contained "EKG". The diagnostic showed the Pro uses a completely different set of Bluetooth services (`0x9004`, `0xF330`) and has none of the EKG+ protocol. Community research suggests the Pro doesn't allow live remote control at all.
3. **The real EKG+ was hiding.** On a later scan it appeared as `FELLOW6EAB`, and it doesn't always broadcast its name. The fix was to stop trusting names and **verify the control channel** on every candidate, remembering the right kettle once found.
4. **Real data changed the protocol handling.** The diagnostic captured the kettle's actual messages. They showed that it only accepts commands written without waiting for a reply, and that it sometimes packs several status messages into one. I replayed that captured data through the app to confirm it was being read correctly.
5. **Packaging for the Mac.** The launcher had to work with the Mac's built-in Python 3.9, so it pins compatible library versions. An attempt at a standalone `.app` ran into macOS *App Translocation* (downloaded apps run from a hidden temporary folder), solved by making the app self-contained, and then macOS Bluetooth permissions, which require a code signature. That part is still in progress, so the release uses the reliable Terminal launcher.
6. **Features from daily use.** Once it worked, I added what I actually wanted day to day: timers, a chime when the water is ready, and a clock so the panel can live on my desk.

## Install

**Requirements:** a Mac with Bluetooth (macOS 11 or later) and a Fellow Stagg **EKG+**. It doesn't work with the EKG Pro.

1. Download **Stagg-Kettle-mac.zip** from the [Releases](../../releases) page and unzip it.
2. Double-click **Start Stagg Kettle.command**. Because it isn't from the App Store, macOS blocks the first launch: go to **System Settings → Privacy & Security** and click **Open Anyway**.
3. When asked, allow **Terminal** to use Bluetooth. The first launch takes about a minute while it sets itself up, then the control panel opens in your browser. Keep the Terminal window open while you use it.

**On the kettle:** Bluetooth must be on (take the kettle off its base, hold the main button, twist to **BLUETOOTH ENABLED**). Close Fellow's phone app, because the kettle connects to one device at a time.

**Troubleshooting:** for connection problems, close the app and run **Diagnose Kettle.command** from the same folder. It lists nearby Bluetooth devices and tests the connection step by step. If the panel says *BLE is not authorized*, turn on Terminal under **System Settings → Privacy & Security → Bluetooth**.

## Repository layout

| Path | What it is |
|---|---|
| `src/stagg_kettle.py` | The app: Bluetooth connection, protocol and control panel |
| `src/diagnose.py` | Bluetooth diagnostic tool |
| `src/*.command` | Double-click launchers that run from source, with a Terminal window |
| `macos-app/` | An experimental standalone `.app` wrapper. It needs a local code signature (`codesign --force --deep -s - "Stagg Kettle.app"`) before macOS will grant it Bluetooth permission |

## Credits

The EKG+ Bluetooth protocol (UUIDs, unlock sequence and command format) comes from Levi McCallum's open-source Home Assistant integration, [stagg-ekg-plus-ha](https://github.com/levi/stagg-ekg-plus-ha), used under the MIT License (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)). That project built on earlier community reverse-engineering of the kettle.

## License

MIT. See [LICENSE](LICENSE).
