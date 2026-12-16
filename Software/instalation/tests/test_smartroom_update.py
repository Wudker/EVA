"""E.W.A. 2.2. Uruchomienie bez brokera, sprzętu ani konta Google."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "nodered"))
import build_flow
from modules.topic_catalog import TopicCatalog


class UpdateTests(unittest.TestCase):
    def plan(self, role):
        result = subprocess.run(["bash", str(HERE / "update_smartroom.sh"), role, "--dry-run"],
                                check=True, text=True, capture_output=True)
        return result.stdout

    def test_only_pi5_installs_daily_oauth(self):
        plan = self.plan("pi5")
        for value in ("OnCalendar=*-*-* 04:15:00 Europe/Warsaw", "Persistent=true",
                      "refresh_token.py --daily", "RestartPreventExitStatus=2",
                      "enable ewa-google-refresh.timer", "restart ewa-brain"):
            self.assertIn(value, plan)
        self.assertNotIn("--login", plan)
        self.assertNotIn("nodered.service", plan)
        pi3 = self.plan("pi3")
        self.assertIn("update_flow.py", pi3)
        self.assertNotIn("ewa-google-refresh", pi3)

    @unittest.skipUnless(shutil.which("node"), "Node.js needed")
    def test_panel_routes(self):
        nodes = build_flow.build(TopicCatalog())
        js = r"""
const nodes=JSON.parse(require('fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const route=nodes.find(n=>n.name==='Katalog, stany i walidacja');
const fn=new Function('msg','context',route.func), ctx=new Map();
new Function('context',route.initialize)(ctx);
const post=(key,value)=>fn({req:{method:'POST',headers:{'x-ewa':'panel'}},payload:{key,value}},ctx);
const scene=(props={})=>post('_scene',JSON.stringify({target:'both',sync_mode:'sync',effect:'sleep',duration_s:1800,...props}));
const {entries}=fn({req:{method:'GET'}},ctx)[0].payload;
const state=(key,payload)=>fn({topic:entries[key].state,payload,retain:true},ctx);
assert.equal(scene()[0].statusCode,409);
state('controller','online');
const basic=post('_both','1')[1];
assert.deepEqual(basic.map(item=>item.topic),[entries.bed_power.set,entries.shelf_power.set]);
assert.ok(basic.every(item=>item.payload==='1'&&!item.retain));
assert.equal(post('_both','2')[0].statusCode,400);
const message=scene()[1];
assert.equal(message.topic,'smartroom/workshop/led_controller/scene/set');
assert.equal(message.retain,false);
assert.equal(JSON.parse(message.payload).duration_s,1800);
for(const invalid of [{duration_s:0},{on_finish:"loop"},{brightness:101},{effect:'alarm'},
    {effect:'sequence',keyframes:[[1,'ffff00',40],[2,'000000',0]]},{target:'bad'},{sync_mode:'bad'}]){
    assert.equal(scene(invalid)[0].statusCode,400);
}
assert.equal(post('lamp_angle','80')[0].statusCode,409);
state('lamp_controller','online');
assert.equal(post('lamp_angle','40')[0].statusCode,400);
assert.equal(post('lamp_angle','121')[0].statusCode,400);
assert.deepEqual(post('lamp_angle','85')[1],
    {topic:'smartroom/workshop/lamp/press_angle/set',payload:'85',qos:0,retain:false});
state('desk_lamp_button','1');
assert.equal(post('lamp_angle','85')[0].statusCode,409);
"""
        subprocess.run(["node", "-e", js], input=json.dumps(nodes), text=True, check=True)
