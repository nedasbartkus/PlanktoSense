# PlanktoSense Host Provisioning with Ansible

The stack runs in Docker-compose on a Radxa Rock 5B (Radxa Debian bookworm, arm64), set up via Ansible

## Get started

1. Flash Radxa OS (or Armbian / Debian bookworm arm64 minimal install)

2. Add machines to `hosts.ini`:
   - Group `r5b` - Radxa Rock 5B devices

   Example `hosts.ini`:

   ```
   [r5b]
   rock5b ansible_host=192.168.1.100 ansible_user=root
   ```

3. Set up venv and activate:

   ```bash
   python -m venv venv
   source venv/bin/activate
   ```

4. Install Ansible:

   ```bash
   pip install ansible
   ```

5. Run playbook:

   ```bash
   cd ansible/
   ansible-playbook orchestrate.yml
   ```

   Docker group applies after logout/reboot. You can verify with: `docker run --rm hello-world`

6. Mount NVMe SSD (optional, for persistent data):

   ```bash
   sudo mkdir -p /mnt/ssd/planktosense && sudo chown "$USER" /mnt/ssd/planktosense   # NVMe SSD, not the SD card
   echo 'PLANKTOSENSE_DATA=/mnt/ssd/planktosense' >> .env    # in src/
   ```

7. In src/: just up (real hardware) or `just mock` (mock data)

## What these playbooks do

`install-docker.yml` installs Docker Engine from Docker's official apt repository on `r5b` hosts;
configures JSON logging; adds the current user to the docker group.

`install-just.yml` installs the `just` task runner (if not present).

`orchestrate.yml` imports the above playbooks in order: Docker → just → project files.

## Post-playbook steps

- Log out and back in (or reboot) so the docker group applies
- Mount NVMe SSD and point the stack at it (step 6)
- In src/: `just up` (real hardware) or `just mock` (mock data)
