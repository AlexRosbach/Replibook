from __future__ import annotations

from replibook.scanner.config_files import classify, parse_dpkg_conffiles, parse_pacman_modified, parse_rpm_verify, should_skip
from replibook.scanner.deployments import parse_compose_ls
from replibook.scanner.docker_scanner import container_from_inspect, parse_mounts, parse_ports
from replibook.scanner.packages import (
    is_versioned_kernel,
    parse_apt_list_local,
    parse_choco_list,
    parse_flatpak_list,
    parse_mas_list,
    parse_npm_global,
    parse_pipx_json,
    parse_snap_list,
    parse_winget_export,
)
from replibook.scanner.repositories import apt_source_is_active, apt_source_keyrings, apt_source_url, dnf_repo_gpg_files
from replibook.scanner.scheduled_tasks import ScheduledTaskScanner
from replibook.scanner.services import display_name, parse_systemctl_show
from replibook.scanner.users import build_linux_accounts
from replibook.utils import ansible_os_family, parse_os_release
from replibook.utils.pkgowner import parse_dpkg_search, parse_pacman_qo, parse_rpm_qf


def test_os_release_family():
    ubuntu = parse_os_release('ID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\n')
    assert ubuntu["VERSION_ID"] == "24.04"
    assert ansible_os_family(ubuntu) == "Debian"
    assert ansible_os_family({"ID": "rocky", "ID_LIKE": "rhel centos fedora"}) == "RedHat"
    assert ansible_os_family({"ID": "somethingnew", "ID_LIKE": "arch"}) == "Archlinux"
    assert ansible_os_family({"ID": "unknown"}) == ""


def test_versioned_kernel_filter():
    assert is_versioned_kernel("linux-image-6.8.0-45-generic")
    assert is_versioned_kernel("linux-headers-6.1.0-18-amd64")
    assert not is_versioned_kernel("linux-image-generic")
    assert not is_versioned_kernel("linux-libc-dev")


def test_apt_list_local():
    output = "Listing...\nfoo/now 1.0 amd64 [installed,local]\nbar/noble,now 2.0 amd64 [installed]\nbaz/now 1 all [installed,automatic,local]\n"
    assert parse_apt_list_local(output) == {"foo", "baz"}


def test_snap_list():
    output = (
        "Name    Version   Rev    Tracking       Publisher   Notes\n"
        "core22  20240111  1122   latest/stable  canonical✓  base\n"
        "snapd   2.61      21184  latest/stable  canonical✓  snapd\n"
        "lxd     5.21.1    28463  5.21/stable/…  canonical✓  -\n"
        "code    1.90      160    latest/stable  vscode✓     classic\n"
        "mytool  0.1       x1     -              -           -\n"
    )
    packages = {p.name: p for p in parse_snap_list(output)}
    assert set(packages) == {"lxd", "code", "mytool"}
    assert packages["lxd"].channel == "5.21/stable"
    assert packages["code"].classic is True
    assert packages["mytool"].source == "local"


def test_flatpak_pipx_npm_mas():
    flatpaks = parse_flatpak_list("org.gimp.GIMP\tflathub\tsystem\ncom.example.App\tfoo\tuser\n")
    assert flatpaks[0].channel == "flathub" and flatpaks[0].user == ""
    assert flatpaks[1].user
    pipx = parse_pipx_json('{"venvs": {"httpie": {"metadata": {"main_package": {"package": "httpie", "package_or_url": "httpie", "package_version": "3.2"}}},'
                           ' "mine": {"metadata": {"main_package": {"package": "mine", "package_or_url": "/home/a/src/mine"}}}}}', "alice")
    assert [(p.name, p.source, p.user) for p in pipx] == [("httpie", "repo", "alice"), ("mine", "local", "alice")]
    npm = parse_npm_global('{"dependencies": {"npm": {"version": "10"}, "typescript": {"version": "5.4"}, "x": {"resolved": "file:../x"}}}')
    assert [(p.name, p.source) for p in npm] == [("typescript", "repo"), ("x", "local")]
    mas = parse_mas_list("497799835  Xcode              (15.0)\n409183694  Keynote  (13.1)\n")
    assert [p.name for p in mas] == ["497799835", "409183694"]


def test_windows_package_parsers():
    winget = parse_winget_export({"Sources": [{"SourceDetails": {"Name": "winget"}, "Packages": [{"PackageIdentifier": "Git.Git"}]}]})
    assert winget[0].name == "Git.Git" and winget[0].manager == "winget"
    choco = parse_choco_list("chocolatey|2.2.2\ngit|2.45.0\n7zip|23.1\n")
    assert [p.name for p in choco] == ["git", "7zip"]


