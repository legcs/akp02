"""Sources de données des widgets. Chacune tourne dans sa propre tâche et expose un instantané.

`version` augmente à chaque changement visible : le mode Widgets ne redessine que si quelque chose a bougé.
Les sources démarrent à la demande (get_source) et restent partagées entre les widgets.
"""
from __future__ import annotations

import asyncio
import collections
import io
import json
import threading
import time
import urllib.parse
import urllib.request

import psutil

UA = "akp02-widgets (local)"
_sources: dict[str, "Source"] = {}
_lock = threading.Lock()


def get_source(name: str, **kw) -> "Source":
    key = name + json.dumps(kw, sort_keys=True)
    with _lock:
        if key not in _sources:
            _sources[key] = {"systeme": SystemSource, "gpu": GpuSource, "media": MediaSource,
                             "meteo": WeatherSource, "discord": DiscordSource,
                             "starcitizen": StarCitizenSource, "processus": ProcessSource,
                             "discord_stream": DiscordStreamSource}[name](**kw)
            _sources[key].start()
        return _sources[key]


def stop_all() -> None:
    with _lock:
        for s in _sources.values():
            s.stop_event.set()
        _sources.clear()


class Source(threading.Thread):
    period = 1.0

    def __init__(self):
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.version = 0
        self.data: dict = {}
        self.error = ""

    def publish(self, data: dict) -> None:
        if data != self.data:
            self.data = data
            self.version += 1

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.poll()
                self.error = ""
            except Exception as e:  # une source en panne ne doit rien casser
                if str(e) != self.error:
                    self.error = str(e)
                    self.version += 1
            self.stop_event.wait(self.period)

    def poll(self) -> None:
        raise NotImplementedError


# ---- processeur, mémoire, réseau, disques ------------------------------------------------
class SystemSource(Source):
    def __init__(self):
        super().__init__()
        self.cpu_hist = collections.deque([0.0] * 60, maxlen=60)
        self.down_hist = collections.deque([0.0] * 60, maxlen=60)
        self.up_hist = collections.deque([0.0] * 60, maxlen=60)
        self._net = None
        psutil.cpu_percent(None)

    def poll(self) -> None:
        cpu = psutil.cpu_percent(None)
        self.cpu_hist.append(cpu)
        net, t = psutil.net_io_counters(), time.time()
        down = up = 0.0
        if self._net:
            n0, t0 = self._net
            dt = max(1e-3, t - t0)
            down, up = (net.bytes_recv - n0.bytes_recv) / dt, (net.bytes_sent - n0.bytes_sent) / dt
        self._net = (net, t)
        self.down_hist.append(down)
        self.up_hist.append(up)
        mem = psutil.virtual_memory()
        freq = psutil.cpu_freq()
        disks = []
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
            except OSError:
                continue
            disks.append((p.device.rstrip("\\"), u.used, u.total))
        self.publish({"cpu": cpu, "freq": freq.current if freq else 0, "cores": psutil.cpu_count(),
                      "mem_used": mem.used, "mem_total": mem.total, "mem_pct": mem.percent,
                      "down": down, "up": up, "disks": disks, "t": int(t)})


# ---- carte graphique (compteurs de performance Windows, toutes marques) -------------------
class GpuSource(Source):
    period = 1.0

    def __init__(self):
        super().__init__()
        self.hist = collections.deque([0.0] * 60, maxlen=60)
        self._q = None
        self.name, self.vram_total = _gpu_identity()

    def poll(self) -> None:
        import win32pdh

        if self._q is None:
            self._q = win32pdh.OpenQuery()
            self._eng = win32pdh.AddEnglishCounter(self._q, r"\GPU Engine(*)\Utilization Percentage")
            self._mem = win32pdh.AddEnglishCounter(self._q, r"\GPU Adapter Memory(*)\Dedicated Usage")
            win32pdh.CollectQueryData(self._q)
            return
        win32pdh.CollectQueryData(self._q)
        mem = win32pdh.GetFormattedCounterArray(self._mem, win32pdh.PDH_FMT_LARGE)
        luid, used = max(((n.split("_phys")[0], v) for n, v in mem.items()), key=lambda x: x[1], default=("", 0))
        per: dict[str, float] = {}
        for n, v in win32pdh.GetFormattedCounterArray(self._eng, win32pdh.PDH_FMT_DOUBLE).items():
            if luid and luid in n:
                kind = n.split("engtype_")[-1]
                per[kind] = per.get(kind, 0.0) + v
        load = min(100.0, max(per.values(), default=0.0))  # comme le Gestionnaire des tâches
        self.hist.append(load)
        self.publish({"load": load, "vram_used": used, "vram_total": self.vram_total, "name": self.name,
                      "t": int(time.time())})


