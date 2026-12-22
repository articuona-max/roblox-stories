#!/usr/bin/env bash
# Launch an Amazon Linux 2023 EC2 instance running Roblox Shorts Studio + Town Story Engine.
# Creates/updates a security group rule for the app port, passes bootstrap.sh as cloud-init user data,
# and waits until the app answers /api/health.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BOOTSTRAP="$SCRIPT_DIR/../amazon-linux/bootstrap.sh"

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
NAME="town-studio"
INSTANCE_TYPE="m7i.xlarge"
PORT="8000"
ALLOWED_CIDR=""
VOLUME_GB="40"
KEY_NAME=""
ROBLOX_REPO="https://github.com/articuona-max/roblox-stories.git"
ROBLOX_REF="main"
TOWN_ENGINE_REPO="https://github.com/CocajolaOffical/town-story-engine.git"
TOWN_ENGINE_REF="main"
VPC_ID=""
SUBNET_ID=""
AMI_ID=""
CPU_CORES=""
CPU_NICE="10"
RENDER_JOBS="2"
WAIT_TIMEOUT="1800"
DRY_RUN="0"

usage() {
  cat <<'EOF'
Launch Roblox Shorts Studio + Town Story Engine on Amazon Linux 2023 (EC2).

Usage:
  deploy/aws/launch.sh [options]

Options:
  --region REGION          AWS region (default: AWS_REGION or us-east-1)
  --name NAME              Resource name prefix (default: town-studio)
  --instance-type TYPE     EC2 instance type (default: m7i.xlarge, x86_64, 4 vCPU, 16 GB)
  --port PORT              App HTTP port (default: 8000)
  --allowed-cidr CIDR      Who may reach the port (default: your current public IP /32;
                           use 0.0.0.0/0 to make it public)
  --volume-gb N            Root EBS volume size in GB (default: 40)
  --key-name NAME          Optional EC2 key pair for SSH
  --vpc-id VPC             VPC for the security group (default: the default VPC)
  --subnet-id SUBNET       Subnet to launch in (required with a non-default VPC)
  --ami AMI                Override the latest Amazon Linux 2023 x86_64 AMI
  --roblox-repo URL        Git repo for Roblox Shorts Studio
  --roblox-ref REF         Branch, tag or commit (default: main)
  --town-repo URL          Git repo for Town Story Engine
  --town-ref REF           Branch, tag or commit (default: main)
  --cpu-cores N            Engine job CPU budget, e.g. 4 (default: min(4, vCPU-2))
  --cpu-nice N             Engine job niceness 0-19 (default: 10)
  --render-jobs N          Blender segment workers for final renders, 1-4 (default: 2)
  --wait-timeout SECONDS   How long to wait for /api/health (default: 1800)
  --dry-run                Print what would happen without calling AWS
  -h, --help               Show this help

The script does NOT render a video. It only provisions the server and opens the port.
EOF
}

die() {
  echo "error: $*" >&2
  exit 1
}

need_value() {
  [ "$#" -ge 2 ] && [ -n "$2" ] || die "$1 needs a value"
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --region) need_value "$@"; REGION="$2"; shift 2 ;;
    --name) need_value "$@"; NAME="$2"; shift 2 ;;
    --instance-type) need_value "$@"; INSTANCE_TYPE="$2"; shift 2 ;;
    --port) need_value "$@"; PORT="$2"; shift 2 ;;
    --allowed-cidr) need_value "$@"; ALLOWED_CIDR="$2"; shift 2 ;;
    --volume-gb) need_value "$@"; VOLUME_GB="$2"; shift 2 ;;
    --key-name) need_value "$@"; KEY_NAME="$2"; shift 2 ;;
    --vpc-id) need_value "$@"; VPC_ID="$2"; shift 2 ;;
    --subnet-id) need_value "$@"; SUBNET_ID="$2"; shift 2 ;;
    --ami) need_value "$@"; AMI_ID="$2"; shift 2 ;;
    --roblox-repo) need_value "$@"; ROBLOX_REPO="$2"; shift 2 ;;
    --roblox-ref) need_value "$@"; ROBLOX_REF="$2"; shift 2 ;;
    --town-repo) need_value "$@"; TOWN_ENGINE_REPO="$2"; shift 2 ;;
    --town-ref) need_value "$@"; TOWN_ENGINE_REF="$2"; shift 2 ;;
    --cpu-cores) need_value "$@"; CPU_CORES="$2"; shift 2 ;;
    --cpu-nice) need_value "$@"; CPU_NICE="$2"; shift 2 ;;
    --render-jobs) need_value "$@"; RENDER_JOBS="$2"; shift 2 ;;
    --wait-timeout) need_value "$@"; WAIT_TIMEOUT="$2"; shift 2 ;;
    --dry-run) DRY_RUN="1"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option $1" ;;
  esac
