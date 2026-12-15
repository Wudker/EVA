"use strict";
// Osobny proces. Gniazdo na wlan0 przekazuje systemd. Edytor zostaje na localhost.
const http = require("node:http");
const { isIPv4 } = require("node:net");

const host = "192.168.0.34:1880";
const origin = "http://" + host;
const routes = new Set(["GET /ewa", "GET /ewa/data", "POST /ewa/set", "GET /ewa/voice", "POST /ewa/voice"]);
const homeIP = ip => isIPv4(ip) && ip.startsWith("192.168.0.") &&
    !["0", "34", "255"].includes(ip.split(".")[3]);

function access(spec) {
    if (spec === "home") return homeIP;
    const ips = new Set(spec.split(","));
    if (![...ips].every(homeIP)) throw Error("Wybierz adresy urządzeń z sieci 192.168.0.0/24.");
    return ip => ips.has(ip);
}

function panel(allowed, port = 1880) {
    return http.createServer({headersTimeout: 8000, requestTimeout: 10000, maxHeaderSize: 8192}, (req, res) => {
        const h = req.headers, post = req.method === "POST";
        res.setHeader("Cache-Control", "no-store");
        res.setHeader("X-Frame-Options", "DENY");
        res.setHeader("X-Content-Type-Options", "nosniff");
        res.setHeader("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'");
        function fail(code, error) {
            if (res.writableEnded || res.destroyed) return;
            res.writeHead(code, {"Content-Type": "application/json; charset=utf-8", Connection: "close"});
            res.end(JSON.stringify({error}));
        }
        if (!allowed(req.socket.remoteAddress) || h.host !== host ||
            (h.origin !== undefined && h.origin !== origin)) return fail(403, "Brak dostępu.");
        if (!routes.has(req.method + " " + req.url)) return fail(404, "Brak takiej strony.");
        if (h["transfer-encoding"] || h.upgrade || h["content-encoding"]) return fail(400, "Nieobsługiwane żądanie.");
        const size = Number(h["content-length"] || 0);
        if (size > 2048 || (!post && size)) return fail(413, "Niepoprawny rozmiar danych.");
        if (post && (h.origin !== origin || h["x-ewa"] !== "panel" ||
            h["content-type"]?.split(";")[0].trim().toLowerCase() !== "application/json")) {
            return fail(403, "Użyj przycisków panelu E.W.A.");
        }
        const chunks = [];
        req.on("data", chunk => chunks.push(chunk));
        req.on("error", () => res.destroy());
        req.on("end", () => {
            // Tworzymy nowy komunikat. Nie przekazujemy ciasteczek, autoryzacji ani adresów od klienta.
            let body;
            if (post) {
                try {
                    const input = JSON.parse(Buffer.concat(chunks).toString("utf8"));
                    if (req.url === "/ewa/voice") {
                        if (!input || !["start", "stop", "listen"].includes(input.action)) throw Error();
                        body = Buffer.from(JSON.stringify({action:input.action}));
                    } else {
                        const {key, value} = input;
                        if (typeof key !== "string" || typeof value !== "string") throw Error();
                        body = Buffer.from(JSON.stringify({key, value}));
                    }
                } catch { return fail(400, "Sprawdź polecenie."); }
            }
            const headers = post ? {"X-EWA": "panel", "Content-Type": "application/json", "Content-Length": body.length} : {};
            const unavailable = () => fail(502, "Panel Node-RED nie odpowiada. Odśwież za chwilę.");
            const up = http.request({host:"127.0.0.1", port, path:req.url, method:req.method, headers, agent:false}, reply => {
                const type = req.url === "/ewa" ? "text/html" : "application/json";
                if (![200, 202, 400, 403, 409, 503].includes(reply.statusCode) ||
                    reply.headers["content-type"]?.split(";")[0].toLowerCase() !== type) {
                    reply.resume();
                    return unavailable();
                }
                res.writeHead(reply.statusCode, {"Content-Type": type + "; charset=utf-8"});
                reply.on("error", () => res.destroy());
                reply.pipe(res);
            });
            up.setTimeout(5000, () => up.destroy(Error("timeout")));
            up.on("error", () => res.headersSent ? res.destroy() : unavailable());
            res.on("close", () => up.destroy());
            up.end(body);
        });
    });
}

if (require.main === module) {
    if (process.env.LISTEN_PID !== String(process.pid) || process.env.LISTEN_FDS !== "1")
        throw Error("Uruchom przez ewa-panel-lan.socket.");
    const server = panel(access(process.argv[2]));
    server.setTimeout(12000);
    server.listen({fd:3});
    // Zwolnij pamięć Pi 3 po zamknięciu stron. Gniazdo pozostaje aktywne w systemd.
    let last = Date.now();
    server.on("request", () => { last = Date.now(); });
    setInterval(() => { if (Date.now() - last > 60000) server.close(); }, 15000).unref();
}
module.exports = {panel, access};

