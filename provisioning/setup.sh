#!/usr/bin/env bash
# a starting script for now, later it would be better to set up a proper provisioning workflow, to not have to clone/wget stuff over ssh login session
# so for now this suffices

# update and install docker
sudo apt update && sudo apt upgrade -y
sudo apt install -y docker.io docker-compose-plugin git curl
sudo usermod -aG docker $USER
# apparenlty rockchip iptables conflict on Radxa Debian builds
sudo update-alternatives --set iptables /usr/sbin/iptables-legacy
sudo update-alternatives --set ip6tables /usr/sbin/ip6tables-legacy
