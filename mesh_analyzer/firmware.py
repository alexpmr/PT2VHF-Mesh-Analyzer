"""#223: escolha de firmware oficial para o rádio conectado (núcleo sem I/O).

Este módulo só recebe dados já baixados (JSON) e devolve decisões: versões,
candidatos de hardware, arquivos, offsets e argumentos do esptool. Rede,
disco e serial ficam em ``firmware_io.py`` e ``firmware_service.py``.

Fontes, as mesmas dos flashers oficiais (pesquisa no PR do #223):

* Meshtastic (flasher.meshtastic.org): lista de versões em
  ``api.meshtastic.org/github/firmware/list``, aparelhos em
  ``api.meshtastic.org/resource/deviceHardware`` e arquivos em
  ``release.meshtastic.org/<versão>/``, guiados pelo manifesto por placa
  ``firmware-<alvo>-<versão>.mt.json`` (nomes, offsets, md5 e tamanho).
* MeshCore (flasher.meshcore.co.uk → flasher.meshcore.io): releases do GitHub
  ``meshcore-dev/MeshCore`` (``companion-``, ``repeater-``, ``room-server-vX.Y.Z``),
  com tamanho e SHA-256 (``digest``) de cada arquivo.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.parse

MESHTASTIC_LIST_URL = "https://api.meshtastic.org/github/firmware/list"
MESHTASTIC_HARDWARE_URL = "https://api.meshtastic.org/resource/deviceHardware"
MESHTASTIC_RELEASE_BASE = "https://release.meshtastic.org"
MESHCORE_RELEASES_URL = "https://api.github.com/repos/meshcore-dev/MeshCore/releases?per_page=9"

# Hosts oficiais. Para os hosts compartilhados do GitHub o caminho também é conferido.
_HOST_PATHS = {
    "api.meshtastic.org": ("/github/firmware/list", "/resource/deviceHardware"),
    "release.meshtastic.org": ("/",),
    "api.github.com": ("/repos/meshcore-dev/MeshCore/releases",),
    "github.com": ("/meshcore-dev/MeshCore/releases/download/",),
    # Destino dos redirecionamentos de download do GitHub (URLs assinadas).
    "objects.githubusercontent.com": ("/github-production-release-asset",),
    "release-assets.githubusercontent.com": ("/github-production-release-asset",),
}
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,160}$")
VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[.\-][0-9A-Za-z]+|[a-z])?$")

PLATFORM_BY_ARCH = {"esp32": "esp32", "esp32-s3": "esp32", "esp32-c3": "esp32",
                    "esp32-c6": "esp32", "nrf52840": "nrf52", "rp2040": "rp2040"}
CHIP_BY_ARCH = {"esp32": "esp32", "esp32-s3": "esp32s3", "esp32-c3": "esp32c3", "esp32-c6": "esp32c6"}
CHIP_BY_MCU = {"esp32": "esp32", "esp32s3": "esp32s3", "esp32c3": "esp32c3", "esp32c6": "esp32c6"}
PLATFORM_LABEL = {"esp32": "ESP32", "nrf52": "nRF52", "rp2040": "RP2040"}
ESP32_APP_OFFSET = 0x10000
ESPTOOL_BAUD = "115200"

MESHCORE_KINDS = ("companion", "repeater", "room-server")
MESHCORE_ROLES = {
    "companion_usb": ("companion", "companion_radio_usb", "Companion USB"),
    "companion_ble": ("companion", "companion_radio_ble", "Companion Bluetooth"),
    "repeater": ("repeater", "repeater", "Repetidor"),
    "room_server": ("room-server", "room_server", "Room Server"),
}

# Nome informado pelo rádio MeshCore (DEVICE_INFO "model", getManufacturerName())
# → prefixo do ambiente PlatformIO usado no nome dos arquivos da release.
# Extraído de variants/*/ no MeshCore (commit 75b04ef). Um nome com vários
# prefixos é ambíguo: o usuário escolhe.
MESHCORE_MODELS = {
    "Elecrow ThinkNode M2": ["ThinkNode_M2"], "Elecrow ThinkNode M3": ["ThinkNode_M3"],
    "Elecrow ThinkNode M4": ["ThinkNode_M4"], "Elecrow ThinkNode M5": ["ThinkNode_M5"],
    "Elecrow ThinkNode M6": ["ThinkNode_M6"], "Elecrow ThinkNode M7": ["ThinkNode_M7"],
    "Elecrow ThinkNode-M1": ["ThinkNode_M1"], "Elecrow ThinkNode-M8": ["ThinkNode_M8"],
    "GAT562 30S Mesh Kit": ["GAT562_30S_Mesh_Kit"], "GAT562 EVB Pro": ["GAT562_Mesh_EVB_Pro"],
    "GAT562 Mesh Tracker Pro": ["GAT562_Mesh_Tracker_Pro"], "GAT562 Mesh Watch 13": ["GAT562_Mesh_Watch13"],
    "Heltec CT62": ["Heltec_ct62"], "Heltec E213": ["Heltec_E213"], "Heltec E290": ["Heltec_E290"],
    "Heltec Mesh Solar": ["Heltec_mesh_solar"], "Heltec MeshPocket": ["Mesh_pocket"],
    "Heltec RC32": ["heltec_rc32", "heltec_rc32_without_display"], "Heltec T096": ["Heltec_t096"],
    "Heltec T1": ["Heltec_t1"], "Heltec T114": ["Heltec_t114", "Heltec_t114_without_display"],
    "Heltec Tower V2": ["Heltec_tower_v2"], "Heltec Tracker V2": ["heltec_tracker_v2"],
    "Heltec V2": ["Heltec_v2"], "Heltec V3": ["Heltec_v3", "Heltec_WSL3"],
    "Heltec V4 OLED": ["heltec_v4", "heltec_v4_expansionkit"], "Heltec V4 TFT": ["heltec_v4_tft"],
    "Heltec V4.3 OLED": ["heltec_v4", "heltec_v4_expansionkit"], "Heltec V4.3 TFT": ["heltec_v4_tft"],
    "Heltec V4 R8 TFT": ["heltec_v4_r8", "heltec_v4_r8_tft"],
    "Heltec Wireless Paper": ["Heltec_Wireless_Paper"],
    "Ikoka Handheld E22 30dBm (Xiao_nrf52)": ["ikoka_handheld_nrf_e22_30dbm", "ikoka_handheld_nrf_e22_30dbm_096",
                                              "ikoka_handheld_nrf_e22_30dbm_096_rotated"],
    "Keepteen LT1": ["KeepteenLT1"],
    "LilyGo T-Beam": ["Tbeam_SX1262", "Tbeam_SX1276", "T_Beam_S3_Supreme_SX1262"],
    "LilyGo T-Beam 1W": ["LilyGo_TBeam_1W"], "LilyGo T-Deck": ["LilyGo_TDeck"],
    "LilyGo T-Echo": ["LilyGo_T-Echo"], "LilyGo T-Echo Card": ["LilyGo_T-Echo_Card"],
    "LilyGo T-Echo Lite": ["LilyGo_T-Echo-Lite", "LilyGo_T-Echo-Lite_non_shell"],
    "LilyGO T-ETH Elite": ["LilyGo_TETH_Elite_sx1262"], "LilyGo T-Impulse-Plus": ["LilyGo_T_Impulse_Plus"],
    "LILYGO T-LoRa V2.1-1.6": ["LilyGo_TLora_V2_1_1_6"],
    "Meshadventurer": ["Meshadventurer_sx1262", "Meshadventurer_sx1268"], "Meshnology W12": ["meshnology_w12"],
    "Meshtiny": ["Meshtiny"], "Minewsemi": ["Minewsemi_me25ls01"], "muzi works R1 Neo": ["R1Neo"],
    "Nano G2 Ultra": ["Nano_G2_Ultra"], "Pico W": ["PicoW"], "ProMicro DIY": ["ProMicro"],
    "RAK 11310": ["RAK_11310"], "RAK 3112": ["RAK_3112"], "RAK 3401": ["RAK_3401"], "RAK 3x72": ["RAK_3x72"],
    "RAK 4631": ["RAK_4631"], "RAK WisMesh Tag": ["RAK_WisMesh_Tag"],
    "Seeed SenseCAP MeshTracker X1": ["MeshTracker_X1"], "Seeed SenseCap Solar": ["SenseCap_Solar"],
    "Seeed Tracker T1000-E": ["t1000e"], "Seeed Wio E5 Dev Board": ["wio-e5"], "Seeed Wio E5 mini": ["wio-e5-mini"],
    "Seeed Wio Tracker L1": ["WioTrackerL1", "WioTrackerL1-1W"], "Seeed Wio WM1110": ["wio_wm1110"],
    "Seeed Xiao-nrf52": ["Xiao_nrf52"], "Station G2": ["Station_G2", "Station_G2_logging"],
    "Station G3 ESP32": ["Station_G3_ESP32", "Station_G3_ESP32_logging"], "Tiny Relay": ["Tiny_Relay"],
    "Unit C6L": ["M5Stack_Unit_C6L"], "Waveshare ESP32-S3-LR1121": ["Waveshare_S3_LR1121"],
    "Waveshare RP2040-LoRa": ["waveshare_rp2040_lora"], "Xiao C3": ["Xiao_C3"], "Xiao RP2040": ["Xiao_rp2040"],
    "Xiao S3": ["Xiao_S3"], "Xiao S3 WIO": ["Xiao_S3_WIO"],
}
MESHCORE_ASSET_RE = re.compile(
    r"^(?P<prefix>[A-Za-z0-9_.-]+?)_(?P<role>companion_radio_ble|companion_radio_usb|[rR]epeater|room_server)"
    r"-v(?P<ver>\d+\.\d+\.\d+)-(?P<sha>[0-9a-f]{7,8})(?P<merged>-merged)?\.(?P<ext>bin|uf2|zip)$")


# --- versões e URLs --------------------------------------------------------------

def parse_version(text):
    found = VERSION_RE.match(str(text or "").strip())
    return tuple(int(x) for x in found.groups()) if found else None


def is_newer(candidate, current):
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return None
    return a > b


def approved_url(url):
    """Aceita só HTTPS dos hosts oficiais, sem usuário, sem porta e no caminho esperado."""
    if not isinstance(url, str) or not url:
        raise ValueError("Endereço de firmware vazio")
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError("Só HTTPS de servidor oficial é aceito para firmware")
    allowed = _HOST_PATHS.get(host)
    if not allowed or not any(parts.path.startswith(p) for p in allowed) or ".." in parts.path:
        raise ValueError("Endereço fora das fontes oficiais de firmware: " + host)
    return url


def _safe_name(name):
    if not isinstance(name, str) or not SAFE_NAME.fullmatch(name):
        raise ValueError("Nome de arquivo inválido no catálogo")
    return name


def meshtastic_base(version):
    if not parse_version(version) or not SAFE_NAME.fullmatch(str(version)):
        raise ValueError("Versão Meshtastic inválida")
    return MESHTASTIC_RELEASE_BASE + "/" + version.lstrip("v") + "/"


def meshtastic_file_url(version, name):
    return meshtastic_base(version) + _safe_name(name)


def meshtastic_manifest_url(version, target):
    return meshtastic_file_url(version, "firmware-" + _safe_name(target) + "-" + version.lstrip("v") + ".mt.json")


def meshtastic_release_manifest_url(version):
    return meshtastic_file_url(version, "firmware-" + version.lstrip("v") + ".json")


def _notes(text, limit=6000):
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()[:limit]


def latest(releases, channel="stable", kind=None):
    """Versão mais nova do canal (stable, ou alpha incluindo tudo); None se não houver."""
    pool = [r for r in releases if (kind is None or r.get("kind") == kind)
            and (channel == "alpha" or r.get("channel") == "stable")]
    pool.sort(key=lambda r: parse_version(r["version"]) or (0, 0, 0), reverse=True)
    return pool[0] if pool else None


# --- Meshtastic --------------------------------------------------------------------

def parse_meshtastic_releases(data):
    if not isinstance(data, dict) or not isinstance(data.get("releases"), dict):
        raise ValueError("Lista de versões Meshtastic em formato inesperado")
    out = []
    for channel in ("stable", "alpha"):
        items = data["releases"].get(channel, [])
        if not isinstance(items, list):
            raise ValueError("Lista de versões Meshtastic em formato inesperado")
        for item in items:
            if not isinstance(item, dict):
                continue
            version = str(item.get("id") or "").lstrip("v")
            if not parse_version(version) or not SAFE_NAME.fullmatch(version):
                continue
            out.append({"protocol": "meshtastic", "version": version, "channel": channel,
                        "title": str(item.get("title") or version)[:120],
                        "notes": _notes(item.get("release_notes")),
                        "page_url": "https://github.com/meshtastic/firmware/releases/tag/v" + version})
    if not out:
        raise ValueError("Nenhuma versão Meshtastic válida no catálogo")
    out.sort(key=lambda r: (r["channel"] != "stable", tuple(-x for x in parse_version(r["version"]))))
    return out


def parse_meshtastic_devices(data):
    if not isinstance(data, list):
        raise ValueError("Lista de aparelhos Meshtastic em formato inesperado")
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        arch = item.get("architecture")
        target = item.get("platformioTarget")
        if arch not in PLATFORM_BY_ARCH or not item.get("activelySupported"):
            continue
        if not isinstance(target, str) or not SAFE_NAME.fullmatch(target):
            continue
        out.append({"hwModel": item.get("hwModel"), "hwModelSlug": str(item.get("hwModelSlug") or ""),
                    "platformioTarget": target, "architecture": arch,
                    "platform": PLATFORM_BY_ARCH[arch],
                    "displayName": str(item.get("displayName") or target)[:80],
                    "partitionScheme": item.get("partitionScheme"),
                    "tags": [str(t) for t in item.get("tags") or []][:6]})
    if not out:
        raise ValueError("Nenhum aparelho Meshtastic suportado no catálogo")
    return out


def meshtastic_candidates(devices, pio_env=None, hw_model=None):
    """Aparelhos compatíveis com o rádio: pio_env exato; senão todos com o mesmo hw_model."""
    if pio_env:
        exact = [d for d in devices if d["platformioTarget"] == pio_env]
        if exact or hw_model in (None, ""):
            return exact
    if hw_model in (None, "", 0, "UNSET"):
        return []
    if isinstance(hw_model, int) or str(hw_model).isdigit():
        return [d for d in devices if d["hwModel"] == int(hw_model)]
    return [d for d in devices if d["hwModelSlug"] == str(hw_model)]


def parse_release_targets(data, version):
    if not isinstance(data, dict) or str(data.get("version", "")).lstrip("v") != version.lstrip("v"):
        raise ValueError("Manifesto da versão não corresponde à versão escolhida")
    targets = {str(t.get("board")) for t in data.get("targets") or [] if isinstance(t, dict)}
    if not targets:
        raise ValueError("Manifesto da versão sem placas")
    return targets


def parse_mt_manifest(data, target, version):
    """Valida o manifesto ``.mt.json``: mesma placa, mesma versão e nomes seguros."""
    if not isinstance(data, dict):
        raise ValueError("Manifesto da placa inválido")
    if data.get("platformioTarget") != target:
        raise ValueError("Manifesto é de outra placa: gravação recusada")
    if str(data.get("version", "")).lstrip("v") != version.lstrip("v"):
        raise ValueError("Manifesto é de outra versão: gravação recusada")
    files = []
    for f in data.get("files") or []:
        if not isinstance(f, dict):
            raise ValueError("Manifesto da placa inválido")
        md5 = str(f.get("md5") or "").lower()
        size = f.get("bytes")
        if not re.fullmatch(r"[0-9a-f]{32}", md5) or not isinstance(size, int) or size <= 0:
            raise ValueError("Manifesto sem md5 ou tamanho válido")
        files.append({"name": _safe_name(f.get("name")), "md5": md5, "bytes": size,
                      "part_name": f.get("part_name")})
    parts = []
    for p in data.get("part") or []:
        try:
            parts.append({"name": str(p["name"]), "subtype": str(p.get("subtype") or ""),
                          "offset": int(str(p["offset"]), 16)})
        except (KeyError, TypeError, ValueError):
            raise ValueError("Tabela de partições inválida no manifesto")
    if not files:
        raise ValueError("Manifesto da placa sem arquivos")
    return {"target": target, "version": version.lstrip("v"), "mcu": str(data.get("mcu") or ""),
            "files": files, "part": parts}


def _partition(man, name, subtype):
    for p in man["part"]:
        if p["name"] == name:
            return p["offset"]
    for p in man["part"]:
        if p["subtype"] == subtype:
            return p["offset"]
    raise ValueError("Partição " + name + " ausente no manifesto")


def _write(version, f, offset=None):
    return {"name": f["name"], "url": meshtastic_file_url(version, f["name"]), "offset": offset,
            "md5": f["md5"], "bytes": f["bytes"], "sha256": None}


def meshtastic_plan(device, man, version, mode):
    if man["target"] != device["platformioTarget"]:
        raise ValueError("Manifesto não é do aparelho escolhido")
    if mode not in ("update", "full"):
        raise ValueError("Modo de gravação inválido")
    version = version.lstrip("v")
    platform = device["platform"]
    base = {"protocol": "meshtastic", "target": device["platformioTarget"],
            "display": device["displayName"], "version": version, "platform": platform, "mode": mode}
    files = man["files"]
    if platform == "esp32":
        chip = CHIP_BY_MCU.get(man["mcu"]) or CHIP_BY_ARCH[device["architecture"]]
        if chip != CHIP_BY_ARCH[device["architecture"]]:
            raise ValueError("Manifesto indica outro chip: gravação recusada")
        by_part = {f["part_name"]: f for f in files if f["part_name"]}
        app0, app1 = by_part.get("app0"), by_part.get("app1")
        if not app0 or not app1:
            raise ValueError("Manifesto ESP32 sem aplicativo ou carregador OTA")
        if mode == "update":
            writes = [_write(version, app0, _partition(man, "app0", "ota_0")),
                      _write(version, app1, _partition(man, "app1", "ota_1"))]
        else:
            factory = next((f for f in files if f["name"].endswith(".factory.bin")), None)
            fs = by_part.get("spiffs")
            if not factory or not fs:
                raise ValueError("Manifesto ESP32 sem imagem completa (.factory.bin) ou littlefs")
            writes = [_write(version, factory, 0), _write(version, app1, _partition(man, "app1", "ota_1")),
                      _write(version, fs, _partition(man, "spiffs", "spiffs"))]
        return dict(base, method="esptool", chip=chip, erase_all=mode == "full",
                    erases_config=mode == "full", writes=writes)
    if mode == "full":
        raise ValueError("Apagar tudo em nRF52/RP2040 não é feito pelo Analyzer; use o flasher oficial")
    uf2 = [f for f in files if f["name"].endswith(".uf2") and "-inkhud" not in f["name"]]
    if len(uf2) != 1:
        raise ValueError("Manifesto sem um único arquivo .uf2")
    return dict(base, method="uf2", chip=None, erase_all=False, erases_config=False,
                writes=[_write(version, uf2[0])])


# --- MeshCore ----------------------------------------------------------------------

def parse_meshcore_releases(data):
    if not isinstance(data, list):
        raise ValueError("Lista de releases MeshCore em formato inesperado")
    out = []
    for item in data:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        found = re.fullmatch(r"(companion|repeater|room-server)-v(\d+\.\d+\.\d+[a-z]?)", str(item.get("tag_name") or ""))
        if not found:
            continue
        kind, version = found.groups()
        assets = []
        for a in item.get("assets") or []:
            if not isinstance(a, dict):
                continue
            digest = str(a.get("digest") or "")
            size = a.get("size")
            url = a.get("browser_download_url")
            if not digest.startswith("sha256:") or not re.fullmatch(r"[0-9a-f]{64}", digest[7:]):
                continue  # sem SHA-256 publicado: não oferecemos
            if not isinstance(size, int) or size <= 0 or not SAFE_NAME.fullmatch(str(a.get("name") or "")):
                continue
            try:
                approved_url(url)
            except ValueError:
                continue
            assets.append({"name": a["name"], "size": size, "sha256": digest[7:], "url": url})
        out.append({"protocol": "meshcore", "kind": kind, "version": version, "tag": item["tag_name"],
                    "channel": "alpha" if item.get("prerelease") else "stable",
                    "title": str(item.get("name") or item["tag_name"])[:120],
                    "notes": _notes(item.get("body")),
                    "page_url": "https://github.com/meshcore-dev/MeshCore/releases/tag/" + item["tag_name"],
                    "published_at": str(item.get("published_at") or "")[:20], "assets": assets})
    if not out:
        raise ValueError("Nenhuma release MeshCore válida")
    return out


def meshcore_prefixes(model):
    return list(MESHCORE_MODELS.get(str(model or "").strip(), []))


def meshcore_role_for(kind):
    """Papel do firmware Companion conforme o transporte em que ele respondeu."""
    return {"serial": "companion_usb", "ble": "companion_ble"}.get(kind)


def _meshcore_platform(files):
    if "merged" in files and "app" in files:
        return "esp32"
    if "uf2" in files and "zip" in files:
        return "nrf52"
    if "uf2" in files and "app" in files:
        return "rp2040"
    return None


def meshcore_candidates(releases, model=None, role="companion_usb", version=None,
                        channel="stable", prefixes=None):
    """Arquivos da release para o modelo e o papel. Vários resultados = o usuário escolhe."""
    if role not in MESHCORE_ROLES:
        return []
    kind, token, _label = MESHCORE_ROLES[role]
    wanted = list(prefixes) if prefixes else meshcore_prefixes(model)
    if not wanted:
        return []
    pool = [r for r in releases if r["kind"] == kind and (version is None or r["version"] == version)]
    rel = latest(pool, channel) if version is None else (pool[0] if pool else None)
    if not rel:
        return []
    found = {}
    for a in rel["assets"]:
        m = MESHCORE_ASSET_RE.fullmatch(a["name"])
        if not m or m.group("role").lower() != token or m.group("prefix") not in wanted:
            continue
        slot = "merged" if m.group("merged") else {"bin": "app", "uf2": "uf2", "zip": "zip"}[m.group("ext")]
        found.setdefault(m.group("prefix"), {})[slot] = a
    out = []
    for prefix in wanted:
        files = found.get(prefix)
        platform = _meshcore_platform(files or {})
        if not platform:
            continue
        out.append({"protocol": "meshcore", "prefix": prefix, "role": role, "kind": kind,
                    "version": rel["version"], "channel": rel["channel"], "platform": platform,
                    "display": prefix.replace("_", " ") + " · " + MESHCORE_ROLES[role][2],
                    "files": files, "release": {k: rel[k] for k in ("tag", "title", "notes", "page_url")}})
    return out


def meshcore_all_prefixes(releases, role="companion_usb"):
    """Placas com arquivos para o papel na release mais nova (para escolha manual)."""
    if role not in MESHCORE_ROLES:
        return []
    kind, token, _ = MESHCORE_ROLES[role]
    rel = latest([r for r in releases if r["kind"] == kind])
    names = set()
    for a in rel["assets"] if rel else []:
        m = MESHCORE_ASSET_RE.fullmatch(a["name"])
        if m and m.group("role").lower() == token:
            names.add(m.group("prefix"))
    return sorted(names, key=str.lower)


def _asset_write(a, offset=None):
    return {"name": a["name"], "url": approved_url(a["url"]), "offset": offset,
            "md5": None, "bytes": a["size"], "sha256": a["sha256"]}


def meshcore_plan(c, mode):
    if mode not in ("update", "full"):
        raise ValueError("Modo de gravação inválido")
    base = {"protocol": "meshcore", "target": c["prefix"] + ":" + c["role"], "display": c["display"],
            "version": c["version"], "platform": c["platform"], "mode": mode, "role": c["role"]}
    if c["platform"] == "esp32":
        if mode == "update":
            writes = [_asset_write(c["files"]["app"], ESP32_APP_OFFSET)]
        else:
            writes = [_asset_write(c["files"]["merged"], 0)]
        # O nome do arquivo MeshCore não diz o chip; o esptool detecta e o
        # cabeçalho da imagem impede gravar imagem de outro chip.
        return dict(base, method="esptool", chip="auto", erase_all=mode == "full",
                    erases_config=mode == "full", writes=writes)
    if mode == "full":
        raise ValueError("Apagar tudo em nRF52/RP2040 não é feito pelo Analyzer; use o flasher oficial")
    return dict(base, method="uf2", chip=None, erase_all=False, erases_config=False,
                writes=[_asset_write(c["files"]["uf2"])])


# --- gravação ----------------------------------------------------------------------

def esptool_argv(plan, port, paths):
    """Argumentos do esptool 5: mesma receita dos flashers oficiais (115200, -z, keep)."""
    if plan.get("method") != "esptool":
        raise ValueError("Plano não é de ESP32")
    if not isinstance(port, str) or not port.strip():
        raise ValueError("Escolha a porta USB do rádio")
    argv = ["--chip", plan["chip"] or "auto", "--port", port.strip(), "--baud", ESPTOOL_BAUD,
            "--before", "default-reset", "--after", "hard-reset", "write-flash"]
    if plan["erase_all"]:
        argv.append("--erase-all")
    argv += ["-z", "--flash-mode", "keep", "--flash-freq", "keep", "--flash-size", "keep"]
    for w in plan["writes"]:
        if w["name"] not in paths:
            raise ValueError("Arquivo " + w["name"] + " não foi baixado")
        argv += [hex(int(w["offset"])), str(paths[w["name"]])]
    return argv


def parse_uf2_info(text):
    info = {"_text": str(text or "")[:2048]}
    for line in str(text or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip().lower()] = v.strip()
    return info


def uf2_family_ok(info, platform):
    """A unidade UF2 montada é do mesmo tipo de chip do firmware?"""
    if not isinstance(info, dict) or not info.get("_text") and not info.get("board-id"):
        return False
    text = (info.get("_text", "") + " " + info.get("board-id", "") + " " + info.get("model", "")).lower()
    is_rp = "rpi-rp2" in text or "rp2040" in text or "rp2350" in text or "raspberry pi rp2" in text
    is_nrf = "nrf52" in text or "nrfx" in text or "rak4631" in text
    if platform == "rp2040":
        return is_rp and not is_nrf
    if platform == "nrf52":
        return is_nrf and not is_rp
    return False


# --- confirmação -------------------------------------------------------------------

_TOKEN_KEYS = ("protocol", "target", "version", "method", "chip", "erase_all", "channel",
               "manual_model", "mode")


def plan_token(plan):
    core = {k: plan.get(k) for k in _TOKEN_KEYS}
    core["writes"] = [(w.get("name"), w.get("offset"), w.get("md5"), w.get("sha256"))
                      for w in plan.get("writes") or []]
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()


def check_confirmation(plan, payload):
    """Exige o token do plano mostrado ao usuário e cada aceite de risco à parte."""
    if not isinstance(payload, dict) or payload.get("token") != plan_token(plan):
        raise PermissionError("O plano mudou desde a confirmação; revise e confirme de novo")
    if payload.get("confirmed") is not True:
        raise PermissionError("Confirme a gravação explicitamente")
    if plan.get("erases_config") and payload.get("accept_erase") is not True:
        raise PermissionError("Aceite que a configuração do rádio será apagada")
    if plan.get("channel") != "stable" and payload.get("accept_prerelease") is not True:
        raise PermissionError("Aceite o risco da versão alpha/beta")
    if plan.get("manual_model") and payload.get("accept_manual_model") is not True:
        raise PermissionError("Aceite o aviso do modelo escolhido manualmente")
    return True


def confirmation_text(plan, current):
    lines = ["Modelo: " + str(plan.get("display")) + " (" + str(plan.get("target")) + ")",
             "Versão: " + (str(current) if current else "desconhecida") + " → " + str(plan.get("version")),
             "Plataforma: " + PLATFORM_LABEL.get(plan.get("platform"), str(plan.get("platform")))]
    if plan.get("erases_config"):
        lines.append("APAGA toda a memória do rádio: configuração, canais, chaves e nós salvos.")
    else:
        lines.append("Atualização: mantém a configuração do rádio.")
    if plan.get("channel") != "stable":
        lines.append("Versão de teste (alpha/beta): pode ter defeitos.")
    if plan.get("manual_model"):
        lines.append("Modelo escolhido à mão: se não for o seu aparelho, ele pode parar de funcionar.")
    return "\n".join(lines)
