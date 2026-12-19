// Panel address for tests: HERA_BIND (default 127.0.0.1:8787), the same variable the server reads.
const bind = process.env.HERA_BIND || "127.0.0.1:8787";
const cut = bind.lastIndexOf(":");
const host = bind.slice(0, cut), port = Number(bind.slice(cut + 1));
module.exports = { host, port, origin: `http://${host}:${port}` };
