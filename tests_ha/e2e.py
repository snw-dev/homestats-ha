"""End to end: starts a real Home Assistant, sets HomeStats up over its API and
checks what a webhook receives.

Linux only: `<venv>/bin/python tests_ha/e2e.py` from the repo root. Uses a
temporary config folder and only listens on 127.0.0.1.
"""
import json
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HA = "http://127.0.0.1:18123"
CLIENT = f"{HA}/"
CPU, MEM, POWER = "sensor.system_monitor_processor_use", "sensor.system_monitor_memory_usage", "sensor.power"
reports: queue.Queue = queue.Queue()
token = ""


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        reports.put((self.path, self.headers.get("Authorization"), body))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def call(path, body=None, form=False):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    data = None
    if body is not None:
        data = (urllib.parse.urlencode(body) if form else json.dumps(body)).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(HA + path, data, headers), timeout=30) as res:
            return json.load(res)
    except urllib.error.HTTPError as err:
        raise AssertionError(f"{path}: {err.code} {err.read().decode()[:400]}") from err


def wait_report(check, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        try:
            report = reports.get(timeout=1)
        except queue.Empty:
            continue
        if check(*report):
            return report[2]
    raise AssertionError("expected report did not arrive")


def suggested(form, key):
    field = next(f for f in form["data_schema"] if f["name"] == key)
    return (field.get("description") or {}).get("suggested_value")


def run(proc, hook):
    global token
    for _ in range(240):
        assert proc.poll() is None, "Home Assistant stopped"
        try:
            call("/api/onboarding")
            break
        except (OSError, AssertionError):
            time.sleep(0.5)
    code = call("/api/onboarding/users", {
        "client_id": CLIENT, "name": "Test", "username": "test", "password": "test-only", "language": "en",
    })["auth_code"]
    token = call("/auth/token", {
        "grant_type": "authorization_code", "code": code, "client_id": CLIENT,
    }, form=True)["access_token"]
    print("Home Assistant", call("/api/config")["version"])

    for entity, value, unit in ((CPU, 12, "%"), (MEM, 48, "%"), (POWER, 230, "W")):
        call(f"/api/states/{entity}", {"state": str(value), "attributes": {"unit_of_measurement": unit}})

    flows, options = "/api/config/config_entries/flow", "/api/config/config_entries/options/flow"
    form = call(flows, {"handler": "homestats"})
    form = call(f"{flows}/{form['flow_id']}", {"target": "webhook", "url": f"{hook}/one", "scan_interval": 5})
    assert form.get("step_id") == "report", form
    assert suggested(form, "cpu_entity") == CPU, form
    done = call(f"{flows}/{form['flow_id']}", {"cpu_entity": CPU, "mem_entity": MEM})
    assert done["type"] == "create_entry", done
    entry_id = done["result"]["entry_id"]
    wait_report(lambda path, auth, body: body.get("cpu_pct") == 12 and body.get("mem_used_pct") == 48)
    wait_report(lambda path, auth, body: "cpu_pct" in body)
    print("setup and interval reports: ok")

    form = call(options, {"handler": entry_id})
    done = call(f"{options}/{form['flow_id']}", {"scan_interval": 5, "extra_entities": [POWER]})
    assert done["type"] == "create_entry", done
    body = wait_report(lambda path, auth, body: "extras" in body)
    assert "cpu_pct" not in body and "mem_used_pct" not in body, body
    form = call(options, {"handler": entry_id})
    assert not suggested(form, "cpu_entity"), form
    print("clear sensors in Configure: ok")

    form = call(flows, {"handler": "homestats", "entry_id": entry_id})
    assert form.get("step_id") == "reconfigure", form
    done = call(f"{flows}/{form['flow_id']}", {"target": "webhook", "url": f"{hook}/two", "token": "abc"})
    assert done.get("reason") == "reconfigure_successful", done
    wait_report(lambda path, auth, body: path == "/two" and auth == "Bearer abc" and "extras" in body)
    print("reconfigure: ok")


def main():
    server = HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(Path("custom_components"), Path(tmp, "custom_components"))
        Path(tmp, "configuration.yaml").write_text(
            "http:\n  server_host: 127.0.0.1\n  server_port: 18123\napi:\nconfig:\nonboarding:\n"
        )
        log = Path(tmp, "out.log")
        with log.open("w") as out:
            proc = subprocess.Popen([sys.executable, "-m", "homeassistant", "-c", tmp], stdout=out, stderr=out)
        try:
            run(proc, f"http://127.0.0.1:{server.server_port}")
        except BaseException:
            print(log.read_text()[-6000:])
            raise
        finally:
            proc.terminate()
            proc.wait(60)
        ours = [
            line for line in log.read_text().splitlines()
            if "homestats" in line and "has not been tested by Home Assistant" not in line
            and (" WARNING " in line or " ERROR " in line)
        ]
        assert not ours, "\n".join(ours)
    print("no warnings from homestats: ok")


if __name__ == "__main__":
    main()
