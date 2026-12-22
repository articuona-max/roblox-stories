#!/usr/bin/env bash
# Install Roblox Shorts Studio + Town Story Engine on Amazon Linux 2023.
#
# Run as root on the instance (cloud-init user-data or: sudo bash bootstrap.sh).
# Optional settings can be passed as environment variables or placed in
# /etc/town-studio-bootstrap.env before the first run.
set -Eeuo pipefail

if [ -f /etc/town-studio-bootstrap.env ]; then
  set -a
  # shellcheck disable=SC1091
  . /etc/town-studio-bootstrap.env
  set +a
fi

APP_DIR="${APP_DIR:-/opt/town-studio}"
DATA_DIR="${DATA_DIR:-/var/lib/town-studio}"
STUDIO_USER="${STUDIO_USER:-townstudio}"
STUDIO_GROUP="${STUDIO_GROUP:-$STUDIO_USER}"
PORT="${PORT:-8000}"
BIND_HOST="${BIND_HOST:-0.0.0.0}"
ROBLOX_REPO="${ROBLOX_REPO:-https://github.com/articuona-max/roblox-stories.git}"
ROBLOX_REF="${ROBLOX_REF:-main}"
TOWN_ENGINE_REPO="${TOWN_ENGINE_REPO:-https://github.com/CocajolaOffical/town-story-engine.git}"
TOWN_ENGINE_REF="${TOWN_ENGINE_REF:-main}"
TOWN_CPU_CORES="${TOWN_CPU_CORES:-}"
TOWN_CPU_NICE="${TOWN_CPU_NICE:-10}"
RENDER_JOBS="${RENDER_JOBS:-2}"
BLENDER_VERSION="${BLENDER_VERSION:-5.2.6}"
BLENDER_URL="${BLENDER_URL:-}"
FFMPEG_URL="${FFMPEG_URL:-}"
PYTHON_BIN="${PYTHON_BIN:-/usr/bin/python3.11}"
LOG_FILE="${LOG_FILE:-/var/log/town-studio-bootstrap.log}"

ROBLOX_DIR="$APP_DIR/Roblox"
ENGINE_DIR="$APP_DIR/town-story-engine"
BACKEND_VENV="$ROBLOX_DIR/Backend/.venv"
ENGINE_VENV="$ENGINE_DIR/.venv"
BLENDER_DIR="/opt/blender"
BLENDER_BIN="$BLENDER_DIR/blender"
SERVICE_FILE="/etc/systemd/system/town-studio.service"
SERVICE_ENV="/etc/town-studio.env"

log() {
  printf '[%s] %s\n' "$(date -u +'%Y-%m-%dT%H:%M:%SZ')" "$*"
}

die() {
  log "ERROR: $*" >&2
  exit 1
}

require_root() {
  if [ "${EUID:-$(id -u)}" -ne 0 ]; then
    die "Run this script as root (for example: sudo bash deploy/amazon-linux/bootstrap.sh)."
  fi
}

check_amazon_linux() {
  [ -r /etc/os-release ] || die "/etc/os-release is missing; this script is for Amazon Linux 2023."
  # shellcheck disable=SC1091
  . /etc/os-release
  if [ "${ID:-}" != "amzn" ] || [[ "${VERSION_ID:-}" != 2023* ]]; then
    die "This script is for Amazon Linux 2023 (found ID=${ID:-?} VERSION_ID=${VERSION_ID:-?})."
  fi
}

validate_settings() {
  if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
    die "PORT must be a number between 1 and 65535."
  fi
  if ! [[ "$TOWN_CPU_NICE" =~ ^[0-9]+$ ]] || [ "$TOWN_CPU_NICE" -gt 19 ]; then
    die "TOWN_CPU_NICE must be a number between 0 and 19."
  fi
  if [ -n "$TOWN_CPU_CORES" ] && ! [[ "$TOWN_CPU_CORES" =~ ^[0-9]+$ ]]; then
    die "TOWN_CPU_CORES must be a positive whole number (or leave it empty for the automatic budget)."
  fi
  case "$RENDER_JOBS" in
    1|2|3|4) ;;
    *) die "RENDER_JOBS must be 1, 2, 3 or 4." ;;
  esac
  if [ -z "$BIND_HOST" ]; then
    die "BIND_HOST cannot be empty."
  fi
  for value in "$APP_DIR" "$DATA_DIR" "$STUDIO_USER" "$STUDIO_GROUP" "$ROBLOX_REPO" "$ROBLOX_REF" \
               "$TOWN_ENGINE_REPO" "$TOWN_ENGINE_REF"; do
    case "$value" in
      *"'"*|*$'\n'*|*' '*) die "Deployment settings must not contain spaces, newlines or single quotes: $value" ;;
    esac
  done
}

