"""Próby offline miksera, instalatora, panelu i kopii. Nie zmieniają systemu."""
from array import array
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "recovery"), str(HERE / "nodered")]
import build_flow
import diagnose_mic
import node_files
from modules.topic_catalog import DEFAULT_FILE, TopicCatalog


class Recovery21(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.catalog = self.root / "mqtt_topics.json"
        self.catalog.write_bytes(DEFAULT_FILE.read_bytes())

    def shell(self, name, *args):
        return subprocess.run(["bash", HERE / name, *args, "--dry-run"], capture_output=True,
                              text=True, check=True).stdout

    def test_scoped_update_and_full_recovery(self):
        plan = self.shell("update_pi3_21.sh")
        self.assertIn("nodered.service", plan)
        self.assertIn("RemainAfterExit=yes", plan)
        for word in ("ewa-usb", "mixer-loaded", "nmcli", "restart mosquitto", "setup_pi3"):
            self.assertNotIn(word, plan)
        self.assertIn("node-red@4", self.shell("recovery.sh", "pi3"))
        self.assertNotIn("node-red@4", self.shell("recovery.sh", "pi3", "--skip-node-red"))
        self.assertNotIn("nodered.service", self.shell("recovery.sh", "pi5"))
        self.assertIn('uiHost: "127.0.0.1"', (HERE / "nodered/settings.js").read_text())

    def mixer(self, *args):
        env = dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"], LOG=str(self.root / "log"))
        for name in ("amixer", "alsactl"):
            path = self.root / name
            path.write_text('''#!/bin/bash
echo "$0 $*" >> "$LOG"
if [[ $1 == -f && $3 == store ]]; then echo "saved" > "$2"; fi
''')
            path.chmod(0o700)
        script = (HERE / "recovery/alsa_init.sh").read_text().replace("dir=/etc/ewa-recovery", f'dir="{self.root}"')
        (self.root / "log").write_text("")
        subprocess.run(["bash", "-c", script, "alsa_init.sh", *args], env=env, check=True)
        return (self.root / "log").read_text()

    def test_first_boot_then_every_restart_preserves_gain(self):
        (self.root / "factory.state").write_text("factory")
        commands = self.mixer()
        self.assertIn("factory.state restore", commands)
        self.assertIn("PGA Capture Volume 40,40", commands)
        self.assertEqual((self.root / "mixer.state").stat().st_mode & 0o777, 0o600)
        (self.root / "mixer.state").write_text("own gain")
        (self.root / "mixer-loaded").touch()
        for _ in range(2):
            commands = self.mixer()
            self.assertIn("mixer.state restore seeed2micvoicec", commands)
            self.assertNotIn("PGA Capture Volume", commands)
            self.assertIn("Left PGA Mixer Line1L Switch on", commands)
            self.assertIn("Right PGA Mixer Line1R Switch on", commands)
            self.assertIn("Left PGA Mixer Mic2L Switch off", commands)
            self.assertIn("Right PGA Mixer Mic2R Switch off", commands)
            self.assertIn("PGA Capture Switch on,on", commands)
            self.assertEqual((self.root / "mixer.state").read_text(), "own gain")

    def test_manual_snapshot_and_repair_are_separate(self):
        (self.root / "mixer.state").write_text("before")
        commands = self.mixer("--save")
        self.assertNotIn(" restore ", commands)
        self.assertNotIn("cset", commands)
        self.assertEqual((self.root / "mixer.previous").read_text(), "before")
        self.assertIn("PGA Capture Volume 40,40", self.mixer("--repair"))

    def test_mic_diagnostic_rejects_dc_and_detects_clipping(self):
        def measure(samples):
            data = array("h", samples * 16000)
            if sys.byteorder == "big":
                data.byteswap()
            return diagnose_mic.analyze(data.tobytes())
        self.assertEqual(measure([2500]), (2500, 0, 0))
        self.assertEqual(measure([-100, 500]), (200, 300, 0))
        self.assertEqual(measure([-32768, 32767])[2], 1)
        with self.assertRaises(ValueError):
            diagnose_mic.analyze(b"\0")

    def test_existing_flow_is_preserved(self):
        path = self.root / "flows.json"
        self.assertTrue(build_flow.write_output(path, [{"id": "a"}], managed=True))
        self.assertTrue(build_flow.write_output(path, [{"id": "b"}], managed=True))
        path.write_text('[{"id": "custom"}]')
        self.assertFalse(build_flow.write_output(path, [{"id": "c"}], managed=True))
        self.assertEqual(json.loads(path.read_text())[0]["id"], "custom")

    def test_flow_has_only_declared_subscriptions_and_valid_connections(self):
        catalog = TopicCatalog(self.catalog)
        flow = build_flow.build(catalog)
        self.assertEqual({node["topic"] for node in flow if node["type"] == "mqtt in"}, set(catalog.states))
        ids = {node["id"] for node in flow}
        self.assertEqual(len(ids), len(flow))
        for node in flow:
            for outputs in node.get("wires", []):
                self.assertLessEqual(set(outputs), ids)
            if node["type"] == "mqtt out":
                self.assertEqual(node["retain"], "false")
        self.assertEqual([n["broker"] for n in flow if n["type"] == "mqtt-broker"], ["127.0.0.1"])

    @unittest.skipUnless(shutil.which("node"), "Test wymaga Node.js")
    def test_real_js_router_validates_commands_and_never_echoes_state(self):
        flow = build_flow.build(TopicCatalog(self.catalog))
        script = r'''
const nodes = JSON.parse(require("fs").readFileSync(0,"utf8"));
const assert = require("node:assert/strict");
const [page, route] = [1,2].map(n=>nodes.find(k=>k.type==="function" && k.outputs===n));
const html = new Function("msg",page.func)({}).payload;
new Function(html.split("<script>")[1].split("</script>")[0]);
const fn = new Function("msg","context",route.func);
const ctx = new Map();
new Function("context",route.initialize)(ctx);
const read = ()=>fn({req:{method:"GET"}},ctx)[0].payload;
const write = (key,value,headers={"x-ewa":"panel"})=>fn({req:{method:"POST",headers},payload:{key,value}},ctx);
const entries = read().entries;
assert.equal(write("bed_color","FF0000")[0].statusCode,409);
for(const [k,e] of Object.entries(entries)){
    const payload={button:"0",rgb:"FFC864",level:"90",switch:k==="shelf_comet"?"1":"0",integer:k==="lamp_angle"?"90":"6",
                   enum:k.endsWith("controller")?"online":k.endsWith("_order")?"RGB":"rainbow"}[e.type];
    assert.equal(fn({topic:e.state,payload,retain:true},ctx),null);
}
assert.equal(Object.keys(read().states).length,Object.keys(entries).length);
assert.deepEqual(write("bed_color","#a12123")[1], {topic:entries.bed_color.set,payload:"A12123",retain:false,qos:0});
assert.equal(write("bed_power","0",{})[0].statusCode,403);
for(const [k,v] of [["bed_color","#aa00"],["bed_period","11"],["bed_power","true"],["controller","online"],
                    ["shelf_current","rainbow"],["shelf_brightness","256"],["shelf_comet","0"],["__proto__","1"]])
    assert.equal(write(k,v)[1],null);
fn({topic:entries.controller.state,payload:"offline"},ctx);
assert.equal(write("bed_color","FF0000")[1],null);
fn({status:{fill:"red"}},ctx);
assert.deepEqual(read().states,{});
'''
        subprocess.run(["node", "-e", script], input=json.dumps(flow), text=True, check=True)

    def test_export_and_restore_only_whitelisted_node_files(self):
        source, target = self.root / "old", self.root / "new"
        source.mkdir()
        for name in ("flows.json", "flows_cred.json", ".config.runtime.json", ".ewa-managed", "noise"):
            (source / name).write_text(name)
        (source / "flows_link.json").symlink_to(source / "noise")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            node_files.collect(archive, source)
        with zipfile.ZipFile(buf) as archive:
            items = {name: archive.read(name) for name in archive.namelist()}
        files = node_files.checked(items, "pi3")
        self.assertEqual(set(files), {"flows.json","flows_cred.json",".config.runtime.json",".ewa-managed"})
        self.assertEqual(node_files.restore(files, target), target)
        self.assertEqual((target / "flows_cred.json").stat().st_mode & 0o777, 0o600)
        (target / "flows.json").write_text("custom")
        self.assertNotEqual(node_files.restore(files, target), target)
        self.assertEqual((target / "flows.json").read_text(), "custom")
        with self.assertRaises(ValueError):
            node_files.checked(items, "pi5")
        with self.assertRaises(ValueError):
            node_files.checked({"node-red/../settings.js": b"data"}, "pi3")


if __name__ == "__main__":
    unittest.main()