def test_dpkg_conffiles():
    output = (
        "adduser\t\n /etc/deluser.conf 773fb95e98a27947de4a95abb3d3f2a2\n"
        "nginx-common:amd64\t\n /etc/nginx/nginx.conf abc123\n /etc/nginx/old.conf def456 obsolete\n"
        "bash\t /etc/bash.bashrc 111\n"
    )
    assert parse_dpkg_conffiles(output) == [
        ("adduser", "/etc/deluser.conf", "773fb95e98a27947de4a95abb3d3f2a2"),
        ("nginx-common", "/etc/nginx/nginx.conf", "abc123"),
        ("bash", "/etc/bash.bashrc", "111"),
    ]


def test_rpm_and_pacman_modified():
    rpm = "S.5....T.  c /etc/ssh/sshd_config\n.......T.  c /etc/untouched\nS.5....T.    /usr/bin/x\n"
    assert parse_rpm_verify(rpm) == ["/etc/ssh/sshd_config"]
    pacman = "Name            : pacman\nBackup Files    :\nMODIFIED\t/etc/pacman.conf\nUNMODIFIED\t/etc/makepkg.conf\n"
    assert parse_pacman_modified(pacman) == [("pacman", "/etc/pacman.conf")]


def test_config_classification():
    assert classify("/etc/systemd/system/x.service") == "unit"
    assert classify("/etc/ufw/user.rules") == "firewall"
    assert classify("/etc/netplan/01.yaml") == "network"
    assert classify("/etc/cron.daily/backup") == "cron"
    assert classify("/etc/cron.d/backup") == "cron"
    assert classify("/etc/nginx/nginx.conf") == "config"
    assert should_skip("/etc/nginx/nginx.conf.dpkg-old")
    assert should_skip("/etc/apt/sources.list.d/x.list")
    assert not should_skip("/etc/sudoers.d/admins")


def test_package_owner_parsers():
    assert parse_dpkg_search("nginx-common: /etc/nginx/nginx.conf\ndiversion by x from: /y\nlibc6:amd64, libc6:i386: /lib/x\n") == {
        "/etc/nginx/nginx.conf": "nginx-common", "/lib/x": "libc6",
    }
    assert parse_rpm_qf(["/a", "/b"], "openssh-server\nfile /b is not owned by any package\n") == {"/a": "openssh-server"}
    assert parse_pacman_qo("/etc/pacman.conf is owned by pacman 6.0.2-9\nerror: No package owns /x\n") == {"/etc/pacman.conf": "pacman"}


def test_systemctl_show():
    output = "Id=nginx.service\nFragmentPath=/usr/lib/systemd/system/nginx.service\n\nId=foo.timer\nFragmentPath=/etc/systemd/system/foo.timer\n"
    units = parse_systemctl_show(output)
    assert units["nginx.service"]["FragmentPath"].endswith("nginx.service")
    assert display_name("nginx.service") == "nginx"
    assert display_name("foo.timer") == "foo.timer"


def test_linux_accounts():
    passwd = (
        "root:x:0:0:root:/root:/bin/bash\n"
        "alice:x:1000:1000:Alice,,,:/home/alice:/bin/bash\n"
        "svc:x:999:999::/var/lib/svc:/usr/sbin/nologin\n"
        "nobody:x:65534:65534:nobody:/nonexistent:/usr/sbin/nologin\n"
    )
    group = "root:x:0:\nsudo:x:27:alice\ndocker:x:998:alice\nalice:x:1000:\ndevs:x:1001:alice,bob\n"
    shadow = "alice:$6$salt$hash:19000:0:99999:7:::\nroot:*:19000::::::\n"
    users, groups = build_linux_accounts(passwd, group, "UID_MIN 1000\nUID_MAX 60000\n", shadow, key_reader=lambda home: ["ssh-ed25519 KEY"])
    assert [u.name for u in users] == ["alice"]
    alice = users[0]
    assert alice.comment == "Alice"
    assert alice.groups == ["devs", "docker", "sudo"]
    assert alice.primary_group == "alice"
    assert alice.password_hash == "$6$salt$hash"
    assert alice.authorized_keys == ["ssh-ed25519 KEY"]
    by_name = {g.name: g for g in groups}
    assert by_name["devs"].members == ["alice"] and not by_name["devs"].system
    assert by_name["sudo"].system


