# Deploy on AWS (Amazon Linux 2023)

This folder adds an Amazon Linux 2023 setup for **Roblox Shorts Studio + Town Story Engine**.
It installs everything on one EC2 instance and opens one port (default **8000**) for both the
API and the browser UI.

Nothing here renders a video. It only prepares the server.

```
deploy/
├─ amazon-linux/
│  ├─ bootstrap.sh          # runs on AL2023: packages, Blender, FFmpeg, Python, systemd, health check
│  ├─ run-studio.sh         # starts Xvfb (for headless Blender) + uvicorn
│  └─ town-studio.service   # systemd unit (installed to /etc/systemd/system/)
└─ aws/
   └─ launch.sh             # runs on your computer: opens the port in a security group and launches EC2
```

## What gets installed on the server

| Piece | Where |
| --- | --- |
| Roblox Shorts Studio repo | `/opt/town-studio/Roblox` |
| Town Story Engine repo | `/opt/town-studio/town-story-engine` |
| Python 3.11 virtual environments | `/opt/town-studio/Roblox/Backend/.venv` and `/opt/town-studio/town-story-engine/.venv` |
| Blender 5.2.6 LTS | `/opt/blender/blender` |
| FFmpeg static build | `/usr/local/bin/ffmpeg` |
| SQLite data, job logs, Studio trash | `/var/lib/town-studio/storage` |
| Service settings | `/etc/town-studio.env` |
| Bootstrap log | `/var/log/town-studio-bootstrap.log` |

The instance runs Amazon Linux 2023 (x86_64). The official Blender download used here is x86_64 only.
The app runs as the unprivileged `townstudio` user. Blender renders through **Xvfb + Mesa software
OpenGL** (no GPU needed). First boot takes roughly 5–15 minutes because it downloads Blender, FFmpeg
and Python packages.

## Before you deploy

