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
if (!body || typeof body.key !== "string" || !own(entries, body.key)) return reply(400, {error:"Nieznana funkcja."});
const e = entries[body.key];
let v = body.value;
if (!e.set || !valid(e, v)) return reply(400, {error:"Sprawdź zakres i typ wartości."});
if (!connected || (e.online && states[e.online] !== "online")) return reply(409, {error:"Brak połączenia ze sterownikiem."});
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

