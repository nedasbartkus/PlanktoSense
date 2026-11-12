# Mock environment on Linux
Set up a container running Debian (armbian we use on our board is a Debian image with patches, device trees, and board config scripts), which we can work on when away from the actual Rock 5B.
Not to be confused with Docker containers - LXD runs long-lived system containers, that you can manage over ssh or any deployment tool much the same way you'd run any Linux system.
This is sufficient for now, but at some point it might no longer be enough due to needing to interface with the hardware. 
1. install LXD by `snap install lxd`, or via your distro's package manager
2. initialize with defaults
  ```
  sudo lxd init --auto
  ```
3. launch debian 13, name the container planktosense
  ```
  lxc launch images:debian/13 planktosense
  ```
4. since we're going to be using Docker, which wasn't meant to run in containers in the first place, it needs some filesystem backing and features so layers can be stored and stacked fast and wasting little space.
  ```
  lxc config set planktosense security.nesting=true security.syscalls.intercept.mknod=true security.syscalls.intercept.setxattr=true
  ```
  Set up storage pool and volume
  ```
  lxc storage create docker btrfs
  lxc storage volume create docker planktosense
  lxc config device add planktosense docker disk pool=docker source=planktosense path=/var/lib/docker
  ```
5. restart container
```
lxc restart
```
6. run commands with `lxc exec planktosense -- <command>`. Type `bash` instead of <command> to get a shell in the container.
