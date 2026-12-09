"""Synthetic scan results shared by the tests and the CI syntax check."""
from __future__ import annotations

import base64
import hashlib

from replibook.models.scan_result import (
    ComposeDeployment,
    ContainerInfo,
    FileInfo,
    GroupInfo,
    NetworkInterfaceInfo,
    PackageInfo,
    RepositoryInfo,
    ScheduledTaskInfo,
    ServiceInfo,
    SystemConfigInfo,
    UserInfo,
)
from replibook.models.serialization import META_KEY


def file_info(path: str, content: bytes = b"x=1\n", **kwargs) -> FileInfo:
    return FileInfo(
        path=path,
        content_b64=base64.b64encode(content).decode(),
        sha256=hashlib.sha256(content).hexdigest(),
        size=len(content),
        **kwargs,
    )



def linux_scan_data() -> dict:
    return {
        META_KEY: {"hostname": "web01", "host_os": "linux", "modules": [], "include_secrets": False},
        "system": [SystemConfigInfo(
            hostname="web01", timezone="Europe/Berlin", locale="de_DE.UTF-8", distribution="ubuntu",
            distribution_version="24.04", distribution_release="noble", os_family="Debian", architecture="x86_64",
        )],
        "repositories": [RepositoryInfo(
            name="docker", manager="apt", url="https://download.docker.com/linux/ubuntu",
            files=[file_info("/etc/apt/sources.list.d/docker.list", b"deb [signed-by=/etc/apt/keyrings/docker.asc] x noble stable\n", kind="repo"),
                   file_info("/etc/apt/keyrings/docker.asc", b"KEY", kind="repo_key")],
        )],
        "packages": [
            PackageInfo(name="nginx", version="1.24", manager="apt"),
            PackageInfo(name="docker-ce", version="27", manager="apt"),
            PackageInfo(name="custom-tool", manager="apt", source="local", note="local deb"),
            PackageInfo(name="lxd", manager="snap", channel="5.21/stable"),
            PackageInfo(name="httpie", manager="pipx", user="alice"),
        ],
        "config_files": [
            file_info("/etc/nginx/sites-available/app", b"server {}\n", package=""),
            FileInfo(path="/etc/nginx/sites-enabled/app", link_target="/etc/nginx/sites-available/app"),
            file_info("/etc/sudoers.d/alice", b"alice ALL=(ALL) NOPASSWD:ALL\n", mode="0440"),
            file_info("/etc/systemd/system/myapp.service", b"[Service]\nExecStart=/bin/true\n", kind="unit"),
            file_info("/etc/sysctl.d/99-custom.conf", b"vm.swappiness=10\n"),
            file_info("/etc/netplan/50-cloud.yaml", b"network: {}\n", kind="network"),
            file_info("/etc/ufw/user.rules", b"*filter\n", kind="firewall"),
            FileInfo(path="/etc/ssl/private/site.key", sensitive=True, skipped_reason="contains secrets; rerun with --include-secrets to capture it"),
        ],
        "users": [UserInfo(name="alice", uid=1000, primary_group="alice", groups=["sudo", "docker"], home="/home/alice",
                           shell="/bin/bash", authorized_keys=["ssh-ed25519 AAAA alice@laptop"])],
        "groups": [GroupInfo(name="alice", gid=1000, members=[]), GroupInfo(name="sudo", gid=27, members=["alice"], system=True)],
        "services": [
            ServiceInfo(name="nginx", enabled=True, state="started", package="nginx"),
            ServiceInfo(name="myapp", enabled=True, state="started", custom=True),
            ServiceInfo(name="apt-daily.timer", enabled=True, state="started"),
            ServiceInfo(name="openvpn@client", enabled=True, state=""),
            ServiceInfo(name="static-helper", enabled=False, state="started"),
        ],
        "scheduled_tasks": [
            ScheduledTaskInfo(name="crontab:alice:1", source="crontab:alice", schedule="15 3 * * *", command="backup.sh {{ x }}", user="alice"),
            ScheduledTaskInfo(name="healthcheck:1", source="/etc/cron.d/healthcheck", schedule="@daily", command="/usr/local/bin/hc", user="root"),
            ScheduledTaskInfo(name="php:1", source="/etc/cron.d/php", schedule="9 * * * *", command="sessionclean", user="root", package="php-common"),
        ],
        "docker": [
            ContainerInfo(name="web", image="nginx:1.27", ports=["8080:80"], volumes=["data:/data"],
                          env_vars={"DB_PASSWORD": "s3cret", "MODE": "{{ prod }}"}, restart_policy="no", networks=["appnet"]),
            ContainerInfo(name="demo-app-1", image="demo:1", compose_project="demo"),
            ContainerInfo(name="builder", image="local/builder:dev", local_image=True),
        ],
        "deployments": [ComposeDeployment(directory="/srv/demo", name="demo", files=[
            file_info("/srv/demo/compose.yml", b"services: {}\n", kind="compose"),
            FileInfo(path="/srv/demo/.env", kind="compose", sensitive=True, skipped_reason="contains secrets"),
        ])],
        "network": [NetworkInterfaceInfo(name="eth0", manager="networkmanager", addresses=["10.0.0.2/24"], gateway4="10.0.0.1",
                                         nameservers=["1.1.1.1"], connection_name="Wired")],
    }
