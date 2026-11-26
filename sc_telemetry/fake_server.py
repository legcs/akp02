"""Faux jeu pour les essais : sert TelemetryStream avec des données qui bougent, sans lancer Star Citizen.

    python sc_telemetry\\fake_server.py [adresse]     (par défaut 127.0.0.1:2942)
"""
import math
import sys
import time
from concurrent import futures
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import grpc  # noqa: E402

import sc_telemetry as sc  # noqa: E402


def frames():
    R = sc.Response
    t0 = time.time()
    was_seated = None
    while True:
        t = time.time() - t0
        seated = (t % 30) < 15  # 15 s aux commandes, 15 s à pied, en boucle
        r = R()
        if was_seated is not None and seated != was_seated:
            r.events.events.add().type = 3 if seated else 4  # siège pris / quitté
        was_seated = seated
        if not seated:
            ac = r.actor
            ac.vitals.health.current, ac.vitals.health.max = 92, 100
            ac.vitals.oxygen.current, ac.vitals.oxygen.max = 100, 100
            ac.vitals.hunger.current, ac.vitals.hunger.max = 62, 100
            ac.vitals.thirst.current, ac.vitals.thirst.max = 41, 100
            ac.vitals.body_temperature.current, ac.vitals.body_temperature.max = 36.8, 42
            ac.vitals.heart_rate = 88
            ac.vitals.gravity = 1.0
            ac.state.locomotion = 1
            ac.state.uec_balance = 1_284_550
            ac.environment.external_temperature = 21.0
            ac.environment.breathable_atmosphere = True
            r.vehicle.SetInParent()  # le jeu envoie un vaisseau vide quand on n'en pilote pas
            yield r
            time.sleep(0.05)
            continue
        v = r.vehicle.state
        v.name, v.class_name, v.manufacturer = "Cutlass Black", "DRAK_Cutlass_Black", "Drake Interplanetary"
        v.type = 1
        v.lights_enabled = int(t) % 20 < 10
        fl = v.flight
        fl.state.is_landed = False
        fl.state.gear = 1
        ins = fl.instruments
        ins.speed = 180 + 120 * math.sin(t / 5)
        ins.hydrogen_fuel = max(0.0, 0.82 - t / 900)
        ins.quantum_fuel = 0.64
        ins.altitude = 4200 + 800 * math.sin(t / 9)
        ins.radar_altitude = 1500 + 400 * math.sin(t / 9)
        ins.vertical_speed_indicator = 35 * math.cos(t / 9)
        ins.heading = (t * 6) % 360
        ins.atmospheric_density = 0.6
        ins.g_meter.current, ins.g_meter.max = 1.2 + abs(math.sin(t)), 9.0
        ins.boost.engaged = int(t) % 7 == 0
        ins.boost.reserves = 0.5 + 0.5 * math.sin(t / 3)
        st = fl.settings
        st.ifcs_coupled.enabled = st.ifcs_coupled.active = True
        st.ifcs_g_safe.enabled = st.ifcs_g_safe.active = True
        st.ifcs_esp.enabled, st.ifcs_esp.active = True, False
        st.ifcs_speed_limiter.enabled = st.ifcs_speed_limiter.active = True
        st.ifcs_cruise_mode.enabled, st.ifcs_cruise_mode.active = True, int(t) % 30 > 15
        p = v.power
        p.powerplants = p.engines = p.weapons = p.coolers = p.life_support = p.shield_generators = True
        p.sensors = p.gravity_generators = p.shield_emitters = True
        a = v.annunciators
        a.pwr = a.wpn = a.thr = a.cool = a.radr = 1
        a.shld = 3 if int(t) % 10 < 5 else 1
        a.qdrv = 2
        a.prox = 5 if int(t) % 12 < 3 else 1
        a.hit = 6 if int(t) % 17 < 2 else 1
        a.misl = 1
        w = r.weapons
        w.preset_index, w.preset_name = 0, "Tout"
        for name in ("CF-337 Panther", "CF-337 Panther", "M5A Laser", "M5A Laser"):
            wp = w.weapons.add(); wp.name, wp.is_powered, wp.ready_to_fire = name, True, True
        cm = w.countermeasures.add(); cm.type, cm.amount = 1, 12
        cm = w.countermeasures.add(); cm.type, cm.amount = 2, 4
        ac = r.actor
        ac.vitals.health.current, ac.vitals.health.max = 78 + 20 * math.sin(t / 11), 100
        ac.vitals.oxygen.current, ac.vitals.oxygen.max = 95, 100
        ac.vitals.hunger.current, ac.vitals.hunger.max = 62, 100
        ac.vitals.thirst.current, ac.vitals.thirst.max = 41, 100
        ac.vitals.body_temperature.current, ac.vitals.body_temperature.max = 36.9, 42
        ac.vitals.heart_rate = 72 + 25 * abs(math.sin(t / 4))
        ac.vitals.gravity, ac.vitals.pressure = 0.98, 101.3
        ac.state.locomotion, ac.state.crew_role, ac.state.seat_name = 3, 1, "pilot_seat"
        ac.state.uec_balance = 1_284_550
        ac.environment.external_temperature = -14.5
        ac.environment.ambient_radiation_rate = 0.02
        ac.environment.breathable_atmosphere = False
        yield r
        time.sleep(0.05)


def handler(request, context):
    for f in frames():
        if not context.is_active():
            return
        yield f


def main():
    addr = sys.argv[1] if len(sys.argv) > 1 else sc.DEFAULT_ADDRESS
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    rpc = grpc.unary_stream_rpc_method_handler(handler, request_deserializer=sc.Request.FromString,
                                               response_serializer=sc.Response.SerializeToString)
    server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(
        "sc.game.telemetry.v1.GameTelemetryService", {"TelemetryStream": rpc}),))
    server.add_insecure_port(addr)
    server.start()
    print(f"faux Star Citizen sur {addr}", flush=True)
    server.wait_for_termination()


if __name__ == "__main__":
    main()
