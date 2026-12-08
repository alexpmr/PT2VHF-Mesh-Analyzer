# SignPath Foundation: application data

Source for the SignPath Foundation Open Source Code Signing application of PT2VHF Mesh Analyzer.

## Project

- **Name:** PT2VHF Mesh Analyzer
- **Repository:** https://github.com/alexpmr/PT2VHF-Mesh-Analyzer
- **Homepage and downloads:** https://www.pt2vhf.com/mesh
- **Maintainer:** Alex Rodrigues (PT2VHF), GitHub [alexpmr](https://github.com/alexpmr). Independent community project.
- **Platforms:** Windows 10/11 x64 (signing requested), Linux and macOS.

## Description

PT2VHF Mesh Analyzer is a free, open-source desktop application for amateur radio operators who run Meshtastic and MeshCore mesh networks. It connects to radios over USB/serial, Bluetooth LE, TCP/Wi-Fi and MQTT, and keeps its own SQLite database. It shows:

- nodes on a map;
- observed RF links and topology;
- messages and traffic;
- telemetry and statistics.

It also offers Ping, Traceroute, automations, PDF/CSV reports and firmware updates.

The application is 100% free, with no advertising, no subscriptions and no paid features. It contains no analytics, telemetry, vulnerability-scanning, exploit or security-bypass functionality.

## License

**GNU General Public License v3.0 (GPL-3.0)**: https://github.com/alexpmr/PT2VHF-Mesh-Analyzer/blob/main/LICENSE

The application bundles third-party Open Source components under their own OSI-approved licenses. Among them, `meshtastic` (Python) is also GPL-3.0.

## Build system

GitHub Actions on GitHub-hosted runners: `.github/workflows/windows.yml`.

1. Run the automated tests.
2. Build the EXE with PyInstaller.
3. Submit the EXE to SignPath.
4. Test the signed EXE.
5. Build the Inno Setup installer.
6. Submit the installer to SignPath.
7. Publish the release with SHA-256 checksums.

Signing is skipped while the SignPath secrets do not exist. Pull requests never request a signature.

## Policies

- Code signing policy: [CODE_SIGNING_POLICY.md](../CODE_SIGNING_POLICY.md)
- Privacy policy: [PRIVACY.md](../PRIVACY.md)
- Security policy: [SECURITY.md](../SECURITY.md)

## Artifacts to sign

- `PT2VHF-Mesh-Analyzer.exe`
- `PT2VHF-Mesh-Analyzer-Setup-Win10-Win11-x64.exe`

## Why signing

Unsigned Windows releases trigger SmartScreen and antivirus warnings because they have no trusted publisher. Signing gives users a verifiable link between this public repository and the files they download.
