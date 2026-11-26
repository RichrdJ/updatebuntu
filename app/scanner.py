import paramiko
import yaml
import socket
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed


@dataclass
class ServerInfo:
    name: str
    host: str
    status: str = "unknown"
    hostname: str = ""
    ubuntu_version: str = ""
    kernel: str = ""
    uptime: str = ""
    cpu_usage: float = 0.0
    memory_total: str = ""
    memory_used: str = ""
    memory_percent: float = 0.0
    disk_usage: list = field(default_factory=list)
    open_ports: list = field(default_factory=list)
    pending_updates: int = 0
    security_updates: int = 0
    update_list: list = field(default_factory=list)
    running_services: list = field(default_factory=list)
    last_scan: str = ""
    reboot_required: bool = False
    load_average: str = ""
    logged_in_users: list = field(default_factory=list)
    docker_containers: list = field(default_factory=list)
    error: str = ""


def load_config(config_path: str = "/config/servers.yml") -> dict:
    path = Path(config_path)
    if not path.exists():
        return {"servers": []}
    with open(path) as f:
        return yaml.safe_load(f) or {"servers": []}


def ssh_connect(host: str, port: int, user: str, key_path: str | None, password: str | None, timeout: int = 10) -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {"hostname": host, "port": port, "username": user, "timeout": timeout}
    if key_path:
        kwargs["key_filename"] = key_path
    elif password:
        kwargs["password"] = password
    client.connect(**kwargs)
    return client


def run_cmd(client: paramiko.SSHClient, cmd: str, timeout: int = 30) -> str:
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    return stdout.read().decode("utf-8", errors="replace").strip()


def scan_server(server_cfg: dict) -> ServerInfo:
    info = ServerInfo(
        name=server_cfg.get("name", server_cfg["host"]),
        host=server_cfg["host"],
    )
    try:
        client = ssh_connect(
            host=server_cfg["host"],
            port=server_cfg.get("port", 22),
            user=server_cfg.get("user", "root"),
            key_path=server_cfg.get("key_path"),
            password=server_cfg.get("password"),
        )
    except Exception as e:
        info.status = "offline"
        info.error = str(e)
        info.last_scan = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return info

    try:
        info.status = "online"
        info.hostname = run_cmd(client, "hostname")
        info.ubuntu_version = run_cmd(client, "lsb_release -ds 2>/dev/null || cat /etc/os-release | grep PRETTY_NAME | cut -d= -f2 | tr -d '\"'")
        info.kernel = run_cmd(client, "uname -r")
        info.uptime = run_cmd(client, "uptime -p 2>/dev/null || uptime")
        info.load_average = run_cmd(client, "cat /proc/loadavg | awk '{print $1, $2, $3}'")

        cpu_line = run_cmd(client, "top -bn1 | grep 'Cpu(s)' | head -1")
        if cpu_line:
            idle_match = re.search(r'(\d+[.,]\d+)\s*id', cpu_line)
            if idle_match:
                idle = float(idle_match.group(1).replace(",", "."))
                info.cpu_usage = round(100.0 - idle, 1)

        mem = run_cmd(client, "free -h | grep Mem")
        if mem:
            parts = mem.split()
            if len(parts) >= 3:
                info.memory_total = parts[1]
                info.memory_used = parts[2]
        mem_pct = run_cmd(client, "free | grep Mem | awk '{printf \"%.1f\", $3/$2 * 100}'")
        if mem_pct:
            try:
                info.memory_percent = float(mem_pct)
            except ValueError:
                pass

        disk_raw = run_cmd(client, "df -h --output=source,size,used,avail,pcent,target -x tmpfs -x devtmpfs -x squashfs 2>/dev/null || df -h | grep -v tmpfs")
        for line in disk_raw.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 6 and not parts[0].startswith("tmpfs"):
                info.disk_usage.append({
                    "device": parts[0],
                    "size": parts[1],
                    "used": parts[2],
                    "available": parts[3],
                    "percent": parts[4],
                    "mount": parts[5],
                })

        ports_raw = run_cmd(client, "ss -tlnp 2>/dev/null | grep LISTEN || netstat -tlnp 2>/dev/null | grep LISTEN")
        for line in ports_raw.splitlines():
            parts = line.split()
            if len(parts) >= 4:
                addr = parts[3]
                proc = ""
                proc_match = re.search(r'users:\(\("([^"]+)"', line)
                if proc_match:
                    proc = proc_match.group(1)
                info.open_ports.append({"address": addr, "process": proc})

        update_check = run_cmd(client, "apt list --upgradable 2>/dev/null | grep -c upgradable || echo 0")
        try:
            info.pending_updates = max(0, int(update_check))
        except ValueError:
            pass

        sec_updates = run_cmd(client, "apt list --upgradable 2>/dev/null | grep -i security | wc -l || echo 0")
        try:
            info.security_updates = max(0, int(sec_updates))
        except ValueError:
            pass

        if info.pending_updates > 0:
            updates_raw = run_cmd(client, "apt list --upgradable 2>/dev/null | tail -20")
            for line in updates_raw.splitlines():
                if "/" in line and "Listing" not in line:
                    pkg = line.split("/")[0]
                    is_security = "security" in line.lower()
                    info.update_list.append({"package": pkg, "security": is_security, "line": line})

        reboot = run_cmd(client, "[ -f /var/run/reboot-required ] && echo yes || echo no")
        info.reboot_required = reboot == "yes"

        services_raw = run_cmd(client, "systemctl list-units --type=service --state=running --no-pager --no-legend 2>/dev/null | head -30")
        for line in services_raw.splitlines():
            parts = line.split()
            if parts:
                info.running_services.append(parts[0].replace(".service", ""))

        who_raw = run_cmd(client, "who 2>/dev/null")
        for line in who_raw.splitlines():
            if line.strip():
                info.logged_in_users.append(line.strip())

        docker_raw = run_cmd(client, "docker ps --format '{{.Names}}\\t{{.Status}}\\t{{.Image}}' 2>/dev/null")
        for line in docker_raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3:
                info.docker_containers.append({
                    "name": parts[0],
                    "status": parts[1],
                    "image": parts[2],
                })

    except Exception as e:
        info.error = str(e)
    finally:
        info.last_scan = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        client.close()

    return info


