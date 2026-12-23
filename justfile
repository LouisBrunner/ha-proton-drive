set default-list

inside_docker := path_exists("/.indocker")
root := justfile_directory()

setup:
    uv sync

[group("dev")]
[parallel]
dev: dev-start (docker-exec 'just dev-hass')

[group("dev")]
[private]
dev-start:
    docker compose up --build

[env("UV_LINK_MODE", "copy")]
[group("dev")]
dev-hass:
    #!/usr/bin/env sh
    uv sync --group hass
    if [ ! -d "{{ root }}/config" ]; then
        mkdir -p "{{ root }}/config"
        hass --config "{{ root }}/config" --script ensure_config
    fi
    hass --config "{{ root }}/config" --debug

[group("dev")]
deploy host="root@homeassistant.local" port="2020":
    scp -rP {{ port }} custom_components/proton_drive {{ host }}:/homeassistant/custom_components/

[group("vet")]
vet: check test

[group("vet")]
check:
    uv run ruff format --diff
    uv run ruff check
    uv run ty check
    uv run tombi format --check --diff
    uv run tombi lint --error-on-warnings

[group("vet")]
[linux]
test:
    uv run --group test pytest

[group("vet")]
[macos]
test: (docker-exec 'uv run --group test pytest')

[group("vet")]
format:
    uv run ruff format
    uv run ruff check --fix
    uv run tombi format

[group("devcontainer")]
devcontainer:
    docker compose exec -it devcontainer ash

[group("devcontainer")]
[private]
docker-exec cmd:
    #!/usr/bin/env sh

    if [ "{{ inside_docker }}" = "true" ]; then
      {{ cmd }}
    else
      docker compose exec -T devcontainer just docker-env '{{ cmd }}'
    fi

[group("devcontainer")]
[private]
docker-env cmd:
    #!/usr/bin/env sh
    export PATH="/tmp/.venv/bin:$PATH"
    export PYTHONPATH="${PYTHONPATH:-}:{{ root }}/custom_components"
    export UV_LINK_MODE=symlink
    export UV_PROJECT_ENVIRONMENT=/tmp/.venv
    {{ cmd }}

[script("uv")]
manifest-sync:
    import json
    import re
    import tomllib
    from pathlib import Path

    root = Path("{{ justfile_dir() }}")

    pyproject = tomllib.loads((root / "pyproject.toml").read_text())
    deps = sorted(
        pyproject["project"]["dependencies"],
        key=lambda d: re.split(r"[><=!~\[]", d)[0].strip(),
    )

    manifest_path = root / "custom_components" / "proton_drive" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())

    if manifest.get("requirements") == deps:
        print("manifest.json requirements already up to date")
    else:
        manifest["requirements"] = deps
        manifest_path.write_text(json.dumps(manifest, indent="\t") + "\n")
        print(f"Updated manifest.json requirements: {deps}")
