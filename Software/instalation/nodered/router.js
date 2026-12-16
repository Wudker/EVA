// Kod węzła Function. Generator wstawia wcześniej stałą entries z katalogu JSON.
const states = context.get("states") || {};
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
function valid(e, v) {
    if (typeof v !== "string" || !v || v.length > 128) return false;
    switch (e.type) {
        case "switch": return Object.values(e.payloads || ["0", "1"]).includes(v);
        case "button": return v === "0" || v === "1";
        case "enum": return own(e.values, v);
        case "rgb": return /^#?[a-f0-9]{6}$/i.test(v);
        case "level": return /^\d{1,3}$/.test(v) && Number(v) <= 255;
        case "integer": return /^-?\d+$/.test(v) && Number(v) >= e.min && Number(v) <= e.max;
        case "number": return /^-?\d+(\.\d+)?([eE][+-]?\d+)?$/.test(v) && Number(v) >= e.min && Number(v) <= e.max;
        default: return false;
    }
}
if (!msg.req) {
    if (msg.status) {
        const connected = msg.status.fill === "green";
        context.set("connected", connected);
        if (!connected) context.set("states", {});
        return null;
    }
    const key = Object.keys(entries).find(k => entries[k].state === msg.topic);
    const v = String(msg.payload);
    if (key && valid(entries[key], v)) {
        states[key] = v;
        context.set("states", states);
        context.set("connected", true);
    }
    return null;  // Stan zatrzymany na brokerze nie może trafić na /set.
}
const connected = context.get("connected") === true;
function reply(code, body, command = null) {
    msg.headers = {"Content-Type":"application/json; charset=utf-8", "Cache-Control":"no-store"};
    msg.statusCode = code;
    msg.payload = body;
    return [msg, command];
}
const pending = context.get("buttonPending") || {};
const cooldowns = Object.fromEntries(Object.entries(pending).map(([k, t]) => [k, Date.now() - t < 1500]));
if (msg.req.method === "GET") return reply(200, {connected, entries, states, cooldowns});
if (msg.req.method !== "POST" || msg.req.headers["x-ewa"] !== "panel") return reply(403, {error:"Użyj panelu E.W.A."});
const body = msg.payload;
if (body && body.key === "_both") {
    if (!connected || states.controller!=="online") return reply(409,{error:"Brak sterownika LED."});
    if (!["0","1"].includes(body.value)) return reply(400,{error:"Błędne polecenie."});
    return reply(202,{accepted:true},[entries.bed_power,entries.shelf_power].map(e=>({
        topic:e.set, payload:body.value, qos:0, retain:false})));
}
if (body && body.key === "_scene") {
    if (!connected || states.controller !== "online") return reply(409, {error:"Sterownik LED jest niedostępny."});
    let v;
    try { v = JSON.parse(body.value); } catch { return reply(400,{error:"Błędny format sceny."}); }
    const invalid = () => reply(400,{error:"Sprawdź efekt, czas i parametry sceny."});
    if (!v || typeof v.effect !== "string" || !own(entries.bed_current.values,v.effect) ||
        ["unknown","alarm"].includes(v.effect) || !["bed","shelf","both"].includes(v.target)) return invalid();
    const scene = {target:v.target, effect:v.effect};
    if (v.target === "both") {
        if (!["independent","sync","mirror","combined"].includes(v.sync_mode)) return invalid();
        scene.sync_mode=v.sync_mode;
    }
    for (const key of ["duration_s","brightness","speed","intensity"]) {
        if (!(key in v)) continue;
        const time = key === "duration_s";
        if (!Number.isInteger(v[key]) || v[key] < (time?1:0) || v[key] > (time?86400:100)) return invalid();
        scene[key] = v[key];
    }
    for (const key of ["color","color_secondary"]) {
        if (!(key in v)) continue;
        if (!valid({type:"rgb"},v[key])) return invalid();
        scene[key] = v[key];
    }
    if ("direction" in v) {
        if (!["forward","reverse","center_out"].includes(v.direction)) return invalid();
        scene.direction=v.direction;
    }
    if(v.effect==="sequence"){
        if (!Array.isArray(v.keyframes) || v.keyframes.length<2 || v.keyframes.length>16) return invalid();
        let last=-1;
        for(const row of v.keyframes){
            if(!Array.isArray(row)||row.length!==3||!Number.isInteger(row[0])||row[0]<=last||
                (last<0 && row[0]!==0)||row[0]>86400||!valid({type:"rgb"},row[1])||
                !Number.isInteger(row[2])||row[2]<0||row[2]>100) return invalid();
            last=row[0];
        }
        if(scene.duration_s && scene.duration_s!==last) return invalid();
        scene.keyframes=v.keyframes;scene.duration_s=last;
    }
    if("transition_s" in v){
        if(!Number.isInteger(v.transition_s)||v.transition_s<0||v.transition_s>600) return invalid();
        scene.transition_s=v.transition_s;
    }
    const defaults={sunrise:1800,sunset:1800,sleep:1800,soft_on:3,soft_off:3,success:4,error:4,notification:4,countdown:60,pomodoro:1500};
    const length=scene.duration_s||defaults[v.effect]||0;
    if(length && scene.transition_s>length) return invalid();
    if("on_finish" in v){
        if(!length || !["off","restore","hold","loop","fade_out"].includes(v.on_finish) ||
           (["sleep","sunset","soft_off"].includes(v.effect) && v.on_finish!=="off")) return invalid();
        scene.on_finish=v.on_finish;
    }
    return reply(202,{accepted:true},{topic:"smartroom/workshop/led_controller/scene/set",
        payload:JSON.stringify(scene),qos:0,retain:false});
}
if (!body || typeof body.key !== "string" || !own(entries, body.key)) return reply(400, {error:"Nieznana funkcja."});
const e = entries[body.key];
let v = body.value;
if (!e.set || !valid(e, v)) return reply(400, {error:"Sprawdź zakres i typ wartości."});
if (!connected || (e.online && states[e.online] !== "online")) return reply(409, {error:"Brak połączenia ze sterownikiem."});
if (body.key==="desk_lamp_button" && states.lamp_controller==="offline")
    return reply(409,{error:"Sterownik lampki jest offline."});
if (body.key==="lamp_angle" && (!/^[1-9][0-9]{1,2}$/.test(v) || states.desk_lamp_button==="1" || cooldowns.desk_lamp_button))
    return reply(409,{error:"Podaj kąt bez zer z przodu i poczekaj na powrót ramienia."});
if (e.type === "button") {
    if (v !== "1") return reply(400, {error:"Przycisk przyjmuje tylko pojedyncze naciśnięcie."});
    if (states[body.key] === "1" || cooldowns[body.key]) return reply(409, {error:"Poczekaj na powrót ramienia lampki."});
    pending[body.key] = Date.now();
    context.set("buttonPending", pending);
}
if (e.keep_one && v === (e.payloads || ["0","1"])[0]) {
    const others = Object.keys(entries).filter(k => k !== body.key && entries[k].keep_one === e.keep_one);
    if (!others.some(k => states[k] === (entries[k].payloads || ["0","1"])[1]))
        return reply(409, {error:"Najpierw włącz inny efekt."});
}
if (e.type === "rgb") v = v.replace(/^#/, "").toUpperCase();
return reply(202, {accepted:true}, {topic:e.set, payload:v, qos:0, retain:false});

