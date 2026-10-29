#!/usr/bin/env bash
# PlanktoSense host setup for a Radxa Rock 5B running Radxa Debian (bookworm, arm64).
# Installs Docker Engine + the compose and buildx plugins from Docker's official apt repo.
# Debian's own repo ships docker.io but no docker-compose-plugin.
#
# Usage (on the Rock, as a sudo-capable user):
#   ./provisioning/setup.sh
# Then LOG OUT AND BACK IN (or reboot) so the docker group applies, and run `just up` in the repo.
#
# TODO: later replace this with a proper provisioning workflow (image build / ansible) instead of
# running it over an SSH session.
set -euo pipefail

if [[ $EUID -eq 0 ]]; then
    echo "Run as your normal user (the script uses sudo where needed)." >&2
    exit 1
fi

. /etc/os-release
echo "==> Host: ${PRETTY_NAME:-unknown} ($(dpkg --print-architecture))"

echo "==> Updating the system"
sudo apt-get update
sudo apt-get upgrade -y
sudo apt-get install -y ca-certificates curl gnupg git iptables

# Radxa's Rockchip kernels lack some nftables features Docker's iptables-nft backend needs.
# Switch to legacy iptables BEFORE installing Docker, or dockerd fails to set up its network.
echo "==> Switching iptables to legacy"
sudo update-alternatives --set iptables /usr/sbin/iptables-legacy
sudo update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy

echo "==> Removing conflicting distro packages (if any)"
for pkg in docker.io docker-doc docker-compose podman-docker containerd runc; do
    if dpkg -s "$pkg" >/dev/null 2>&1; then
        sudo apt-get remove -y "$pkg"
    fi
done

echo "==> Adding Docker's apt repository"
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/debian ${VERSION_CODENAME} stable" |
    sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update

echo "==> Installing Docker Engine, compose and buildx plugins"
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker

echo "==> Adding $USER to the docker group"
sudo usermod -aG docker "$USER"

# `just` runs the repo's task targets (just up / down / logs / mock / test).
if ! command -v just >/dev/null 2>&1; then
    sudo apt-get install -y just || echo "!! 'just' not in apt; see https://github.com/casey/just#installation"
fi

cat <<EOF

Done. Next steps:
  1. Log out and back in (or reboot): the docker group membership only applies to new logins.
     Check with: docker run --rm hello-world
  2. Mount the NVMe SSD and point the stack at it, e.g.
       sudo mkdir -p /mnt/nvme/planktosense && sudo chown "$USER" /mnt/nvme/planktosense
       echo 'PLANKTOSENSE_DATA=/mnt/nvme/planktosense' >> .env    # in the repo root
     TODO: add the fstab entry for the NVMe (by UUID) once the disk layout is fixed.
  3. In the repo: just up     (real hardware)   or   just mock   (mock data)
EOF