done

validate() {
  if ! [[ "$PORT" =~ ^[0-9]+$ ]] || [ "$PORT" -lt 1 ] || [ "$PORT" -gt 65535 ]; then
    die "--port must be between 1 and 65535."
  fi
  if ! [[ "$VOLUME_GB" =~ ^[0-9]+$ ]] || [ "$VOLUME_GB" -lt 20 ] || [ "$VOLUME_GB" -gt 1000 ]; then
    die "--volume-gb must be between 20 and 1000."
  fi
  if ! [[ "$WAIT_TIMEOUT" =~ ^[0-9]+$ ]]; then
    die "--wait-timeout must be a whole number of seconds."
  fi
  if ! [[ "$CPU_NICE" =~ ^[0-9]+$ ]] || [ "$CPU_NICE" -gt 19 ]; then
    die "--cpu-nice must be between 0 and 19."
  fi
  if [ -n "$CPU_CORES" ] && { ! [[ "$CPU_CORES" =~ ^[0-9]+$ ]] || [ "$CPU_CORES" -lt 1 ]; }; then
    die "--cpu-cores must be a positive whole number."
  fi
  case "$RENDER_JOBS" in
    1|2|3|4) ;;
    *) die "--render-jobs must be 1, 2, 3 or 4." ;;
  esac
  case "$NAME" in
    ""|*[!A-Za-z0-9._-]*) die "--name may only contain letters, numbers, dots, dashes and underscores." ;;
  esac
  case "$REGION" in
    ""|*[!A-Za-z0-9-]*) die "--region is not a valid AWS region name." ;;
  esac
  case "$INSTANCE_TYPE" in
    ""|*[!A-Za-z0-9.-]*) die "--instance-type is not valid." ;;
  esac
  for value in "$ROBLOX_REPO" "$ROBLOX_REF" "$TOWN_ENGINE_REPO" "$TOWN_ENGINE_REF"; do
    case "$value" in
      ""|*"'"*|*$'\n'*|*' '*) die "Repo URLs and refs must not be empty or contain spaces, newlines or single quotes." ;;
    esac
  done
  if [ -n "$ALLOWED_CIDR" ] && ! [[ "$ALLOWED_CIDR" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/([0-9]|[12][0-9]|3[0-2])$ ]]; then
    die "--allowed-cidr must be an IPv4 CIDR like 203.0.113.10/32 or 0.0.0.0/0."
  fi
}

validate
[ -f "$BOOTSTRAP" ] || die "bootstrap script not found at $BOOTSTRAP"
for tool in gzip base64; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool is required on this machine."
done

if [ -z "$ALLOWED_CIDR" ]; then
  if [ "$DRY_RUN" = "1" ]; then
    ALLOWED_CIDR="203.0.113.10/32"
  else
    MY_IP="$(curl -fsS --max-time 8 https://checkip.amazonaws.com 2>/dev/null | tr -d '[:space:]')" \
      || die "Could not detect your public IP. Pass --allowed-cidr CIDR (for example 203.0.113.10/32)."
    [[ "$MY_IP" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] \
      || die "Public IP detection returned '$MY_IP'. Pass --allowed-cidr CIDR."
    ALLOWED_CIDR="${MY_IP}/32"
    echo "Opening TCP ${PORT} only to your current public IP: ${ALLOWED_CIDR}"
    echo "(Use --allowed-cidr 0.0.0.0/0 if you want the app reachable from anywhere.)"
  fi
fi

if [ "$DRY_RUN" != "1" ]; then
  command -v aws >/dev/null 2>&1 || die "AWS CLI v2 is required (https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)."
  command -v python3 >/dev/null 2>&1 || die "python3 is required on this machine to check /api/health."
fi

TMP_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "$TMP_DIR"
}
trap cleanup EXIT

