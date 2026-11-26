# Updatebuntu

Docker-based dashboard for monitoring and patching your Ubuntu servers.

## Features

- **Dashboard** — CPU, memory, disk, uptime, kernel, OS version per server
- **Update management** — see pending updates, security updates, patch with one click
- **Open ports** — which ports are listening and which process owns them
- **Docker containers** — running containers per server
- **Logged-in users** — who is currently connected
- **Reboot detection** — shows when a server needs a reboot
- **All settings in the GUI** — add, edit, remove servers from the web interface
- **Connection test** — test SSH connectivity before saving
- **Encrypted passwords** — stored with Fernet encryption on disk
- **Auto-refresh** — configurable scan interval

## Quick start

```bash
git clone https://github.com/YOUR_USER/updatebuntu.git
cd updatebuntu

# Create a directory for your SSH keys
mkdir ssh_keys
cp ~/.ssh/id_rsa ssh_keys/

# Start the stack
docker compose up -d
```

Open **http://localhost:8080** and add your servers via **Instellingen**.

## SSH setup

The container connects to your servers via SSH. You have two options:

### Option 1: SSH key (recommended)

1. Place your private key in the `ssh_keys/` directory
2. The key is mounted read-only at `/data/ssh_keys/` in the container
3. Add the public key to `~/.ssh/authorized_keys` on each server

### Option 2: Password

1. Select "Wachtwoord" as authentication type when adding a server
2. Passwords are encrypted at rest using Fernet symmetric encryption

## Architecture

```
updatebuntu/
├── app/
│   ├── main.py              # Flask API + routes
│   ├── scanner.py            # SSH-based server scanning
│   └── templates/
│       └── dashboard.html    # Single-page dashboard
├── docker-compose.yml        # Docker stack
├── Dockerfile
└── requirements.txt
```

## Volumes

| Mount | Purpose |
|-------|---------|
| `updatebuntu_data:/data` | Persistent config (servers, settings, encryption key) |
| `./ssh_keys:/data/ssh_keys:ro` | SSH private keys (read-only) |

## API

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/servers` | GET | List configured servers |
| `/api/servers` | POST | Add a server |
| `/api/servers/<name>` | PUT | Update a server |
| `/api/servers/<name>` | DELETE | Remove a server |
| `/api/scan` | GET | Scan all servers |
| `/api/scan/<name>` | GET | Scan one server |
| `/api/update/<name>` | POST | Apply updates |
| `/api/settings` | GET/PUT | App settings |
| `/api/test-connection` | POST | Test SSH connection |

## Requirements on servers

- SSH access (key or password)
- `apt` package manager (Ubuntu/Debian)
- Root or sudo access for applying updates
