if (![200,202,400,403,409,503].includes(msg.statusCode) || !msg.payload || typeof msg.payload !== "object") {
    msg.statusCode = 503;
    msg.payload = {error:"Obsługa nasłuchu jest niedostępna. Sprawdź instalację usługi na Pi 3."};
}
msg.headers = {"Content-Type":"application/json; charset=utf-8", "Cache-Control":"no-store"};
return msg;