install_packages() {
  log "Installing Amazon Linux packages..."
  dnf -y install \
    python3.11 python3.11-pip python3.11-pip-wheel python3.11-devel \
    gcc swig \
    git curl tar xz unzip jq rsync gzip \
    mesa-libGL mesa-libEGL mesa-libGLU mesa-libgbm mesa-dri-drivers mesa-vulkan-drivers \
    libglvnd-egl libglvnd-glx libxcb \
    libX11 libXext libXfixes libXi libXrender libXcursor libXdamage libXcomposite \
    libXtst libXxf86vm libXinerama libXrandr libXau libXdmcp \
    libxkbcommon libxkbcommon-x11 libSM libICE libuuid \
    fontconfig libgomp alsa-lib libnotify glib2 \
    libwayland-client libwayland-egl libwayland-server libdrm vulkan-loader \
    xorg-x11-server-Xvfb xorg-x11-xauth
}

install_blender() {
  if [ ! -x "$BLENDER_BIN" ]; then
    local arch
    arch="$(uname -m)"
    if [ -z "$BLENDER_URL" ]; then
      if [ "$arch" != "x86_64" ]; then
        die "The official Blender ${BLENDER_VERSION} download is x86_64-only. Launch an x86_64 instance or set BLENDER_URL."
      fi
      BLENDER_URL="https://download.blender.org/release/Blender${BLENDER_VERSION%.*}/blender-${BLENDER_VERSION}-linux-x64.tar.xz"
    fi
    log "Downloading Blender ${BLENDER_VERSION} from ${BLENDER_URL} ..."
    local tmp
    tmp="$(mktemp -d)"
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 -o "$tmp/blender.tar.xz" "$BLENDER_URL"
    rm -rf "$BLENDER_DIR"
    mkdir -p "$BLENDER_DIR"
    tar -xJf "$tmp/blender.tar.xz" -C "$BLENDER_DIR" --strip-components=1
    rm -rf "$tmp"
    [ -x "$BLENDER_BIN" ] || die "Blender archive did not contain blender at $BLENDER_BIN."
  fi
  ln -sf "$BLENDER_BIN" /usr/local/bin/blender
  "$BLENDER_BIN" --version | head -n 1
}

install_ffmpeg() {
  if [ ! -x /usr/local/bin/ffmpeg ]; then
    local arch ff_arch
    arch="$(uname -m)"
    case "$arch" in
      x86_64) ff_arch="amd64" ;;
      aarch64|arm64) ff_arch="arm64" ;;
      *) die "No static FFmpeg build is configured for architecture $arch; set FFMPEG_URL." ;;
    esac
    if [ -z "$FFMPEG_URL" ]; then
      FFMPEG_URL="https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-${ff_arch}-static.tar.xz"
    fi
    log "Downloading FFmpeg from ${FFMPEG_URL} ..."
    local tmp ff_bin
    tmp="$(mktemp -d)"
    curl -fL --retry 3 --retry-delay 2 --connect-timeout 20 -o "$tmp/ffmpeg.tar.xz" "$FFMPEG_URL"
    tar -xJf "$tmp/ffmpeg.tar.xz" -C "$tmp"
    ff_bin="$(find "$tmp" -maxdepth 3 -type f -name ffmpeg | head -n 1)"
    [ -n "$ff_bin" ] || die "FFmpeg archive did not contain an ffmpeg binary."
    install -m 0755 "$ff_bin" /usr/local/bin/ffmpeg
    if [ -f "$(dirname "$ff_bin")/ffprobe" ]; then
      install -m 0755 "$(dirname "$ff_bin")/ffprobe" /usr/local/bin/ffprobe
    fi
    rm -rf "$tmp"
  fi
  /usr/local/bin/ffmpeg -version | head -n 1
}

create_user_and_dirs() {
  if ! getent group "$STUDIO_GROUP" >/dev/null; then
    groupadd --system "$STUDIO_GROUP"
  fi
  if ! id "$STUDIO_USER" >/dev/null 2>&1; then
    useradd --system --gid "$STUDIO_GROUP" --home-dir "$DATA_DIR" --create-home --shell /sbin/nologin "$STUDIO_USER"
  fi
  install -d -m 0750 -o "$STUDIO_USER" -g "$STUDIO_GROUP" "$DATA_DIR"
  install -d -m 0750 -o "$STUDIO_USER" -g "$STUDIO_GROUP" "$DATA_DIR/storage"
  install -d -m 0755 "$APP_DIR"
}

