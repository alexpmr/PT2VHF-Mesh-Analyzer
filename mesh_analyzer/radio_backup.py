"""#227: backups da configuração do rádio feitos pela Atualização de firmware.

O arquivo ``firmware/backups/radio-<conexão>-<AAAAMMDD-HHMMSS>.json`` é gravado
antes de cada gravação de firmware (#223). Este módulo lista, resume, compara e
restaura esses arquivos.

Regras de segurança:

* o backup só é aplicado no mesmo protocolo; nó ou modelo diferentes exigem
  aceite explícito, e as chaves do nó (grupo ``security``) nunca vão para outro
  rádio;
* campos ou valores que o firmware atual não conhece são pulados e informados;
* nada que é segredo (PSK, senha Wi-Fi, chaves) sai daqui para a interface ou
  para o log: canais aparecem só como "canal com chave";
* no Meshtastic a escrita vai em transação quando a biblioteca oferece
  (``beginSettingsTransaction``/``commitSettingsTransaction``).

Formato 2 (desde #227): campos com valor padrão gravados explicitamente,
``identity`` (nó, modelo, firmware) e, no MeshCore, a chave de cada canal.
Backups da v0.6.64 (formato 1) continuam aceitos: neles um campo ausente quer
dizer "valor padrão".
"""
from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path

FORMAT = 2
FILE_RE = re.compile(r"^radio-([0-9]{1,9})-([0-9]{8}-[0-9]{6})\.json$")
MAX_BYTES = 4 * 1024 * 1024
OTHER_RADIO = ("O backup é de outro rádio. Aplicar copia canais, região, papel e nome para este aparelho; "
               "as chaves do nó não são copiadas.")
# Grupos que ``meshtastic.Node.writeConfig`` sabe gravar (os outros encerram o processo na biblioteca).
WRITABLE = {"device", "position", "power", "network", "display", "lora", "bluetooth", "security",
            "mqtt", "serial", "external_notification", "store_forward", "range_test", "telemetry",
            "canned_message", "audio", "remote_hardware", "neighbor_info", "detection_sensor",
            "ambient_lighting", "paxcounter", "traffic_management"}
MC_OTHER = ("manual_add_contacts", "telemetry_mode_base", "telemetry_mode_loc", "telemetry_mode_env",
            "adv_loc_policy", "multi_acks")


# --- arquivos -------------------------------------------------------------------------------
def folder(profile) -> Path:
    path = Path(profile) / "firmware" / "backups"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def path_for(profile, name) -> Path:
    name = str(name or "")
    if not FILE_RE.match(name):
        raise ValueError("Arquivo de backup inválido")
    path = folder(profile) / name
    if path.parent.resolve() != folder(profile).resolve():
        raise ValueError("Arquivo de backup inválido")
    return path


def write_backup(profile, source_id, data, stamp) -> str:
    from . import firmware_io as fio
    path = path_for(profile, "radio-" + str(int(source_id)) + "-" + stamp + ".json")
    out = fio.write_json(path, data)
    try:
        os.chmod(out, 0o600)
    except OSError:
        pass
    return out


def load(profile, name):
    path = path_for(profile, name)
    if not path.is_file():
        raise ValueError("Backup não encontrado")
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("Arquivo de backup grande demais")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ValueError("Arquivo de backup ilegível") from None
    if not isinstance(data, dict) or data.get("protocol") not in ("meshtastic", "meshcore"):
        raise ValueError("Arquivo não é um backup de rádio do Mesh Analyzer")
    return data, raw


def listing(profile):
    out = []
    for path in sorted(folder(profile).glob("radio-*.json"), key=lambda p: p.name, reverse=True):
        match = FILE_RE.match(path.name)
        if not match:
            continue
        item = {"file": path.name, "source_id": int(match.group(1)), "size": path.stat().st_size}
        try:
            data, _raw = load(profile, path.name)
            ident = backup_identity(data)
            item.update(created=data.get("created"), protocol=data.get("protocol"), radio=ident["name"],
                        node=node_label(ident["node_num"]), model=ident["model"], firmware=ident["firmware"])
        except ValueError as exc:
            item["error"] = str(exc)
        out.append(item)
    out.sort(key=lambda i: (str(i.get("created") or ""), i["file"]), reverse=True)
    return out


