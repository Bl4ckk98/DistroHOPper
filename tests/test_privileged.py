"""The administrator helper, driven through its real protocol against a fake root folder."""

from __future__ import annotations

import os
import threading

import pytest

from distrohopper.core.events import Emitter
from distrohopper.privileged.client import HelperClient, HelperError


@pytest.fixture
def helper(tmp_path, monkeypatch):
    root = tmp_path / "root"
    (root / "etc/NetworkManager/system-connections").mkdir(parents=True)
    (root / "etc/fstab").write_text("UUID=abc / btrfs defaults 0 0\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost\n")
    env = {**os.environ, "DISTROHOPPER_TEST_ROOT": str(root)}
    client = HelperClient(Emitter(cancel=threading.Event()), env=env)
    yield client, root, tmp_path
    client.close()


def test_ping_and_unknown_operations(helper):
    client, _root, _tmp = helper
    assert client.call("ping")["uid"] == os.getuid()
    with pytest.raises(HelperError, match="unknown operation"):
        client.call("shell.run", command="id")


def test_network_connections_lose_the_old_hardware(helper):
    client, root, tmp = helper
    stage = tmp / "stage/etc/NetworkManager/system-connections"
    stage.mkdir(parents=True)
    (stage / "Home.nmconnection").write_text(
        "[connection]\nid=Home\ninterface-name=wlp3s0\n\n[wifi]\nmac-address=AA:BB:CC:DD:EE:FF\nssid=Home\n"
    )
    (stage / "Office.nmconnection").write_text("[connection]\nid=Office\n")
    (root / "etc/NetworkManager/system-connections/Office.nmconnection").write_text("[connection]\nid=Office\n")
    res = client.call("network.restore", dir=str(tmp / "stage"), strip_hardware=True)
    assert res["added"] == ["Home"] and res["skipped"] == ["Office"]
    text = (root / "etc/NetworkManager/system-connections/Home.nmconnection").read_text()
    assert "interface-name" not in text and "mac-address" not in text and "ssid=Home" in text


def test_etc_files_are_limited_to_known_folders(helper):
    client, root, tmp = helper
    src = tmp / "files"
    src.mkdir()
    (src / "evil").write_text("root::0:0::/root:/bin/sh\n")
    with pytest.raises(HelperError, match="not a file this program restores"):
        client.call("etc.install", path="/etc/passwd", source=str(src / "evil"))
    with pytest.raises(HelperError, match="not a file this program restores"):
        client.call("etc.install", path="/etc/sudoers.d/../shadow", source=str(src / "evil"))
    (src / "rule").write_text('ACTION=="add", SUBSYSTEM=="usb"\n')
    client.call("etc.install", path="/etc/udev/rules.d/99-mine.rules", source=str(src / "rule"), mode=0o4755)
    installed = root / "etc/udev/rules.d/99-mine.rules"
    assert installed.read_text().startswith("ACTION") and installed.stat().st_mode & 0o7777 == 0o755


def test_fstab_lines_are_checked_and_get_nofail(helper):
    client, root, _tmp = helper
    with pytest.raises(HelperError, match="bad fstab line"):
        client.call("fstab.add", lines=["UUID=x /mnt/data"])
    res = client.call(
        "fstab.add", lines=["UUID=1234 /var/mnt/Data btrfs defaults 0 0", "UUID=5678 /usr ext4 defaults 0 0"]
    )
    assert res["added"] == ["/var/mnt/Data"]
    text = (root / "etc/fstab").read_text()
    assert "defaults,nofail" in text and "/usr" not in text.split("DistroHOPper")[-1]
    assert list((root / "etc").glob("fstab.before-distrohopper-*"))


def test_hosts_lines_are_validated(helper):
    client, root, _tmp = helper
    res = client.call(
        "hosts.append", lines=["192.168.1.10 nas.local nas", "not a hosts line; rm -rf /", "127.0.0.1 localhost"]
    )
    assert res["added"] == 1
    assert "nas.local" in (root / "etc/hosts").read_text() and "rm -rf" not in (root / "etc/hosts").read_text()


def test_package_names_are_validated(helper):
    client, _root, _tmp = helper
    res = client.call("packages.install", manager="dnf", names=["htop", "--setopt=x", "$(id)"])
    assert res["installed"] == ["htop"]
