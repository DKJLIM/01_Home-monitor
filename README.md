# Home Monitor Display System

This is a personal repository for a smart home display system setup, using the WaveShare 7.5inch E-ink display on a Raspberry Pi.

## Features

- Live dashboard refreshed every 60 seconds
- TfL (Transport for London) live arrivals
- Weather across the day (Open-Meteo, no API key), for the city set in `config.ini`
- Remote status message, postable from anywhere via a Cloudflare Tunnel
- E-ink display integration with WaveShare 7.5" display
- Runs as a systemd service: starts on boot, restarts automatically on crash

## Hardware Requirements

- Raspberry Pi (any model with GPIO pins)
- WaveShare 7.5" E-ink display (V2)
- MicroSD card (16GB+ recommended)
- Internet connection

## Installation

1. Clone the repository to your Raspberry Pi:
   ```bash
   git clone https://github.com/DKJLIM/01_Home-monitor.git home-monitor
   cd home-monitor
   ```

2. Run the setup script:
   ```bash
   ./scripts/start.sh
   ```

This will:
- Enable the SPI interface (required for the e-ink display)
- Install required system and Python packages, and `cloudflared`
- Create a virtual environment and install the project into it
- Install and start `home-monitor.service`, `status-app.service`, and
  `cloudflared-tunnel.service` via systemd, all enabled to start on boot

Re-running `./scripts/start.sh` at any time is safe — setup steps are skipped
if already done, and the systemd service is reinstalled/restarted with
whatever's currently checked out.

## Usage

The dashboard runs as a systemd service (`home-monitor.service`), not a
foreground process — manage it with `systemctl`/`journalctl`:

```bash
# Check whether it's running
systemctl status home-monitor

# Follow live logs
journalctl -u home-monitor -f

# Restart it (e.g. after a manual code change without a full ./scripts/start.sh)
sudo systemctl restart home-monitor

# Stop it
sudo systemctl stop home-monitor

# Disable it from starting on boot
sudo systemctl disable home-monitor
```

### Optional: TfL API key

The dashboard works without one (unauthenticated requests, lower rate limit).
To use a key, put it in a `.env` file in the repo root on the Pi:
```
TFL_API_KEY=your_key_here
```
`home-monitor.service` reads this file automatically (`.env` is gitignored,
so it's never committed).

### Remote status message

The dashboard has a status box (right half of the display) that shows a
short message you can post from anywhere, via a Cloudflare Tunnel — no
domain or Cloudflare account needed.

**One-time setup on the Pi:** add a passphrase to `.env`:
```
STATUS_APP_TOKEN=choose-your-own-passphrase
```
(Nothing generates this for you — pick your own and keep it private.)

**Posting a message:** the dashboard always shows the current posting URL in
the status box when no message is set (also readable via
`cat tunnel_url.txt` on the Pi). Visit that URL, enter your passphrase and
message, and it appears on the display within about a minute.

Note: this uses Cloudflare's free *quick tunnel*, so the URL changes every
time `cloudflared-tunnel.service` restarts (e.g. after a Pi reboot) — always
check the dashboard/`tunnel_url.txt` for the current one rather than
bookmarking it. If you later add a domain to Cloudflare, this can be
upgraded to a named tunnel with a fixed URL.

## Development

The dashboard can be iterated on entirely on your own machine — no Pi or
e-ink hardware needed:

```bash
# One-shot: render the current dashboard to dashboard_preview.png and exit
python src/run.py --preview

# Live iterate loop: re-renders on every save and auto-refreshes a browser tab
python scripts/dev_preview.py
```

`--preview` skips all display-hardware initialisation (`ScreenRenderer`
falls back automatically if the WaveShare driver isn't importable anyway),
so this works the same on macOS/Linux dev machines as it does on the Pi.

## Weather

The header shows the current weather (icon, temperature, description and the
day's high/low). A one-line strip in the top-right quadrant shows the day across
the configured hours (icon, temperature, chance of rain; past hours greyed, the
current one boxed). Trains fill the left column and the status message has the
bottom-right quadrant ("No status set." until one is posted). Positions are the
`WEATHER_QUADRANT` / `STATUS_QUADRANT` constants in `src/run.py`. Pick the place
in `config.ini`:

```ini
[weather]
city = London
country = United Kingdom     # or a 2-letter code, e.g. GB
units = celsius              # or fahrenheit
hours = 6, 9, 12, 15, 18, 21
```

Defaults to London if the file or keys are missing. Edits apply on the next
refresh, no restart needed. Check a setup from the repo root with
`python src/modules/weather_client.py`. If the lookup or network fails, the last
good forecast keeps showing (or the weather is just left off) — the trains are
never affected.

## Auto-update

`scripts/home-monitor-update.timer` makes the Pi check GitHub every 5 minutes
(`scripts/auto_update.sh`). When `main` has a new commit it fast-forwards,
checks the code compiles (rolling back if not) and restarts `home-monitor`. So
deploying is just `git push`. Nothing connects into the Pi.

```bash
journalctl -u home-monitor-update -n 20     # what the last runs did
systemctl list-timers home-monitor-update   # when it runs next
./scripts/auto_update.sh                    # run it by hand
sudo systemctl disable --now home-monitor-update.timer   # turn it off
```

To deploy only tested changes, point it at another branch with
`Environment=AUTO_UPDATE_BRANCH=release` in `home-monitor-update.service`.

## Project Structure

```
├── config.ini              # Weather city/country and other settings
├── src/
│   ├── run.py              # Entry point — the long-running dashboard loop
│   │                       #   (also supports `--preview` for one-shot local rendering)
│   ├── status_server.py    # Remote status-message web app
│   └── modules/            # Screen renderer, TfL client, weather client + icons
│   └── assets/
│       └── lib/            # Vendored WaveShare EPD driver
├── scripts/
│   ├── start.sh                     # Setup + installs/starts the systemd services
│   ├── home-monitor.service         # systemd unit — the dashboard
│   ├── status-app.service           # systemd unit — the status web app
│   ├── cloudflared-tunnel.service   # systemd unit — the tunnel
│   ├── cloudflared_tunnel.py        # Launches cloudflared, captures its public URL
│   └── dev_preview.py               # Local live-preview dev loop
```

## Troubleshooting

### Display Issues
- Ensure SPI is enabled: `sudo raspi-config` → Interface Options → SPI → Yes
- Check connections between Pi and display
- Verify display model matches the code (7.5" V2)

### Service Not Running
- Check status: `systemctl status home-monitor`
- View logs: `journalctl -u home-monitor -e`
- Re-run setup: `./scripts/start.sh`

### Common Error Messages
- **"SPI device not found"**: Enable SPI in raspi-config
- **"Permission denied"**: Check that the Pi user running the service (`dkjlim`) has access to `/dev/gpiomem` and `/dev/spidev*` (normally via the `gpio`/`spi` groups)

## Contributing

This is a personal project, but feel free to fork and adapt for your needs.

## License

Personal use license - see project for details.
