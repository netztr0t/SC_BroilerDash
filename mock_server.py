"""Fake Telemetry API server for trying the dashboard without the game.

Serves GameTelemetryService on 127.0.0.1:2943 with the passphrase "mock" and
plays a 150 s loop: a ship in flight with a quantum jump and shield hits
(0-120 s), on foot (120-135 s), then a ground vehicle (135-150 s). All values are invented.

    python mock_server.py               # loop starts landed on the pad
    python mock_server.py --offset 70   # jump straight to the combat part
    python mock_server.py --offset 120  # on foot; --offset 136 ground vehicle
    python bridge.py --mock
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from concurrent import futures
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "generated"))

import grpc  # noqa: E402

from sc.game.telemetry.v1 import api_pb2, api_pb2_grpc  # noqa: E402
from sc.game.telemetry.v1 import types_pb2 as t  # noqa: E402

PASSPHRASE = "mock"
INTERVAL = 0.05  # 20 Hz like the game's default
CYCLE = 150.0  # seconds per scenario loop

ANN = t.VehicleAnnunciator


def build_frame(seq: int, now: float, start: float, over: dict | None = None) -> api_pb2.TelemetryStreamResponse:
    el = now - start
    c = el % CYCLE
    f = api_pb2.TelemetryStreamResponse()
    f.header.sequence = seq
    f.header.game_time_unix_ms = int(now * 1000)

    f.game.state = t.GAME_STATE_IN_GAME
    f.game.game_mode = "SC_Default"
    dbg = f.game.debug
    dbg.fps = 58 + 6 * math.sin(el / 3)
    dbg.frame_time_ms = 1000 / dbg.fps
    dbg.network.ping_ms = 42 + 8 * math.sin(el / 5)
    dbg.shard_name = "EUE-MOCK-01"

    # ---- actor -------------------------------------------------------------
    a = f.actor
    v = a.vitals
    v.health.current, v.health.max = (100 if c < 70 else max(18, 100 - (c - 70) * 2.2)), 100
    v.oxygen.current, v.oxygen.max = 1.0, 1.0
    v.hunger.current, v.hunger.max = max(0.0, 82 - el / 20 % 82), 100
    v.thirst.current, v.thirst.max = max(0.0, 64 - el / 14 % 64), 100
    v.body_temperature.current = 36.8 + 0.4 * math.sin(el / 20)
    v.body_temperature.max = 37
    v.heart_rate = 72 + (40 if 70 <= c < 95 else 0) + 4 * math.sin(el)
    v.gravity = 0.0 if 20 <= c <= 105 else 0.98
    v.pressure = 1.0
    v.intoxication_level = 0

    s = a.state
    s.player_name = "Mock_Pilot"
    s.locomotion = t.ACTOR_LOCOMOTION_STATE_SEATED
    s.crew_role = t.ACTOR_CREW_ROLE_PILOT
    s.seat_name = "Pilotensitz"
    s.operator_mode = (t.ACTOR_OPERATOR_MODE_QUANTUM_NAVIGATION if 30 <= c < 60 else
                       t.ACTOR_OPERATOR_MODE_COMBAT if 70 <= c < 95 else
                       t.ACTOR_OPERATOR_MODE_SCANNING if 95 <= c < 105 else
                       t.ACTOR_OPERATOR_MODE_MINING if 105 <= c < 120 else t.ACTOR_OPERATOR_MODE_FLIGHT)
    s.uec_balance = 1_284_550
    s.crime_stat = 0
    for loc_id, name in (("stanton", "Stanton"), ("crusader", "Crusader"),
                         ("orison", "Orison") if c < 30 else ("yela", "Yela")):
        s.location.hierarchy.add(id=loc_id, display_name=name)
    s.location.jurisdiction.display_name = "Crusader Industries"
    s.location.armistice_zone = c < 10
    tc = s.tracked_contract
    if c < 60:  # two contracts in turn, so the dashboard's mission list gets two entries
        tc.revision = 3
        tc.details.title = "Settle a Score"
        tc.details.giver_name = "Eckhart Security"
        tc.details.current_objective.text = "Zerstöre das Schiff des Ziels"
        tc.details.objectives_completed = 1
        tc.details.objectives_total = 3
    else:
        tc.revision = 4
        tc.details.contract_id = "mock-delivery"
        tc.details.title = "Covalex: Lieferung nach Area18"
        tc.details.giver_name = "Covalex Shipping"
        tc.details.current_objective.text = "Liefere 3/5 Kisten nach Area18"
        tc.details.objectives_completed = 0
        tc.details.objectives_total = 2
        tc.details.ends_at_unix_ms = int((now + 3600) * 1000)

    env = a.environment
    in_atmo = c < 20 or c > 105
    env.external_temperature = 18.0 if in_atmo else -230.0
    env.ambient_radiation_rate = 0.45 if 95 <= c <= 105 else 0.02
    env.breathable_atmosphere = in_atmo

    # ---- vehicle -----------------------------------------------------------
    vs = f.vehicle.state
    vs.name = "Cutlass Black"
    vs.class_name = "DRAK_Cutlass_Black"
    vs.manufacturer = "Drake Interplanetary"
    if 95 <= c < 120:  # scanning and mining in a miner, so the breakability calculator has stock heads
        vs.name, vs.class_name, vs.manufacturer = "Prospector", "MISC_Prospector", "Musashi Industrial & Starflight Concern"
    vs.type = t.VEHICLE_TYPE_SPACESHIP
    vs.lights_enabled = c < 20
    vs.doors.open_state = t.VehicleDoorState.DOOR_OPEN_STATE_CLOSED
    vs.doors.lock_state = t.VehicleDoorState.DOOR_LOCK_STATE_LOCKED
    hit = 70 <= c < 95
    vs.health = 1.0 if c < 70 else max(0.55, 1 - (c - 70) / 60)
    vs.shields.level = 0.15 + 0.5 * (1 - (c - 70) / 25) if hit else 1.0
    base = vs.shields.level
    vs.shields.faces.extend([max(0.0, base - 0.25), min(1.0, base + 0.1), base, min(1.0, base + 0.05)])
    vs.master_mode.mode = t.VEHICLE_MASTER_MODE_NAVIGATION if 25 <= c < 65 else t.VEHICLE_MASTER_MODE_SCM
    vs.master_mode.spooled = not (25 <= c < 28 or 65 <= c < 68)

    an = vs.annunciators
    for name in ("pwr", "wpn", "thr", "cool", "qdrv", "radr", "prox", "misl"):
        setattr(an, name, ANN.ANNUNCIATOR_STATE_NOMINAL)
    an.shld = ANN.ANNUNCIATOR_STATE_MAJOR_FLASHING if hit and vs.shields.level < 0.3 else (
        ANN.ANNUNCIATOR_STATE_MINOR_ON if hit else ANN.ANNUNCIATOR_STATE_NOMINAL)
    an.hit = ANN.ANNUNCIATOR_STATE_MAJOR_ON if hit else ANN.ANNUNCIATOR_STATE_OFF
    an.misl = ANN.ANNUNCIATOR_STATE_MINOR_FLASHING if 80 <= c < 86 else ANN.ANNUNCIATOR_STATE_OFF
    an.prox = ANN.ANNUNCIATOR_STATE_MINOR_ON if c < 12 or c > 112 else ANN.ANNUNCIATOR_STATE_OFF
    an.qdrv = ANN.ANNUNCIATOR_STATE_OFF if 30 <= c < 60 else ANN.ANNUNCIATOR_STATE_NOMINAL

    pw = vs.power
    for name in ("powerplants", "engines", "weapons", "coolers", "life_support",
                 "gravity_generators", "sensors", "shield_generators", "shield_emitters"):
        setattr(pw, name, True)
    pw.gravity_generators = not hit

    fl = vs.flight
    landed = c < 6 or c > 114
    fl.state.is_landed = landed
    fl.state.gear = (t.VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED if c < 8 or c > 112
                     else t.VEHICLE_COMPONENT_DEPLOYMENT_STATE_RETRACTED)
    for name in ("ifcs_coupled", "ifcs_esp", "ifcs_gravity_compensation", "ifcs_g_safe",
                 "ifcs_proximity_assist", "ifcs_stability", "ifcs_core", "ifcs_speed_limiter"):
        getattr(fl.settings, name).enabled = True
        getattr(fl.settings, name).active = True
    fl.settings.ifcs_cruise_mode.enabled = True
    fl.settings.ifcs_cruise_mode.active = 60 <= c < 70
    fl.settings.ifcs_speed_limiter.active = not hit

    ins = fl.instruments
    if landed:
        speed = 0.0
    elif 30 <= c < 60:  # quantum jump
        speed = 0.0 if c < 35 else 50_000_000 * math.sin(math.pi * (c - 35) / 25) + 200
    else:
        speed = 120 + 90 * math.sin(el / 6) + (110 if hit else 0)
    ins.speed = max(0.0, speed)
    ins.hydrogen_fuel = max(0.12, 0.96 - c / 140)
    ins.quantum_fuel = 0.88 if c < 35 else max(0.18, 0.88 - (c - 35) / 40)
    ins.g_meter.current = 1.2 + 2.8 * abs(math.sin(el / 4)) + (3 if hit else 0)
    ins.g_meter.max = 9.2 if c > 70 else 4.1
    ins.boost.engaged = hit and c % 4 < 2
    ins.boost.output = 1.0 if ins.boost.engaged else 0.0
    ins.boost.reserves = max(0.0, 1 - (c - 70) / 30) if hit else 1.0
    ins.boost.critical = ins.boost.reserves < 0.25
    if in_atmo:
        ins.altitude = 0 if landed else 40 + 900 * abs(math.sin(el / 15))
        ins.radar_altitude = ins.altitude
        ins.atmospheric_density = 1.18
    else:
        ins.radar_altitude = 1_000_000
    ins.vertical_speed_indicator = 0 if landed else 12 * math.sin(el / 3)
    ins.heading = (el * 7) % 360

    qt = vs.quantum_travel
    qt.destination.display_name = "Yela"
    if 30 <= c < 33:
        qt.state, qt.calibration_ratio, qt.spool_ratio = t.QUANTUM_TRAVEL_STATE_ALIGNING, (c - 30) / 3, (c - 30) / 3
    elif 33 <= c < 35:
        qt.state, qt.calibration_ratio, qt.spool_ratio = t.QUANTUM_TRAVEL_STATE_IDLE, 1, 1
    elif 35 <= c < 60:
        qt.state = t.QUANTUM_TRAVEL_STATE_TRAVELING
        qt.spool_ratio = qt.calibration_ratio = 1
        qt.eta_seconds = 60 - c
        qt.remaining_distance_m = 1_970_000_000 * (60 - c) / 25
    elif 60 <= c < 75:
        qt.state = t.QUANTUM_TRAVEL_STATE_COOLDOWN
    else:
        qt.state = t.QUANTUM_TRAVEL_STATE_IDLE

    # ---- weapons -----------------------------------------------------------
    w = f.weapons
    w.preset_name = "Alle Waffen"
    for i in range(4):  # the game sends one entry per gun, by display name
        w.weapons.add(name="CF-337 Panther Repeater" if i < 2 else "CF-227 Badger Repeater", is_powered=True,
                      ready_to_fire=not (hit and i == 3), contained_in_preset=i < 3)
    w.countermeasures.add(type=t.Countermeasures.COUNTERMEASURE_TYPE_DECOY, amount=24 if c < 80 else 18)
    w.countermeasures.add(type=t.Countermeasures.COUNTERMEASURE_TYPE_NOISE, amount=6)

    # ---- after the ship: on foot (120-135 s), then a ground vehicle (135-150 s)
    if 120 <= c < 135:
        f.ClearField("vehicle")
        f.ClearField("weapons")
        s.locomotion = t.ACTOR_LOCOMOTION_STATE_ON_FOOT
        s.ClearField("crew_role")
        s.ClearField("operator_mode")
        s.seat_name = ""
        v.gravity = 0.16
        env.breathable_atmosphere = False
        env.external_temperature = -171.0
    elif c >= 135:
        f.ClearField("weapons")
        for field in ("shields", "quantum_travel", "master_mode", "annunciators"):
            vs.ClearField(field)
        vs.name, vs.class_name, vs.manufacturer = "Ursa Rover", "RSI_Ursa_Rover", "Roberts Space Industries"
        vs.type = t.VEHICLE_TYPE_GROUND
        vs.lights_enabled = True
        vs.health = 0.82
        ins.speed = 9 + 4 * math.sin(el / 2)
        ins.ClearField("quantum_fuel")
        ins.ClearField("altitude")
        ins.heading = (200 + 20 * math.sin(el / 5)) % 360
        s.seat_name = "Fahrersitz"
        s.ClearField("operator_mode")
        v.gravity = 0.16
        env.breathable_atmosphere = False
        env.external_temperature = -171.0

    # ---- state changed by TriggerGameAction (power buttons etc.)
    if over and f.HasField("vehicle"):
        pw = vs.power
        if over.get("power") is False:
            for name in ("powerplants", "engines", "weapons", "coolers", "life_support",
                         "gravity_generators", "sensors", "shield_generators", "shield_emitters"):
                setattr(pw, name, False)
        else:
            for key, fields in (("engines", ("engines",)), ("weapons", ("weapons",)),
                                ("shields", ("shield_generators", "shield_emitters"))):
                if key in over:
                    for name in fields:
                        setattr(pw, name, over[key])
        if "nav" in over:
            vs.master_mode.mode = t.VEHICLE_MASTER_MODE_NAVIGATION if over["nav"] else t.VEHICLE_MASTER_MODE_SCM
            vs.master_mode.spooled = now - over["nav_at"] > 2
        if "coupled" in over:
            fl.settings.ifcs_coupled.active = over["coupled"]
        if "lights" in over:
            vs.lights_enabled = over["lights"]
        if "gear" in over:
            moving = now - over["gear_at"] < 3  # like the game: the gear needs a moment
            fl.state.gear = getattr(t, "VEHICLE_COMPONENT_DEPLOYMENT_STATE_" + (
                ("DEPLOYING" if moving else "DEPLOYED") if over["gear"] else ("RETRACTING" if moving else "RETRACTED")))
        if "doors" in over:
            vs.doors.open_state = (t.VehicleDoorState.DOOR_OPEN_STATE_OPENED if over["doors"]
                                   else t.VehicleDoorState.DOOR_OPEN_STATE_CLOSED)
        if "locked" in over:
            vs.doors.lock_state = (t.VehicleDoorState.DOOR_LOCK_STATE_LOCKED if over["locked"]
                                   else t.VehicleDoorState.DOOR_LOCK_STATE_UNLOCKED)

    # ---- events ------------------------------------------------------------
    prev = (el - INTERVAL) % CYCLE
    for at, ev in ((0, "ENTER_SEAT"), (120, "LEAVE_SEAT"), (135, "ENTER_SEAT")):
        if (prev > c and at == 0) or (prev < at <= c):
            f.events.events.add(type=getattr(t.GameEvent, f"GAME_EVENT_TYPE_ACTOR_{ev}"))
    return f


class Service(api_pb2_grpc.GameTelemetryServiceServicer):
    # action -> (state key, value) for the fake ship
    ACTIONS = {
        "v_power_set_on": ("power", True), "v_power_set_off": ("power", False),
        "v_power_set_thrusters_on": ("engines", True), "v_power_set_thrusters_off": ("engines", False),
        "v_power_set_shields_on": ("shields", True), "v_power_set_shields_off": ("shields", False),
        "v_power_set_weapons_on": ("weapons", True), "v_power_set_weapons_off": ("weapons", False),
        "v_lights_on": ("lights", True), "v_lights_off": ("lights", False),
        "v_deploy_landing_system": ("gear", True), "v_retract_landing_system": ("gear", False),
        "v_open_all_doors": ("doors", True), "v_close_all_doors": ("doors", False),
        "v_lock_all_doors": ("locked", True), "v_unlock_all_doors": ("locked", False),
        "v_master_mode_set_nav": ("nav", True), "v_master_mode_set_scm": ("nav", False),
        "v_ifcs_vector_decoupling_off": ("coupled", True), "v_ifcs_vector_decoupling_on": ("coupled", False),
        "v_flightready": ("power", True), "v_self_destruct": None, "v_eject": None,
        "v_atc_request": None, "v_toggle_qdrive_engagement": None, "v_invoke_ping": None,
        "v_set_flight_mode": None, "v_set_scan_mode": None, "v_set_mining_mode": None,
        "v_scanning_trigger_scan": None, "v_inc_scan_focus_level": None, "v_dec_scan_focus_level": None,
        "v_toggle_mining_laser_type": None, "v_mining_use_consumable1": None, "v_mining_use_consumable2": None,
        "v_mining_use_consumable3": None, "v_jettison_volatile_cargo": None,
        **{name: None for name in (
            "v_set_salvage_mode", "v_salvage_focus_all_heads", "v_salvage_focus_left", "v_salvage_focus_right",
            "v_salvage_focus_fracture", "v_salvage_focus_disintegrate", "v_salvage_cycle_modifiers_focused",
            "v_salvage_decrease_beam_spacing", "v_salvage_increase_beam_spacing", "v_salvage_toggle_beam_spacing_axis",
            "v_salvage_toggle_gimbal_mode", "v_salvage_reset_gimbal",
            "tractor_beam_vehicle_decrease_distance", "tractor_beam_vehicle_increase_distance",
            "v_set_guns_mode", "v_weapon_gimbals_state_toggle", "v_weapon_staggered_fire_toggle",
            "v_weapon_pip_toggle_lead_lag", "v_target_hail", "v_atc_loading_area_request", "v_toggle_docking_request")},
        **{f"emote_{n}": None for n in (
            "agree angry atease attention blah bored bow burp cheer chicken clap come cry dance disagree "
            "failure flex flirt gasp gloat greet laugh launch point rude salute sit sleep smell taunt "
            "threaten wait wave whistle "
        ).split()},
    }

    def __init__(self, offset: float = 0.0) -> None:
        self.offset = offset
        self.over: dict = {}
        self.last_trigger: dict[str, float] = {}

    def _check(self, context) -> None:
        md = dict(context.invocation_metadata())
        if md.get("authorization") != f"Bearer {PASSPHRASE}":
            context.abort(grpc.StatusCode.UNAUTHENTICATED, "wrong passphrase")

    def TelemetryStream(self, request, context):
        self._check(context)
        start = time.time() - self.offset
        seq = last_rev = 0
        while context.is_active():
            seq += 1
            frame = build_frame(seq, time.time(), start, self.over)
            tc = frame.actor.state.tracked_contract
            if tc.revision == last_rev:  # like the game: contract details only once per revision and client
                tc.ClearField("details")
            last_rev = tc.revision
            yield frame
            time.sleep(INTERVAL)

    def ListTriggerableActions(self, request, context):
        self._check(context)
        return api_pb2.ListTriggerableActionsResponse(actions=[
            api_pb2.TriggerableAction(action_name=name, category="mock") for name in self.ACTIONS])

    def TriggerGameAction(self, request, context):
        self._check(context)
        name = request.action_name
        if name not in self.ACTIONS:
            return api_pb2.TriggerGameActionResponse(status=api_pb2.TRIGGER_GAME_ACTION_STATUS_UNKNOWN_ACTION)
        now = time.time()
        if now - self.last_trigger.get(name, 0) < 0.5:  # like the game: heavily rate limited
            return api_pb2.TriggerGameActionResponse(status=api_pb2.TRIGGER_GAME_ACTION_STATUS_RATE_LIMITED)
        self.last_trigger[name] = now
        effect = self.ACTIONS[name]
        if effect:
            key, value = effect
            self.over[key] = value
            self.over[f"{key}_at"] = now
            if key == "power" and value:  # power on brings the subsystems back
                for sub in ("engines", "shields", "weapons"):
                    self.over.pop(sub, None)
        print(f"[mock] action {name}")
        return api_pb2.TriggerGameActionResponse(status=api_pb2.TRIGGER_GAME_ACTION_STATUS_OK)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fake Star Citizen Telemetry API")
    parser.add_argument("--offset", type=float, default=0.0, help="start this many seconds into the loop")
    args = parser.parse_args()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=8))
    api_pb2_grpc.add_GameTelemetryServiceServicer_to_server(Service(args.offset), server)
    server.add_insecure_port("127.0.0.1:2943")
    server.start()
    print("[mock] Telemetry-Mock auf 127.0.0.1:2943 (Passphrase 'mock')")
    server.wait_for_termination()


if __name__ == "__main__":
    main()