ENV_FILE="$TMP_DIR/bootstrap.env"
USER_DATA="$TMP_DIR/user-data.sh"
HEALTH_FILE="$TMP_DIR/health.json"
{
  echo "PORT=$PORT"
  echo "BIND_HOST=0.0.0.0"
  echo "ROBLOX_REPO=$ROBLOX_REPO"
  echo "ROBLOX_REF=$ROBLOX_REF"
  echo "TOWN_ENGINE_REPO=$TOWN_ENGINE_REPO"
  echo "TOWN_ENGINE_REF=$TOWN_ENGINE_REF"
  echo "TOWN_CPU_NICE=$CPU_NICE"
  echo "RENDER_JOBS=$RENDER_JOBS"
  if [ -n "$CPU_CORES" ]; then
    echo "TOWN_CPU_CORES=$CPU_CORES"
  fi
} > "$ENV_FILE"

BOOTSTRAP_B64="$(gzip -9 -c "$BOOTSTRAP" | base64 | tr -d '\n')"
{
  cat <<'EOF'
#!/bin/bash
set -euo pipefail
cat >/etc/town-studio-bootstrap.env <<'ENV_EOF'
EOF
  cat "$ENV_FILE"
  cat <<'EOF'
ENV_EOF
chmod 600 /etc/town-studio-bootstrap.env
echo '
EOF
  printf '%s' "$BOOTSTRAP_B64"
  cat <<'EOF'
' | base64 -d | gzip -d >/root/town-studio-bootstrap.sh
chmod 700 /root/town-studio-bootstrap.sh
/root/town-studio-bootstrap.sh
EOF
} > "$USER_DATA"
chmod 600 "$USER_DATA"

USER_DATA_BYTES="$(wc -c < "$USER_DATA" | tr -d ' ')"
if [ "$USER_DATA_BYTES" -gt 16000 ]; then
  die "Generated user-data is ${USER_DATA_BYTES} bytes (EC2 limit is 16000)."
fi

SG_NAME="${NAME}-sg"

if [ "$DRY_RUN" = "1" ]; then
  cat <<EOF
Dry run only (no AWS resources will be created).

Region:         ${REGION}
Name:           ${NAME}
Instance type:  ${INSTANCE_TYPE}
Port:           ${PORT}/tcp
Allowed CIDR:   ${ALLOWED_CIDR}
Root volume:    ${VOLUME_GB} GB gp3
Repos:          ${ROBLOX_REPO}@${ROBLOX_REF}
                ${TOWN_ENGINE_REPO}@${TOWN_ENGINE_REF}
CPU budget:     ${CPU_CORES:-auto (min(4, vCPU-2))} cores, nice ${CPU_NICE}
Render jobs:    ${RENDER_JOBS}
User data:      ${USER_DATA_BYTES} bytes

AWS commands that would run:
  aws ssm get-parameter --region ${REGION} --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64
  aws ec2 describe-security-groups / create-security-group ${SG_NAME}
  aws ec2 authorize-security-group-ingress --protocol tcp --port ${PORT} --cidr ${ALLOWED_CIDR}
  aws ec2 run-instances --region ${REGION} --image-id <AL2023-AMI> --instance-type ${INSTANCE_TYPE} \\
      --security-group-ids <SG_ID> --block-device-mappings <root ${VOLUME_GB}GB gp3> --user-data <bootstrap>
  then wait for: http://<public-ip>:${PORT}/api/health
EOF
  exit 0
fi

echo "Checking AWS credentials..."
CALLER="$(aws sts get-caller-identity --region "$REGION" --query Arn --output text)" \
  || die "AWS credentials are not working. Configure AWS CLI credentials first."
echo "AWS identity: $CALLER"

