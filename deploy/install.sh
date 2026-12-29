#!/usr/bin/env bash
# 在 Ubuntu / Debian 云服务器上安装本项目并注册 systemd 服务。
# 用法：
#   sudo bash deploy/install.sh
# 默认安装到 /opt/kook-game。请先把 .env 准备好（或安装后再填）。
set -euo pipefail

PROJECT_DIR="/opt/kook-game"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

if [[ "${EUID}" -ne 0 ]]; then
  echo "请用 root 运行：sudo bash deploy/install.sh" >&2
  exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
  echo "缺少 python3，请先安装：apt-get update && apt-get install -y python3 python3-venv" >&2
  exit 1
fi

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)'; then
  echo "需要 Python 3.9 或更高版本，当前：$(python3 --version 2>&1)" >&2
  exit 1
fi

if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "缺少 python3-venv，请先安装：apt-get update && apt-get install -y python3-venv" >&2
  exit 1
fi

echo "[1/5] 复制项目到 ${PROJECT_DIR}"
mkdir -p "${PROJECT_DIR}"
if [[ "${SOURCE_DIR}" != "${PROJECT_DIR}" ]]; then
  install -m 0644 "${SOURCE_DIR}"/*.py "${SOURCE_DIR}/requirements.txt" "${PROJECT_DIR}/"
  mkdir -p "${PROJECT_DIR}/assets"
  install -m 0644 "${SOURCE_DIR}/assets/kook.ico" "${PROJECT_DIR}/assets/"
  if [[ -f "${SOURCE_DIR}/.env" ]]; then
    install -m 0600 "${SOURCE_DIR}/.env" "${PROJECT_DIR}/.env"
  fi
fi

if [[ ! -f "${PROJECT_DIR}/.env" ]]; then
  install -m 0600 "${SOURCE_DIR}/.env.example" "${PROJECT_DIR}/.env"
  echo "    已生成 ${PROJECT_DIR}/.env，请填入 KOOK_BOT_TOKEN 后再启动服务。"
fi

echo "[2/5] 创建虚拟环境并安装依赖"
if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "    正在安装 ffmpeg…"
  apt-get update
  apt-get install -y ffmpeg
fi
python3 -m venv "${PROJECT_DIR}/.venv"
"${PROJECT_DIR}/.venv/bin/python" -m pip install --upgrade pip
"${PROJECT_DIR}/.venv/bin/python" -m pip install -r "${PROJECT_DIR}/requirements.txt"

echo "[3/5] 安装 systemd 服务"
install -m 0644 "${SOURCE_DIR}/deploy/kook-game.service" /etc/systemd/system/kook-game.service
systemctl daemon-reload
systemctl enable kook-game.service

echo "[4/5] 当前配置检查"
if grep -q '^KOOK_BOT_TOKEN=$' "${PROJECT_DIR}/.env" || ! grep -q '^KOOK_BOT_TOKEN=.' "${PROJECT_DIR}/.env"; then
  echo "    ${PROJECT_DIR}/.env 里还没有填 KOOK_BOT_TOKEN。"
  echo "    填好后运行：systemctl start kook-game && journalctl -u kook-game -f"
  exit 0
fi

echo "[5/5] 启动服务"
systemctl restart kook-game.service
echo "已启动。查看日志：journalctl -u kook-game -f"