clone_or_update() {
  local repo="$1" ref="$2" dest="$3"
  if [ -d "$dest/.git" ]; then
    log "Updating $(basename "$dest") to ${ref}..."
    git -C "$dest" remote set-url origin "$repo"
    git -C "$dest" fetch --depth 1 origin "$ref"
    git -C "$dest" -c advice.detachedHead=false checkout --force FETCH_HEAD
  else
    if [ -e "$dest" ]; then
      die "$dest already exists but is not a git checkout; remove it or choose another APP_DIR."
    fi
    log "Cloning ${repo} (${ref}) ..."
    git clone --depth 1 --branch "$ref" "$repo" "$dest"
  fi
}

sync_sources() {
  if ! [ -x "$PYTHON_BIN" ]; then
    die "$PYTHON_BIN is missing after package installation."
  fi
  clone_or_update "$ROBLOX_REPO" "$ROBLOX_REF" "$ROBLOX_DIR"
  clone_or_update "$TOWN_ENGINE_REPO" "$TOWN_ENGINE_REF" "$ENGINE_DIR"
  [ -f "$ROBLOX_DIR/Backend/requirements.txt" ] || die "Roblox repo is missing Backend/requirements.txt."
  [ -f "$ENGINE_DIR/requirements.txt" ] || die "Town engine repo is missing requirements.txt."
  chmod +x "$ROBLOX_DIR/deploy/amazon-linux/bootstrap.sh" \
           "$ROBLOX_DIR/deploy/amazon-linux/run-studio.sh" 2>/dev/null || true
}

make_venv() {
  local py="$1" venv="$2"
  if [ ! -x "$venv/bin/python" ]; then
    log "Creating virtual environment ${venv} ..."
    if ! "$py" -m venv "$venv"; then
      rm -rf "$venv"
      "$py" -m venv --without-pip "$venv"
    fi
  fi
  if ! "$venv/bin/python" -m pip --version >/dev/null 2>&1; then
    if ! "$venv/bin/python" -m ensurepip --upgrade >/dev/null 2>&1; then
      local get_pip
      get_pip="$(mktemp)"
      curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$get_pip"
      "$venv/bin/python" "$get_pip"
      rm -f "$get_pip"
    fi
  fi
}

install_python_deps() {
  make_venv "$PYTHON_BIN" "$BACKEND_VENV"
  log "Installing backend Python packages..."
  "$BACKEND_VENV/bin/python" -m pip install --disable-pip-version-check --upgrade pip
  "$BACKEND_VENV/bin/python" -m pip install --disable-pip-version-check -r "$ROBLOX_DIR/Backend/requirements.txt"

  make_venv "$PYTHON_BIN" "$ENGINE_VENV"
  log "Installing Town Story Engine Python packages..."
  "$ENGINE_VENV/bin/python" -m pip install --disable-pip-version-check --upgrade pip
  "$ENGINE_VENV/bin/python" -m pip install --disable-pip-version-check -r "$ENGINE_DIR/requirements.txt"
}

write_engine_settings() {
  if [ ! -f "$ENGINE_DIR/settings.json" ]; then
    log "Writing engine settings.json (Blender path and render jobs)."
    cat > "$ENGINE_DIR/settings.json" <<EOF
{
  "voice": {
    "provider": "edge",
    "speed": 1.1,
    "edge_voice": "en-US-AndrewNeural",
    "kokoro_voice": "am_puck",
    "elevenlabs_voice": "TX3LPaxmHKxFdv7VOQHJ"
  },
  "blender": "$BLENDER_BIN",
  "render_jobs": $RENDER_JOBS
}
EOF
  fi
  if [ ! -f "$ENGINE_DIR/keys.env" ] && [ -f "$ENGINE_DIR/keys.example.env" ]; then
    cp "$ENGINE_DIR/keys.example.env" "$ENGINE_DIR/keys.env"
  fi
  chown -R "$STUDIO_USER:$STUDIO_GROUP" "$APP_DIR"
}

verify_engine_install() {
  log "Running the Town Story Engine setup check as $STUDIO_USER..."
  runuser -u "$STUDIO_USER" -- env \
    HOME="$DATA_DIR" \
    PATH="/usr/local/bin:/usr/bin:/bin" \
    "$ENGINE_VENV/bin/python" "$ENGINE_DIR/setup_check.py" \
    || die "Town Story Engine setup check failed (see the lines above)."
}