# ---------------------------------------------------------------- VPC / AMI
if [ -z "$VPC_ID" ]; then
  if [ -n "$SUBNET_ID" ]; then
    VPC_ID="$(aws ec2 describe-subnets --region "$REGION" --subnet-ids "$SUBNET_ID" \
      --query 'Subnets[0].VpcId' --output text)" || die "Could not read subnet $SUBNET_ID."
  else
    VPC_ID="$(aws ec2 describe-vpcs --region "$REGION" --filters Name=isDefault,Values=true \
      --query 'Vpcs[0].VpcId' --output text)" || die "Could not look up the default VPC."
  fi
fi
if [ -z "$VPC_ID" ] || [ "$VPC_ID" = "None" ]; then
  die "No default VPC found. Pass --vpc-id and --subnet-id (with a public IPv4)."
fi
if [ -z "$SUBNET_ID" ]; then
  DEFAULT_VPC="$(aws ec2 describe-vpcs --region "$REGION" --filters Name=isDefault,Values=true \
    --query 'Vpcs[0].VpcId' --output text 2>/dev/null || true)"
  if [ "$VPC_ID" != "$DEFAULT_VPC" ]; then
    die "A non-default VPC needs --subnet-id so the instance launches in a public subnet."
  fi
fi

if [ -z "$AMI_ID" ]; then
  echo "Looking up the latest Amazon Linux 2023 AMI..."
  AMI_ID="$(aws ssm get-parameter --region "$REGION" \
    --name /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
    --query 'Parameter.Value' --output text)" || die "Could not read the AL2023 AMI parameter in $REGION."
fi
[ -n "$AMI_ID" ] && [ "$AMI_ID" != "None" ] || die "Could not resolve an Amazon Linux 2023 AMI."
echo "AMI: $AMI_ID"

# --------------------------------------------------------- security group
SG_ID="$(aws ec2 describe-security-groups --region "$REGION" \
  --filters Name=group-name,Values="$SG_NAME" Name=vpc-id,Values="$VPC_ID" \
  --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || true)"
if [ -z "$SG_ID" ] || [ "$SG_ID" = "None" ]; then
  echo "Creating security group ${SG_NAME} in ${VPC_ID}..."
  SG_ID="$(aws ec2 create-security-group --region "$REGION" \
    --group-name "$SG_NAME" --description "Roblox Shorts Studio app port" --vpc-id "$VPC_ID" \
    --tag-specifications "ResourceType=security-group,Tags=[{Key=Name,Value=$SG_NAME}]" \
    --query 'GroupId' --output text)" || die "Could not create security group ${SG_NAME}."
else
  echo "Using existing security group ${SG_NAME}: ${SG_ID}"
fi