# --- identidade -------------------------------------------------------------------------------
def node_label(num):
    return "!%08x" % num if isinstance(num, int) else None


def _num_from_hex(text):
    try:
        num = int(str(text).lstrip("!")[:8], 16)
    except (TypeError, ValueError):
        return None
    return num or None


def _clean(text):
    text = str(text or "").strip()
    return text or None


def radio_identity(iface):
    if getattr(iface, "is_meshcore", False):
        info = dict(getattr(iface, "self_info", {}) or {})
        dev = dict(getattr(iface, "device_info", {}) or {})
        return {"protocol": "meshcore", "node_num": _num_from_hex(info.get("public_key")),
                "model": _clean(dev.get("model")), "firmware": _clean(dev.get("ver")), "name": _clean(info.get("name"))}
    node = getattr(iface, "localNode", None)
    num = getattr(node, "nodeNum", None)
    if not isinstance(num, int):
        my = getattr(iface, "myInfo", None)
        num = my.get("my_node_num") if isinstance(my, dict) else getattr(my, "my_node_num", None)
    meta = getattr(iface, "metadata", None)
    model = None
    hw = getattr(meta, "hw_model", None)
    if isinstance(hw, int) and hw > 0:
        try:
            from meshtastic.protobuf import mesh_pb2
            model = mesh_pb2.HardwareModel.Name(hw)
        except Exception:
            model = str(hw)
    nodes = getattr(iface, "nodesByNum", {}) or {}
    user = (nodes.get(num) or {}).get("user") or {} if isinstance(nodes, dict) else {}
    if not model and user.get("hwModel") not in (None, "", "UNSET"):
        model = str(user.get("hwModel"))
    return {"protocol": "meshtastic", "node_num": num if isinstance(num, int) else None, "model": model,
            "firmware": _clean(getattr(meta, "firmware_version", None)), "name": _clean(user.get("longName"))}


def backup_identity(data):
    ident = dict(data.get("identity") or {})
    if data.get("protocol") == "meshcore":
        info = data.get("self_info") or {}
        dev = data.get("device_info") or {}
        ident.setdefault("node_num", _num_from_hex(info.get("public_key")))
        ident.setdefault("model", _clean(dev.get("model")))
        ident.setdefault("firmware", _clean(dev.get("ver")))
        ident.setdefault("name", _clean(info.get("name")))
    else:
        owner = data.get("owner") or {}
        meta = data.get("metadata") or {}
        ident.setdefault("node_num", _num_from_hex(owner.get("id")) if owner.get("id") else None)
        model = meta.get("hwModel") or owner.get("hwModel")
        ident.setdefault("model", _clean(model) if model != "UNSET" else None)
        ident.setdefault("firmware", _clean(meta.get("firmwareVersion")))
        ident.setdefault("name", _clean(owner.get("longName")))
    ident["protocol"] = data.get("protocol")
    if not isinstance(ident.get("node_num"), int):
        ident["node_num"] = None
    return ident


def compare(backup, current):
    """Motivos pelos quais o backup pode não ser deste rádio (lista vazia = mesmo rádio)."""
    if backup["protocol"] != current["protocol"]:
        raise ValueError("O backup é de um rádio " + _proto(backup["protocol"]) + " e o rádio conectado é "
                         + _proto(current["protocol"]) + "; a restauração não é possível")
    reasons = []
    if backup["node_num"] is None:
        reasons.append("não foi possível confirmar o nó do backup")
    elif current["node_num"] is not None and backup["node_num"] != current["node_num"]:
        reasons.append("nó diferente: backup " + node_label(backup["node_num"]) + ", rádio conectado "
                       + node_label(current["node_num"]))
    if backup["model"] and current["model"] and backup["model"] != current["model"]:
        reasons.append("modelo diferente: backup " + backup["model"] + ", rádio conectado " + current["model"])
    return reasons


def _proto(p):
    return "MeshCore" if p == "meshcore" else "Meshtastic"


# --- resumo sem segredos -----------------------------------------------------------------------
def _key_label(psk_b64):
    try:
        raw = base64.b64decode(str(psk_b64 or ""), validate=False)
    except Exception:
        return "canal com chave"
    if not raw:
        return "sem chave"
    return "chave padrão" if len(raw) == 1 else "canal com chave"


