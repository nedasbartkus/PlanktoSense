# Mock environment on Linux
Set up a container running Debian (armbian we use on our board is a Debian image with patches, device trees, and board config scripts), which we can work on when away from the actual Rock 5B.
Not to be confused with Docker containers - LXD runs long-lived system containers, that you can manage over ssh or any deployment tool much the same way you'd run any Linux system.
This is sufficient for now, but at some point it might no longer be enough due to needing to interface with the hardware. 
1. install LXD by `snap install lxd`, or via your distro's package manager
2. initialize with defaults
  ```
  sudo lxd init --auto
  ```
3. launch debian 13, name the container whatever
  ```
  lxc launch images:debian/13 whatever
  ```
4. since we're going to be using Docker, which wasn't meant to run in containers in the first place, it needs some filesystem backing and features so layers can be stored and stacked fast and wasting little space.
  ```
  lxc config set whatever security.nesting=true security.syscalls.intercept.mknod=true security.syscalls.intercept.setxattr=true
  ```
5. restart container
```
lxc restart
```
6. run commands with `lxc exec whatever -- <command>`. Type `bash` instead of <command> to get a shell in the container.