EXISTING_CIDRS="$(aws ec2 describe-security-groups --region "$REGION" --group-ids "$SG_ID" \
  --query "SecurityGroups[0].IpPermissions[?FromPort==\`$PORT\` && ToPort==\`$PORT\` && IpProtocol=='tcp'].IpRanges[].CidrIp" \
  --output text 2>/dev/null || true)"
if printf '%s\n' "$EXISTING_CIDRS" | tr '\t' '\n' | grep -Fxq "$ALLOWED_CIDR" \
   || printf '%s\n' "$EXISTING_CIDRS" | tr '\t' '\n' | grep -Fxq "0.0.0.0/0"; then
  echo "TCP ${PORT} is already open in ${SG_NAME}."
else
  echo "Opening TCP ${PORT} in ${SG_NAME} to ${ALLOWED_CIDR}..."
  aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_ID" \
    --protocol tcp --port "$PORT" --cidr "$ALLOWED_CIDR" >/dev/null \
    || die "Could not open TCP ${PORT} in ${SG_ID}."
fi

# ------------------------------------------------------------- launch EC2
ROOT_DEVICE="$(aws ec2 describe-images --region "$REGION" --image-ids "$AMI_ID" \
  --query 'Images[0].RootDeviceName' --output text 2>/dev/null || true)"
if [ -z "$ROOT_DEVICE" ] || [ "$ROOT_DEVICE" = "None" ]; then
  ROOT_DEVICE="/dev/xvda"
fi

RUN_ARGS=(
  ec2 run-instances
  --region "$REGION"
  --image-id "$AMI_ID"
  --instance-type "$INSTANCE_TYPE"
  --count 1
  --security-group-ids "$SG_ID"
  --user-data "file://$USER_DATA"
  --block-device-mappings "DeviceName=${ROOT_DEVICE},Ebs={VolumeSize=${VOLUME_GB},VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}"
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${NAME}}]"
  --query 'Instances[0].InstanceId'
  --output text
)
if [ -n "$SUBNET_ID" ]; then
  RUN_ARGS+=(--subnet-id "$SUBNET_ID")
fi
if [ -n "$KEY_NAME" ]; then
  RUN_ARGS+=(--key-name "$KEY_NAME")
fi

echo "Launching ${INSTANCE_TYPE} instance in ${REGION}..."
INSTANCE_ID="$(aws "${RUN_ARGS[@]}")" || die "EC2 run-instances failed."
[ -n "$INSTANCE_ID" ] && [ "$INSTANCE_ID" != "None" ] || die "EC2 did not return an instance id."
echo "Instance: $INSTANCE_ID"

aws ec2 wait instance-running --region "$REGION" --instance-ids "$INSTANCE_ID" \
  || die "Instance $INSTANCE_ID did not reach running state."
aws ec2 wait instance-status-ok --region "$REGION" --instance-ids "$INSTANCE_ID" \
  || echo "Warning: instance status check is still pending; continuing to wait for the app."

PUBLIC_IP="$(aws ec2 describe-instances --region "$REGION" --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)"
if [ -z "$PUBLIC_IP" ] || [ "$PUBLIC_IP" = "None" ]; then
  die "Instance $INSTANCE_ID has no public IPv4 address. Use a public subnet with auto-assign public IPv4, or check the EC2 console."
fi

APP_URL="http://${PUBLIC_IP}:${PORT}"
echo "Waiting for the bootstrap to finish at ${APP_URL}/api/health ..."
echo "(First boot downloads Blender, FFmpeg and Python packages; this can take 5-15 minutes.)"

START_TS="$(date +%s)"
DEADLINE=$((START_TS + WAIT_TIMEOUT))
READY="0"
while [ "$(date +%s)" -le "$DEADLINE" ]; do
  if curl -fsS --max-time 5 "${APP_URL}/api/health" -o "$HEALTH_FILE" 2>/dev/null; then
    if HEALTH_SUMMARY="$(python3 - "$HEALTH_FILE" 2>/dev/null <<'PY'
import json
import sys

health = json.load(open(sys.argv[1], encoding="utf-8"))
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
    raise SystemExit(1)
print("CPU budget %s/%s cores, nice %s" % (town.get("cpu_limit"), town.get("cpu_total"), town.get("cpu_nice")))
PY
)"; then
      READY="1"
      break
    fi
  fi
  NOW="$(date +%s)"
  echo "  still waiting... $((NOW - START_TS))s elapsed"
  sleep 10
done

if [ "$READY" != "1" ]; then
  echo "" >&2
  echo "Town Studio did not answer healthy within ${WAIT_TIMEOUT}s." >&2
  echo "Instance ${INSTANCE_ID} is still running (${APP_URL})." >&2
  echo "Inspect the bootstrap log with:" >&2
  echo "  aws ec2 get-console-output --region ${REGION} --instance-id ${INSTANCE_ID} --output text | tail -n 120" >&2
  echo "or connect to the instance and run: sudo tail -n 200 /var/log/town-studio-bootstrap.log" >&2
  exit 1
fi

cat <<EOF

Town Studio is ready!
  URL:             ${APP_URL}
  Instance:        ${INSTANCE_ID} (${INSTANCE_TYPE}, ${REGION})
  Security group:  ${SG_ID} (TCP ${PORT} from ${ALLOWED_CIDR})
  Server check:    ${HEALTH_SUMMARY}

Open ${APP_URL} in your browser.
Stop:      aws ec2 stop-instances --region ${REGION} --instance-ids ${INSTANCE_ID}
Terminate: aws ec2 terminate-instances --region ${REGION} --instance-ids ${INSTANCE_ID}
EOF