def summary(data):
    ident = backup_identity(data)
    out = {"protocol": data.get("protocol"), "created": data.get("created"), "node": node_label(ident["node_num"]),
           "model": ident["model"], "firmware": ident["firmware"], "radio": ident["name"], "channels": []}
    if data.get("protocol") == "meshcore":
        info = data.get("self_info") or {}
        out["owner"] = _clean(info.get("name"))
        if all(info.get(k) is not None for k in ("radio_freq", "radio_bw", "radio_sf", "radio_cr")):
            out["lora"] = "%s MHz · BW %s kHz · SF%s · CR%s" % (info["radio_freq"], info["radio_bw"],
                                                              info["radio_sf"], info["radio_cr"])
        if info.get("tx_power") is not None:
            out["tx_power"] = info.get("tx_power")
        for ch in data.get("channels") or []:
            name = str(ch.get("name") or "")
            if not name or ch.get("empty"):
                continue
            key = ("canal com chave" if ch.get("secret") else
                   "chave pelo nome (#canal)" if name.startswith("#") else "chave não está no backup")
            out["channels"].append({"index": int(ch.get("index") or 0), "name": name, "key": key})
        return out
    cfg = data.get("localConfig") or {}
    lora, device = cfg.get("lora") or {}, cfg.get("device") or {}
    owner = data.get("owner") or {}
    if owner.get("longName"):
        out["owner"] = owner["longName"] + (" (" + owner["shortName"] + ")" if owner.get("shortName") else "")
    out["region"] = lora.get("region") or "UNSET"
    out["modem_preset"] = lora.get("modemPreset") or "LONG_FAST"
    out["role"] = device.get("role") or "CLIENT"
    out["modules"] = sorted(k for k, v in (data.get("moduleConfig") or {}).items() if isinstance(v, dict) and v.get("enabled"))
    for pos, ch in enumerate(data.get("channels") or []):
        role = ch.get("role") or "DISABLED"
        if role == "DISABLED":
            continue
        settings = ch.get("settings") or {}
        out["channels"].append({"index": int(ch.get("index", pos) or 0), "role": role,
                                "name": settings.get("name") or ("(padrão do preset)" if role == "PRIMARY" else ""),
                                "key": _key_label(settings.get("psk"))})
    return out


# --- Meshtastic --------------------------------------------------------------------------------
def _fields(descriptor):
    out = {}
    for f in descriptor.fields:
        out[f.json_name] = f
        out[f.name] = f
    return out


def _parse_one(cls, key, value):
    from google.protobuf.json_format import ParseDict
    try:
        ParseDict({key: value}, cls())
        return True
    except Exception:
        return False


