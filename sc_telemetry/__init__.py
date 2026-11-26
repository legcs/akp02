"""Client de la télémétrie officielle de Star Citizen (service gRPC sc.game.telemetry.v1.GameTelemetryService).

Le jeu (4.10.201 et suivantes) peut héberger des services gRPC sur 127.0.0.1:2942 (réglage grpc.client.server.*).
TelemetryStream renvoie en continu des TelemetryStreamResponse, environ 20 par seconde : vaisseau, armes,
événements, personnage, retour de force, tourelle.

Les définitions ne sont pas livrées avec ce projet : ce sont des descripteurs protobuf intégrés à StarCitizen.exe.
Au premier usage, elles sont extraites du jeu installé (extract_proto.py), puis gardées dans le cache
(cache\\sc_telemetry), et extraites de nouveau quand le jeu est mis à jour.
"""
from __future__ import annotations

import json
import os
import string
from pathlib import Path

DEFAULT_ADDRESS = "127.0.0.1:2942"
METHOD = "/sc.game.telemetry.v1.GameTelemetryService/TelemetryStream"
FILES = ("sc/game/telemetry/v1/types.proto", "sc/game/telemetry/v1/api.proto")

_pool = None


class Unavailable(RuntimeError):
    """Star Citizen introuvable : impossible d'obtenir les définitions de la télémétrie."""


def find_game_exe() -> Path | None:
    """StarCitizen.exe : variable SC_EXE, sinon les emplacements habituels sur chaque lecteur (LIVE puis PTU)."""
    env = os.environ.get("SC_EXE")
    if env and Path(env).is_file():
        return Path(env)
    try:  # le jeu en cours d'exécution donne son propre chemin
        import psutil

        for p in psutil.process_iter(["name", "exe"]):
            if (p.info.get("name") or "").lower() == "starcitizen.exe" and p.info.get("exe"):
                return Path(p.info["exe"])
    except Exception:
        pass
    rel = [Path("Program Files/Roberts Space Industries/StarCitizen"), Path("Roberts Space Industries/StarCitizen"),
           Path("StarCitizen"), Path("Games/Roberts Space Industries/StarCitizen"), Path("Jeux/Roberts Space Industries/StarCitizen")]
    for drive in (f"{d}:/" for d in string.ascii_uppercase):
        if not os.path.exists(drive):
            continue
        for r in rel:
            for branch in ("LIVE", "PTU"):
                p = Path(drive) / r / branch / "Bin64" / "StarCitizen.exe"
                if p.is_file():
                    return p
    return None


def _descriptor_blobs() -> list[bytes]:
    here = Path(__file__).resolve().parent
    local = [here / "types.pb", here / "api.pb"]  # copies locales éventuelles (développement)
    if all(p.exists() for p in local):
        return [p.read_bytes() for p in local]
    import paths

    exe = find_game_exe()
    cache = paths.CACHE / "sc_telemetry"
    stamp = cache / "source.json"
    cached = [cache / "types.pb", cache / "api.pb"]
    if exe is not None:
        st = exe.stat()
        key = {"exe": str(exe), "size": st.st_size, "mtime": int(st.st_mtime)}
        try:
            if all(p.exists() for p in cached) and json.loads(stamp.read_text(encoding="utf-8")) == key:
                return [p.read_bytes() for p in cached]
        except (OSError, ValueError):
            pass
        from .extract_proto import extract

        found = extract(str(exe), "telemetry")
        if all(f in found for f in FILES):
            cache.mkdir(parents=True, exist_ok=True)
            for f, p in zip(FILES, cached):
                p.write_bytes(found[f])
            stamp.write_text(json.dumps(key), encoding="utf-8")
            return [found[f] for f in FILES]
    if all(p.exists() for p in cached):  # jeu déplacé ou désinstallé : dernière extraction connue
        return [p.read_bytes() for p in cached]
    raise Unavailable("Star Citizen introuvable : définitions de la télémétrie indisponibles")


def _get_pool():
    global _pool
    if _pool is None:
        from google.protobuf import descriptor_pb2, descriptor_pool

        pool = descriptor_pool.DescriptorPool()
        for blob in _descriptor_blobs():
            fd = descriptor_pb2.FileDescriptorProto()
            fd.ParseFromString(blob)
            pool.Add(fd)
        _pool = pool
    return _pool


def message(name: str):
    """Classe de message : message("TelemetryStreamResponse")."""
    from google.protobuf import message_factory

    return message_factory.GetMessageClass(_get_pool().FindMessageTypeByName(f"sc.game.telemetry.v1.{name}"))


def __getattr__(name: str):  # sc_telemetry.Request / sc_telemetry.Response, chargées à la demande
    if name == "Request":
        return message("TelemetryStreamRequest")
    if name == "Response":
        return message("TelemetryStreamResponse")
    raise AttributeError(name)


def enum_name(msg, field: str) -> str:
    """Nom court d'une valeur d'énumération : VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED -> DEPLOYED."""
    fd = msg.DESCRIPTOR.fields_by_name[field]
    v = fd.enum_type.values_by_number.get(getattr(msg, field))
    if v is None:
        return ""
    prefix = "_".join(w for w in fd.enum_type.values[0].name.split("_") if w != "UNSPECIFIED") + "_"
    return v.name[len(prefix):] if v.name.startswith(prefix) else v.name


def stream(address: str = DEFAULT_ADDRESS, timeout: float | None = None):
    """Itère sur les réponses du jeu ; lève grpc.RpcError si le jeu ne répond pas."""
    import grpc

    req, resp = message("TelemetryStreamRequest"), message("TelemetryStreamResponse")
    channel = grpc.insecure_channel(address, options=[("grpc.max_receive_message_length", 16 << 20)])
    call = channel.unary_stream(METHOD, request_serializer=req.SerializeToString, response_deserializer=resp.FromString)
    try:
        yield from call(req(), timeout=timeout, wait_for_ready=False)
    finally:
        channel.close()
