# Privacy policy

PT2VHF Mesh Analyzer runs on your computer. It has no advertising, no analytics and no telemetry. Your radio data, messages, node lists and settings stay in the local SQLite database in your data folder.

The application connects to the network only for the features below. Each one is part of something you see or turn on in the application.

## Your radios and brokers

- **Meshtastic and MeshCore radios** over USB/serial, Bluetooth LE or TCP/Wi-Fi, as you configure them.
- **MQTT brokers** you add as a connection.

## Official site (www.pt2vhf.com)

- **Update check:** `https://www.pt2vhf.com/update.php?product=mesh` returns the latest version and file list. The request carries only the product name and the application's User-Agent.
- **Update download:** files come from `https://www.pt2vhf.com/downloads/mesh-analyzer/` and are checked against SHA-256 before installing.
- **Download counter:** after an update is downloaded, the application sends `https://www.pt2vhf.com/download.php` the product (`mesh`) and the package category (for example, Windows installer). It sends no identifier, no settings and no radio data. A failure here never blocks the update.
- **Support data:** the "Support the project" screen reads a digitally signed (Ed25519) configuration from the site. Nothing about you or your contribution is sent.

## Maps and weather

- **Map tiles:** `tile.openstreetmap.org`, `tile.opentopomap.org` and `server.arcgisonline.com`, when the map is open, and OpenStreetMap when a planning PDF is generated.
- **Elevation tiles:** `s3.amazonaws.com/elevation-tiles-prod`, for coverage and terrain analysis.
- **Weather:** `api.open-meteo.com` for weather layers, and `api.rainviewer.com` for the radar layer.
- **Map library:** Leaflet from `unpkg.com`.

These services receive the map area being viewed, as any web map does.

## Firmware updates (Tools menu)

When you open firmware update: `api.meshtastic.org` and `release.meshtastic.org` for Meshtastic firmware, and `api.github.com` (MeshCore releases) for MeshCore firmware.

## Alerts you configure

- **Telegram:** if you turn on Telegram alerts, the application sends the alert text to `api.telegram.org` with the bot token you entered. The token stays on your computer.

## Web access on your network

If you turn on web access, other devices on your network can open the application with the access rules you choose. It is off by default.

## Contact

Use the contact page at https://www.pt2vhf.com/contato or open an issue on GitHub.
