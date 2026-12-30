"""The home's lights (home.py, scripts/house.py, routes/home.py) against a
pretend LIFX bulb: a real UDP socket on this machine that answers the real
LIFX LAN packets, so the protocol, the registry and the page's doors are
all exercised the way the real bulbs are.

What must hold:
  - a light found by searching can be set and read back as what was set,
    by name or as "all", and the address is remembered for next time;
  - a bulb that stops answering is reported as not answering, quickly,
    never hung on; one that moved is found again at its new address;
  - a dropped packet is asked again, so one lost UDP packet isn't a miss;
  - the page's doors: GET lists every light with what it can do, POST
    changes it, an unknown light is a 404.
"""
from __future__ import annotations

import socket
import struct
import threading

import pytest
from flask import Flask

import home
from routes import home as home_route
from scripts import house
from tools.ear import lifx_light as lifx


class PretendBulbs:
    """One UDP socket playing any number of LIFX bulbs, each a target number
    with a label and a light state. `drop` counts packets to ignore before
    answering (a lossy Wi-Fi); `silent` stops it answering at all."""

    def __init__(self, bulbs):
        self.bulbs = {target: {"label": label, "product": product, "hue": 0, "saturation": 0,
                               "brightness": 65535, "kelvin": 3500, "power": 0}
                      for target, label, product in bulbs}
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.drop = 0
        self.silent = False
        self.seen = []
        self._running = True
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self._running = False
        self.sock.close()

    def _reply(self, address, target, packet, message_type, payload=b""):
        out = lifx.build_packet(message_type, payload, target=target, source=packet["source"],
                                sequence=packet["sequence"])
        self.sock.sendto(out, address)

    def _serve(self):
        while self._running:
            try:
                data, address = self.sock.recvfrom(1024)
            except OSError:
                return
            packet = lifx.parse_packet(data)
            self.seen.append(packet["type"])
            if self.silent:
                continue
            if self.drop:
                self.drop -= 1
                continue
            wants_ack = data[22] & 2
            targets = list(self.bulbs) if packet["target"] == 0 else [packet["target"]]
            for target in targets:
                bulb = self.bulbs.get(target)
                if bulb is None:
                    continue
                kind = packet["type"]
                if kind == lifx.GET_SERVICE:
                    self._reply(address, target, packet, lifx.STATE_SERVICE, struct.pack("<BI", 1, self.port))
                elif kind == lifx.GET_LABEL:
                    self._reply(address, target, packet, lifx.STATE_LABEL, bulb["label"].encode().ljust(32, b"\0"))
                elif kind == lifx.GET_VERSION:
                    self._reply(address, target, packet, lifx.STATE_VERSION, struct.pack("<III", 1, bulb["product"], 0))
                elif kind == lifx.LIGHT_GET:
                    self._reply(address, target, packet, lifx.LIGHT_STATE, struct.pack(
                        "<HHHHhH32sQ", bulb["hue"], bulb["saturation"], bulb["brightness"], bulb["kelvin"], 0,
                        bulb["power"], bulb["label"].encode(), 0))
                elif kind == lifx.SET_COLOR:
                    _r, bulb["hue"], bulb["saturation"], bulb["brightness"], bulb["kelvin"], _d = struct.unpack(
                        "<BHHHHI", packet["payload"])
                elif kind == lifx.SET_POWER:
                    bulb["power"] = struct.unpack_from("<H", packet["payload"])[0]
                if wants_ack:
                    self._reply(address, target, packet, lifx.ACKNOWLEDGEMENT)


@pytest.fixture
def bulbs(data_dir, monkeypatch):
    pretend = PretendBulbs([(0xAA0000000001, "Lamp", 181), (0xAA0000000002, "Living Room", 10)])
    monkeypatch.setattr(home.LifxDriver, "broadcast", ("127.0.0.1", pretend.port))
    yield pretend
    pretend.close()


