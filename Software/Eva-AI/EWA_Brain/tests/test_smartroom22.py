import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from modules.brain import Brain
from modules.smartroom import MQTTLights, AVAILABILITY
from modules.led_scenes import parse_scene, TOPIC
from test_mqtt_lights import Client


class Scenes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        projects = root / "projects.json"
        projects.write_text('{"schema_version":1,"projects":[]}')
        self.client = Client()
        self.lights = MQTTLights({"host":"test"}, self.client, timeout=.004)
        self.brain = Brain(projects, root / "db", Mock(side_effect=AssertionError("Model")), self.lights)
        self.addCleanup(self.lights.close)

    def simulate(self, ok=True, stale=False, wrong=False):
        def publish(topic, value, **opts):
            data=json.loads(value)
            self.assertEqual(opts, {"qos":0, "retain":False})
            self.assertEqual(topic, TOPIC+"/set")
            self.client.published.append(data)
            ack={"id":"other" if wrong else data["id"], "ok":ok}
            self.client.message(TOPIC+"/ack", json.dumps(ack), stale)
            return SimpleNamespace(rc=0)
        self.client.publish=publish

    def test_bedtime(self):
        self.simulate()
        for text, seconds in [("Ewa, dobranoc!",1800),("dobra noc",1800),
                              ("dobranoc przez trzydzieści sekund",30),("dobranoc na 10 minut",600)]:
            answer=self.brain.handle(text)
            self.assertEqual(answer["device_status"],"confirmed")
            data=self.client.published[-1]
            self.assertEqual((data['effect'],data['target'],data['duration_s']),("sleep","both",seconds))
        self.assertEqual(len(self.client.published),4)

    def test_others(self):
        self.simulate()
        for phrase,effect,target in [("włącz ognisko na obu paskach","fire","both"),
                ("ustaw wschód słońca przy łóżku","sunrise","bed"),
                ("włącz kominek na półce","fireplace","shelf"),
                ("uruchom test kolorów","sequence","both"),
                ("włącz zorzę polarną na pięć minut na półce","aurora","shelf")]:
            self.assertEqual(self.brain.handle(phrase)["device_status"],"confirmed")
            data=self.client.published[-1]
            self.assertEqual((data['effect'],data['target']),(effect,target))

    def test_ack(self):
        for opts, expected in [({"stale":True},"sent_unconfirmed"),({"wrong":True},"sent_unconfirmed"),
                               ({"ok":False},"rejected")]:
            self.simulate(**opts)
            self.assertEqual(self.brain.handle("dobranoc")["device_status"],expected)
        self.client.message(AVAILABILITY,"offline")
        self.assertEqual(self.brain.handle("dobranoc")["device_status"],"offline")
        self.assertEqual(len(self.client.published),3)

    def test_negative(self):
        for text in ["nie włączaj ogniska", "życzę ci dobranoc", "wyłącz ognisko jutro",
                     "dobranoc za pięć minut","co znaczy dobranoc","włącz ognisko i zgaś półkę",
                     "włącz alarm","ustaw budzik na siódmą"]:
            self.assertIsNone(parse_scene(text))
        self.assertIn("error",parse_scene("dobranoc na 0 minut"))

    def test_shelf_colour(self):
        self.brain.handle("ustaw półkę na niebiesko")
        self.assertEqual(self.client.published[0][:2],("smartroom/workshop/led_shelf/color/set","0000FF"))

    def test_lamp_calibration_no_pulse(self):
        base="smartroom/workshop/lamp/"
        self.client.message(base+"availability","online")
        for text in ["ustaw kąt serwa lampki na osiemdziesiąt pięć stopni","ustaw kąt serwa na 90"]:
            self.assertEqual(self.brain.handle(text)["device_status"],"confirmed")
        self.assertEqual([(t,v) for t,v,_ in self.client.published],[(base+"press_angle/set","85"),(base+"press_angle/set","90")])
        self.client.published.clear()
        for text in ["ustaw kąt serwa na 40","ustaw kąt serwa na 121","nie ustawiaj kąta serwa na 90 stopni"]:
            self.assertNotEqual(self.lights.catalog.parse(text) or {},{"action":"write","key":"lamp_angle","value":90})
        self.client.message(base+"availability","offline")
        self.assertEqual(self.brain.handle("ustaw kąt serwa na 75 stopni")["device_status"],"offline")
        self.assertFalse(self.client.published)
