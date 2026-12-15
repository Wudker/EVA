"""Lamp button, voice routes, selective flow upgrade and Wi-Fi gateway."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "nodered"))
import build_flow
import update_flow
from modules.topic_catalog import TopicCatalog


class RemotePanelTests(unittest.TestCase):
    def test_selective_upgrade_keeps_custom_nodes_and_broker_settings(self):
        flow = build_flow.build(TopicCatalog())
        old = copy.deepcopy(flow)
        broker = next(n for n in old if n["type"] == "mqtt-broker")
        broker["broker"] = "my-broker"
        custom = {"id":"custom", "type":"comment", "z":build_flow.uid("tab"), "name":"Moja notatka"}
        old.append(custom)
        changed = update_flow.merge(old, flow)
        self.assertIn(custom, changed)
        self.assertEqual(next(n for n in changed if n["type"] == "mqtt-broker")["broker"], "my-broker")
        self.assertEqual(update_flow.merge(changed, flow), changed)

    def test_upgrade_rejects_route_collisions_and_invalid_files(self):
        flow = build_flow.build(TopicCatalog())
        for data in ({}, [{"id":"x"}, {"id":"x"}],
                     [{"id":"other", "type":"http in", "method":"get", "url":"/ewa/voice"}]):
            with self.subTest(data=data), self.assertRaises(ValueError):
                update_flow.merge(data, flow)

    def test_upgrade_makes_private_exact_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "flows.json"
            before = b'[{"id":"custom","type":"comment"}]'
            path.write_bytes(before)
            backup = update_flow.update(path)
            self.assertEqual(backup.read_bytes(), before)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertIsNone(update_flow.update(path))

    def test_install_plan_is_scoped_and_enables_control_service(self):
        result = subprocess.run(["bash", str(HERE / "update_panel_remote.sh"), "--dry-run"],
                                text=True, capture_output=True, check=True)
        for value in ("enable ewa-voice-control.service", "voice_control.py", "EWA_ALLOW=home", "update_flow.py"):
            self.assertIn(value, result.stdout)
        for value in ("sudo reboot", "restart mosquitto", "PGA Capture Volume", "pkill"):
            self.assertNotIn(value, result.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node.js needed")
    def test_router_button_and_voice_contract(self):
        flow = build_flow.build(TopicCatalog())
        script = r'''
const nodes=JSON.parse(require('fs').readFileSync(0,'utf8'));
const assert=require('node:assert/strict');
const route=nodes.find(n=>n.name==='Katalog, stany i walidacja');
const fn=new Function('msg','context',route.func), ctx=new Map();
new Function('context',route.initialize)(ctx);
const get=()=>fn({req:{method:'GET'}},ctx)[0].payload;
const post=value=>fn({req:{method:'POST',headers:{'x-ewa':'panel'}},payload:{key:'desk_lamp_button',value}},ctx);
assert.equal(post('1')[0].statusCode,409);
fn({status:{fill:'green'}},ctx);
const entry=get().entries.desk_lamp_button;
assert.equal(fn({topic:entry.state,payload:'0',retain:true},ctx),null);
assert.equal(get().states.desk_lamp_button,'0');
assert.equal(post('0')[0].statusCode,400);
let result=post('1');
assert.deepEqual(result[1],{topic:'smartroom/workshop/lamp/set',payload:'1',qos:0,retain:false});
assert.equal(post('1')[0].statusCode,409); // server-side double-click guard
assert.equal(get().cooldowns.desk_lamp_button,true);
ctx.set('buttonPending',{});
fn({topic:entry.state,payload:'1',retain:false},ctx);
assert.equal(post('1')[0].statusCode,409);
fn({topic:entry.state,payload:'0',retain:false},ctx);
assert.equal(post('1')[0].statusCode,202);
const voice=nodes.find(n=>n.name==='Polecenia nasłuchu');
const v=new Function('msg',voice.func);
assert.equal(v({req:{method:'POST',headers:{}},payload:{action:'start'}})[0].statusCode,403);
assert.equal(v({req:{method:'POST',headers:{'x-ewa':'panel'}},payload:{action:'shell'}})[0].statusCode,400);
for(const action of ['start','stop','listen']) {
 const response=v({req:{method:'POST',headers:{'x-ewa':'panel'}},payload:{action,command:'ignored'}});
 assert.deepEqual(JSON.parse(response[1].payload),{action});
 assert.equal(response[1].method,'POST');
}
const http=nodes.find(n=>n.name==='Klient głosowy na Pi 3');
assert.equal(http.url,'http://127.0.0.1:8765/control');
assert.deepEqual(nodes.filter(n=>n.type==='http in'&&n.url==='/ewa/voice').map(n=>n.method).sort(),['get','post']);
const vr=new Function('msg',nodes.find(n=>n.name==='Stan nasłuchu').func);
assert.equal(vr({statusCode:'ECONNREFUSED',payload:''}).statusCode,503);
'''
        subprocess.run(["node", "-e", script], input=json.dumps(flow), text=True, check=True)

    @unittest.skipUnless(shutil.which("node"), "Node.js needed")
    def test_wifi_gateway_forwards_only_fixed_voice_actions(self):
        script = r'''
const assert=require('node:assert/strict'),http=require('node:http');
const {panel}=require(process.argv[1]);
(async()=>{
 let received=[];
 const upstream=http.createServer((req,res)=>{let b='';req.on('data',d=>b+=d);req.on('end',()=>{
 received.push([req.method,req.url,b]); res.writeHead(200,{'Content-Type':'application/json'});res.end('{"state":"off","running":false}');});});
 await new Promise(r=>upstream.listen(0,'127.0.0.1',r));
 const gateway=panel(()=>true,upstream.address().port);
 await new Promise(r=>gateway.listen(0,'127.0.0.1',r));
 const request=(path,body,origin='http://192.168.0.34:1880')=>new Promise((resolve,reject)=>{
 const data=body===null?null:JSON.stringify(body);
 const req=http.request({host:'127.0.0.1',port:gateway.address().port,path,method:data?'POST':'GET',headers:{Host:'192.168.0.34:1880',Origin:origin,'X-EWA':'panel','Content-Type':'application/json',...(data?{'Content-Length':Buffer.byteLength(data)}:{})}},res=>{res.resume();res.on('end',()=>resolve(res.statusCode));});req.on('error',reject);req.end(data);});
 try {
 assert.equal(await request('/ewa/voice',null),200);
 assert.equal(await request('/ewa/voice',{action:'listen',command:'ignored'}),200);
 assert.deepEqual(JSON.parse(received[1][2]),{action:'listen'});
 assert.equal(await request('/ewa/voice',{action:'shell'}),400);
 assert.equal(await request('/ewa/voice',{action:'start'},'http://foreign.example'),403);
 assert.equal(await request('/flows',null),404);
 assert.equal(received.length,2);
 } finally {gateway.closeAllConnections();gateway.close();upstream.closeAllConnections();upstream.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
'''
        subprocess.run(["node", "-e", script, str(HERE / "panel_lan/panel.cjs")], check=True, timeout=15)


if __name__ == "__main__":
    unittest.main()
