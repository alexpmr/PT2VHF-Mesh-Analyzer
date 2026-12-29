"""Administração de repetidores e room servers MeshCore pela malha, com campos em vez de comandos.

Usa os comandos de texto do firmware (https://docs.meshcore.io/cli_commands/). É preciso ter entrado
com a senha de administrador. Cada campo custa uma ida e volta pela malha, então a tela lê aos poucos.
"""
from __future__ import annotations

import re
import time

REPEATER, ROOM = 2, 3


def _field(name, label, group, kind="int", low=None, high=None, options=None, only=None, note="", reboot=False):
    return {"name": name, "label": label, "group": group, "type": kind, "min": low, "max": high,
            "options": options, "only": only, "note": note, "reboot": reboot}


FIELDS = [
    _field("name", "Nome", "Identificação", "text", 1, 31),
    _field("lat", "Latitude", "Identificação", "float", -90, 90),
    _field("lon", "Longitude", "Identificação", "float", -180, 180),
    _field("owner.info", "Dados do responsável", "Identificação", "text", 0, 119),
    _field("radio", "Frequência, banda, SF e CR", "Rádio", "radio", reboot=True,
           note="MHz,kHz,SF,CR. Vale depois de reiniciar; um valor errado tira o nó da rede."),
    _field("tx", "Potência (dBm)", "Rádio", "int", 1, 30),
    _field("dutycycle", "Tempo máximo no ar (%)", "Rádio", "float", 1, 100),
    _field("rxdelay", "Atraso de recepção", "Rádio", "float", 0, 20),
    _field("txdelay", "Atraso de retransmissão", "Rádio", "float", 0, 2),
    _field("direct.txdelay", "Atraso de retransmissão direta", "Rádio", "float", 0, 2),
    _field("cad", "Ouvir antes de transmitir (CAD)", "Rádio", "switch"),
    _field("agc.reset.interval", "Reinício do ganho automático (s)", "Rádio", "int", 0, 1000),
    _field("repeat", "Retransmitir pacotes", "Encaminhamento", "switch"),
    _field("flood.max", "Saltos máximos por inundação", "Encaminhamento", "int", 0, 64),
    _field("path.hash.mode", "Tamanho do prefixo de caminho", "Encaminhamento", "choice",
           options=[["0", "1 byte"], ["1", "2 bytes"], ["2", "3 bytes"]]),
    _field("loop.detect", "Detecção de laços", "Encaminhamento", "choice",
           options=[["off", "Desligada"], ["minimal", "Mínima"], ["moderate", "Moderada"], ["strict", "Rigorosa"]]),
    _field("multi.acks", "Confirmações repetidas", "Encaminhamento", "choice", options=[["0", "Desligadas"], ["1", "Ligadas"]]),
    _field("advert.interval", "Anúncio aos vizinhos (min)", "Anúncios", "int", 60, 240, note="0 desliga."),
    _field("flood.advert.interval", "Anúncio para toda a rede (h)", "Anúncios", "int", 3, 168, note="0 desliga."),
    _field("guest.password", "Senha de convidado", "Acesso", "text", 0, 15),
    _field("allow.read.only", "Leitura sem senha", "Acesso", "switch", only=ROOM),
]
BY_NAME = {f["name"]: f for f in FIELDS}
ZERO_IS_OFF = {"advert.interval", "flood.advert.interval"}
ACTIONS = ("advert", "clock", "clock sync", "ver", "clear stats", "reboot")
_RADIO_RE = re.compile(r"\d{3,4}(?:\.\d+)?,\d{1,3}(?:\.\d+)?,\d{1,2},\d")


def fields_for(contact_type):
    return [f for f in FIELDS if f["only"] in (None, contact_type)]


def _target(iface, num):
    contact = iface.contact(num)
    kind = int(contact.get("type") or 0)
    if kind not in (REPEATER, ROOM):
        raise ValueError("Só repetidores e room servers têm administração remota")
    return kind


def _known(iface, num, name):
    field = BY_NAME.get(name)
    if field is None or field["only"] not in (None, _target(iface, num)):
        raise ValueError("Ajuste desconhecido: " + str(name))
    return field