def _gpu_identity() -> tuple[str, int]:
    """Nom et mémoire dédiée de la carte la mieux dotée, lus dans le registre des pilotes d'affichage."""
    import winreg

    best = ("Carte graphique", 0)
    base = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(k, sub) as s:
                        name = winreg.QueryValueEx(s, "DriverDesc")[0]
                        size = winreg.QueryValueEx(s, "HardwareInformation.qwMemorySize")[0]
                        size = int.from_bytes(size, "little") if isinstance(size, bytes) else int(size)
                        if size > best[1]:
                            best = (name, size)
                except OSError:
                    continue
    except OSError:
        pass
    return best


# ---- média en cours (Spotify, navigateur, lecteur Windows…) -----------------------------------
class MediaSource(Source):
    period = 1.0

    def __init__(self):
        super().__init__()
        self._loop = asyncio.new_event_loop()
        self._mgr = None
        self._thumb_key = None
        self.cover = None  # image PIL de la pochette

    def poll(self) -> None:
        self._loop.run_until_complete(self._poll())

    async def _poll(self) -> None:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M

        if self._mgr is None:
            self._mgr = await M.request_async()
        s = self._mgr.get_current_session()
        if not s:
            self.publish({})
            return
        p = await s.try_get_media_properties_async()
        tl = s.get_timeline_properties()
        state = int(s.get_playback_info().playback_status)  # 4 = lecture, 5 = pause
        key = (p.title, p.artist, p.album_title)
        if key != self._thumb_key:
            self._thumb_key = key
            self.cover = await _read_thumb(p.thumbnail) if p.thumbnail else None
        app = s.source_app_user_model_id.split("!")[-1].split(".")[-1].replace(".exe", "")
        pos, end = tl.position.total_seconds(), tl.end_time.total_seconds()
        if state == 4 and tl.last_updated_time:  # la position n'est mise à jour que de temps en temps
            import datetime
            pos += (datetime.datetime.now(datetime.timezone.utc) - tl.last_updated_time).total_seconds()
        self.publish({"title": p.title, "artist": p.artist, "album": p.album_title, "app": app,
                      "playing": state == 4, "pos": int(min(pos, end) if end else pos), "end": int(end),
                      "cover": id(self.cover)})


async def _read_thumb(ref):
    from PIL import Image
    from winrt.windows.storage.streams import Buffer, InputStreamOptions

    try:
        stream = await ref.open_read_async()
        size = stream.size
        buf = Buffer(size)
        await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        return Image.open(io.BytesIO(bytes(buf))).convert("RGB")
    except Exception:
        return None


