"""Ajustes do rádio MeshCore ligado a este computador, com conferência depois de gravar.

O firmware Companion só responde "OK" a cada gravação. Por isso, no fim, o rádio é lido de novo e
cada campo é comparado com o que foi pedido.
"""
from __future__ import annotations

BANDWIDTHS = (7.8, 10.4, 15.6, 20.8, 31.25, 41.7, 62.5, 125.0, 250.0, 500.0)
TELEMETRY_MODES = (0, 1, 2)  # ninguém, só contatos autorizados, todos
OTHER = ("telemetry_mode_base", "telemetry_mode_loc", "telemetry_mode_env", "adv_loc_policy", "multi_acks")
# Ordem de gravação: o que muda a rede de rádio vai por último.
ORDER = ("name", "coords", "other", "path_hash_mode", "ble_pin", "tx_power", "radio")
NOT_READ_BACK = {"ble_pin"}


def read(iface):
    info, device = iface.self_info, iface.device_info
    values = {"name": str(info.get("name") or ""), "latitude": info.get("adv_lat") or 0, "longitude": info.get("adv_lon") or 0,
              "radio_freq": info.get("radio_freq"), "radio_bw": info.get("radio_bw"), "radio_sf": info.get("radio_sf"),
              "radio_cr": info.get("radio_cr"), "tx_power": info.get("tx_power"),
              "auto_add": not bool(info.get("manual_add_contacts"))}
    for key in OTHER:
        if info.get(key) is not None:
            values[key] = int(info[key])
    if device.get("path_hash_mode") is not None:
        values["path_hash_mode"] = int(device["path_hash_mode"])
    return {"values": values, "max_tx_power": info.get("max_tx_power") or 30, "bandwidths": list(BANDWIDTHS),
            "model": str(device.get("model") or ""), "firmware": str(device.get("ver") or "")}


def _number(value, low, high, label, whole=False):
    if type(value) is bool or not isinstance(value, (int, float)) or (whole and type(value) is not int) \
            or not low <= value <= high:
        raise ValueError("%s: use um valor de %s a %s" % (label, low, high))
    return value


def validate(changes, current, max_power=30):
    """Valida e devolve só o que muda de fato em relação ao que o rádio tem."""
    if not isinstance(changes, dict) or not changes:
        raise ValueError("Nenhuma alteração enviada")
    unknown = set(changes) - set(current) - {"ble_pin"}
    if unknown:
        raise ValueError("Este rádio não tem o ajuste " + ", ".join(sorted(map(str, unknown))))
    limits = {"latitude": (-90, 90, "Latitude", False), "longitude": (-180, 180, "Longitude", False),
              "radio_freq": (150, 2500, "Frequência (MHz)", False), "radio_sf": (5, 12, "Fator de espalhamento (SF)", True),
              "radio_cr": (5, 8, "Taxa de código (CR)", True), "tx_power": (-9, max_power, "Potência (dBm)", True),
              "adv_loc_policy": (0, 1, "Posição nos anúncios", True), "multi_acks": (0, 1, "Confirmações repetidas", True),
              "path_hash_mode": (0, 2, "Tamanho do prefixo de caminho", True)}
    clean = {}
    for key, value in changes.items():
        if key == "name":
            value = str(value or "").strip()
            if not 1 <= len(value.encode("utf-8")) <= 31:
                raise ValueError("Nome do rádio: de 1 a 31 bytes")
        elif key == "auto_add":
            if type(value) is not bool:
                raise ValueError("Adição automática deve ser sim ou não")
        elif key == "radio_bw":
            if value not in BANDWIDTHS:
                raise ValueError("Largura de banda não suportada")
        elif key == "ble_pin":
            if not isinstance(value, str) or not value.isdigit() or not (value == "0" or len(value) == 6 and value[0] != "0"):
                raise ValueError("PIN do Bluetooth: 6 dígitos sem começar por zero, ou 0 para o PIN mostrado na tela")
        elif key.startswith("telemetry_mode_"):
            if type(value) is not int or value not in TELEMETRY_MODES:
                raise ValueError("Permissão de telemetria inválida")
        else:
            low, high, label, whole = limits[key]
            value = _number(value, low, high, label, whole)
        if key == "ble_pin" or not _same(key, value, current.get(key)):
            clean[key] = value
    if not clean:
        raise ValueError("Nenhuma alteração detectada")
    return clean


def _same(key, wanted, found):
    if isinstance(wanted, float) or isinstance(found, float):
        try:
            return abs(float(wanted) - float(found)) < (0.0006 if key.startswith("radio_") else 0.000002)
        except (TypeError, ValueError):
            return False
    return wanted == found


def _steps(clean, current):
    """Agrupa os campos nos comandos que o firmware oferece."""
    merged = {**current, **clean}
    groups = {"name": ("name",), "coords": ("latitude", "longitude"), "other": ("auto_add", *OTHER),
              "path_hash_mode": ("path_hash_mode",), "ble_pin": ("ble_pin",), "tx_power": ("tx_power",),
              "radio": ("radio_freq", "radio_bw", "radio_sf", "radio_cr")}
    for kind in ORDER:
        fields = [f for f in groups[kind] if f in clean]
        if not fields:
            continue
        if kind == "coords":
            args = (merged["latitude"], merged["longitude"])
        elif kind == "radio":
            # A biblioteca corta para kHz inteiros; a folga evita perder 1 kHz no arredondamento.
            args = (merged["radio_freq"] + 1e-6, merged["radio_bw"] + 1e-6, merged["radio_sf"], merged["radio_cr"])
        elif kind == "other":
            args = ({"manual_add_contacts": not merged["auto_add"], **{k: merged.get(k, 0) for k in OTHER}},)
        else:
            args = (merged[kind],)
        yield kind, fields, args


def apply(iface, changes):
    """Grava os ajustes e confere. Uma recusa interrompe o restante e fica indicada no resultado."""
    iface.reread()
    before = read(iface)
    clean = validate(changes, before["values"], before["max_tx_power"])
    result, refused = [], False
    for kind, fields, args in _steps(clean, before["values"]):
        state = "skipped"
        if not refused:
            try:
                iface.apply_setting(kind, *args)
                state = "written"
            except RuntimeError:
                state, refused = "refused", True
        result += [{"field": f, "state": state} for f in fields]
    checked = True
    try:
        iface.reread()
    except RuntimeError:
        checked = False
    now = read(iface)
    for row in result:
        if row["state"] == "written" and checked and row["field"] not in NOT_READ_BACK:
            row["state"] = "confirmed" if _same(row["field"], clean[row["field"]], now["values"].get(row["field"])) else "different"
    return {**now, "results": result, "checked": checked,
            "ok": all(r["state"] in ("confirmed", "written") for r in result) and checked}
