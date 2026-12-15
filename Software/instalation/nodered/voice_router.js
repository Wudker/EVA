// Only fixed local actions. Never accept a command, filename or URL from a browser.
function reject(code, error) {
    msg.statusCode = code;
    msg.headers = {"Content-Type":"application/json; charset=utf-8", "Cache-Control":"no-store"};
    msg.payload = {error};
    return [msg, null];
}
if (msg.req.method === "GET") {
    msg.payload = "";
} else if (msg.req.method === "POST" && msg.req.headers["x-ewa"] === "panel") {
    if (!msg.payload || !["start", "stop", "listen"].includes(msg.payload.action))
        return reject(400, "Nieznane polecenie nasłuchu.");
    msg.payload = JSON.stringify({action:msg.payload.action});
} else return reject(403, "Użyj panelu Ewy.");
msg.method = msg.req.method;
msg.headers = {"Content-Type":"application/json", "X-EWA":"panel"};
msg.requestTimeout = 4000;
return [null, msg];
