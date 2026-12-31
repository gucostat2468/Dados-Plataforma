"""Servidor HTTP local do painel (WASM/módulos/workers exigem http)."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import argparse, functools

def servir(pasta, porta=8765):
    pasta = Path(pasta).resolve()
    if not (pasta / "index.html").exists():
        raise FileNotFoundError(f"index.html não encontrado em {pasta}")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(pasta))
    with ThreadingHTTPServer(("127.0.0.1", porta), handler) as srv:
        print(f"Painel em http://127.0.0.1:{porta}/index.html")
        srv.serve_forever()

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("pasta"); ap.add_argument("--porta", type=int, default=8765)
    a = ap.parse_args(); servir(a.pasta, a.porta)
