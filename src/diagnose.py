#!/usr/bin/env python3
"""Bluetooth diagnostic for the Stagg EKG+ controller. Paste the output to Claude."""
import asyncio
import platform
import sys

from bleak import BleakClient, BleakScanner
import bleak

SERVICE_UUID = "00001820-0000-1000-8000-00805f9b34fb"
CHAR_UUID = "00002a80-0000-1000-8000-00805f9b34fb"
INIT_SEQUENCE = bytes.fromhex("efdd0b3031323334353637383930313233349a6d")
KEYWORDS = ("stagg", "ekg", "fellow", "kettle")


async def main():
    print("=== Stagg EKG+ diagnostic ===")
    print(f"macOS {platform.mac_ver()[0]} | Python {sys.version.split()[0]} | bleak {getattr(bleak, '__version__', '?')}")
    print("\nScanning for 15 seconds… (keep the kettle on its base, plugged in)\n")
    try:
        found = await BleakScanner.discover(timeout=15.0, return_adv=True)
    except Exception as e:  # noqa: BLE001
        print(f"SCAN FAILED: {type(e).__name__}: {e}")
        print("-> Most likely Terminal isn't allowed to use Bluetooth. Open System Settings >"
              " Privacy & Security > Bluetooth and turn Terminal on, then try again.")
        return

    rows = sorted(found.values(), key=lambda da: da[1].rssi or -999, reverse=True)
    print(f"Found {len(rows)} Bluetooth device(s):")
    candidates = []
    for dev, adv in rows:
        name = adv.local_name or dev.name or "(no name)"
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        hit = SERVICE_UUID in uuids or any(k in name.lower() for k in KEYWORDS)
        if hit:
            candidates.append(dev)
        short = ",".join(u[4:8] for u in uuids) or "-"
        print(f"  {'>>' if hit else '  '} {name[:30]:30}  signal {adv.rssi:>4}  services {short}  id {dev.address}")

    if not rows:
        print("\nNo devices at all -> Bluetooth permission for Terminal is probably off"
              " (System Settings > Privacy & Security > Bluetooth), or Bluetooth is off on the Mac.")
        return

    # Also try the strongest unnamed devices (the EKG+ may not advertise a name).
    candidates += [d for d, a in rows if not (a.local_name or d.name)][:6]

    for dev in candidates:
        print(f"\n--- Trying {dev.name or '(no name)'}  [{dev.address}] ---")
        try:
            async with BleakClient(dev, timeout=15.0) as client:
                print("  connected")
                has_char = False
                for svc in client.services:
                    chars = ", ".join(f"{c.uuid[4:8]}({'/'.join(c.properties)})" for c in svc.characteristics)
                    print(f"  service {svc.uuid[4:8]}: {chars}")
                    has_char |= any(c.uuid.lower() == CHAR_UUID for c in svc.characteristics)
                if not has_char:
                    print("  not the kettle (no 2a80 characteristic)")
                    continue
                got = []
                await client.start_notify(CHAR_UUID, lambda _s, d: got.append(bytes(d)))
                for resp in (False, True):
                    try:
                        await client.write_gatt_char(CHAR_UUID, INIT_SEQUENCE, response=resp)
                        print(f"  init write ok (response={resp})")
                        break
                    except Exception as e:  # noqa: BLE001
                        print(f"  init write failed (response={resp}): {e}")
                await asyncio.sleep(5)
                print(f"  received {len(got)} message(s): {' '.join(g.hex() for g in got[:20])}")
                print("\n  THIS IS THE KETTLE.")
                return
        except Exception as e:  # noqa: BLE001
            print(f"  could not connect: {type(e).__name__}: {e}")
    print("\nCould not reach the kettle. See notes above.")


asyncio.run(main())