def test_apt_sources():
    listing = "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu noble stable\n"
    assert apt_source_keyrings(listing) == ["/etc/apt/keyrings/docker.gpg"]
    assert apt_source_url(listing) == "https://download.docker.com/linux/ubuntu"
    assert apt_source_is_active("/x.list", listing)
    assert not apt_source_is_active("/x.list", "# deb https://old\n")
    deb822 = "Types: deb\nURIs: https://ppa.launchpadcontent.net/x/ubuntu/\nSuites: noble\nSigned-By: /etc/apt/keyrings/x.gpg\n"
    assert apt_source_keyrings(deb822) == ["/etc/apt/keyrings/x.gpg"]
    assert apt_source_url(deb822) == "https://ppa.launchpadcontent.net/x/ubuntu/"
    assert not apt_source_is_active("/x.sources", deb822 + "Enabled: no\n")
    assert dnf_repo_gpg_files("gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-x https://example/key\n") == ["/etc/pki/rpm-gpg/RPM-GPG-KEY-x"]


def test_compose_ls():
    output = '[{"Name":"demo","Status":"running(1)","ConfigFiles":"/srv/demo/compose.yml,/srv/demo/override.yml"}]'
    assert parse_compose_ls(output) == {"demo": "/srv/demo"}
    assert parse_compose_ls("garbage") == {}


def test_docker_inspect_mapping():
    attrs = {
        "Name": "/web",
        "Image": "sha256:abc",
        "Config": {
            "Image": "nginx:1.27",
            "Env": ["PATH=/usr/bin", "DB_PASSWORD=x", "MODE=prod"],
            "Cmd": ["nginx", "-g", "daemon off;"],
            "Labels": {"com.docker.compose.project": "demo"},
            "User": "101",
        },
        "HostConfig": {
            "RestartPolicy": {"Name": "always"},
            "PortBindings": {"80/tcp": [{"HostIp": "", "HostPort": "8080"}], "53/udp": [{"HostIp": "127.0.0.1", "HostPort": "5353"}]},
            "NetworkMode": "appnet",
            "Privileged": True,
            "CapAdd": ["NET_ADMIN"],
            "Devices": [{"PathOnHost": "/dev/net/tun", "PathInContainer": "/dev/net/tun", "CgroupPermissions": "rwm"}],
        },
        "Mounts": [
            {"Type": "volume", "Name": "data", "Source": "/var/lib/docker/volumes/data/_data", "Destination": "/data", "RW": True},
            {"Type": "bind", "Source": "/srv/conf", "Destination": "/conf", "RW": False, "Mode": "ro"},
        ],
        "NetworkSettings": {"Networks": {"appnet": {}, "bridge": {}}},
        "State": {"Running": False},
    }
    image = {"Config": {"Env": ["PATH=/usr/bin"], "Cmd": ["nginx", "-g", "daemon off;"]}, "RepoDigests": []}
    container = container_from_inspect(attrs, image)
    assert container.name == "web"
    assert container.env_vars == {"DB_PASSWORD": "x", "MODE": "prod"}
    assert container.command == []
    assert container.restart_policy == "always"
    assert container.ports == ["127.0.0.1:5353:53/udp", "8080:80"]
    assert container.volumes == ["data:/data", "/srv/conf:/conf:ro"]
    assert container.networks == ["appnet"] and container.network_mode == ""
    assert container.compose_project == "demo"
    assert container.local_image is True
    assert container.running is False
    assert container.privileged and container.capabilities == ["NET_ADMIN"]
    assert container.devices == ["/dev/net/tun:/dev/net/tun:rwm"]

    host_mode = container_from_inspect({"Name": "/h", "Config": {"Image": "x"}, "HostConfig": {"NetworkMode": "host"}}, None)
    assert host_mode.network_mode == "host" and host_mode.networks == []
    assert host_mode.restart_policy == "no"
    assert host_mode.local_image is False


def test_ports_and_mounts_helpers():
    assert parse_ports({"PortBindings": {"80/tcp": None}}) == []
    assert parse_mounts([{"Type": "tmpfs", "Destination": "/tmp"}]) == []


def test_cron_parsing():
    scanner = ScheduledTaskScanner()
    tasks = scanner._parse_crontab(
        "SHELL=/bin/sh\n# comment\n*/5 * * * * root /usr/bin/check\n@reboot root /usr/bin/boot\n", source="/etc/cron.d/x", system_crontab=True,
    )
    assert [(t.schedule, t.user, t.command) for t in tasks] == [("*/5 * * * *", "root", "/usr/bin/check"), ("@reboot", "root", "/usr/bin/boot")]
    user = scanner._parse_crontab("0 1 * * * echo hi\n", source="crontab:alice", system_crontab=False)
    assert user[0].command == "echo hi" and user[0].user == ""