def meshtastic_plan(iface, data, same_radio):
    """Calcula, sem gravar nada, o que muda no rádio. Devolve grupos, canais e dono."""
    from google.protobuf.json_format import ParseDict
    node = getattr(iface, "localNode", None)
    if node is None or getattr(node, "localConfig", None) is None:
        raise ValueError("Configuração do rádio ainda não sincronizada; aguarde o rádio reconectar")
    legacy = int(data.get("format") or 1) < 2
    plan = {"groups": [], "channels": [], "owner": None, "skipped": [], "unchanged": [], "legacy": legacy}
    skip = lambda item, reason: plan["skipped"].append({"item": item, "reason": reason})
    for key in ("localConfig", "moduleConfig"):
        source = data.get(key)
        target = getattr(node, key, None)
        if not isinstance(source, dict):
            continue
        if target is None:
            skip(key, "o rádio ainda não enviou esta parte da configuração")
            continue
        groups = _fields(target.DESCRIPTOR)
        for gkey, gval in source.items():
            field = groups.get(gkey)
            item = key + "." + gkey
            if field is not None and field.type != field.TYPE_MESSAGE:
                continue  # "version" e afins: informativo
            if field is None:
                skip(item, "não existe nesta versão do firmware")
                continue
            if not isinstance(gval, dict):
                skip(item, "formato inválido no arquivo")
                continue
            if field.name not in WRITABLE:
                skip(item, "esta versão da biblioteca Meshtastic não grava este grupo")
                continue
            if field.name == "security" and not same_radio:
                skip(item, "as chaves do nó não são copiadas para outro rádio")
                continue
            current = getattr(target, field.name)
            cls = type(current)
            new = cls()
            if not legacy:
                new.CopyFrom(current)
            subfields = _fields(cls.DESCRIPTOR)
            accepted = {}
            for k, v in gval.items():
                sub = subfields.get(k)
                if sub is None:
                    skip(item + "." + k, "não existe nesta versão do firmware")
                elif not _parse_one(cls, k, v):
                    skip(item + "." + k, "valor incompatível com esta versão do firmware")
                else:
                    accepted[k] = v
                    new.ClearField(sub.name)
            ParseDict(accepted, new)
            if new.SerializeToString(deterministic=True) == current.SerializeToString(deterministic=True):
                plan["unchanged"].append(item)
            else:
                plan["groups"].append((key, field.name, new))
    channels = getattr(node, "channels", None) or []
    if data.get("channels") and channels:
        from meshtastic.protobuf import channel_pb2
        for pos, ch in enumerate(data.get("channels") or []):
            if not isinstance(ch, dict):
                continue
            index = int(ch.get("index", pos) or 0)
            label = "canal " + str(index)
            if index >= len(channels):
                skip(label, "este rádio tem só " + str(len(channels)) + " canais")
                continue
            new = channel_pb2.Channel()
            try:
                ParseDict(ch, new)
            except Exception:
                try:
                    new = channel_pb2.Channel()
                    ParseDict(ch, new, ignore_unknown_fields=True)
                    skip(label + " (campos novos)", "não existem nesta versão do firmware")
                except Exception:
                    skip(label, "formato incompatível com esta versão do firmware")
                    continue
            new.index = index
            if new.SerializeToString(deterministic=True) == channels[index].SerializeToString(deterministic=True):
                plan["unchanged"].append(label)
            else:
                plan["channels"].append((index, new))
    elif data.get("channels"):
        skip("canais", "o rádio ainda não enviou a lista de canais")
    owner = data.get("owner") or {}
    if owner.get("longName") or owner.get("shortName"):
        num = getattr(node, "nodeNum", None)
        nodes = getattr(iface, "nodesByNum", {}) or {}
        cur = (nodes.get(num) or {}).get("user") or {} if isinstance(nodes, dict) else {}
        want = (str(owner.get("longName") or "")[:39], str(owner.get("shortName") or "")[:4], bool(owner.get("isLicensed")))
        if (cur.get("longName"), cur.get("shortName"), bool(cur.get("isLicensed"))) == want:
            plan["unchanged"].append("nome")
        else:
            plan["owner"] = want
    return plan


def plan_items(plan, protocol):
    if protocol == "meshcore":
        return [s["item"] for s in plan["steps"]]
    items = []
    if plan.get("owner"):
        items.append("nome")
    items += ["canal " + str(i) for i, _c in plan["channels"]]
    items += [k + "." + n for k, n, _m in plan["groups"]]
    return items


def apply_meshtastic(iface, plan):
    node = iface.localNode
    begin = getattr(node, "beginSettingsTransaction", None)
    commit = getattr(node, "commitSettingsTransaction", None)
    transaction = callable(begin) and callable(commit)
    steps = []

    def run(item, fn):
        try:
            fn()
            steps.append({"item": item, "state": "write_requested"})
            return True
        except Exception as exc:  # o texto da exceção pode citar valores: só o tipo sai daqui
            steps.append({"item": item, "state": "error", "error": type(exc).__name__})
            return False

    if transaction and not run("abrir transação", begin):
        return transaction, steps, False
    ok = True
    if plan.get("owner"):
        long_name, short_name, licensed = plan["owner"]
        ok = run("nome", lambda: node.setOwner(long_name=long_name, short_name=short_name, is_licensed=licensed))
    for index, new in plan["channels"]:
        if not ok:
            break

        def write_channel(index=index, new=new):
            node.channels[index].CopyFrom(new)
            node.writeChannel(index)
        ok = run("canal " + str(index), write_channel)
    for key, name, new in plan["groups"]:
        if not ok:
            break

        def write_group(key=key, name=name, new=new):
            getattr(getattr(node, key), name).CopyFrom(new)
            node.writeConfig(name)
        ok = run(key + "." + name, write_group)
    if transaction and ok:
        ok = run("confirmar transação", commit)
    return transaction, steps, ok


# --- MeshCore ---------------------------------------------------------------------------------
def _mc_channels(iface):
    try:
        return iface.channels(include_secret=True)
    except TypeError:
        return iface.channels()


