import os
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parent.parent / "scripts" / "set-machine-hostname.sh"


def make_fake_bin(path: Path, name: str, body: str) -> None:
    fake = path / name
    fake.write_text(f"#!/bin/bash\n{body}\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def make_root(tmp_path: Path, hosts_line="127.0.1.1\told-name") -> Path:
    """A synthetic filesystem root the script can safely write into.

    CLASSPAD_TEST_ROOT is the script's only test seam — it never touches the
    real /etc, and (importantly here) never renames the host running the
    suite.
    """
    root = tmp_path / "root"
    (root / "etc").mkdir(parents=True)
    (root / "opt" / "classpad").mkdir(parents=True)
    hosts = "127.0.0.1\tlocalhost\n"
    if hosts_line:
        hosts += hosts_line + "\n"
    (root / "etc" / "hosts").write_text(hosts)
    return root


def run(root: Path, tmp_path: Path, serial="R90ABCDE"):
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir(exist_ok=True)
    make_fake_bin(fakebin, "dmidecode", f'echo "{serial}"')
    env = dict(os.environ)
    env["PATH"] = f"{fakebin}:{env['PATH']}"
    env["CLASSPAD_TEST_ROOT"] = str(root)
    return subprocess.run(
        ["bash", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=10
    )


def test_sets_hostname_hosts_and_machine_id(tmp_path):
    root = make_root(tmp_path)
    result = run(root, tmp_path)

    assert result.returncode == 0, result.stderr
    assert (root / "etc" / "hostname").read_text() == "CPadR90ABCDE\n"
    assert "127.0.1.1\tCPadR90ABCDE" in (root / "etc" / "hosts").read_text()
    assert (root / "opt" / "classpad" / "machine_id").read_text() == "CPadR90ABCDE\n"


def test_appends_hosts_entry_when_none_present(tmp_path):
    root = make_root(tmp_path, hosts_line="")
    run(root, tmp_path)

    hosts = (root / "etc" / "hosts").read_text()
    assert "127.0.0.1\tlocalhost" in hosts  # existing content preserved
    assert "127.0.1.1\tCPadR90ABCDE" in hosts


def test_strips_whitespace_from_serial(tmp_path):
    root = make_root(tmp_path)
    run(root, tmp_path, serial="  R90 ABCDE \n")

    assert (root / "etc" / "hostname").read_text() == "CPadR90ABCDE\n"


def test_no_usable_serial_leaves_everything_untouched(tmp_path):
    # A machine whose firmware reports nothing usable should still boot to a
    # working kiosk under whatever name it has — never a hard failure.
    root = make_root(tmp_path)
    (root / "etc" / "hostname").write_text("existing-name\n")
    result = run(root, tmp_path, serial="None")

    assert result.returncode == 0
    assert "WARNING" in result.stderr
    assert (root / "etc" / "hostname").read_text() == "existing-name\n"
    assert not (root / "opt" / "classpad" / "machine_id").exists()


def test_empty_serial_leaves_everything_untouched(tmp_path):
    root = make_root(tmp_path)
    result = run(root, tmp_path, serial="")

    assert result.returncode == 0
    assert "WARNING" in result.stderr
    assert not (root / "etc" / "hostname").exists()


def test_idempotent_across_repeated_runs(tmp_path):
    # This runs on every boot, so re-running must converge rather than
    # accumulate (a second 127.0.1.1 line in particular).
    root = make_root(tmp_path)
    run(root, tmp_path)
    first = (root / "etc" / "hosts").read_text()
    result = run(root, tmp_path)

    assert result.returncode == 0
    assert (root / "etc" / "hosts").read_text() == first
    assert first.count("127.0.1.1") == 1


def test_renames_a_machine_carrying_a_cloned_hostname(tmp_path):
    # The case this whole script exists for: a Clonezilla restore comes up
    # holding the golden machine's identity, and must take its own.
    root = make_root(tmp_path, hosts_line="127.0.1.1\tCPadGOLDEN01")
    (root / "etc" / "hostname").write_text("CPadGOLDEN01\n")
    (root / "opt" / "classpad" / "machine_id").write_text("CPadGOLDEN01\n")

    run(root, tmp_path, serial="R90CLONE9")

    assert (root / "etc" / "hostname").read_text() == "CPadR90CLONE9\n"
    hosts = (root / "etc" / "hosts").read_text()
    assert "CPadGOLDEN01" not in hosts
    assert "127.0.1.1\tCPadR90CLONE9" in hosts
    assert (root / "opt" / "classpad" / "machine_id").read_text() == "CPadR90CLONE9\n"


def test_missing_deploy_dir_is_not_fatal(tmp_path):
    # install.sh creates /opt/classpad before ever calling this, but at boot
    # the directory could be missing on a half-provisioned machine — the
    # hostname is still worth setting.
    root = make_root(tmp_path)
    (root / "opt" / "classpad").rmdir()
    result = run(root, tmp_path)

    assert result.returncode == 0
    assert (root / "etc" / "hostname").read_text() == "CPadR90ABCDE\n"
