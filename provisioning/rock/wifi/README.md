# Rock 5B Wi-Fi: customer network + setup hotspot

The Rock joins the customer's own Wi-Fi and is reached at `http://planktosense.local`
(hostname `planktosense`, mDNS via avahi). When it cannot reach any saved network, it opens a
password-protected setup hotspot, `PlanktoSense-Setup`, with a captive portal
([balena wifi-connect](https://github.com/balena-os/wifi-connect)) for picking the customer's network.
The hotspot is only for setup: the radio cannot be an access point and a client at the same time.

## Network stack

| Interface | Managed by | Purpose |
| --- | --- | --- |
| `wlP2p33s0` (RTL8852BE, rtw89) | NetworkManager | customer Wi-Fi / setup hotspot |
| `wlan0` (second netdev on the same radio) | nobody | unused |
| `enP4p65s0` | netplan + systemd-networkd (`/etc/systemd/network/05-redpitaya.network`) | Red Pitaya, 10.42.0.1/24 |
| `enx*` | netplan + systemd-networkd | PlanktoCam USB link, 10.55.0.1/24 |

`10-planktosense.conf` keeps NetworkManager away from everything except `wlP2p33s0`. Netplan also
tags its own interfaces `NM_UNMANAGED=1` through udev.

## Files

| File | Installed to | |
| --- | --- | --- |
| `migrate-wifi-to-nm.sh` | run from here | one-off move of Wi-Fi from netplan to NetworkManager, with automatic rollback |
| `10-planktosense.conf` | `/etc/NetworkManager/conf.d/` | NM manages Wi-Fi only |
| `install.sh` | run from here | installs wifi-connect, the script and units below, and the per-device password |
| `planktosense-wifi-setup.sh` | `/opt/planktosense/bin/` | `watch` (fallback) / `now` (open hotspot once) |
| `planktosense-wifi-fallback.service` | `/etc/systemd/system/` | boot fallback; **disabled** until enabled by hand |
| `planktosense-wifi-setup.service` | `/etc/systemd/system/` | open the hotspot on demand (UI button) |
| — | `/etc/planktosense/wifi-setup.env` | SSID, per-device password (print it on the device label), timings |

## Fresh Rock

```sh
scp -r provisioning/rock/wifi root@<rock>:/root/planktosense-wifi
ssh root@<rock>
cd /root/planktosense-wifi
./migrate-wifi-to-nm.sh install     # NM installed but idle; saved netplan Wi-Fis imported
./migrate-wifi-to-nm.sh switch      # Wi-Fi drops briefly; rolls back by itself after 4 min...
./migrate-wifi-to-nm.sh confirm     # ...unless you reconnect (new DHCP address!) and confirm
hostnamectl set-hostname planktosense && sed -i 's/\b<old-hostname>\b/planktosense/g' /etc/hosts
./install.sh
systemctl enable --now planktosense-wifi-fallback   # when ready for customers
```

Netplan's Wi-Fi file is kept in `/root/planktosense-wifi-backup/`.

## Using it

- Open the hotspot now: `systemctl start planktosense-wifi-setup`. The Rock drops off its
  current Wi-Fi.
- Join `PlanktoSense-Setup` with the password from `/etc/planktosense/wifi-setup.env`. The portal
  opens automatically, or at `http://192.168.42.1`. Pick the network and enter its password; the
  Rock saves it and joins it.
- With no portal activity for `ACTIVITY_TIMEOUT` (600 s), the hotspot closes and the Rock retries
  its saved networks. Once a phone has opened the portal, wifi-connect ignores that timeout, so the
  script also closes the hotspot after `SESSION_TIMEOUT` (900 s) no matter what. In `watch` mode it
  reopens after another `WAIT` (60 s) without Wi-Fi.
- The portal only lists networks found in one scan taken just before the hotspot starts (the radio
  cannot scan while it is a hotspot). The script runs a full rescan first; a network that was off at
  that moment is still missing until the next session.
- wifi-connect deletes the saved profile of the network you pick before trying it, and the new one
  too if the attempt fails. The script snapshots the profiles and puts back any lost this way.
- Saved networks: `nmcli connection show`; forget one: `nmcli connection delete "<ssid>"`.
- Do not test the hotspot from a laptop that needs its Wi-Fi for anything else: joining the
  hotspot takes the laptop offline. Use a phone.