# ---- météo (Open-Meteo, sans clé) -----------------------------------------------------------------
class WeatherSource(Source):
    period = 900.0

    def __init__(self, ville: str = ""):
        super().__init__()
        self.ville = ville.strip()
        self._place = None

    def poll(self) -> None:
        if not self.ville:
            self.publish({"erreur": "Choisis une ville dans la configuration"})
            return
        if self._place is None:
            q = urllib.parse.urlencode({"name": self.ville, "count": 1, "language": "fr"})
            r = _get_json(f"https://geocoding-api.open-meteo.com/v1/search?{q}")
            if not r.get("results"):
                self.publish({"erreur": f"Ville inconnue : {self.ville}"})
                return
            self._place = r["results"][0]
        pl = self._place
        q = urllib.parse.urlencode({
            "latitude": pl["latitude"], "longitude": pl["longitude"], "timezone": "auto", "forecast_days": 4,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,relative_humidity_2m,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min"})
        r = _get_json(f"https://api.open-meteo.com/v1/forecast?{q}")
        c, d = r["current"], r["daily"]
        self.publish({"lieu": pl["name"], "temp": c["temperature_2m"], "ressenti": c["apparent_temperature"],
                      "code": c["weather_code"], "vent": c["wind_speed_10m"], "humidite": c["relative_humidity_2m"],
                      "jour": bool(c.get("is_day", 1)),
                      "jours": list(zip(d["time"], d["weather_code"], d["temperature_2m_max"], d["temperature_2m_min"]))})

    def run(self) -> None:  # nouvel essai rapide après une erreur réseau
        while not self.stop_event.is_set():
            try:
                self.poll()
                self.error = ""
                wait = self.period
            except Exception as e:
                self.error = str(e); self.version += 1
                wait = 60
            self.stop_event.wait(wait)


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


# ---- Discord : salon vocal --------------------------------------------------------------------------
class DiscordSource(Source):
    """Suit le salon vocal par le RPC local ; `members` dans l'ordre d'arrivée."""

    def __init__(self):
        super().__init__()
        self.channel = None   # (nom, serveur)
        self.members: dict = {}
        self.order: list[str] = []
        self.status = "connexion…"

    def bump(self) -> None:
        self.version += 1

    def run(self) -> None:
        from discord_rpc import AuthNeeded, DiscordRPC, RPCError, load_config
        from voice_panel import _member

        stop = self.stop_event
        while not stop.is_set():
            rpc = None
            try:
                conf = load_config()
                rpc = DiscordRPC(conf["client_id"])
                rpc.connect()
                rpc.login(conf)
                rpc.subscribe("VOICE_CHANNEL_SELECT")
                current, guilds = None, {}
                EV = ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP")

                def select():
                    nonlocal current
                    if current:
                        for e in EV:
                            rpc.unsubscribe(e, {"channel_id": current})
                    data = rpc.request("GET_SELECTED_VOICE_CHANNEL")
                    if not data:
                        current, self.channel, self.members, self.order = None, None, {}, []
                        self.status = "pas dans un salon"
                        self.bump(); return
                    current = data["id"]
                    gid = data.get("guild_id")
                    if gid and gid not in guilds:
                        try:
                            guilds[gid] = rpc.request("GET_GUILD", {"guild_id": gid}).get("name", "")
                        except RPCError:
                            guilds[gid] = ""
                    from textdraw import strip_emoji  # noms de serveur et de salon sans décoration

                    self.channel = (strip_emoji(data.get("name")) or "Appel",
                                    strip_emoji(guilds.get(gid, "")) if gid else "Appel privé")
                    ms = [_member(v) for v in data.get("voice_states", [])]
                    self.members = {m.uid: m for m in ms}
                    self.order = [m.uid for m in ms]
                    self.status = "connecté"
                    self.bump()
                    for e in EV:
                        rpc.subscribe(e, {"channel_id": current})

                select()
                while not stop.is_set():
                    for ev in rpc.poll_events():
                        kind, d = ev.get("evt"), ev.get("data") or {}
                        if kind == "VOICE_CHANNEL_SELECT":
                            select()
                        elif kind in ("VOICE_STATE_CREATE", "VOICE_STATE_UPDATE"):
                            m = _member(d)
                            old = self.members.get(m.uid)
                            if old:
                                m.speaking = old.speaking
                            else:
                                self.order.append(m.uid)
                            self.members[m.uid] = m
                            self.bump()
                        elif kind == "VOICE_STATE_DELETE":
                            uid = d["user"]["id"]
                            self.members.pop(uid, None)
                            if uid in self.order:
                                self.order.remove(uid)
                            self.bump()
                        elif kind in ("SPEAKING_START", "SPEAKING_STOP"):
                            m = self.members.get(d.get("user_id"))
                            if m:
                                m.speaking = kind == "SPEAKING_START"
                                self.bump()
                    stop.wait(0.03)
            except AuthNeeded:
                self.channel, self.members, self.order = None, {}, []
                self.status = "application Discord à configurer"; self.bump(); stop.wait(10)
            except (RPCError, OSError, ValueError) as e:
                self.channel, self.members, self.order = None, {}, []
                self.status = "Discord injoignable"; self.error = str(e); self.bump(); stop.wait(5)
            finally:
                if rpc:
                    rpc.close()


# ---- Star Citizen : télémétrie officielle du jeu (gRPC local) ---------------------------------------
class StarCitizenSource(Source):
    """Garde la dernière image de chaque partie du flux (vaisseau, armes, personnage) et les derniers événements.

    Le flux arrive vers 20 fois par seconde : la version n'avance qu'au plus 5 fois par seconde, pour que l'écran
    ne soit pas redessiné plus souvent que nécessaire.
    """

    EVENTS = {1: "Apparition", 2: "Mort", 3: "Siège pris", 4: "Siège quitté", 5: "Réapparition", 6: "À terre"}

    def __init__(self, adresse: str = ""):
        super().__init__()
        import sc_telemetry
        self.address = adresse.strip() or sc_telemetry.DEFAULT_ADDRESS
        self.vehicle = None
        self.weapons = None
        self.actor = None
        self.events: list[tuple[float, str]] = []
        self.connected = False
        self.game_running = False
        self.last_frame = 0.0
        self.vehicle_t = 0.0
        self._last_bump = 0.0

    def in_vehicle(self) -> bool:
        """Vrai quand le jeu décrit un vaisseau récent et que le personnage est assis (ou que son état est inconnu)."""
        if not self.connected or self.vehicle is None or time.time() - self.vehicle_t > 3:
            return False
        loco = self.actor.state.locomotion if self.actor is not None else 0
        return loco in (0, 3)  # inconnu ou assis

    def _bump(self, force: bool = False) -> None:
        now = time.time()
        if force or now - self._last_bump >= 0.2:
            self._last_bump = now
            self.version += 1

    def _game_running(self) -> bool:
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == "starcitizen.exe":
                return True
        return False

    def run(self) -> None:
        import grpc

        import sc_telemetry

        while not self.stop_event.is_set():
            self.game_running = self._game_running()
            if not self.game_running:
                if self.connected or self.vehicle or self.actor:
                    self.connected, self.vehicle, self.weapons, self.actor = False, None, None, None
                self.error = ""
                self._bump(True)
                self.stop_event.wait(5)
                continue
            try:
                for r in sc_telemetry.stream(self.address):
                    if self.stop_event.is_set():
                        return
                    if not self.connected:
                        self.connected = True
                        self.error = ""
                    if r.HasField("vehicle"):
                        st = r.vehicle.state if r.vehicle.HasField("state") else None
                        # un état sans nom ni classe = pas de vaisseau
                        self.vehicle = st if st is not None and (st.name or st.class_name) else None
                        if self.vehicle is not None:
                            self.vehicle_t = time.time()
                    if r.HasField("weapons"):
                        self.weapons = r.weapons
                    if r.HasField("actor"):
                        self.actor = r.actor
                    if r.HasField("events"):
                        for e in r.events.events:
                            self.events = (self.events + [(time.time(), self.EVENTS.get(e.type, "Événement"))])[-6:]
                            if e.type in (2, 4, 5, 6):  # mort, siège quitté, réapparition, à terre : plus de vaisseau
                                self.vehicle = None
                            self._bump(True)
                    self.last_frame = time.time()
                    self._bump()
                self.connected = False
                self._bump(True)
            except grpc.RpcError as e:
                self.connected = False
                self.error = e.code().name if hasattr(e, "code") else str(e)
                self._bump(True)
            except sc_telemetry.Unavailable as e:  # définitions introuvables : on réessaie plus tard
                self.connected = False
                self.error = str(e)
                self._bump(True)
                self.stop_event.wait(30)
            self.stop_event.wait(3)


# ---- applications ouvertes ---------------------------------------------------------------------------
class ProcessSource(Source):
    """Noms (en minuscules) des programmes en cours, relevés toutes les 3 s ; la version n'avance que s'ils changent
    pour les programmes surveillés (WATCHED), pas à chaque processus qui va et vient."""

    period = 3.0
    WATCHED = {"discord.exe", "discordptb.exe", "discordcanary.exe", "starcitizen.exe"}

    def __init__(self):
        super().__init__()
        self.running: set[str] = set()

    def poll(self) -> None:
        names = {(p.info.get("name") or "").lower() for p in psutil.process_iter(["name"])}
        watched = names & self.WATCHED
        if watched != self.running:
            self.running = watched
            self.version += 1

    def any_running(self, exes) -> bool:
        return bool(self.running & set(exes))

# ---- Discord : partage d'écran regardé ---------------------------------------------------------------
class DiscordStreamSource(Source):
    """Repère, par l'accessibilité de Windows, le partage d'écran que l'utilisateur regarde dans Discord
    (bouton « Arrêter de regarder ») et capture seulement la vignette de la vidéo, environ 8 fois par seconde.

    Le RPC de Discord ne dit rien des partages : c'est la seule voie. La fenêtre ne doit pas être réduite.
    """

    STOP = ("arrêter de regarder", "stop watching")
    WATCH = ("regarder le stream", "watch stream", "rejoindre le stream", "join stream")
    ENDED = ("ce stream est terminé", "this stream has ended", "le stream est terminé")
    SCREEN = ("écran de ", "'s screen")
    SKIP = ("messages sur ", "messages in ")  # listes de messages : jamais parcourues

    def __init__(self, auto_ouvrir: bool = False):
        super().__init__()
        self.auto_open = bool(auto_ouvrir)
        self.active = False     # un partage est regardé : on capture sa vidéo
        self.available = False  # un partage est en cours dans la vue d'appel, regardé ou non
        self.streamer = ""
        self.frame = None
        self.note = ""
        self._hwnd = None
        self._tile = None      # vignette de la vidéo, en coordonnées écran
        self._scan_t = 0.0
        self._auto_done: set[str] = set()  # partages déjà ouverts par nous : pas de réouverture si l'utilisateur les ferme

    def run(self) -> None:
        import ctypes

        import uiautomation as auto

        ctypes.windll.user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # pixels réels, comme UIA
        with auto.UIAutomationInitializerInThread():
            while not self.stop_event.is_set():
                try:
                    if time.time() - self._scan_t > (2 if self.available else 4):
                        self._scan_t = time.time()
                        self._scan(auto)
                    if self.active:
                        self._grab()
                    self.error = ""
                except Exception as e:
                    if str(e) != self.error:
                        self.error = str(e)
                        self.version += 1
                self.stop_event.wait(0.12 if self.active else 1.0)

    def _scan(self, auto) -> None:
        import wincapture

        found = None
        # les fenêtres détachées (appel, stream) d'abord, la fenêtre principale ensuite
        wins = sorted(wincapture.discord_windows(), key=lambda w: w[1].endswith(" - Discord"))
        for hwnd, title, *_ in wins:
            info = self._inspect(auto.ControlFromHandle(hwnd), limit=1500 if title.endswith(" - Discord") else 600)
            if info and (found is None or (info["watching"] and not found[1]["watching"])):
                found = (hwnd, info)
            if found and found[1]["watching"]:
                break
        was = (self.active, self.available, self.streamer)
        if found:
            hwnd, info = found
            self.available, self.active, self.streamer = True, info["watching"], info["streamer"]
            self._hwnd, self._tile = hwnd, info["tile"]
            if self.active:
                self._auto_done.add(self.streamer)
            elif self.auto_open and info["watch"] is not None and self.streamer not in self._auto_done:
                self._auto_done.add(self.streamer)  # une seule fois : si l'utilisateur le ferme, on n'insiste pas
                try:
                    info["watch"].GetInvokePattern().Invoke()
                    self._scan_t = time.time() - 1.5  # revérifie vite pour passer en capture
                except Exception as e:
                    self.error = f"ouverture du partage : {e}"
        else:
            self.active = self.available = False
            self.streamer, self._tile, self.frame = "", None, None
            self._auto_done.clear()
        if not self.active:
            self.frame = None
        if (self.active, self.available, self.streamer) != was:
            self.version += 1

    def _inspect(self, root, limit: int) -> dict | None:
        """Partage repéré dans cette fenêtre : {watching, streamer, tile, watch}, sinon None.

        watching : bouton « Arrêter de regarder » présent ; sinon un partage est seulement disponible (vignette
        « …, stream, … » ou bouton « Regarder le stream »). Les listes de messages ne sont jamais parcourues.
        """
        stop = ended = False
        streamer, tile_name, tile, watch = "", "", None, None
        stack, seen = [(root, 0)], 0
        while stack and seen < limit:
            c, depth = stack.pop()
            seen += 1
            name = (c.Name or "").strip()
            low = name.lower()
            kind = c.ControlTypeName
            if kind == "ListControl" and low.startswith(self.SKIP):
                continue
            if kind == "ButtonControl" and low in self.STOP:
                stop = True
            elif kind == "ButtonControl" and low.startswith(self.WATCH) and watch is None:
                watch = c
            elif low.startswith(self.ENDED):
                ended = True
            elif kind == "TextControl" and not streamer:
                if low.startswith(self.SCREEN[0]):
                    streamer = name[len(self.SCREEN[0]):].strip()
                elif low.endswith(self.SCREEN[1]):
                    streamer = name[: -len(self.SCREEN[1])].strip()
            elif kind == "ButtonControl" and ", stream," in low and tile is None:
                r = c.BoundingRectangle
                tile = (r.left, r.top, r.right, r.bottom)
                tile_name = name.split(", stream,", 1)[1].strip()
            if depth < 30:
                stack.extend((ch, depth + 1) for ch in reversed(c.GetChildren()))
        if ended or not (stop or watch is not None or tile is not None):
            return None
        return {"watching": stop, "streamer": streamer or tile_name or "Quelqu'un", "tile": tile, "watch": watch}

    def _grab(self) -> None:
        import win32gui

        import wincapture

        img = wincapture.capture(self._hwnd)
        if img is None:
            if self.note != "réduite":
                self.note, self.frame = "réduite", None
                self.version += 1
            return
        self.note = ""
        if self._tile:
            ox, oy = win32gui.ClientToScreen(self._hwnd, (0, 0))
            l, t, r, b = self._tile
            box = (max(0, l - ox), max(0, t - oy), min(img.width, r - ox), min(img.height, b - oy))
            if box[2] - box[0] > 50 and box[3] - box[1] > 50:
                img = img.crop(box)
        if img.width > 1280:
            img = img.resize((1280, round(img.height * 1280 / img.width)))
        self.frame = img
        self.version += 1