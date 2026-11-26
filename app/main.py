from flask import Flask, render_template, jsonify, request, send_from_directory
from scanner import scan_all, scan_server, apply_updates
import json
import os
from pathlib import Path
from cryptography.fernet import Fernet

app = Flask(__name__)

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_FILE = DATA_DIR / "servers.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
KEY_FILE = DATA_DIR / ".key"


def get_cipher():
    if not KEY_FILE.exists():
        KEY_FILE.write_bytes(Fernet.generate_key())
    return Fernet(KEY_FILE.read_bytes())


def encrypt(value: str) -> str:
    if not value:
        return ""
    return get_cipher().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    if not value:
        return ""
    try:
        return get_cipher().decrypt(value.encode()).decode()
    except Exception:
        return value


def load_servers() -> list:
    if not CONFIG_FILE.exists():
        return []
    data = json.loads(CONFIG_FILE.read_text())
    return data if isinstance(data, list) else []


def save_servers(servers: list):
    CONFIG_FILE.write_text(json.dumps(servers, indent=2))


def load_settings() -> dict:
    defaults = {"scan_interval": 300, "theme": "dark"}
    if not SETTINGS_FILE.exists():
        return defaults
    try:
        saved = json.loads(SETTINGS_FILE.read_text())
        defaults.update(saved)
    except Exception:
        pass
    return defaults


def save_settings(settings: dict):
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2))


def server_to_scanner_cfg(server: dict) -> dict:
    cfg = {
        "name": server.get("name", server.get("host", "")),
        "host": server.get("host", ""),
        "port": server.get("port", 22),
        "user": server.get("user", "root"),
    }
    if server.get("auth_type") == "password" and server.get("password"):
        cfg["password"] = decrypt(server["password"])
    elif server.get("key_path"):
        cfg["key_path"] = server["key_path"]
    else:
        cfg["key_path"] = "/data/ssh_keys/id_rsa"
    return cfg


def server_for_api(server: dict) -> dict:
    s = dict(server)
    if "password" in s:
        s["password"] = "••••••••" if s["password"] else ""
    return s


@app.route("/")
def dashboard():
    return render_template("dashboard.html")


@app.route("/api/servers", methods=["GET"])
def api_get_servers():
    return jsonify([server_for_api(s) for s in load_servers()])


@app.route("/api/servers", methods=["POST"])
def api_add_server():
    data = request.json
    if not data or not data.get("host"):
        return jsonify({"error": "Host is verplicht"}), 400

    servers = load_servers()
    name = data.get("name") or data["host"]
    if any(s.get("name", s.get("host")) == name for s in servers):
        return jsonify({"error": "Server met deze naam bestaat al"}), 400

    server = {
        "name": name,
        "host": data["host"],
        "port": int(data.get("port", 22)),
        "user": data.get("user", "root"),
        "auth_type": data.get("auth_type", "key"),
    }
    if server["auth_type"] == "password" and data.get("password"):
        server["password"] = encrypt(data["password"])
    if data.get("key_path"):
        server["key_path"] = data["key_path"]

    servers.append(server)
    save_servers(servers)
    return jsonify(server_for_api(server)), 201


@app.route("/api/servers/<name>", methods=["PUT"])
def api_update_server(name):
    data = request.json
    servers = load_servers()
    for i, s in enumerate(servers):
        if s.get("name", s.get("host")) == name:
            s["host"] = data.get("host", s["host"])
            s["port"] = int(data.get("port", s.get("port", 22)))
            s["user"] = data.get("user", s.get("user", "root"))
            s["auth_type"] = data.get("auth_type", s.get("auth_type", "key"))
            if data.get("name"):
                s["name"] = data["name"]
            if s["auth_type"] == "password" and data.get("password") and data["password"] != "••••••••":
                s["password"] = encrypt(data["password"])
            if data.get("key_path"):
                s["key_path"] = data["key_path"]
            servers[i] = s
            save_servers(servers)
            return jsonify(server_for_api(s))
    return jsonify({"error": "Server niet gevonden"}), 404


@app.route("/api/servers/<name>", methods=["DELETE"])
def api_delete_server(name):
    servers = load_servers()
    servers = [s for s in servers if s.get("name", s.get("host")) != name]
    save_servers(servers)
    return jsonify({"ok": True})


@app.route("/api/scan")
def api_scan():
    servers = load_servers()
    cfgs = [server_to_scanner_cfg(s) for s in servers]
    from scanner import scan_all as _scan_all, scan_server as _scan
    from concurrent.futures import ThreadPoolExecutor, as_completed
    results = []
    with ThreadPoolExecutor(max_workers=min(len(cfgs), 10) if cfgs else 1) as pool:
        futures = {pool.submit(_scan, c): c for c in cfgs}
        for f in as_completed(futures):
            results.append(f.result().__dict__)
    results.sort(key=lambda s: s.get("name", ""))
    return jsonify(results)


@app.route("/api/scan/<server_name>")
def api_scan_one(server_name):
    servers = load_servers()
    for s in servers:
        if s.get("name", s.get("host")) == server_name:
            info = scan_server(server_to_scanner_cfg(s))
            return jsonify(info.__dict__)
    return jsonify({"error": "Server niet gevonden"}), 404


@app.route("/api/update/<server_name>", methods=["POST"])
def api_update(server_name):
    security_only = request.json.get("security_only", False) if request.json else False
    servers = load_servers()
    for s in servers:
        if s.get("name", s.get("host")) == server_name:
            result = apply_updates(server_to_scanner_cfg(s), security_only=security_only)
            return jsonify({"result": result})
    return jsonify({"error": "Server niet gevonden"}), 404


@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    return jsonify(load_settings())


@app.route("/api/settings", methods=["PUT"])
def api_update_settings():
    data = request.json
    settings = load_settings()
    settings.update(data)
    save_settings(settings)
    return jsonify(settings)


@app.route("/api/test-connection", methods=["POST"])
def api_test_connection():
    data = request.json
    cfg = {
        "name": "test",
        "host": data.get("host", ""),
        "port": int(data.get("port", 22)),
        "user": data.get("user", "root"),
    }
    if data.get("auth_type") == "password":
        cfg["password"] = data.get("password", "")
    elif data.get("key_path"):
        cfg["key_path"] = data["key_path"]
    else:
        cfg["key_path"] = "/data/ssh_keys/id_rsa"

    info = scan_server(cfg)
    if info.status == "online":
        return jsonify({"success": True, "hostname": info.hostname, "os": info.ubuntu_version})
    return jsonify({"success": False, "error": info.error})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=os.environ.get("DEBUG", "false").lower() == "true")
