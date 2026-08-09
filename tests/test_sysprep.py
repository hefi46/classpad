import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "sysprep.sh"


def make_root(tmp_path: Path) -> Path:
    """A synthetic filesystem root standing in for the golden machine."""
    root = tmp_path / "root"
    for d in (
        "etc/ssh",
        "var/lib/dbus",
        "var/lib/systemd",
        "var/lib/NetworkManager",
        "opt/classpad/documents/wordprocessor",
        "tmp",
    ):
        (root / d).mkdir(parents=True)

    (root / "etc/machine-id").write_text("0123456789abcdef0123456789abcdef\n")
    (root / "etc/hostname").write_text("CPadGOLDEN01\n")
    (root / "etc/hosts").write_text("127.0.0.1\tlocalhost\n127.0.1.1\tCPadGOLDEN01\n")
    (root / "etc/ssh/ssh_host_ed25519_key").write_text("PRIVATE")
    (root / "etc/ssh/ssh_host_ed25519_key.pub").write_text("PUBLIC")
    (root / "etc/ssh/sshd_config").write_text("# config, must survive")
    (root / "var/lib/dbus/machine-id").write_text("0123456789abcdef0123456789abcdef\n")
    (root / "var/lib/systemd/random-seed").write_bytes(b"\x00" * 32)
    (root / "var/lib/NetworkManager/internal-wifi.lease").write_text("lease")
    # The WiFi profile itself is the reason to clone rather than reinstall —
    # it must survive sysprep.
    (root / "etc/NetworkManager/system-connections").mkdir(parents=True)
    (root / "etc/NetworkManager/system-connections/classpad-school-wifi.nmconnection").write_text(
        "[wifi]\nssid=SchoolNet\n"
    )
    (root / "opt/classpad/config_cache.json").write_text('{"plugins": []}')
    (root / "opt/classpad/machine_id").write_text("CPadGOLDEN01\n")
    (root / "opt/classpad/background_image.png").write_bytes(b"\x89PNG")
    (root / "opt/classpad/documents/wordprocessor/alice-story.txt").write_text("my story")
    return root


def run(root: Path):
    env = dict(os.environ)
    env["CLASSPAD_TEST_ROOT"] = str(root)
    return subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30
    )


def test_truncates_machine_id_without_deleting_it(tmp_path):
    # Truncated, not removed: systemd treats an empty-but-present
    # /etc/machine-id as uninitialised and generates a fresh one at boot.
    root = make_root(tmp_path)
    result = run(root)

    assert result.returncode == 0, result.stderr
    assert (root / "etc/machine-id").exists()
    assert (root / "etc/machine-id").read_text() == ""
    assert not (root / "var/lib/dbus/machine-id").exists()


def test_preserves_a_dbus_machine_id_symlink(tmp_path):
    # Debian normally symlinks this to /etc/machine-id; removing the symlink
    # would break dbus, and clearing the target already covers it.
    root = make_root(tmp_path)
    link = root / "var/lib/dbus/machine-id"
    link.unlink()
    link.symlink_to(root / "etc/machine-id")

    run(root)

    assert link.is_symlink()


def test_removes_ssh_host_keys_but_not_sshd_config(tmp_path):
    root = make_root(tmp_path)
    run(root)

    assert not (root / "etc/ssh/ssh_host_ed25519_key").exists()
    assert not (root / "etc/ssh/ssh_host_ed25519_key.pub").exists()
    assert (root / "etc/ssh/sshd_config").exists()


def test_removes_random_seed_and_dhcp_leases(tmp_path):
    root = make_root(tmp_path)
    run(root)

    assert not (root / "var/lib/systemd/random-seed").exists()
    assert not (root / "var/lib/NetworkManager/internal-wifi.lease").exists()


def test_keeps_the_wifi_connection_profile(tmp_path):
    # Carrying the school WiFi credentials into every clone is a main reason
    # imaging beats reinstalling per machine — wiping it would throw that away.
    root = make_root(tmp_path)
    run(root)

    profile = root / "etc/NetworkManager/system-connections/classpad-school-wifi.nmconnection"
    assert profile.exists()
    assert "SchoolNet" in profile.read_text()


def test_clears_classpad_runtime_state(tmp_path):
    root = make_root(tmp_path)
    run(root)

    assert not (root / "opt/classpad/config_cache.json").exists()
    assert not (root / "opt/classpad/machine_id").exists()
    assert not (root / "opt/classpad/background_image.png").exists()


def test_removes_saved_child_documents(tmp_path):
    # These hold a child's name and free text; copying the golden machine's
    # onto every machine in the school is a privacy problem, not just clutter.
    root = make_root(tmp_path)
    run(root)

    assert not (root / "opt/classpad/documents").exists()


def test_sets_a_diagnostic_golden_hostname(tmp_path):
    # Every clone rewrites this at boot, so a machine still calling itself
    # classpad-golden is one where classpad-hostname.service didn't run.
    root = make_root(tmp_path)
    run(root)

    assert (root / "etc/hostname").read_text() == "classpad-golden\n"
    assert "127.0.1.1\tclasspad-golden" in (root / "etc/hosts").read_text()


def test_warns_to_power_off_rather_than_reboot(tmp_path):
    # A reboot regenerates machine-id and re-derives the hostname, undoing
    # the two steps above and dirtying the image about to be taken.
    root = make_root(tmp_path)
    result = run(root)

    assert "POWER OFF" in result.stdout
    assert "do not reboot" in result.stdout


def test_is_idempotent(tmp_path):
    root = make_root(tmp_path)
    run(root)
    result = run(root)

    assert result.returncode == 0, result.stderr
    assert (root / "etc/machine-id").read_text() == ""