def test_a_light_set_by_name_reads_back_as_what_was_set_and_all_means_every_light(bulbs, capsys):
    assert house.main(["set", "lamp", "--brightness", "30", "--colour", "amber"]) == 0
    lamp = home.find("Lamp")[0]
    state = home.DRIVERS["lifx"].state(lamp)
    assert state["power"] is True, "asking for a brightness turns a light that was off on"
    assert (round(state["hue"]), round(state["brightness"], 2), round(state["saturation"], 1)) == (40, 0.3, 0.9)
    assert "Lamp: on, 30%" in capsys.readouterr().out

    assert house.main(["set", "all", "--off"]) == 0
    assert all(light["state"]["power"] is False for light in home.lights())
    assert "Lamp: off; Living Room: off" in capsys.readouterr().out

    # A white-only bulb takes warmth, keeps to its own range, and ignores hue.
    living_room = home.change("living", kelvin=9000, hue=200)[0]
    assert living_room["capabilities"]["colour"] is False
    assert living_room["state"]["kelvin"] == 6500 and living_room["state"]["saturation"] == 0


def test_the_lights_are_searched_for_once_and_then_remembered(bulbs):
    home.lights()
    searches = bulbs.seen.count(lifx.GET_SERVICE)
    home.lights()
    home.change("all", power=True)
    assert bulbs.seen.count(lifx.GET_SERVICE) == searches == 1


def test_one_dropped_packet_is_asked_again_not_counted_as_a_miss(bulbs):
    home.lights()
    bulbs.drop = 1
    assert home.change("lamp", power=True)[0]["state"]["power"] is True


def test_a_light_that_stops_answering_is_said_to_quickly_and_one_that_moved_is_found_again(bulbs, capsys):
    import time
    home.lights()
    bulbs.silent = True
    started = time.monotonic()
    assert house.main(["set", "lamp", "--on"]) == 1
    assert time.monotonic() - started < 6, "an unanswered bulb is given up on, not hung on"
    assert "Lamp: not answering" in capsys.readouterr().out

    # The router gives the bulbs a new address: the old one goes quiet, the
    # search finds them at the new one, and the change still lands.
    moved = PretendBulbs([(0xAA0000000001, "Lamp", 181)])
    try:
        home.LifxDriver.broadcast = ("127.0.0.1", moved.port)
        assert home.change("lamp", power=True)[0]["state"]["power"] is True
        assert home.find("lamp")[0]["port"] == moved.port
    finally:
        moved.close()


def test_a_name_that_is_no_light_says_which_lights_there_are(bulbs, capsys):
    assert house.main(["set", "kitchen", "--off"]) == 1
    assert "there is Lamp, Living Room" in capsys.readouterr().err


@pytest.fixture
def page(bulbs):
    app = Flask(__name__)
    app.config.update(TESTING=True)
    home_route.register(app)
    return app.test_client()


def test_the_light_page_lists_each_light_with_what_it_can_do_and_changes_it(page):
    lights = page.get("/api/home/lights").get_json()["lights"]
    assert [(light["label"], light["capabilities"]["colour"]) for light in lights] == [
        ("Lamp", True), ("Living Room", False)]
    assert lights[0]["capabilities"]["kelvin_min"] == 1500 and lights[0]["state"]["power"] is False

    lamp_id = lights[0]["id"]
    changed = page.post(f"/api/home/lights/{lamp_id}", json={"power": True, "brightness": 0.5, "hue": 120,
                                                             "saturation": 1}).get_json()["lights"]
    assert len(changed) == 1 and changed[0]["state"]["power"] is True
    assert round(changed[0]["state"]["hue"]) == 120 and round(changed[0]["state"]["brightness"], 2) == 0.5

    both = page.post("/api/home/lights/all", json={"power": False}).get_json()["lights"]
    assert [light["state"]["power"] for light in both] == [False, False]


def test_the_light_page_refuses_an_unknown_light_and_a_change_that_is_not_one(page):
    assert page.post("/api/home/lights/nosuchbulb", json={"power": True}).status_code == 404
    assert page.post("/api/home/lights/all", json={"brightness": "very"}).status_code == 400
    assert page.post("/api/home/lights/all", json={}).status_code == 400
