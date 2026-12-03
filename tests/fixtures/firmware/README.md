# Fixtures de firmware (#223)

Gravadas em 29/11/2026, sem rede no CI.

| Arquivo | Origem |
|---|---|
| `meshtastic_firmware_list.json` | Real, `https://api.meshtastic.org/github/firmware/list`, cortado (2 estáveis, 1 alpha, 1 PR; notas com 200 caracteres). |
| `meshtastic_device_hardware.json` | Real, `https://api.meshtastic.org/resource/deviceHardware`, 13 aparelhos. |
| `meshtastic_heltec-v4.mt.json` | Real, `types/example.mt.json` do web-flasher (v2.7.18). |
| `meshtastic_heltec-v3.mt.json` | **Sintético**: nomes e offsets (app1 0x340000, spiffs 0x670000) conferidos no manifesto real da 2.7.26; md5 fictícios. |
| `meshtastic_rak4631.mt.json` | **Sintético**: nomes reais da 2.7.26; md5 e tamanhos fictícios. |
| `meshtastic_release_2.7.26.54e0d8d.json` | **Sintético** no formato real `firmware-<ver>.json` (`{version, targets:[{board, platform}]}`), só com alguns alvos. |
| `meshcore_releases.json` | Real, `https://api.github.com/repos/meshcore-dev/MeshCore/releases?per_page=6`, só com os assets de Heltec V3/WSL3, RAK 4631, Pico W, T-Beam SX1262, T114 e T-Echo. |
