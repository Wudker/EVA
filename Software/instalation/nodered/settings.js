// E.W.A. 2.1 – nowa instalacja na Pi 3. Panel i edytor dostępne przez tunel SSH.
function local(req, res, next) {
    if (!/^(localhost|127\.0\.0\.1)(:\d+)?$/i.test(req.headers.host || "")) return res.sendStatus(403);
    if (req.headers.origin && req.headers.origin !== "http://" + req.headers.host) return res.sendStatus(403);
    next();
}
module.exports = {
    uiHost: "127.0.0.1",
    uiPort: 1880,
    flowFile: "flows.json",
    flowFilePretty: true,
    httpAdminMiddleware: local,
    httpNodeMiddleware: local,
    externalModules: {autoInstall: false},
    editorTheme: {projects: {enabled: false}},
    logging: {console: {level: "info", metrics: false, audit: false}}
};
