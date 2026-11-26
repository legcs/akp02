"""Extrait les descripteurs protobuf intégrés à StarCitizen.exe.

Le code C++ généré par protoc embarque chaque FileDescriptorProto sérialisé ; il commence par le champ 1 (nom).
On lit les champs un par un tant qu'ils ont un numéro valable pour FileDescriptorProto, puis on décode le bloc.

En ligne de commande, affiche les définitions trouvées :
    python -I extract_proto.py "<StarCitizen>\\LIVE\\Bin64\\StarCitizen.exe" telemetry
"""
from __future__ import annotations

import re
import sys

from google.protobuf import descriptor_pb2


def _varint(buf, i):
    shift = val = 0
    while True:
        b = buf[i]
        i += 1
        val |= (b & 0x7F) << shift
        if not b & 0x80:
            return val, i
        shift += 7


def _block_end(buf, start):
    i = start
    while i < len(buf):
        try:
            tag, j = _varint(buf, i)
        except IndexError:
            return i
        field, wt = tag >> 3, tag & 7
        if not 1 <= field <= 14 or wt not in (0, 2):
            return i
        if wt == 0:
            _, j = _varint(buf, j)
        else:
            ln, j = _varint(buf, j)
            if ln > 1 << 20 or j + ln > len(buf):
                return i
            j += ln
        i = j
    return i


def extract(exe: str, motif: str) -> dict[str, bytes]:
    """{nom du .proto : FileDescriptorProto sérialisé} pour les fichiers dont le nom contient motif."""
    data = open(exe, "rb").read()
    found: dict[str, bytes] = {}
    for m in re.finditer(rb"\x0a([\x05-\x7f])([a-z0-9_/]+\.proto)", data):
        name = m.group(2)
        if motif.encode() not in name or len(name) != m.group(1)[0] or name.decode() in found:
            continue
        blob = data[m.start():_block_end(data, m.start())]
        fd = descriptor_pb2.FileDescriptorProto()
        try:
            fd.ParseFromString(blob)
        except Exception:
            continue
        if fd.message_type or fd.service or fd.enum_type:
            found[name.decode()] = blob
    return found


def describe(blob: bytes) -> str:
    """Texte lisible d'un descripteur, façon .proto."""
    fd = descriptor_pb2.FileDescriptorProto()
    fd.ParseFromString(blob)
    types = {v: k[5:].lower() for k, v in descriptor_pb2.FieldDescriptorProto.Type.items()}
    out = [f"// ===== {fd.name} (package {fd.package}) ; dépendances : {list(fd.dependency)}"]
    for s in fd.service:
        out.append(f"service {s.name} {{")
        for meth in s.method:
            cs = "stream " if meth.client_streaming else ""
            ss = "stream " if meth.server_streaming else ""
            out.append(f"  rpc {meth.name}({cs}{meth.input_type}) returns ({ss}{meth.output_type});")
        out.append("}")

    def dump(msg, ind=""):
        out.append(f"{ind}message {msg.name} {{")
        for e in msg.enum_type:
            out.append(f"{ind}  enum {e.name} {{ " + "; ".join(f"{v.name}={v.number}" for v in e.value) + " }")
        for n in msg.nested_type:
            dump(n, ind + "  ")
        for f in msg.field:
            lab = "repeated " if f.label == 3 else ""
            t = f.type_name or types[f.type]
            oneof = f" [oneof {msg.oneof_decl[f.oneof_index].name}]" if f.HasField("oneof_index") else ""
            out.append(f"{ind}  {lab}{t} {f.name} = {f.number};{oneof}")
        out.append(f"{ind}}}")
    for e in fd.enum_type:
        out.append(f"enum {e.name} {{ " + "; ".join(f"{v.name}={v.number}" for v in e.value) + " }")
    for msg in fd.message_type:
        dump(msg)
    return "\n".join(out)


if __name__ == "__main__":
    for name, blob in extract(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "telemetry").items():
        print(describe(blob))