def scan_all(config_path: str = "/config/servers.yml") -> list[ServerInfo]:
    cfg = load_config(config_path)
    servers = cfg.get("servers", [])
    results = []

    with ThreadPoolExecutor(max_workers=min(len(servers), 10) if servers else 1) as pool:
        futures = {pool.submit(scan_server, s): s for s in servers}
        for future in as_completed(futures):
            results.append(future.result())

    return sorted(results, key=lambda s: s.name)


def apply_updates(server_cfg: dict, security_only: bool = False) -> str:
    try:
        client = ssh_connect(
            host=server_cfg["host"],
            port=server_cfg.get("port", 22),
            user=server_cfg.get("user", "root"),
            key_path=server_cfg.get("key_path"),
            password=server_cfg.get("password"),
            timeout=15,
        )
    except Exception as e:
        return f"Connection failed: {e}"

    try:
        run_cmd(client, "DEBIAN_FRONTEND=noninteractive apt-get update -qq", timeout=120)
        if security_only:
            output = run_cmd(client, "DEBIAN_FRONTEND=noninteractive apt-get upgrade -y -o Dpkg::Options::='--force-confold' -o Dpkg::Options::='--force-confdef' $(apt list --upgradable 2>/dev/null | grep -i security | cut -d/ -f1 | tail -n+2 | tr '\\n' ' ')", timeout=600)
        else:
            output = run_cmd(client, "DEBIAN_FRONTEND=noninteractive apt-get upgrade -y -o Dpkg::Options::='--force-confold' -o Dpkg::Options::='--force-confdef'", timeout=600)
        return output or "Updates applied successfully."
    except Exception as e:
        return f"Update failed: {e}"
    finally:
        client.close()
