# Robo_Shot ROS2 통신 환경 (서버 PC·비전 PC 공통, CycloneDDS. 같은 망 또는 Tailscale VPN)
# Tailscale을 쓰면 IP는 `tailscale ip -4` 로 확인한 100.x.x.x 주소를 넣는다.
#
# 사용:
#   ROBO_SHOT_SERVER_IP=172.16.0.11 ROBO_SHOT_VISION_IP=172.16.0.12 \
#     source ~/workspace/Robo_Shot/app/robot/config/robo_shot_env.sh
#   (IP를 매번 쓰기 싫으면 아래 기본값을 고친다)
#
# .bashrc의 다른 프로젝트 설정(cobot: lo 전용, 디스커버리 서버 등)을 이 터미널에서만 덮어쓴다.

_RS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ---- PC마다 다른 값 ----
export ROBO_SHOT_SERVER_IP="${ROBO_SHOT_SERVER_IP:-172.16.0.11}"   # 서버 PC (sewoong)
export ROBO_SHOT_VISION_IP="${ROBO_SHOT_VISION_IP:-172.16.0.12}"   # 비전 PC: 실제 IP로 바꾸기
# 망 장치: 지정하지 않으면 Tailscale(VPN)이 켜져 있으면 tailscale0, 아니면 인터넷이 나가는 장치
if [ -z "${ROBO_SHOT_IFACE}" ]; then
  if ip link show tailscale0 >/dev/null 2>&1; then
    ROBO_SHOT_IFACE=tailscale0
  else
    ROBO_SHOT_IFACE="$(ip route show default 2>/dev/null | awk '{print $5; exit}')"
  fi
fi
export ROBO_SHOT_IFACE

source /opt/ros/jazzy/setup.bash

unset ROS_SUPER_CLIENT ROS_DISCOVERY_SERVER ROS_LOCALHOST_ONLY ROS_STATIC_PEERS
export ROS_DOMAIN_ID=42
export ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET
export RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CYCLONEDDS_URI="file://${_RS_DIR}/cyclonedds_lan.xml"

# Robo_Shot 워크스페이스가 빌드돼 있으면 함께 불러온다
if [ -f "${_RS_DIR}/../install/setup.bash" ]; then
  source "${_RS_DIR}/../install/setup.bash"
fi

ros2 daemon stop >/dev/null 2>&1

echo "[Robo_Shot] DOMAIN=${ROS_DOMAIN_ID} RMW=${RMW_IMPLEMENTATION} IFACE=${ROBO_SHOT_IFACE}"
echo "[Robo_Shot] 서버=${ROBO_SHOT_SERVER_IP} 비전=${ROBO_SHOT_VISION_IP}"
if [ -z "${ROBO_SHOT_IFACE}" ] || ! ip link show "${ROBO_SHOT_IFACE}" >/dev/null 2>&1; then
  echo "[Robo_Shot] 경고: 망 장치를 찾지 못했습니다. ROBO_SHOT_IFACE=<장치이름> 으로 지정하세요 (ip -br addr)."
fi
unset _RS_DIR