def meshcore_plan(iface, data, same_radio):
    info = data.get("self_info") or {}
    cur = dict(getattr(iface, "self_info", {}) or {})
    if not cur:
        raise ValueError("O rádio MeshCore ainda não enviou a configuração; aguarde reconectar")
    plan = {"steps": [], "skipped": [], "unchanged": []}
    skip = lambda item, reason: plan["skipped"].append({"item": item, "reason": reason})

    def step(item, kind, args, changed):
        if changed:
            plan["steps"].append({"item": item, "kind": kind, "args": args})
        else:
            plan["unchanged"].append(item)

    name = _clean(info.get("name"))
    if name:
        if len(name.encode("utf-8")) > 31:
            skip("nome", "maior que o permitido pelo firmware")
        else:
            step("nome", "name", [name], name != cur.get("name"))
    lat, lon = info.get("adv_lat"), info.get("adv_lon")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            step("posição", "coords", [lat, lon], (lat, lon) != (cur.get("adv_lat"), cur.get("adv_lon")))
        else:
            skip("posição", "valor incompatível")
    radio = [info.get(k) for k in ("radio_freq", "radio_bw", "radio_sf", "radio_cr")]
    if all(isinstance(v, (int, float)) for v in radio):
        freq, bw, sf, cr = radio
        if 137 <= freq <= 2500 and 7 <= bw <= 500 and 5 <= int(sf) <= 12 and 5 <= int(cr) <= 8:
            args = [freq, bw, int(sf), int(cr)]
            step("rádio LoRa", "radio", args, args != [cur.get(k) for k in ("radio_freq", "radio_bw", "radio_sf", "radio_cr")])
        else:
            skip("rádio LoRa", "valor incompatível com este firmware")
    power = info.get("tx_power")
    if isinstance(power, int):
        top = cur.get("max_tx_power")
        if isinstance(top, int) and top > 0 and power > top:
            skip("potência", "acima do máximo deste rádio (" + str(top) + " dBm)")
        else:
            step("potência", "tx_power", [power], power != cur.get("tx_power"))
    if any(k in info for k in MC_OTHER):
        merged = {k: cur[k] for k in MC_OTHER if k in cur}
        for k in MC_OTHER:
            if k not in info:
                continue
            if k not in cur:
                skip("parâmetros." + k, "não existe nesta versão do firmware")
            else:
                merged[k] = info[k]
        if len(merged) == len(MC_OTHER):
            step("parâmetros", "other", [merged], any(merged[k] != cur.get(k) for k in MC_OTHER))
    current = {int(c.get("index") or 0): c for c in _mc_channels(iface)}
    try:
        limit = int((getattr(iface, "device_info", {}) or {}).get("max_channels") or 0) or len(current)
    except (TypeError, ValueError):
        limit = len(current)
    for ch in data.get("channels") or []:
        cname = str(ch.get("name") or "")
        if not cname or ch.get("empty"):
            continue
        index = int(ch.get("index") or 0)
        item = "canal " + str(index) + " (" + cname + ")"
        if index >= limit:
            skip(item, "este rádio tem só " + str(limit) + " canais")
            continue
        secret = ch.get("secret")
        now = current.get(index) or {}
        if secret:
            try:
                raw = bytes.fromhex(str(secret))
            except ValueError:
                raw = b""
            if len(raw) != 16:
                skip(item, "chave do canal inválida no arquivo")
                continue
            changed = not (now.get("name") == cname and str(now.get("secret") or "") == raw.hex())
            step(item, "channel", [index, cname, raw.hex()], changed)
        elif cname.startswith("#"):
            step(item, "channel", [index, cname, None], now.get("name") != cname)
        elif now.get("name") == cname:
            plan["unchanged"].append(item)
        else:
            skip(item, "a chave deste canal não está no backup (backup antigo); configure o canal à mão")
    return plan


def apply_meshcore(iface, plan):
    steps = []
    ok = True
    for s in plan["steps"]:
        try:
            iface.apply_setting(s["kind"], *s["args"])
            steps.append({"item": s["item"], "state": "write_requested"})
        except Exception as exc:
            steps.append({"item": s["item"], "state": "error", "error": type(exc).__name__})
            ok = False
    return False, steps, ok
