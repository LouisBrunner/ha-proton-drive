# Proton Drive

**Disclaimer: This is a third-party application not officially supported by Proton.**

Proton Drive integration for Home Assistant (compatible with HACS).

## Installation

1. Add this repository (`https://github.com/LouisBrunner/ha-proton-drive`) as a custom repository in the HACS menu.

2. Install by clicking this button:

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=LouisBrunner&repository=ha-proton-drive)

## Development

```bash
# run HA in dev mode, accessible at http://localhost:8123
just dev
# run tests & linters
just vet
# fix formatting issues
just format
# sync the manifest with pyproject
just manifest-sync
```