write_service_config() {
  log "Writing ${SERVICE_ENV} and ${SERVICE_FILE}..."
  {
    echo "APP_DIR=$APP_DIR"
    echo "BIND_HOST=$BIND_HOST"
    echo "PORT=$PORT"
    echo "PATH=/usr/local/bin:/usr/bin:/bin"
    echo "HOME=$DATA_DIR"
    echo "SHORTS_STORAGE_DIR=$DATA_DIR/storage"
    echo "TOWN_ENGINE_DIR=$ENGINE_DIR"
    echo "TOWN_ENGINE_PYTHON=$ENGINE_VENV/bin/python"
    echo "TOWN_CPU_NICE=$TOWN_CPU_NICE"
    if [ -n "$TOWN_CPU_CORES" ]; then
      echo "TOWN_CPU_CORES=$TOWN_CPU_CORES"
    fi
    echo "LIBGL_ALWAYS_SOFTWARE=1"
    echo "PYTHONUNBUFFERED=1"
  } > "$SERVICE_ENV"
  chown "root:$STUDIO_GROUP" "$SERVICE_ENV"
  chmod 0640 "$SERVICE_ENV"

  sed \
    -e "s|@STUDIO_USER@|$STUDIO_USER|g" \
    -e "s|@STUDIO_GROUP@|$STUDIO_GROUP|g" \
    -e "s|@APP_DIR@|$APP_DIR|g" \
    "$ROBLOX_DIR/deploy/amazon-linux/town-studio.service" > "$SERVICE_FILE"
  chmod 0644 "$SERVICE_FILE"
}

open_local_firewall() {
  if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
    log "Opening TCP port ${PORT} in firewalld..."
    firewall-cmd --permanent --add-port="${PORT}/tcp" >/dev/null
    firewall-cmd --reload >/dev/null
  else
    log "firewalld is not active; the EC2 security group controls port ${PORT}."
  fi
}

start_service() {
  log "Starting town-studio.service ..."
  systemctl daemon-reload
  systemctl enable town-studio.service >/dev/null
  systemctl restart town-studio.service
}

service_is_healthy() {
  local output
  output="$(curl -fsS --max-time 3 "http://127.0.0.1:${PORT}/api/health" 2>/dev/null)" || return 1
  "$BACKEND_VENV/bin/python" -c '
import json, sys
health = json.loads(sys.stdin.read())
town = health.get("town") or {}
checks = {
    "api": health.get("status") == "ok",
    "town_available": bool(town.get("available")),
    "engine_python": bool(town.get("python_ready")),
    "blender": bool(town.get("blender_ready")),
    "ffmpeg": bool(town.get("ffmpeg_ready")),
}
bad = [name for name, ok in checks.items() if not ok]
if bad:
    raise SystemExit("not ready: " + ", ".join(bad))
print("CPU budget: %s/%s cores, nice %s" % (town.get("cpu_limit"), town.get("cpu_total"), town.get("cpu_nice")))
' <<<"$output" 2>/dev/null
}

wait_for_service() {
  local attempt
  for attempt in $(seq 1 60); do
    if service_is_healthy >/dev/null 2>&1; then
      log "Town Studio is healthy: $(service_is_healthy)"
      return 0
    fi
    sleep 2
  done
  log "Town Studio did not become healthy; service logs follow:"
  systemctl --no-pager --full status town-studio.service || true
  journalctl -u town-studio.service -n 100 --no-pager || true
  return 1
}

main() {
  require_root
  mkdir -p "$(dirname "$LOG_FILE")"
  exec > >(tee -a "$LOG_FILE") 2>&1
  log "Starting Town Studio bootstrap (log: $LOG_FILE)"
  check_amazon_linux
  validate_settings
  install_packages
  install_blender
  install_ffmpeg
  [ -x /usr/bin/Xvfb ] || die "Xvfb was not installed; Blender needs it for headless rendering."
  create_user_and_dirs
  sync_sources
  install_python_deps
  write_engine_settings
  verify_engine_install
  write_service_config
  open_local_firewall
  start_service
  wait_for_service || die "Town Studio failed its health check. Check: journalctl -u town-studio -n 100"
  log "Done. Open TCP port ${PORT} in the EC2 security group, then visit http://<public-ip>:${PORT}/"
  log "Service: systemctl status town-studio | Logs: journalctl -u town-studio -f | Data: ${DATA_DIR}/storage"
}

main "$@"
