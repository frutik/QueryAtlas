"""QueryAtlas local web app.

  .venv/bin/python app/server.py [--port 8765]    then open http://127.0.0.1:8765

Listens on 127.0.0.1 only: it reads any local file path you type in.
"""
import argparse
import http.server
import json
import pathlib
import threading
import traceback

import duckdb

import core

PAGE = pathlib.Path(__file__).with_name("index.html")
con = duckdb.connect()
lock = threading.Lock()  # one DuckDB connection, one request at a time
state = {"pop": None}


def api(route, body):
    if route == "/api/inspect":
        return core.inspect(con, body["path"])
    if route == "/api/load":
        state["pop"] = core.Population(con, body)
        return state["pop"].info
    pop = state["pop"]
    if route == "/api/strata":
        if pop is None:
            raise ValueError("load a population first")
        return pop.strata(body["cut_head"], body["cut_torso"])
    if route in ("/api/sample", "/api/export"):
        # The recipe carries its source, so this also works after a server restart with the page still open.
        pop, st, sample = core.run(body, con, pop)
        state["pop"] = pop
        if route == "/api/export":
            return {"csv": core.to_csv(sample["rows"]), "recipe": {**body, "population": pop.info}}
        return {"strata": st, **sample}
    raise KeyError(route)


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            with lock:
                self._send(200, api(self.path, body))
        except KeyError as e:
            self._send(400, {"error": f"missing or unknown: {e}"})
        except (ValueError, duckdb.Error) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # keep the server alive; show the error in the page
            traceback.print_exc()
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    port = ap.parse_args().port
    print(f"QueryAtlas on http://127.0.0.1:{port}")
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
