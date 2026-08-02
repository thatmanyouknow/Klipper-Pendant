# Moonraker update manager

Moonraker can pull this repository and restart the pendant service from the Mainsail or Fluidd update screen.

Add the following block to `moonraker.conf`, replacing the repository URL with the real GitHub account:

```ini
[update_manager klipper-pendant]
type: git_repo
path: ~/klipper-pendant
origin: https://github.com/YOUR_GITHUB_USERNAME/klipper-pendant.git
primary_branch: main
managed_services: klipper-pendant
```

Restart Moonraker:

```bash
sudo systemctl restart moonraker
```

The private configuration remains in `~/.config/klipper-pendant/config.json`, outside the Git checkout.