def read_field(iface, num, name):
    """``{"supported", "value"}``; um firmware antigo pode não ter o ajuste."""
    _known(iface, num, name)
    reply = iface.admin_command(num, "get " + name).strip()
    if not reply.startswith(">"):
        return {"name": name, "supported": False, "reply": reply[:120]}
    value = reply[1:].strip()
    # O firmware guarda as quebras de linha desse campo como "|".
    return {"name": name, "supported": True, "value": value.replace("|", "\n") if name == "owner.info" else value}


def clean_value(field, value):
    kind, label = field["type"], field["label"]
    if kind == "switch":
        if value not in ("on", "off"):
            raise ValueError(label + ": ligado ou desligado")
        return value
    if kind == "choice":
        if value not in [o[0] for o in field["options"]]:
            raise ValueError(label + ": opção inválida")
        return value
    text = str(value if value is not None else "").strip()
    if kind == "text":
        text = text.replace("\r", "").replace("\n", "|") if field["name"] == "owner.info" else text
        if not field["min"] <= len(text.encode("utf-8")) <= field["max"] or any(ord(c) < 32 for c in text):
            raise ValueError("%s: de %d a %d bytes" % (label, field["min"], field["max"]))
        return text
    if kind == "radio":
        text = text.replace(" ", "")
        if not _RADIO_RE.fullmatch(text):
            raise ValueError("Rádio: use frequência,banda,SF,CR, por exemplo 915.8,250,10,5")
        freq, bw, sf, cr = text.split(",")
        if not (150 <= float(freq) <= 2500 and 7 <= float(bw) <= 500 and 5 <= int(sf) <= 12 and 5 <= int(cr) <= 8):
            raise ValueError("Rádio: valores fora do permitido")
        return text
    try:
        number = int(text) if kind == "int" else float(text.replace(",", "."))
    except ValueError:
        raise ValueError(label + ": informe um número") from None
    if not (number == 0 and field["name"] in ZERO_IS_OFF) and not field["min"] <= number <= field["max"]:
        raise ValueError("%s: de %s a %s" % (label, field["min"], field["max"]))
    return str(number) if kind == "int" else text.replace(",", ".")


def _matches(field, wanted, found):
    if field["type"] in ("int", "float", "radio"):
        try:
            a, b = ([float(x) for x in str(v).rstrip("%").split(",")] for v in (wanted, found))
            return len(a) == len(b) and all(abs(x - y) < 0.0051 for x, y in zip(a, b))
        except ValueError:
            return False
    return wanted == found


def write_field(iface, num, name, value):
    """Grava e lê de volta: só diz que gravou o que o nó devolveu."""
    field = _known(iface, num, name)
    value = clean_value(field, value)
    reply = iface.admin_command(num, "set %s %s" % (name, value)).strip()
    if not reply.upper().startswith("OK"):
        raise ValueError("O nó recusou: " + (reply[:120] or "sem detalhe"))
    current = read_field(iface, num, name)
    raw = str(current.get("value", "")).replace("\n", "|") if name == "owner.info" else current.get("value")
    return {**current, "confirmed": bool(current["supported"]) and _matches(field, value, raw), "reboot": field["reboot"]}


def set_admin_password(iface, num, password):
    _target(iface, num)
    password = str(password or "")
    if not 1 <= len(password.encode("utf-8")) <= 15 or any(ord(c) < 33 for c in password):
        raise ValueError("Senha de administrador: de 1 a 15 caracteres, sem espaços")
    reply = iface.admin_command(num, "password " + password).strip()
    # O nó repete a senha na resposta; ela não volta para a tela nem para o registro.
    if not reply.lower().startswith("password now"):
        raise ValueError("O nó não confirmou a senha nova; a anterior pode continuar valendo")
    return {"ok": True}


def action(iface, num, name):
    if name not in ACTIONS:
        raise ValueError("Ação desconhecida")
    _target(iface, num)
    if name == "reboot":
        iface.send_command(num, "reboot")
        return {"reply": ""}
    if name == "clock sync":
        # O horário deste computador vai escrito no comando.
        return {"reply": iface.admin_command(num, "time %d" % int(time.time()))[:160]}
    return {"reply": iface.admin_command(num, name)[:160]}
