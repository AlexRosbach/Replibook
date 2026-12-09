from __future__ import annotations

import json

from replibook.models.scan_result import ContainerInfo
from replibook.scanner.base import BaseScanner
from replibook.utils import has_command

_DEFAULT_NETWORKS = {"bridge", "host", "none", "default", ""}
COMPOSE_PROJECT_LABEL = "com.docker.compose.project"


def container_from_inspect(attrs: dict, image_attrs: dict | None = None) -> ContainerInfo:
    """Build a ContainerInfo from `docker inspect` data.

    ``image_attrs`` is the `docker image inspect` data of the container image. It is
    used to drop values that the image already defines (environment, command), so
    the generated task only contains what was configured for this container.
    """
    config = attrs.get("Config") or {}
    host_config = attrs.get("HostConfig") or {}
    image_config = (image_attrs or {}).get("Config") or {}
    labels = config.get("Labels") or {}

    name = str(attrs.get("Name", "")).lstrip("/")
    image_env = set(image_config.get("Env") or [])
    env = {}
    for entry in config.get("Env") or []:
        if entry in image_env or "=" not in entry:
            continue
        key, value = entry.split("=", 1)
        env[key] = value

    command = config.get("Cmd") or []
    if command == (image_config.get("Cmd") or []):
        command = []
    entrypoint = config.get("Entrypoint") or []
    if entrypoint == (image_config.get("Entrypoint") or []):
        entrypoint = []

    mode = str(host_config.get("NetworkMode") or "")
    if mode in {"host", "none"} or mode.startswith("container:"):
        network_mode, networks = mode, []
    else:
        network_mode = ""
        networks = sorted(
            net for net in ((attrs.get("NetworkSettings") or {}).get("Networks") or {})
            if net not in _DEFAULT_NETWORKS
        )

    restart = str(((host_config.get("RestartPolicy") or {}).get("Name")) or "no")

    devices = []
    for device in host_config.get("Devices") or []:
        host_path = device.get("PathOnHost")
        container_path = device.get("PathInContainer") or host_path
        perms = device.get("CgroupPermissions") or "rwm"
        if host_path:
            devices.append(f"{host_path}:{container_path}:{perms}")

    return ContainerInfo(
        name=name,
        image=str(config.get("Image", "")),
        ports=parse_ports(host_config),
        volumes=parse_mounts(attrs.get("Mounts") or []),
        env_vars=env,
        restart_policy=restart,
        command=list(command),
        entrypoint=list(entrypoint),
        networks=networks,
        network_mode=network_mode,
        user=str(config.get("User") or ""),
        privileged=bool(host_config.get("Privileged")),
        capabilities=sorted(host_config.get("CapAdd") or []),
        devices=devices,
        compose_project=str(labels.get(COMPOSE_PROJECT_LABEL, "")),
        local_image=image_attrs is not None and not (image_attrs.get("RepoDigests") or []),
        running=bool((attrs.get("State") or {}).get("Running", True)),
    )


def parse_ports(host_config: dict) -> list[str]:
    ports = []
    for container_port, bindings in (host_config.get("PortBindings") or {}).items():
        port, _, proto = container_port.partition("/")
        suffix = f"/{proto}" if proto and proto != "tcp" else ""
        for binding in bindings or []:
            host_port = binding.get("HostPort", "")
            host_ip = binding.get("HostIp", "")
            if not host_port:
                continue
            prefix = f"{host_ip}:" if host_ip and host_ip not in {"0.0.0.0", "::"} else ""
            ports.append(f"{prefix}{host_port}:{port}{suffix}")
    return sorted(set(ports))


def parse_mounts(mounts: list[dict]) -> list[str]:
    volumes = []
    for mount in mounts:
        destination = mount.get("Destination", "")
        if not destination:
            continue
        if mount.get("Type") == "volume" and mount.get("Name"):
            source = mount["Name"]
        else:
            source = mount.get("Source", "")
        if not source:
            continue
        read_only = mount.get("RW") is False or mount.get("Mode") == "ro"
        volumes.append(f"{source}:{destination}:ro" if read_only else f"{source}:{destination}")
    return volumes


class DockerScanner(BaseScanner):
    def scan(self) -> list[ContainerInfo]:
        containers = self._scan_sdk()
        if containers is None:
            containers = self._scan_cli()
        return sorted(containers, key=lambda c: c.name)

    def _scan_sdk(self) -> list[ContainerInfo] | None:
        try:
            import docker  # type: ignore[import-not-found]

            client = docker.from_env()
            items = client.containers.list(all=True)
        except Exception:
            return None

        containers = []
        image_cache: dict[str, dict | None] = {}
        for item in items:
            attrs = item.attrs
            image_id = attrs.get("Image", "")
            if image_id not in image_cache:
                try:
                    image_cache[image_id] = client.images.get(image_id).attrs
                except Exception:
                    image_cache[image_id] = None
            containers.append(container_from_inspect(attrs, image_cache[image_id]))
        return containers

    def _scan_cli(self) -> list[ContainerInfo]:
        if not has_command("docker"):
            return []
        ids = self._run(["docker", "ps", "-aq"]).split()
        if not ids:
            return []
        try:
            inspected = json.loads(self._run(["docker", "inspect", *ids], timeout=60) or "[]")
        except json.JSONDecodeError:
            return []
        image_ids = sorted({item.get("Image", "") for item in inspected if item.get("Image")})
        images: dict[str, dict] = {}
        if image_ids:
            try:
                for image in json.loads(self._run(["docker", "image", "inspect", *image_ids], timeout=60) or "[]"):
                    images[image.get("Id", "")] = image
            except json.JSONDecodeError:
                pass
        return [container_from_inspect(item, images.get(item.get("Image", ""))) for item in inspected]
