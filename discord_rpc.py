"""Client minimal du RPC local de Discord (tube nommé Windows), pour lire le salon vocal de l'utilisateur.

Trames : op (u32 LE), longueur (u32 LE), JSON. op 0 = poignée de main, 1 = trame, 2 = fermeture, 3/4 = ping/pong.
Autorisation : AUTHORIZE (fenêtre dans Discord) -> code -> échange contre un jeton sur l'API OAuth2
-> AUTHENTICATE. Le jeton est gardé dans config\\discord-token.json et rafraîchi tout seul.

Une seule tâche lit et écrit : sur un tube Windows ouvert en mode synchrone, une écriture attendrait la fin
d'une lecture bloquée, d'où la lecture par PeekNamedPipe.
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from ctypes import wintypes
from pathlib import Path

# Dans le dossier du projet plutôt que %APPDATA% : une application Windows empaquetée (le bureau Claude,
# par exemple) voit son %APPDATA% redirigé ailleurs, et les fichiers ne seraient pas partagés.
import paths  # noqa: E402

CONF_DIR = Path(os.environ.get("AKP02_CONFIG_DIR") or paths.CONFIG)
CONF_FILE = CONF_DIR / "discord.json"
TOKEN_FILE = CONF_DIR / "discord-token.json"
API = "https://discord.com/api/v10"
UA = "akp02-voice-panel (local)"
SCOPES = ["rpc", "rpc.voice.read"]

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.PeekNamedPipe.restype = wintypes.BOOL


class RPCError(Exception):
    pass


class AuthNeeded(RPCError):
    pass


def load_config() -> dict:
    """client_id / client_secret / redirect_uri : variables d'environnement, sinon config\\discord.json."""
    conf = {}
    if CONF_FILE.exists():
        conf = json.loads(CONF_FILE.read_text(encoding="utf-8"))
    for key in ("client_id", "client_secret", "redirect_uri"):
        env = os.environ.get(f"AKP02_DISCORD_{key.upper()}")
        if env:
            conf[key] = env
    conf.setdefault("redirect_uri", "http://localhost")
    if not conf.get("client_id") or not conf.get("client_secret"):
        raise AuthNeeded(f"identifiants de l'application Discord absents : remplir {CONF_FILE}")
    return conf


class DiscordRPC:
    def __init__(self, client_id: str):
        self.client_id = client_id
        self.pipe = None
        self._buf = b""
        self.pending_events: list[dict] = []
        self.user: dict | None = None

    # ---- tube ----------------------------------------------------------------
    def connect(self) -> None:
        last = None
        for i in range(10):
            try:
                self.pipe = open(rf"\\.\pipe\discord-ipc-{i}", "r+b", buffering=0)
                break
            except OSError as e:
                last = e
        else:
            raise RPCError(f"Discord n'est pas lancé ({last})")
        self._send(0, {"v": 1, "client_id": self.client_id})
        ready = self._wait(lambda m: m.get("evt") in ("READY", "ERROR"), 10)
        if ready.get("evt") == "ERROR":
            raise RPCError(f"poignée de main refusée : {ready.get('data')}")
        self.user = ready["data"].get("user")

    def close(self) -> None:
        if self.pipe:
            try:
                self._send(2, {})
            except OSError:
                pass
            self.pipe.close()
            self.pipe = None

    def _send(self, op: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.pipe.write(struct.pack("<II", op, len(data)) + data)

    def _available(self) -> int:
        import msvcrt

        n = wintypes.DWORD(0)
        h = msvcrt.get_osfhandle(self.pipe.fileno())
        if not _k32.PeekNamedPipe(h, None, 0, None, ctypes.byref(n), None):
            raise RPCError("Discord a fermé la connexion")
        return n.value

    def _read_frame(self) -> dict | None:
        """Lit une trame si elle est complète, sans jamais bloquer."""
        n = self._available()
        if n:
            self._buf += self.pipe.read(n)
        if len(self._buf) < 8:
            return None
        op, ln = struct.unpack("<II", self._buf[:8])
        if len(self._buf) < 8 + ln:
            return None
        body, self._buf = self._buf[8:8 + ln], self._buf[8 + ln:]
        msg = json.loads(body) if body else {}
        if op == 3:      # ping -> pong
            self._send(4, msg)
            return None
        if op == 2:
            raise RPCError(f"Discord a fermé la connexion : {msg}")
        return msg

    def _wait(self, pred, timeout: float) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            m = self._read_frame()
            if m is None:
                time.sleep(0.01)
                continue
            if pred(m):
                return m
            if m.get("cmd") == "DISPATCH":
                self.pending_events.append(m)
        raise RPCError("Discord ne répond pas")

    # ---- commandes -------------------------------------------------------------
    def request(self, cmd: str, args: dict | None = None, evt: str | None = None, timeout: float = 10) -> dict:
        nonce = str(uuid.uuid4())
        msg = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            msg["evt"] = evt
        self._send(1, msg)
        r = self._wait(lambda m: m.get("nonce") == nonce, timeout)
        if r.get("evt") == "ERROR":
            raise RPCError(f"{cmd} : {r['data'].get('message')} ({r['data'].get('code')})")
        return r.get("data") or {}

    def subscribe(self, evt: str, args: dict | None = None) -> None:
        self.request("SUBSCRIBE", args, evt)

    def unsubscribe(self, evt: str, args: dict | None = None) -> None:
        try:
            self.request("UNSUBSCRIBE", args, evt)
        except RPCError:
            pass

    def poll_events(self) -> list[dict]:
        """Renvoie les événements arrivés depuis le dernier appel (sans bloquer)."""
        while (m := self._read_frame()) is not None:
            if m.get("cmd") == "DISPATCH":
                self.pending_events.append(m)
        out, self.pending_events = self.pending_events, []
        return out

    # ---- autorisation --------------------------------------------------------------
    def login(self, conf: dict) -> dict:
        """Authentifie la connexion ; demande l'accord dans Discord la première fois seulement."""
        tok = _load_token()
        if tok and tok.get("expires_at", 0) - time.time() < 3600 and tok.get("refresh_token"):
            tok = _token_request(conf, grant_type="refresh_token", refresh_token=tok["refresh_token"])
        if tok:
            try:
                return self.request("AUTHENTICATE", {"access_token": tok["access_token"]})
            except RPCError:
                pass  # jeton révoqué ou périmé : on redemande
        print("Discord demande ton accord dans sa fenêtre…", flush=True)
        code = self.request("AUTHORIZE", {"client_id": self.client_id, "scopes": SCOPES}, timeout=120)["code"]
        tok = _token_request(conf, grant_type="authorization_code", code=code)
        return self.request("AUTHENTICATE", {"access_token": tok["access_token"]})


def _load_token() -> dict | None:
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _token_request(conf: dict, **form) -> dict:
    body = urllib.parse.urlencode({"client_id": conf["client_id"], "client_secret": conf["client_secret"],
                                   "redirect_uri": conf["redirect_uri"], **form}).encode()
    req = urllib.request.Request(f"{API}/oauth2/token", data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            tok = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RPCError(f"échange du jeton refusé ({e.code}) : {e.read().decode(errors='replace')}") from None
    tok["expires_at"] = time.time() + tok.get("expires_in", 0)
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(tok), encoding="utf-8")
    return tok