1. Install the [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
   and configure credentials that can create EC2 instances and security groups:
   `aws sts get-caller-identity`.
2. **Push the code you want deployed.** `launch.sh` clones the repos below, so it will not see
   uncommitted local changes:
   - `https://github.com/articuona-max/roblox-stories.git` (default ref `main`)
   - `https://github.com/CocajolaOffical/town-story-engine.git` (default ref `main`)

   To deploy another branch or commit, pass `--roblox-ref` / `--town-ref`; to use different repos,
   pass `--roblox-repo` / `--town-repo`.
3. Make sure the repos do not contain secrets. `keys.env` stays on the server; bootstrap creates it
   from `keys.example.env` (empty values). Never put keys in user-data or chat.

## Quick deploy

From the `Roblox/` folder:

```bash
chmod +x deploy/aws/launch.sh deploy/amazon-linux/bootstrap.sh deploy/amazon-linux/run-studio.sh
deploy/aws/launch.sh --region us-east-1 --name town-studio
```

The launcher:

1. Looks up the latest Amazon Linux 2023 x86_64 AMI.
2. Creates (or reuses) a security group named `town-studio-sg`.
3. **Opens inbound TCP 8000** to your current public IP (`/32` by default, detected with
   [checkip.amazonaws.com](https://checkip.amazonaws.com)).
4. Launches `m7i.xlarge` (4 vCPU, 16 GB) with a 40 GB encrypted gp3 root volume.
5. Passes `bootstrap.sh` as cloud-init user data; it installs Blender, FFmpeg, Python packages,
   systemd service and starts the app on `0.0.0.0:8000`.
6. Waits for `GET /api/health` to report the API, engine Python, Blender and FFmpeg all ready, then
   prints `http://<public-ip>:8000`.

Useful options:

| Option | Default | Meaning |
| --- | --- | --- |
| `--allowed-cidr CIDR` | your public IP `/32` | IPv4 CIDR allowed to reach the app. `0.0.0.0/0` makes it public (see Security). |
| `--port PORT` | `8000` | Single port for UI + API; opened in the security group and firewalld (if active). |
| `--instance-type TYPE` | `m7i.xlarge` | Use x86_64 and ideally 4+ vCPU / 16 GB for renders. |
| `--volume-gb N` | `40` | Root disk size; renders and frames need space. |
| `--cpu-cores N` | auto | CPU cores town engine jobs may use; default `min(4, vCPU-2)`. |
| `--cpu-nice N` | `10` | Lower scheduling priority for town engine jobs (0–19). |
| `--render-jobs N` | `2` | Parallel Blender segment workers for **Final** (1–4). |
| `--wait-timeout SECONDS` | `1800` | How long the launcher waits for `/api/health` on first boot. |
| `--vpc-id` / `--subnet-id` | default VPC | Needed when there is no default VPC or you need a public subnet. |
| `--key-name NAME` | none | Optional SSH key pair (port 22 is not opened automatically). |
| `--dry-run` | off | Print the planned AWS actions without creating anything. |
| `--help` | — | Full option list. |

Preview the AWS actions first:

```bash
deploy/aws/launch.sh --dry-run --region us-east-1 --name town-studio
```

### Public access

The app has **no built-in login**. By default the port is open only to your current public IP.
If you move networks, add the new IP:

```bash
aws ec2 authorize-security-group-ingress \
  --group-id <SG_ID> --protocol tcp --port 8000 --cidr <NEW_IP>/32
```

`--allowed-cidr 0.0.0.0/0` opens the app to anyone on the internet. Only use that temporarily or
put authentication/HTTPS in front of it.

## Verify and manage

```bash
curl -s http://<PUBLIC_IP>:8000/api/health | python3 -m json.tool
```

Look for:

- `"status": "ok"`
- `"town": {"available": true, "python_ready": true, "blender_ready": true, "ffmpeg_ready": true, ...}`
- `cpu_limit` / `cpu_total` / `cpu_nice` — for example `2/4` cores and nice `10` on a 4 vCPU instance.

On the server (SSH or EC2 Instance Connect / SSM):

```bash
sudo systemctl status town-studio
sudo journalctl -u town-studio -f
sudo tail -n 100 /var/log/town-studio-bootstrap.log
```

Stop / terminate from your computer:

```bash
aws ec2 stop-instances --region us-east-1 --instance-ids <INSTANCE_ID>
aws ec2 terminate-instances --region us-east-1 --instance-ids <INSTANCE_ID>
```

## CPU throttling

Town engine jobs (Check, Voice, Preview, Final, Post) are always started by the backend through
`nice` and, when the budget is smaller than the instance, `taskset`:

- **`TOWN_CPU_NICE`** — default `10` (lower priority, so the UI/API stay responsive).
- **`TOWN_CPU_CORES`** — default `max(1, min(4, available vCPUs - 2))`, so on a 4 vCPU instance jobs
  use at most 2 cores and leave 2 for the OS/API. On 8+ vCPU they use at most 4.
- Blender/FFmpeg inherit the affinity mask, and `OMP_NUM_THREADS` / `OPENBLAS_NUM_THREADS` /
  `MKL_NUM_THREADS` default to the same budget.

The Town Stories panel shows the current budget (`CPU 2/4 cores`). Change it on the server:

```bash
sudo nano /etc/town-studio.env     # edit TOWN_CPU_CORES / TOWN_CPU_NICE
sudo systemctl restart town-studio
```

Or set it at launch with `--cpu-cores 3 --cpu-nice 10`.

## Deploy on an existing Amazon Linux 2023 instance

If you already launched an AL2023 x86_64 instance and just want to run the installer there:

1. Copy `deploy/amazon-linux/bootstrap.sh` to the instance (`scp`) or clone the repo on it.
2. Run as root:

```bash
sudo ROBLOX_REPO=https://github.com/articuona-max/roblox-stories.git \
     ROBLOX_REF=main \
     TOWN_ENGINE_REPO=https://github.com/CocajolaOffical/town-story-engine.git \
     TOWN_ENGINE_REF=main \
     PORT=8000 \
     bash bootstrap.sh
```

3. Open TCP 8000 in the instance's security group (EC2 console or `aws ec2 authorize-security-group-ingress`).
   AL2023 has no active firewall by default; if `firewalld` is active, bootstrap opens the port there too.
4. Re-running `bootstrap.sh` updates tracked repo files, Python packages and the service, while leaving
   `/var/lib/town-studio/storage` and untracked engine clips in place.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Launch times out waiting for `/api/health` | Instance console output or `/var/log/town-studio-bootstrap.log`; package/pip/Blender download can be slow on small instances. |
| `town.available` is false | `TOWN_ENGINE_DIR` in `/etc/town-studio.env` and that the engine repo cloned to `/opt/town-studio/town-story-engine`. |
| `blender_ready` is false | `sudo -u townstudio /opt/blender/blender --version`; `settings.json` must point to `/opt/blender/blender`. |
| Blender fails only in a render | `journalctl -u town-studio -n 150`; Xvfb/Mesa libraries must be installed and `DISPLAY` is set by `run-studio.sh`. |
| Page does not load from your computer | Security group ingress for TCP 8000 from your IP, and the instance has a public IPv4 address. |
| 502/connection refused | `sudo systemctl status town-studio`; the app binds `0.0.0.0:8000` via `BIND_HOST`/`PORT`. |

## Security notes

- There is **no login/auth** in the app yet, and the API can create/edit stories and start CPU-heavy
  jobs. Keep the security group scoped to trusted IPs.
- Storage lives outside the repo in `/var/lib/town-studio/storage` (git-ignored locally too).
- Secrets belong in `/opt/town-studio/town-story-engine/keys.env` on the server only, never in git or
  user-data. The bootstrap does not print keys.
- For HTTPS, place an Application Load Balancer / reverse proxy in front and restrict the instance
  port to the proxy's security group.
