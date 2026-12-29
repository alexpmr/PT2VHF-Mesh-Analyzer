"""Configurações prontas do rádio e precisão da posição por canal, com os mesmos valores do Mesh Analyzer para Android.

Só propõe o que muda, "de X para Y"; quem grava é a tela de ajustes, depois da confirmação da pessoa.
"""
from __future__ import annotations

from datetime import datetime

SETUPS = {"with_me": ("Comigo", "CLIENT"), "home_base": ("Base em casa", "CLIENT_BASE"),
          "near_base": ("Perto da minha base", "CLIENT_MUTE")}
MESHCORE_SETUPS = {"core_brazil": "Rede Brasil"}
CORE_BRAZIL = {"radio_freq": 923.125, "radio_bw": 62.5, "radio_sf": 8, "radio_cr": 8, "path_hash_mode": 1}
MAX_PUBLIC_PRECISION = 15  # firmware 2.8 em diante, canal com chave pública
PRECISIONS = (0, *range(10, 20), 32)


def posix_zone(year=None):
    """Fuso deste computador como o rádio o recebe; None onde há horário de verão, cujas regras não são ditas aqui."""
    year = year or datetime.now().year
    offsets = {datetime(y, month, 1).astimezone().utcoffset() for y in (year, year + 1) for month in range(1, 13)}
    if len(offsets) != 1:
        return None
    minutes = int(offsets.pop().total_seconds() // 60)
    hour, rest = divmod(abs(minutes), 60)
    name = f"{'-' if minutes < 0 else '+'}{hour:02d}" + (f"{rest:02d}" if rest else "")
    # O nome tem o sinal comum; o que vem depois dele, o contrário.
    return f"<{name}>{'-' if minutes > 0 else ''}{hour}" + (f":{rest:02d}" if rest else "")


def plan(device, setup, zone=None):
    """O que ``setup`` muda num rádio Meshtastic lido por ``read_device``."""
    if setup not in SETUPS:
        raise ValueError("Configuração pronta desconhecida")
    now = {group: {f["name"]: f for f in fields} for group, fields in device["editable_sections"].items()}
    value = lambda group, name: now.get(group, {}).get(name, {}).get("value")
    region = value("lora", "region")
    elsewhere = region not in (None, "UNSET", "ANZ")
    other_net = region not in (None, "UNSET") and (not value("lora", "use_preset") or value("lora", "modem_preset") != "LONG_FAST")
    wanted = []
    if not elsewhere and not other_net:
        wanted += [("lora", "region", "ANZ"), ("lora", "use_preset", True), ("lora", "modem_preset", "LONG_FAST"),
                   ("lora", "channel_num", 0), ("lora", "override_frequency", 0.0)]
    wanted += [("lora", "hop_limit", 3), ("lora", "tx_enabled", True), ("lora", "tx_power", 0),
               ("device", "role", SETUPS[setup][1]), ("device", "rebroadcast_mode", "ALL"),
               ("device", "node_info_broadcast_secs", 10800), ("position", "position_broadcast_secs", 3600)]
    if zone:
        wanted.append(("device", "tzdef", zone))
    if value("position", "gps_mode") not in (None, "NOT_PRESENT"):
        wanted += [("position", "gps_mode", "ENABLED"), ("position", "position_broadcast_smart_enabled", True)]
    if setup == "home_base":
        wanted.append(("power", "is_power_saving", False))
    steps, missing = [], []
    for group, name, new in wanted:
        field = now.get(group, {}).get(name)
        if field is None or (field["type"] == "enum" and new not in field["options"]):
            missing.append(group + "." + name)
        elif field["value"] != new:
            steps.append({"group": group, "name": name, "label": field["label"], "from": field["value"], "to": new})
    notes = []
    if elsewhere:
        notes.append("region_kept")
    if other_net:
        notes.append("preset_kept")
    if value("position", "fixed_position"):
        notes.append("fixed_kept")
    if "device.role" in missing:
        raise ValueError("Este firmware não tem o papel " + SETUPS[setup][1] + ". Atualize o rádio antes.")
    return {"setup": setup, "revision": device["full_revision"], "steps": steps, "notes": notes, "region": region}


def plan_meshcore(settings, setup):
    if setup not in MESHCORE_SETUPS:
        raise ValueError("Configuração pronta desconhecida")
    values = settings["values"]
    steps = [{"group": "meshcore", "name": k, "label": k, "from": values[k], "to": v}
             for k, v in CORE_BRAZIL.items() if k in values and
             (values[k] is None or abs(float(values[k]) - v) > 0.0006)]
    return {"setup": setup, "steps": steps, "notes": []}
