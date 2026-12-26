"""Tests for ForgeProof provenance engine (forgeproof.py).

Run with: python -m pytest test_forgeproof.py -v
Integration tests require ssh-keygen: python -m pytest test_forgeproof.py -m integration -v
"""

from __future__ import annotations

import builtins
import importlib.util
import inspect
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.parse import urlsplit

import pytest

# ---------------------------------------------------------------------------
# Import forgeproof.py as a module (it's not a package)
# ---------------------------------------------------------------------------

SCRIPT_DIR = Path(__file__).resolve().parent
FORGEPROOF_PY = SCRIPT_DIR / "forgeproof.py"
FIXTURE_V101 = SCRIPT_DIR / "fixtures" / "v101"
FIXTURE_V110 = SCRIPT_DIR / "fixtures" / "v110"
FIXTURE_V122 = SCRIPT_DIR / "fixtures" / "v122"
FIXTURE_V130 = SCRIPT_DIR / "fixtures" / "v130"

spec = importlib.util.spec_from_file_location("forgeproof", FORGEPROOF_PY)
fp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fp)


# ---------------------------------------------------------------------------
# Signing helpers for tests
#
# v1.2.1 makes verify REQUIRE a present, canonical, valid signature (and a
# present public_key), so any bundle that must verify GREEN has to be really
# signed — the "fake-signature" mock cannot satisfy signature_is_canonical +
# verify_signature. One ephemeral ssh-keygen keypair is generated on first use
# and shared across the suite; tests that build signed bundles gate on
# ssh-keygen the same way the frozen-fixture compat tests do.
# ---------------------------------------------------------------------------

import shutil  # noqa: E402  (also imported later; needed by the helpers below)


def _skip_without_sshkeygen() -> None:
    """Skip locally when ssh-keygen is absent; fail loudly in CI (where it is
    always installed). Mirrors TestV101Compat._require_sshkeygen."""
    if not shutil.which("ssh-keygen"):
        if os.environ.get("CI"):
            pytest.fail("ssh-keygen missing in CI — signing test must not be skipped")
        pytest.skip("ssh-keygen not available")


_TEST_SIGNING_KEY: "tuple[Path, str] | None" = None


def _test_signing_key() -> "tuple[Path, str]":
    """(private_key_path, public_key_text) for one shared ephemeral Ed25519
    keypair, generated once via ssh-keygen. Call _skip_without_sshkeygen first."""
    global _TEST_SIGNING_KEY
    if _TEST_SIGNING_KEY is None:
        priv, pub = fp.generate_ephemeral_keypair("testsign")
        _TEST_SIGNING_KEY = (priv, pub.read_text().strip())
    return _TEST_SIGNING_KEY


def _sign_bundle(bundle: dict) -> dict:
    """Sign a bundle in place exactly as cmd_finalize does: set public_key, then
    compute root_digest over everything except root_digest/signature, then sign
    that digest. Returns the same dict so callers can chain. Requires ssh-keygen
    (gate with _skip_without_sshkeygen before calling)."""
    priv, pub_text = _test_signing_key()
    bundle.pop("root_digest", None)
    bundle.pop("signature", None)
    bundle["public_key"] = pub_text
    bundle["root_digest"] = fp.sha256_hex(fp.canonical_json(bundle))
    bundle["signature"] = fp.sign_ed25519(bundle["root_digest"], priv)
    return bundle


def _shape_valid_bundle_json() -> str:
    """A structurally valid (shape-only) bundle for gate tests. The PR gate
    checks format + non-empty signature/public_key/root_digest strings, NOT the
    cryptography (it runs under a 10s hook budget), so a placeholder signature
    is sufficient and realistic for exercising the gate's allow path."""
    return json.dumps({
        "format": fp.RPACK_FORMAT,
        "version": fp.RPACK_VERSION,
        "signature": "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----",
        "public_key": "ssh-ed25519 AAAA test",
        "root_digest": "0" * 64,
    })


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolated_system_temp(tmp_path_factory, monkeypatch):
    """Keep every engine temp-dir operation away from the real system temp.
    Without this, cmd_reset --all (which globs and DELETES
    forgeproof_*_ed25519* in tempfile.gettempdir()) would destroy real
    in-progress signing keys machine-wide when the tests run, and key-file
    assertions would flake on leftovers."""
    tdir = tmp_path_factory.mktemp("fp-system-temp")
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tdir))
    return tdir


@pytest.fixture
def tmp_chain_dir(tmp_path, monkeypatch):
    """Redirect CHAIN_DIR to a temp directory."""
    monkeypatch.setattr(fp, "CHAIN_DIR", tmp_path)
    return tmp_path


@pytest.fixture
def sample_chain(tmp_chain_dir):
    """Create a sample initialized chain (genesis block, no real keypair)."""
    issue = "99"
    genesis = {
        "index": 0,
        "timestamp": "2026-01-01T00:00:00+00:00",
        "action": "genesis",
        "data": {
            "issue": 99,
            "title": "Test issue",
            "requirements": ["REQ-1: Do something", "REQ-2: Test it"],
        },
        "prev_hash": fp.GENESIS_PREV_HASH,
        "hash": "",
        "signature": "",
    }
    # Compute real hash
    block_for_hash = {k: v for k, v in genesis.items() if k not in ("hash", "signature")}
    genesis["hash"] = fp.sha256_hex(fp.canonical_json(block_for_hash))

    fp.save_chain(issue, [genesis])
    return issue, [genesis]


# ---------------------------------------------------------------------------
# Utility function tests
# ---------------------------------------------------------------------------


class TestSha256:
    def test_sha256_hex_empty_string(self):
        # Known SHA-256 of empty string
        assert fp.sha256_hex("") == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

    def test_sha256_hex_known_value(self):
        assert fp.sha256_hex("hello") == "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"

    def test_sha256_file(self, tmp_path):
        f = tmp_path / "test.txt"
        f.write_text("hello")
        assert fp.sha256_file(f) == fp.sha256_hex("hello")

    def test_sha256_file_binary(self, tmp_path):
        f = tmp_path / "bin.dat"
        f.write_bytes(b"\x00\x01\x02")
        result = fp.sha256_file(f)
        assert len(result) == 64  # valid hex digest


class TestCanonicalJson:
    def test_sorted_keys(self):
        result = fp.canonical_json({"b": 2, "a": 1})
        assert result == '{"a":1,"b":2}'

    def test_no_whitespace(self):
        result = fp.canonical_json({"key": "value"})
        assert " " not in result

    def test_deterministic(self):
        obj1 = {"z": 1, "a": 2, "m": 3}
        obj2 = {"a": 2, "m": 3, "z": 1}
        assert fp.canonical_json(obj1) == fp.canonical_json(obj2)

    def test_nested(self):
        obj = {"outer": {"b": 2, "a": 1}}
        result = fp.canonical_json(obj)
        assert '"a":1' in result
        assert result.index('"a"') < result.index('"b"')


# ---------------------------------------------------------------------------
# cmd_preflight tests
# ---------------------------------------------------------------------------


_SSHKEYGEN_INSTALL = ("Install OpenSSH 8.1+ (included on macOS/Linux; on Windows, "
                      "run Windows Update or install Git for Windows)")
_SSHKEYGEN_TOO_OLD = ("ssh-keygen found but `-Y verify` failed; ForgeProof needs "
                      "OpenSSH 8.1 or later")


class TestCmdPreflight:
    def _preflight(self, capsys, monkeypatch, sshkeygen, found=True):
        """Run cmd_preflight with every child process replaced: gh answers,
        and `sshkeygen(cmd, kwargs)` stands in for ssh-keygen. Returns the
        exit code, the printed output, the ssh-keygen entry, and each
        ssh-keygen call as subprocess.run received it: (argv, kwargs, text of
        the allowed-signers file, text of the signature file). An ssh-keygen
        started any other way (subprocess.Popen, subprocess.call), under
        whatever spelling, fails the test."""
        spawned = []
        elsewhere = []

        def is_sshkeygen(cmd) -> bool:
            return Path(str(cmd[0])).name.lower() in ("ssh-keygen", "ssh-keygen.exe")

        def fake_subprocess_run(cmd, **kwargs):
            if not is_sshkeygen(cmd):
                return subprocess.CompletedProcess(
                    cmd, 0, stdout="gh version 2.0.0\n", stderr="")
            files = [Path(cmd[i]).read_text() if len(cmd) > i else None
                     for i in (4, 10)]
            spawned.append((list(cmd), kwargs, *files))
            return sshkeygen(cmd, kwargs)

        def other_spawn(cmd, *args, **kwargs):
            elsewhere.append(list(cmd))
            return MagicMock(returncode=0)

        monkeypatch.setattr(fp.subprocess, "run", fake_subprocess_run)
        monkeypatch.setattr(fp.subprocess, "Popen", other_spawn)
        monkeypatch.setattr(fp.subprocess, "call", other_spawn)
        monkeypatch.setattr(
            fp.shutil, "which", lambda name: (
                f"/usr/bin/{name}" if found or name != "ssh-keygen" else None))
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_preflight(MagicMock())
        assert [cmd for cmd in elsewhere if is_sshkeygen(cmd)] == []
        assert all(argv[0] == "ssh-keygen" for argv, *_ in spawned)
        out = json.loads(capsys.readouterr().out)
        [entry] = [c for c in out["checks"] if c["dependency"] == "ssh-keygen"]
        return exc_info.value.code, out, entry, spawned

    def test_preflight_sshkeygen_probe_is_non_interactive(self, capsys, monkeypatch):
        """Regression: preflight used to call `ssh-keygen -h`, which is NOT a
        help flag — it starts interactive key generation and blocks forever
        on its stdin prompt (froze live sessions for minutes while Claude
        Code backgrounded and retried it). Preflight may spawn ssh-keygen in
        one shape only: a `-Y verify` of the embedded known-answer signature,
        which reads no private key and asks nothing, with the message fed
        through input= (a pipe, never a terminal) and under a timeout."""
        code, out, entry, spawned = self._preflight(
            capsys, monkeypatch,
            lambda cmd, kwargs: subprocess.CompletedProcess(cmd, 0, "", ""))
        assert code == 0 and out["ok"] is True
        assert list(entry) == ["dependency", "ok", "detail", "install"]
        assert entry == {"dependency": "ssh-keygen", "ok": True,
                         "detail": "ssh-keygen -Y verify works",
                         "install": _SSHKEYGEN_INSTALL}

        [(argv, kwargs, allowed_signers, signature)] = spawned
        assert len(argv) == 11
        assert argv[:4] == ["ssh-keygen", "-Y", "verify", "-f"]
        assert argv[5:10] == ["-I", "forgeproof", "-n", "forgeproof", "-s"]
        assert allowed_signers == f"forgeproof {fp._SSHSIG_PROBE_PUBLIC_KEY}\n"
        assert signature == fp._SSHSIG_PROBE_SIGNATURE
        assert kwargs["input"] == fp._SSHSIG_PROBE_MESSAGE
        assert "stdin" not in kwargs and "shell" not in kwargs
        assert kwargs["timeout"] == 10
        # Never -h, never key generation, never a bare ssh-keygen.
        assert not {"-h", "-t", "-N", "sign"} & set(argv)

    def test_preflight_reports_old_sshkeygen(self, capsys, monkeypatch):
        """An ssh-keygen older than 8.1 has no -Y: it prints its usage and
        exits 1. Preflight says so before a run starts."""
        code, out, entry, spawned = self._preflight(
            capsys, monkeypatch,
            lambda cmd, kwargs: subprocess.CompletedProcess(
                cmd, 1, "", "unknown option -- Y\nusage: ssh-keygen [-q]\n"))
        assert code == 1 and out["ok"] is False
        assert entry == {"dependency": "ssh-keygen", "ok": False,
                         "detail": _SSHKEYGEN_TOO_OLD,
                         "install": _SSHKEYGEN_INSTALL}
        assert len(spawned) == 1

    def test_preflight_probe_timeout(self, capsys, monkeypatch):
        """A probe that does not come back is a failed check, never a hung
        session."""
        def never_returns(cmd, kwargs):
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])

        code, out, entry, spawned = self._preflight(
            capsys, monkeypatch, never_returns)
        assert code == 1 and out["ok"] is False
        assert (entry["ok"], entry["detail"]) == (
            False, "ssh-keygen -Y verify did not finish within 10 seconds")
        assert len(spawned) == 1

    def test_preflight_reports_missing_sshkeygen(self, capsys, monkeypatch):
        """Not on PATH: reported as before, and nothing is spawned."""
        code, out, entry, spawned = self._preflight(
            capsys, monkeypatch, None, found=False)
        assert code == 1 and out["ok"] is False
        assert entry == {"dependency": "ssh-keygen", "ok": False,
                         "detail": "ssh-keygen not found",
                         "install": _SSHKEYGEN_INSTALL}
        assert spawned == []

    def test_sshsig_supported_survives_a_vanished_sshkeygen(self, monkeypatch):
        def gone(cmd, **kwargs):
            raise FileNotFoundError(2, "No such file or directory", cmd[0])

        monkeypatch.setattr(fp.subprocess, "run", gone)
        monkeypatch.setattr(fp.shutil, "which", lambda name: None)
        assert fp.sshsig_supported() == (False, "ssh-keygen not found")

    def test_sshsig_supported_says_not_found_only_when_not_on_path(
            self, monkeypatch):
        """FileNotFoundError has other causes (the temp directory is gone):
        with an ssh-keygen on PATH the probe does not blame its absence."""
        def no_temp(*args, **kwargs):
            raise FileNotFoundError(2, "No usable temporary directory found")

        monkeypatch.setattr(fp.tempfile, "TemporaryDirectory", no_temp)
        monkeypatch.setattr(fp.shutil, "which", lambda name: f"/usr/bin/{name}")
        assert fp.sshsig_supported() == (False, "ssh-keygen could not be started")

    @pytest.mark.parametrize("error", [
        OSError(8, "Exec format error"),
        OSError(22, "%1 is not a valid Win32 application", None, 193),
        PermissionError(13, "Permission denied")], ids=["ENOEXEC", "WinError 193",
                                                        "EACCES"])
    def test_preflight_reports_an_unstartable_sshkeygen(
            self, capsys, monkeypatch, error):
        """A file named ssh-keygen that the system cannot start (empty, wrong
        format, a directory) is a failed check, as it was a passed one in
        v1.4.0: the report is printed either way."""
        def unstartable(cmd, kwargs):
            raise error

        code, out, entry, spawned = self._preflight(
            capsys, monkeypatch, unstartable)
        assert code == 1 and out["ok"] is False
        assert entry == {"dependency": "ssh-keygen", "ok": False,
                         "detail": "ssh-keygen could not be started",
                         "install": _SSHKEYGEN_INSTALL}
        assert len(spawned) == 1

    def test_preflight_with_an_empty_file_named_sshkeygen_prints_json(
            self, tmp_path):
        """The same through the real command line, on every platform: an
        empty file named ssh-keygen (ssh-keygen.exe on Windows), alone on
        PATH. v1.4.0 printed its report here."""
        name = "ssh-keygen.exe" if os.name == "nt" else "ssh-keygen"
        (tmp_path / name).write_bytes(b"")
        (tmp_path / name).chmod(0o755)
        r = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "preflight"], cwd=tmp_path,
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", timeout=60,
            env=dict(os.environ, PATH=str(tmp_path)))
        assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
        [entry] = [c for c in json.loads(r.stdout)["checks"]
                   if c["dependency"] == "ssh-keygen"]
        assert (entry["ok"], entry["detail"]) == (
            False, "ssh-keygen could not be started")

    def test_probe_constants_verify(self):
        """The known answer itself, on this machine's real ssh-keygen: the
        embedded signature verifies, and only for the embedded message."""
        key_type, _blob, comment = fp._SSHSIG_PROBE_PUBLIC_KEY.split(" ")
        assert (key_type, comment) == ("ssh-ed25519", "forgeproof-preflight")
        assert fp.signature_is_canonical(fp._SSHSIG_PROBE_SIGNATURE)
        assert "\n" not in fp._SSHSIG_PROBE_MESSAGE
        _skip_without_sshkeygen()
        assert fp.sshsig_supported() == (True, "ssh-keygen -Y verify works")
        assert fp.verify_signature(
            fp._SSHSIG_PROBE_MESSAGE + "x", fp._SSHSIG_PROBE_SIGNATURE,
            fp._SSHSIG_PROBE_PUBLIC_KEY) is False

    def test_engine_states_openssh_8_1(self):
        """`ssh-keygen -Y` arrived in OpenSSH 8.1; 8.0 does not have it."""
        engine = FORGEPROOF_PY.read_text(encoding="utf-8")
        assert "8.0+" not in engine and "OpenSSH 8.0" not in engine
        assert "(OpenSSH 8.1+)" in fp.__doc__

    def test_cli_output_is_utf8_on_every_platform(self, tmp_path):
        """Regression: `summary` emits an em dash; on Windows a piped stdout
        defaulted to a legacy codepage and produced mojibake. The CLI must
        emit UTF-8 regardless of platform or console."""
        chain_dir = tmp_path / ".forgeproof"
        chain_dir.mkdir()
        shutil.copyfile(FIXTURE_V101 / "issue-999.rpack",
                        chain_dir / "issue-999.rpack")
        env = dict(os.environ)
        env.pop("PYTHONIOENCODING", None)  # must not rely on the env
        result = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "summary", "--issue", "999"],
            cwd=tmp_path, capture_output=True, timeout=60, env=env)
        assert result.returncode == 0, result.stderr
        text = result.stdout.decode("utf-8")  # strict: raises on mojibake
        assert "ForgeProof Provenance — Issue #999" in text
        assert "�" not in text

    def test_run_closes_stdin_by_default(self, monkeypatch):
        """No engine subprocess may inherit an open stdin — any child that
        prompts interactively would hang the whole hook/skill invocation."""
        captured = {}

        def fake_subprocess_run(cmd, **kwargs):
            captured.clear()
            captured.update(kwargs)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(fp.subprocess, "run", fake_subprocess_run)
        fp.run(["anything"])
        assert captured.get("stdin") == subprocess.DEVNULL
        # Callers that feed stdin via input= must still work (subprocess.run
        # forbids combining stdin= and input=)
        fp.run(["anything"], input="data")
        assert "stdin" not in captured
        assert captured.get("input") == "data"


# ---------------------------------------------------------------------------
# Chain operation tests
# ---------------------------------------------------------------------------


class TestChainOperations:
    def test_chain_path(self, tmp_chain_dir):
        assert fp.chain_path("42") == tmp_chain_dir / "chain-42.json"

    def test_save_and_load_roundtrip(self, tmp_chain_dir):
        chain = [{"index": 0, "action": "genesis", "data": {}}]
        fp.save_chain("1", chain)
        loaded = fp.load_chain("1")
        assert loaded == chain

    def test_load_chain_missing_exits(self, tmp_chain_dir):
        with pytest.raises(SystemExit):
            fp.load_chain("nonexistent")

    def test_build_block_computes_hash(self):
        block = fp.build_block(
            index=0, action="genesis", data={"test": True},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        assert "hash" in block
        assert len(block["hash"]) == 64

    def test_build_block_hash_is_correct(self):
        block = fp.build_block(
            index=0, action="genesis", data={"test": True},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        # Recompute manually
        block_for_hash = {k: v for k, v in block.items() if k not in ("hash", "signature")}
        expected = fp.sha256_hex(fp.canonical_json(block_for_hash))
        assert block["hash"] == expected

    def test_build_block_chain_linkage(self):
        b0 = fp.build_block(
            index=0, action="genesis", data={},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        b1 = fp.build_block(
            index=1, action="file-edit", data={"path": "a.py"},
            prev_hash=b0["hash"], key_path=None,
        )
        assert b1["prev_hash"] == b0["hash"]
        assert b1["hash"] != b0["hash"]

    def test_build_block_without_key_empty_signature(self):
        block = fp.build_block(
            index=0, action="genesis", data={},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        assert block["signature"] == ""

    def test_get_key_path_missing(self):
        assert fp.get_key_path("nonexistent_99999") is None


# ---------------------------------------------------------------------------
# cmd_init tests
# ---------------------------------------------------------------------------


class TestCmdInit:
    def _make_args(self, issue="1", title=None, requirements=(), force=False):
        argv = ["init", "--issue", issue]
        if title is not None:
            argv += ["--title", title]
        for r in requirements:
            argv += ["--requirement", r]
        if force:
            argv.append("--force")
        return fp.build_parser().parse_args(argv)

    def _mock_keygen_and_sign(self, tmp_chain_dir):
        """Context manager that mocks both keypair generation and signing."""
        priv = tmp_chain_dir / "key"
        pub = tmp_chain_dir / "key.pub"
        priv.write_text("fake_private")
        pub.write_text("ssh-ed25519 AAAA fake")
        keygen_patch = patch.object(fp, "generate_ephemeral_keypair", return_value=(priv, pub))
        sign_patch = patch.object(fp, "sign_ed25519", return_value="fake-signature")
        return keygen_patch, sign_patch

    def test_init_creates_chain(self, tmp_chain_dir):
        keygen_patch, sign_patch = self._mock_keygen_and_sign(tmp_chain_dir)
        with keygen_patch, sign_patch, patch("sys.stdout"):
            fp.cmd_init(self._make_args(
                issue="1",
                title="Test",
                requirements=("REQ-1: Do it",),
            ))

        assert (tmp_chain_dir / "chain-1.json").exists()
        chain = json.loads((tmp_chain_dir / "chain-1.json").read_text())
        assert len(chain) == 1
        assert chain[0]["action"] == "genesis"
        assert chain[0]["data"]["title"] == "Test"
        assert chain[0]["data"]["requirements"] == ["REQ-1: Do it"]

    def test_init_title_survives_quotes(self, tmp_chain_dir):
        """The whole point of the flag surface: titles containing quote
        characters reach the chain intact (v1.0.x quoted-JSON --data broke)."""
        title = """He said "don't" — 100% of $titles `work` now"""
        keygen_patch, sign_patch = self._mock_keygen_and_sign(tmp_chain_dir)
        with keygen_patch, sign_patch, patch("sys.stdout"):
            fp.cmd_init(self._make_args(issue="8", title=title))
        chain = json.loads((tmp_chain_dir / "chain-8.json").read_text())
        assert chain[0]["data"]["title"] == title

    def test_init_data_flag_rejected(self, tmp_chain_dir, capsys):
        with pytest.raises(SystemExit) as exc_info:
            fp.build_parser().parse_args(["init", "--issue", "1", "--data", "{}"])
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "removed in v1.1.0" in err
        assert "--title" in err

    def test_init_rejects_non_numeric_issue_before_keygen(
            self, tmp_chain_dir, capsys, _isolated_system_temp):
        """Validation must precede side effects: a bad --issue must not leave
        orphaned key files in the temp directory."""
        with patch.object(fp, "generate_ephemeral_keypair",
                          side_effect=AssertionError("keygen must not run")):
            with pytest.raises(SystemExit):
                fp.cmd_init(self._make_args(issue="not-a-number"))
        assert "--issue must be a canonical number" in capsys.readouterr().err
        assert list(_isolated_system_temp.iterdir()) == []

    def test_init_rejects_leading_zero_issue(self, tmp_chain_dir, capsys):
        """Leading-zero issue numbers made the filename ('007') and the bundle
        int (7) disagree, so a tampered chain was never checked -> false green.
        Reject non-canonical numbers before any side effect."""
        with patch.object(fp, "generate_ephemeral_keypair",
                          side_effect=AssertionError("keygen must not run")):
            with pytest.raises(SystemExit):
                fp.cmd_init(self._make_args(issue="007"))
        assert "canonical" in capsys.readouterr().err

    def test_init_rejects_unicode_digit_issue(self, tmp_chain_dir, capsys):
        """'³'/'①' pass str.isdigit() but crash int(); must be rejected
        cleanly before the keypair is generated."""
        with patch.object(fp, "generate_ephemeral_keypair",
                          side_effect=AssertionError("keygen must not run")):
            with pytest.raises(SystemExit):
                fp.cmd_init(self._make_args(issue="³"))
        assert "canonical" in capsys.readouterr().err

    def test_init_rejects_colonless_requirement(self, tmp_chain_dir, capsys):
        """A requirement without a colon was silently dropped at finalize and
        inflated coverage to 100%/pass; reject it at init."""
        with patch.object(fp, "generate_ephemeral_keypair",
                          side_effect=AssertionError("keygen must not run")):
            with pytest.raises(SystemExit):
                fp.cmd_init(self._make_args(
                    issue="1", requirements=("REQ-1 no colon here",)))
        assert "REQ-1: text" in capsys.readouterr().err

    def test_init_genesis_block_structure(self, tmp_chain_dir):
        keygen_patch, sign_patch = self._mock_keygen_and_sign(tmp_chain_dir)
        with keygen_patch, sign_patch, patch("sys.stdout"):
            fp.cmd_init(self._make_args(issue="5"))

        chain = json.loads((tmp_chain_dir / "chain-5.json").read_text())
        genesis = chain[0]
        assert genesis["index"] == 0
        assert genesis["action"] == "genesis"
        assert genesis["prev_hash"] == fp.GENESIS_PREV_HASH

    def test_init_dies_if_chain_exists_no_force(self, tmp_chain_dir):
        (tmp_chain_dir / "chain-1.json").write_text("[]")
        with pytest.raises(SystemExit):
            fp.cmd_init(self._make_args(issue="1"))

    def test_init_force_overwrites(self, tmp_chain_dir):
        (tmp_chain_dir / "chain-1.json").write_text("[]")
        (tmp_chain_dir / "issue-1.rpack").write_text("{}")

        keygen_patch, sign_patch = self._mock_keygen_and_sign(tmp_chain_dir)
        with keygen_patch, sign_patch, patch("sys.stdout"):
            fp.cmd_init(self._make_args(issue="1", force=True))

        chain = json.loads((tmp_chain_dir / "chain-1.json").read_text())
        assert len(chain) == 1
        assert chain[0]["action"] == "genesis"
        # Old rpack should be deleted
        assert not (tmp_chain_dir / "issue-1.rpack").exists()


# ---------------------------------------------------------------------------
# cmd_record tests
# ---------------------------------------------------------------------------


class TestCmdRecord:
    def _parse(self, *argv):
        return fp.build_parser().parse_args(["record", *argv])

    def _record(self, *argv):
        with patch.object(fp, "get_key_path", return_value=None), patch("sys.stdout"):
            fp.cmd_record(self._parse(*argv))

    def test_record_appends_block(self, sample_chain, tmp_chain_dir, tmp_path,
                                   monkeypatch):
        issue, chain = sample_chain
        monkeypatch.chdir(tmp_path)
        f = tmp_path / "test.py"
        f.write_text("print('x')\n")
        self._record("--issue", issue, "--action", "file-edit",
                     "--path", "test.py", "--operation", "create")

        loaded = fp.load_chain(issue)
        assert len(loaded) == 2
        assert loaded[1]["action"] == "file-edit"
        assert loaded[1]["data"]["path"] == "test.py"
        # The engine computed the hash natively — no shell, no sha256sum
        assert loaded[1]["data"]["sha256"] == fp.sha256_file(f)

    def test_record_rejects_absolute_path(self, sample_chain, tmp_chain_dir,
                                          tmp_path, monkeypatch, capsys):
        """An absolute --path verifies GREEN on any other checkout even if the
        file there was modified (verify resolves it relative to cwd and just
        reports 'not found'). Reject absolute paths at record time."""
        issue, _ = sample_chain
        monkeypatch.chdir(tmp_path)
        f = tmp_path / "abs.py"
        f.write_text("x = 1\n")
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "file-edit",
                         "--path", str(f), "--operation", "create")
        assert "must be relative" in capsys.readouterr().err

    def test_record_normalizes_path_spelling(self, sample_chain, tmp_chain_dir,
                                             tmp_path, monkeypatch):
        """Different spellings of one physical file must dedup to one artifact:
        record stores a normalized forward-slash relative path."""
        issue, _ = sample_chain
        monkeypatch.chdir(tmp_path)
        (tmp_path / "src").mkdir()
        (tmp_path / "src" / "x.py").write_text("y = 1\n")
        for spelling in ("src/x.py", "src/../src/x.py", "./src/x.py"):
            self._record("--issue", issue, "--action", "file-edit",
                         "--path", spelling, "--operation", "modify")
        paths = {b["data"]["path"] for b in fp.load_chain(issue)
                 if b["action"] == "file-edit"}
        assert paths == {"src/x.py"}, f"path not normalized: {paths}"

    def test_record_increments_index(self, sample_chain, tmp_chain_dir):
        issue, chain = sample_chain
        self._record("--issue", issue, "--action", "decision",
                     "--context", "test", "--choice", "a", "--rationale", "because")

        loaded = fp.load_chain(issue)
        assert loaded[1]["index"] == 1

    def test_record_links_prev_hash(self, sample_chain, tmp_chain_dir):
        issue, chain = sample_chain
        self._record("--issue", issue, "--action", "decision",
                     "--context", "c", "--choice", "x", "--rationale", "r")

        loaded = fp.load_chain(issue)
        assert loaded[1]["prev_hash"] == loaded[0]["hash"]

    def test_record_rejects_invalid_action(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit) as exc_info:
            self._parse("--issue", issue, "--action", "invalid-action")
        assert exc_info.value.code == 2
        capsys.readouterr()

    def test_record_rejects_data_flag(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit) as exc_info:
            self._parse("--issue", issue, "--action", "decision", "--data", '{"x": 1}')
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert "removed in v1.1.0" in err
        assert "--context" in err


class TestCmdRecordFlags:
    """The discrete-flag surface must produce data dicts byte-identical in
    shape to what the v1.0.x --data JSON produced (bundle compat)."""

    def _record(self, issue, *argv):
        with patch.object(fp, "get_key_path", return_value=None), patch("sys.stdout"):
            fp.cmd_record(fp.build_parser().parse_args(
                ["record", "--issue", issue, *argv]))

    def test_shapes_match_v101_literals(self, sample_chain, tmp_chain_dir,
                                        tmp_path, monkeypatch):
        issue, _ = sample_chain
        monkeypatch.chdir(tmp_path)
        f = tmp_path / "x.py"
        f.write_text("y = 1\n")
        cases = [
            (
                ["--action", "branch-create", "--branch", "forgeproof/1",
                 "--base", "main", "--base-sha", "abc123"],
                {"branch": "forgeproof/1", "base": "main", "base_sha": "abc123"},
            ),
            (
                ["--action", "file-edit", "--path", "x.py", "--operation", "create"],
                {"path": "x.py", "operation": "create", "sha256": fp.sha256_file(f)},
            ),
            (
                ["--action", "decision", "--context", "ctx",
                 "--choice", "ch", "--rationale", "why"],
                {"context": "ctx", "choice": "ch", "rationale": "why"},
            ),
            (
                ["--action", "test-result", "--suite", "pytest",
                 "--passed", "3", "--failed", "1",
                 "--covers", "REQ-1=test_a,test_b", "--covers", "REQ-2=test_c",
                 "--failed-test", "test_d"],
                {"suite": "pytest", "passed": 3, "failed": 1,
                 "coverage": {"REQ-1": ["test_a", "test_b"], "REQ-2": ["test_c"]},
                 "failed_tests": ["test_d"]},
            ),
            (
                ["--action", "lint-result", "--tool", "ruff",
                 "--errors", "0", "--warnings", "2"],
                {"tool": "ruff", "errors": 0, "warnings": 2},
            ),
        ]
        for argv, expected in cases:
            self._record(issue, *argv)
            assert fp.load_chain(issue)[-1]["data"] == expected, argv

    def test_shapes_match_fixture_blocks(self):
        """Key sets must equal what the real v1.0.1 engine wrote (the frozen
        fixture), not just what this suite believes v1.0.1 wrote."""
        chain = json.loads((FIXTURE_V101 / "chain-999.json").read_text())
        by_action = {b["action"]: b["data"] for b in chain}
        assert set(by_action["file-edit"]) == {"path", "operation", "sha256"}
        assert set(by_action["decision"]) == {"context", "choice", "rationale"}
        assert set(by_action["test-result"]) == {
            "suite", "passed", "failed", "coverage", "failed_tests"}

    def test_file_edit_missing_file_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record(issue, "--action", "file-edit",
                         "--path", "does/not/exist.py", "--operation", "create")
        assert "file not found" in capsys.readouterr().err

    def test_wrong_flags_for_action_die(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record(issue, "--action", "decision",
                         "--context", "c", "--choice", "x", "--rationale", "r",
                         "--branch", "nope")
        err = capsys.readouterr().err
        assert "unexpected --branch" in err
        assert "--context" in err  # names the expected set

    def test_missing_required_flag_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record(issue, "--action", "test-result", "--suite", "pytest")
        err = capsys.readouterr().err
        assert "missing" in err
        assert "--passed" in err

    def test_covers_malformed_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record(issue, "--action", "test-result", "--suite", "pytest",
                         "--passed", "1", "--failed", "0", "--covers", "no-equals-sign")
        assert "--covers" in capsys.readouterr().err

    def test_zero_counts_are_recorded(self, sample_chain, tmp_chain_dir):
        issue, _ = sample_chain
        self._record(issue, "--action", "test-result", "--suite", "pytest",
                     "--passed", "0", "--failed", "0")
        data = fp.load_chain(issue)[-1]["data"]
        assert data["passed"] == 0 and data["failed"] == 0
        assert data["coverage"] == {} and data["failed_tests"] == []


# ---------------------------------------------------------------------------
# cmd_verify tests (using pre-built bundles)
# ---------------------------------------------------------------------------


class TestCmdVerify:
    def _build_minimal_bundle(self, tmp_chain_dir, issue="1"):
        """Build a minimal validly-signed bundle for testing verification.
        v1.2.1 requires a real signature to verify, so this signs for real and
        the callers gate on ssh-keygen via the skip below."""
        _skip_without_sshkeygen()
        genesis = fp.build_block(
            index=0, action="genesis",
            data={"issue": 1, "title": "Test", "requirements": ["REQ-1: X"]},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        fp.save_chain(issue, [genesis])

        bundle = {
            "version": fp.RPACK_VERSION,
            "format": fp.RPACK_FORMAT,
            "issue": {"number": 1, "title": "Test", "url": ""},
            "requirements": [{"id": "REQ-1", "text": "X", "status": "covered", "tests": ["t1"]}],
            "artifacts": [],
            "decisions": [],
            "evaluation": {
                "status": "pass",
                "tests_passed": 1,
                "tests_failed": 0,
                "lint_errors": 0,
                "requirement_coverage": "100%",
                "uncovered_requirements": [],
                "failed_tests": [],
            },
            "chain_hash": fp.sha256_hex(fp.chain_path(issue).read_text()),
        }
        _sign_bundle(bundle)

        rpack_path = tmp_chain_dir / f"issue-{issue}.rpack"
        rpack_path.write_text(json.dumps(bundle, indent=2))
        return rpack_path, bundle

    def test_verify_valid_bundle(self, tmp_chain_dir, capsys):
        rpack_path, _ = self._build_minimal_bundle(tmp_chain_dir)
        args = MagicMock()
        args.rpack = str(rpack_path)

        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        assert exc_info.value.code == 0  # verified

        output = json.loads(capsys.readouterr().out)
        assert output["verified"] is True
        assert output["errors"] == []

    def test_verify_rejects_whitespace_signature_trailer(self, tmp_chain_dir, capsys):
        """End-to-end (v1.2.2): a whitespace-only trailer on an otherwise valid
        signature must turn verify red. The signature is excluded from
        root_digest, so only the canonical check catches this — ssh-keygen
        itself ignores the trailing bytes and would still pass."""
        rpack_path, bundle = self._build_minimal_bundle(tmp_chain_dir)
        bundle["signature"] = bundle["signature"] + "\n"
        rpack_path.write_text(json.dumps(bundle, indent=2))
        args = MagicMock()
        args.rpack = str(rpack_path)
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        assert exc_info.value.code == 1
        output = json.loads(capsys.readouterr().out)
        assert output["verified"] is False
        assert any("canonical" in e.lower() for e in output["errors"])

    def test_verify_tampered_bundle_fails(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._build_minimal_bundle(tmp_chain_dir)
        # Tamper with the bundle
        bundle["evaluation"]["tests_passed"] = 999
        rpack_path.write_text(json.dumps(bundle, indent=2))

        args = MagicMock()
        args.rpack = str(rpack_path)

        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        assert exc_info.value.code == 1  # failed

        output = json.loads(capsys.readouterr().out)
        assert output["verified"] is False
        assert any("Root digest mismatch" in e for e in output["errors"])

    def test_verify_missing_bundle_exits(self, tmp_chain_dir):
        args = MagicMock()
        args.rpack = str(tmp_chain_dir / "nonexistent.rpack")
        with pytest.raises(SystemExit):
            fp.cmd_verify(args)

    def test_verify_tampered_chain(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._build_minimal_bundle(tmp_chain_dir)
        # Tamper with the chain file
        chain_file = fp.chain_path("1")
        chain_file.write_text("[]")

        args = MagicMock()
        args.rpack = str(rpack_path)

        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)

        output = json.loads(capsys.readouterr().out)
        assert any("Chain hash mismatch" in e for e in output["errors"])


# ---------------------------------------------------------------------------
# cmd_detect tests
# ---------------------------------------------------------------------------


class TestCmdDetect:
    def test_detect_python_project(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "test"\n')

        args = MagicMock()
        args.project_root = str(tmp_path)

        # Mock subprocess for runtime checks
        with patch.object(fp, "run") as mock_run:
            mock_run.return_value = MagicMock(returncode=0, stdout="Python 3.11.0")
            fp.cmd_detect(args)

        output = json.loads(capsys.readouterr().out)
        assert output["detected"] is True
        assert output["languages"][0]["language"] == "python"

    def test_detect_no_config(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        args = MagicMock()
        args.project_root = str(tmp_path)

        fp.cmd_detect(args)

        output = json.loads(capsys.readouterr().out)
        assert output["detected"] is False


# ---------------------------------------------------------------------------
# cmd_reset tests
# ---------------------------------------------------------------------------


class TestCmdReset:
    def _make_args(self, issue=None, all_flag=False):
        args = MagicMock()
        args.issue = issue
        # Use setattr for 'all' since it's a keyword
        args.all = all_flag
        return args

    def test_reset_single_issue(self, tmp_chain_dir, capsys):
        (tmp_chain_dir / "chain-5.json").write_text("[]")
        (tmp_chain_dir / "issue-5.rpack").write_text("{}")
        (tmp_chain_dir / "issue-5.sigstore.json").write_text("{}")
        (tmp_chain_dir / "issue-5.pub.pem").write_text("PEM")

        fp.cmd_reset(self._make_args(issue="5"))

        assert not (tmp_chain_dir / "chain-5.json").exists()
        assert not (tmp_chain_dir / "issue-5.rpack").exists()
        assert not (tmp_chain_dir / "issue-5.sigstore.json").exists()
        assert not (tmp_chain_dir / "issue-5.pub.pem").exists()
        output = json.loads(capsys.readouterr().out)
        assert output["count"] == 4

    def test_reset_all(self, tmp_chain_dir, capsys):
        (tmp_chain_dir / "chain-1.json").write_text("[]")
        (tmp_chain_dir / "chain-2.json").write_text("[]")
        (tmp_chain_dir / "issue-1.rpack").write_text("{}")
        (tmp_chain_dir / "issue-1.sigstore.json").write_text("{}")
        (tmp_chain_dir / "issue-2.pub.pem").write_text("PEM")

        fp.cmd_reset(self._make_args(all_flag=True))

        assert not (tmp_chain_dir / "chain-1.json").exists()
        assert not (tmp_chain_dir / "chain-2.json").exists()
        assert not (tmp_chain_dir / "issue-1.rpack").exists()
        assert not (tmp_chain_dir / "issue-1.sigstore.json").exists()
        assert not (tmp_chain_dir / "issue-2.pub.pem").exists()
        output = json.loads(capsys.readouterr().out)
        assert output["count"] == 5

    def test_reset_nonexistent_issue(self, tmp_chain_dir, capsys):
        fp.cmd_reset(self._make_args(issue="999"))
        output = json.loads(capsys.readouterr().out)
        assert output["count"] == 0

    def test_reset_no_args_exits(self, tmp_chain_dir):
        with pytest.raises(SystemExit):
            fp.cmd_reset(self._make_args())


# ---------------------------------------------------------------------------
# cmd_summary tests
# ---------------------------------------------------------------------------


class TestCmdSummary:
    def test_summary_outputs_markdown(self, tmp_chain_dir, capsys):
        bundle = {
            "version": fp.RPACK_VERSION,
            "format": fp.RPACK_FORMAT,
            "issue": {"number": 1, "title": "Test", "url": ""},
            "requirements": [{"id": "REQ-1", "text": "Do it", "status": "covered", "tests": ["test_x"]}],
            "artifacts": [{"path": "src/a.py", "operation": "create", "sha256": "abc"}],
            "decisions": [],
            "evaluation": {
                "status": "pass", "tests_passed": 5, "tests_failed": 0,
                "lint_errors": 0, "requirement_coverage": "100%",
                "uncovered_requirements": [], "failed_tests": [],
            },
            "root_digest": "abc123",
            "public_key": "",
            "signature": "",
            "chain_hash": "",
        }
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps(bundle))

        args = MagicMock()
        args.issue = "1"
        fp.cmd_summary(args)

        output = capsys.readouterr().out
        assert "## ForgeProof Provenance" in output
        assert "REQ-1" in output
        assert "PASS" in output
        assert "test_x" in output

    def test_summary_missing_rpack_exits(self, tmp_chain_dir):
        args = MagicMock()
        args.issue = "999"
        with pytest.raises(SystemExit):
            fp.cmd_summary(args)

    @pytest.mark.parametrize("bad_digest", [7, None, ["x"], {"a": 1}])
    def test_summary_non_string_root_digest_dies_cleanly(
            self, tmp_chain_dir, bad_digest):
        """A non-string root_digest used to traceback on the [:16] slice; it must
        die cleanly through the required-field guard instead (v1.2.2)."""
        bundle = {
            "version": fp.RPACK_VERSION, "format": fp.RPACK_FORMAT,
            "issue": {"number": 1, "title": "Test", "url": ""},
            "requirements": [], "artifacts": [], "decisions": [],
            "evaluation": {"status": "pass", "tests_passed": 1, "tests_failed": 0,
                           "lint_errors": 0, "requirement_coverage": "100%",
                           "uncovered_requirements": [], "failed_tests": []},
            "root_digest": bad_digest, "public_key": "", "signature": "",
            "chain_hash": "",
        }
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps(bundle))
        args = MagicMock()
        args.issue = "1"
        with pytest.raises(SystemExit):
            fp.cmd_summary(args)


class TestCmdGatePr:
    """PreToolUse hook gate for 'gh pr create'."""

    def _run_gate(self, event: dict | str | None) -> int:
        stdin_text = "" if event is None else (
            event if isinstance(event, str) else json.dumps(event)
        )
        with patch("sys.stdin", new=__import__("io").StringIO(stdin_text)):
            with pytest.raises(SystemExit) as exc_info:
                fp.cmd_gate_pr(MagicMock())
        code = exc_info.value.code
        return 0 if code is None else code

    def test_allows_when_bundle_exists(self, tmp_chain_dir):
        (tmp_chain_dir / "issue-1.rpack").write_text(_shape_valid_bundle_json())
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 0

    def test_blocks_when_bundle_is_garbage(self, tmp_chain_dir, capsys):
        """A file merely named *.rpack must not satisfy the gate — pre-v1.2.1 it
        did (existence-only glob), letting a garbage file bypass the gate."""
        (tmp_chain_dir / "issue-1.rpack").write_text("not a signed bundle")
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2
        assert "BLOCK" in capsys.readouterr().err

    def test_blocks_when_bundle_missing_signature(self, tmp_chain_dir):
        """Valid JSON with the wrong shape (no signing fields) is not a bundle."""
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps({
            "format": fp.RPACK_FORMAT, "root_digest": "0" * 64, "public_key": "x"}))
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2

    def test_allows_when_one_of_several_is_valid(self, tmp_chain_dir):
        """A garbage candidate alongside a valid one still allows."""
        (tmp_chain_dir / "garbage.rpack").write_text("{}")
        (tmp_chain_dir / "issue-1.rpack").write_text(_shape_valid_bundle_json())
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 0

    def test_gate_accepts_bom_prefixed_bundle(self, tmp_chain_dir, capsys):
        """verify reads a bundle through a UTF-8 byte-order mark, so the gate
        must too: a valid bundle behind EF BB BF is still a bundle (v1.4.0
        blocked it). The mark in front of anything else changes nothing."""
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        rpack = tmp_chain_dir / "issue-996.rpack"
        rpack.write_bytes(
            b"\xef\xbb\xbf" + (FIXTURE_V130 / "issue-996.rpack").read_bytes())
        assert self._run_gate(event) == 0
        assert capsys.readouterr().out == ""
        for garbage in (b"not a signed bundle", b"{}", b"\xef\xbb\xbf{}"):
            rpack.write_bytes(b"\xef\xbb\xbf" + garbage)
            assert self._run_gate(event) == 2
            assert "BLOCK" in capsys.readouterr().err

    def test_blocks_on_deeply_nested_bundle(self, tmp_chain_dir, capsys):
        """A deeply nested .rpack makes json.loads raise RecursionError. The
        gate must swallow it and fail CLOSED (exit 2), never crash to a
        fail-open exit 1 that lets 'gh pr create' through (v1.2.2)."""
        (tmp_chain_dir / "deep.rpack").write_text("[" * 2000 + "]" * 2000)
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2
        assert "BLOCK" in capsys.readouterr().err

    def test_blocks_when_signature_not_sshsig(self, tmp_chain_dir):
        """A non-empty but non-SSHSIG signature is not a signed bundle — the
        gate shape-checks the signing fields, not just their presence (v1.2.2)."""
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps({
            "format": fp.RPACK_FORMAT, "signature": "notasignature",
            "public_key": "ssh-ed25519 AAAA", "root_digest": "0" * 64}))
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2

    def test_blocks_when_public_key_not_ssh(self, tmp_chain_dir):
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps({
            "format": fp.RPACK_FORMAT,
            "signature": "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----",
            "public_key": "notakey", "root_digest": "0" * 64}))
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2

    def test_blocks_when_root_digest_not_hex(self, tmp_chain_dir):
        (tmp_chain_dir / "issue-1.rpack").write_text(json.dumps({
            "format": fp.RPACK_FORMAT,
            "signature": "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----",
            "public_key": "ssh-ed25519 AAAA", "root_digest": "nothex" + "0" * 58}))
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2

    def test_deeply_nested_event_exits_cleanly(self, tmp_chain_dir):
        """A deeply nested hook EVENT on stdin (separate from the candidate-file
        parse) made json raise RecursionError → exit 1 + traceback. An
        unparseable event must exit cleanly — the gate's fail-safe is allow, not
        crash (v1.2.2)."""
        assert self._run_gate("[" * 2000 + "]" * 2000) == 0

    def test_blocks_when_no_bundle(self, tmp_chain_dir, capsys):
        event = {"tool_name": "Bash", "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2
        captured = capsys.readouterr()
        assert "BLOCK" in captured.err
        # Dual-protocol: deny JSON on stdout for exit-code-independent blocking
        decision = json.loads(captured.out)["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        assert decision["hookEventName"] == "PreToolUse"

    def test_allows_unrelated_bash_command(self, tmp_chain_dir):
        event = {"tool_name": "Bash", "tool_input": {"command": "ls -la"}}
        assert self._run_gate(event) == 0

    def test_blocks_powershell_tool(self, tmp_chain_dir, capsys):
        """Claude Code on Windows has a first-class PowerShell tool; the gate
        must cover it or 'gh pr create' via PowerShell bypasses provenance."""
        event = {"tool_name": "PowerShell",
                 "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 2
        captured = capsys.readouterr()
        assert "BLOCK" in captured.err
        assert json.loads(captured.out)[
            "hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_allows_powershell_with_bundle(self, tmp_chain_dir):
        (tmp_chain_dir / "issue-1.rpack").write_text(_shape_valid_bundle_json())
        event = {"tool_name": "PowerShell",
                 "tool_input": {"command": "gh pr create --fill"}}
        assert self._run_gate(event) == 0

    def test_allows_non_shell_tool(self, tmp_chain_dir):
        event = {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/x"}}
        assert self._run_gate(event) == 0

    def test_allows_when_stdin_unparseable(self, tmp_chain_dir):
        assert self._run_gate("not json {") == 0

    def test_allows_when_stdin_empty(self, tmp_chain_dir):
        assert self._run_gate("") == 0


# ---------------------------------------------------------------------------
# cmd_finalize artifact recheck
# ---------------------------------------------------------------------------


class TestFinalizeRecheck:
    """finalize must refuse to sign a bundle whose recorded artifacts no
    longer match disk — and must not corrupt the chain when it refuses."""

    def _setup(self, tmp_chain_dir, tmp_path, monkeypatch, issue="3"):
        monkeypatch.chdir(tmp_path)
        priv = tmp_path / "key"
        pub = tmp_path / "key.pub"
        priv.write_text("fake_private")
        pub.write_text("ssh-ed25519 AAAA fake")
        artifact = tmp_path / "art.py"
        artifact.write_text("a = 1\n")
        with patch.object(fp, "generate_ephemeral_keypair", return_value=(priv, pub)), \
             patch.object(fp, "sign_ed25519", return_value="sig"), patch("sys.stdout"):
            fp.cmd_init(fp.build_parser().parse_args(
                ["init", "--issue", issue, "--title", "recheck", "--force"]))
        self._record(issue, priv, "--action", "file-edit",
                     "--path", "art.py", "--operation", "create")
        return issue, artifact, priv

    def _record(self, issue, priv, *argv):
        with patch.object(fp, "get_key_path", return_value=priv), \
             patch.object(fp, "sign_ed25519", return_value="sig"), patch("sys.stdout"):
            fp.cmd_record(fp.build_parser().parse_args(
                ["record", "--issue", issue, *argv]))

    def _finalize(self, issue, priv):
        args = fp.build_parser().parse_args(
            ["finalize", "--issue", issue, "--commit", "0" * 40])
        # load_attestation_signer is patched with a REAL signer from a fixed
        # seed (this class feeds finalize a literal fake_private file the
        # OpenSSH parser would rightly reject); everything downstream —
        # statement build, DSSE signing, sidecar writes — still runs for real.
        with patch.object(fp, "get_key_path", return_value=priv), \
             patch.object(fp, "sign_ed25519", return_value="sig"), \
             patch.object(fp, "delete_private_key"), \
             patch.object(fp.shutil, "which", return_value=None), \
             patch.object(fp, "load_attestation_signer",
                          return_value=fp.EphemeralEd25519Signer(bytes(32))), \
             patch("sys.stdout"):
            fp.cmd_finalize(args)

    def test_finalize_dies_on_stale_artifact(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        issue, artifact, priv = self._setup(tmp_chain_dir, tmp_path, monkeypatch)
        chain_len_before = len(fp.load_chain(issue))
        artifact.write_text("a = 2  # modified after recording\n")

        with pytest.raises(SystemExit):
            self._finalize(issue, priv)
        err = capsys.readouterr().err
        assert "artifact recheck failed" in err
        assert "art.py" in err
        # The refused finalize must not have appended a finalize block
        assert len(fp.load_chain(issue)) == chain_len_before

    def test_finalize_dies_on_missing_artifact(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        issue, artifact, priv = self._setup(tmp_chain_dir, tmp_path, monkeypatch)
        artifact.unlink()
        with pytest.raises(SystemExit):
            self._finalize(issue, priv)
        assert "missing from disk" in capsys.readouterr().err

    def test_finalize_succeeds_when_clean(
            self, tmp_chain_dir, tmp_path, monkeypatch):
        issue, artifact, priv = self._setup(tmp_chain_dir, tmp_path, monkeypatch)
        self._finalize(issue, priv)
        bundle = json.loads((tmp_chain_dir / f"issue-{issue}.rpack").read_text())
        assert bundle["artifacts"] == [
            {"path": "art.py", "operation": "create",
             "sha256": fp.sha256_file(artifact)}]

    def test_reedited_file_rechecks_latest_and_dedups(
            self, tmp_chain_dir, tmp_path, monkeypatch):
        """Earlier records of a re-edited file are superseded, not stale: the
        recheck uses the latest record per path, and the bundle lists the file
        once with the hash that matches disk."""
        issue, artifact, priv = self._setup(tmp_chain_dir, tmp_path, monkeypatch)
        artifact.write_text("a = 2\n")
        self._record(issue, priv, "--action", "file-edit",
                     "--path", "art.py", "--operation", "modify")
        self._finalize(issue, priv)
        bundle = json.loads((tmp_chain_dir / f"issue-{issue}.rpack").read_text())
        assert bundle["artifacts"] == [
            {"path": "art.py", "operation": "modify",
             "sha256": fp.sha256_file(artifact)}]


# ---------------------------------------------------------------------------
# cmd_lint_hook (PostToolUse hook)
# ---------------------------------------------------------------------------


class TestCmdLintHook:
    def _invoke(self, stdin_text: str) -> int:
        with patch("sys.stdin", io.StringIO(stdin_text)):
            with pytest.raises(SystemExit) as exc_info:
                fp.cmd_lint_hook(MagicMock())
        code = exc_info.value.code
        return 0 if code is None else code

    def _detection(self, argv=("lintx", "check", "."), language="python"):
        return {"detected": True, "languages": [{
            "language": language,
            "config_files": ["pyproject.toml"],
            "runtime_available": True,
            "test_runner": None,
            "linter": {"name": "lintx", "command": " ".join(argv), "argv": list(argv)},
        }]}

    def _event(self, path) -> str:
        return json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(path)}})

    def test_deeply_nested_event_exits_cleanly(self, tmp_chain_dir):
        """A deeply nested hook event must not traceback; lint-hook always
        no-ops on an unparseable event (exit 0) (v1.2.2)."""
        assert self._invoke("[" * 2000 + "]" * 2000) == 0

    def test_malformed_stdin_silent(self, tmp_chain_dir, capsys):
        assert self._invoke("not json {") == 0
        assert capsys.readouterr().out == ""

    def test_no_active_chain_silent(self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")
        # No chain-*.json in CHAIN_DIR: the hook must not even detect/lint
        with patch.object(fp, "detect_toolchain",
                          side_effect=AssertionError("must not detect without a chain")):
            assert self._invoke(self._event(target)) == 0
        assert capsys.readouterr().out == ""

    def _activate_chain(self, tmp_chain_dir):
        (tmp_chain_dir / "chain-1.json").write_text("[]")

    def test_clean_file_silent(self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")
        clean = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with patch.object(fp, "detect_toolchain", return_value=self._detection()), \
             patch.object(fp, "run", return_value=clean) as mock_run:
            assert self._invoke(self._event(target)) == 0
        assert capsys.readouterr().out == ""
        # Lint ran against the single edited file, not the project
        assert mock_run.call_args[0][0] == ["lintx", "check", "x.py"]

    def test_findings_emitted_as_additional_context(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "x.py"
        target.write_text("import os\n")
        dirty = subprocess.CompletedProcess(
            [], 1, stdout="x.py:1:1: F401 'os' imported but unused\n", stderr="")
        with patch.object(fp, "detect_toolchain", return_value=self._detection()), \
             patch.object(fp, "run", return_value=dirty):
            assert self._invoke(self._event(target)) == 0  # findings never block
        out = json.loads(capsys.readouterr().out)
        hook_out = out["hookSpecificOutput"]
        assert hook_out["hookEventName"] == "PostToolUse"
        assert "F401" in hook_out["additionalContext"]
        assert "x.py" in hook_out["additionalContext"]

    def test_findings_truncated_to_20_lines(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")
        many = "\n".join(f"x.py:{i}:1: E501 line too long" for i in range(1, 100))
        dirty = subprocess.CompletedProcess([], 1, stdout=many, stderr="")
        with patch.object(fp, "detect_toolchain", return_value=self._detection()), \
             patch.object(fp, "run", return_value=dirty):
            self._invoke(self._event(target))
        context = json.loads(capsys.readouterr().out)[
            "hookSpecificOutput"]["additionalContext"]
        # header line + at most 20 finding lines
        assert len(context.splitlines()) <= 21

    def test_file_outside_project_silent(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys, tmp_path_factory):
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        outside = tmp_path_factory.mktemp("elsewhere") / "y.py"
        outside.write_text("y = 1\n")
        with patch.object(fp, "detect_toolchain",
                          side_effect=AssertionError("must not lint outside files")):
            assert self._invoke(self._event(outside)) == 0
        assert capsys.readouterr().out == ""

    def test_extension_language_mismatch_silent(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "notes.md"
        target.write_text("# notes\n")
        with patch.object(fp, "detect_toolchain", return_value=self._detection()), \
             patch.object(fp, "run",
                          side_effect=AssertionError("must not lint .md with a python linter")):
            assert self._invoke(self._event(target)) == 0
        assert capsys.readouterr().out == ""

    def test_project_scope_linter_skipped(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        """golangci-lint has no per-file mode; the hook must not run a
        project-wide lint on every edit (that is the v1.0.x behavior this
        release removes)."""
        self._activate_chain(tmp_chain_dir)
        monkeypatch.chdir(tmp_path)
        target = tmp_path / "m.go"
        target.write_text("package m\n")
        detection = self._detection(argv=("golangci-lint", "run"), language="go")
        with patch.object(fp, "detect_toolchain", return_value=detection), \
             patch.object(fp, "run",
                          side_effect=AssertionError("must not run project-scope lint")):
            assert self._invoke(self._event(target)) == 0
        assert capsys.readouterr().out == ""


# ---------------------------------------------------------------------------
# Portable toolchain detection
# ---------------------------------------------------------------------------


class TestDetectPortable:
    def test_find_project_python_prefers_venv(self, tmp_path):
        if os.name == "nt":
            venv_py = tmp_path / ".venv" / "Scripts" / "python.exe"
        else:
            venv_py = tmp_path / ".venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True)
        venv_py.write_text("")
        assert fp.find_project_python(tmp_path) == str(venv_py)

    def test_find_project_python_falls_back_to_engine(self, tmp_path):
        assert fp.find_project_python(tmp_path) == sys.executable

    def test_find_js_tool_filesystem_first(self, tmp_path, monkeypatch):
        bin_dir = tmp_path / "node_modules" / ".bin"
        bin_dir.mkdir(parents=True)
        for name in ("eslint", "eslint.cmd", "eslint.exe"):
            (bin_dir / name).write_text("")
        monkeypatch.setattr(fp.shutil, "which",
                            lambda _: pytest.fail("PATH consulted before node_modules/.bin"))
        found = fp.find_js_tool(tmp_path, "eslint")
        assert found is not None
        assert "node_modules" in found

    def test_find_js_tool_never_probes_npx(self, tmp_path, monkeypatch):
        """A missing JS tool is 'unavailable', never a network fetch."""
        monkeypatch.setattr(fp.shutil, "which", lambda _: None)
        with patch.object(fp, "run",
                          side_effect=AssertionError("no subprocess probes for JS tools")):
            assert fp.find_js_tool(tmp_path, "eslint") is None

    def test_detect_structured_no_shell(self, tmp_path, monkeypatch):
        """Simulated minimal machine (nothing on PATH): detection must use
        list-form subprocess calls only and degrade gracefully."""
        (tmp_path / "pyproject.toml").write_text("[project]\n")
        (tmp_path / "package.json").write_text("{}\n")
        (tmp_path / "go.mod").write_text("module x\n")
        monkeypatch.setattr(fp.shutil, "which", lambda _: None)

        calls = []

        def fake_run(cmd, **kwargs):
            assert isinstance(cmd, list), f"string command passed to run(): {cmd!r}"
            assert not kwargs.get("shell"), f"shell=True used: {cmd!r}"
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(fp, "run", fake_run)
        result = fp.detect_toolchain(tmp_path)

        assert result["detected"] is True
        langs = {l["language"]: l for l in result["languages"]}
        assert set(langs) == {"python", "javascript", "go"}
        # No node on PATH, no node_modules: JS runtime and tools unavailable
        assert langs["javascript"]["runtime_available"] is False
        assert langs["javascript"]["linter"] is None
        assert langs["javascript"]["test_runner"]["available"] is False
        assert langs["go"]["runtime_available"] is False
        # Python probes ran (list-form) and produced argv + command pairs
        assert calls
        runner = langs["python"]["test_runner"]
        assert isinstance(runner["argv"], list)
        assert all(isinstance(a, str) for a in runner["argv"])
        assert isinstance(runner["command"], str)

    def test_engine_source_has_no_shell_isms(self):
        source = FORGEPROOF_PY.read_text()
        for banned in ("shell=True", "sha256sum", "head -20", "2>/dev/null",
                       '"which ', "shell_run"):
            assert banned not in source, f"shell-ism found in engine: {banned}"


# ---------------------------------------------------------------------------
# Malformed-input robustness (clean die / fail-safe, never a traceback)
# ---------------------------------------------------------------------------


class TestMalformedInputRobustness:
    """Adversarial stress found raw tracebacks on corrupt files and wrong-shape
    hook events. Every entry point must die cleanly or fail safe."""

    def _cli(self, cwd, *args, stdin=None):
        return subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), *args], cwd=cwd,
            input=stdin, capture_output=True, text=True, timeout=60)

    def _no_traceback(self, result):
        assert "Traceback (most recent call last)" not in result.stderr, (
            f"raw traceback leaked:\n{result.stderr}")

    @pytest.mark.parametrize("content", ["", "   ", "{ truncated", "not json",
                                         "﻿{}", "[]"])
    def test_verify_malformed_rpack_dies_clean(self, tmp_path, content):
        rpack = tmp_path / "bad.rpack"
        rpack.write_text(content, encoding="utf-8")
        r = self._cli(tmp_path, "verify", "--rpack", "bad.rpack")
        self._no_traceback(r)
        assert r.returncode != 0

    def test_verify_rpack_is_a_directory_dies_clean(self, tmp_path):
        (tmp_path / "adir.rpack").mkdir()
        r = self._cli(tmp_path, "verify", "--rpack", "adir.rpack")
        self._no_traceback(r)
        assert r.returncode != 0

    def test_verify_corrupt_chain_beside_intact_bundle_fails_closed(self, tmp_path):
        """A real signed bundle whose chain file is later corrupted must fail
        closed with a clean message, not traceback."""
        fixture = FIXTURE_V101
        cd = tmp_path / ".forgeproof"
        cd.mkdir()
        shutil.copyfile(fixture / "issue-999.rpack", cd / "issue-999.rpack")
        (cd / "chain-999.json").write_text("{ corrupt", encoding="utf-8")
        (tmp_path / "src").mkdir()
        shutil.copyfile(fixture / "src" / "example.py", tmp_path / "src" / "example.py")
        r = self._cli(tmp_path, "verify", "--rpack", ".forgeproof/issue-999.rpack")
        self._no_traceback(r)
        assert r.returncode != 0

    @pytest.mark.parametrize("event", ["42", '"hello"', '["x"]', "null",
                                       '{"tool_input": "notadict"}',
                                       '{"tool_name": "Bash", "tool_input": {"command": 5}}'])
    def test_gate_wrong_shape_event_never_crashes(self, tmp_path, event):
        r = self._cli(tmp_path, "gate-pr", stdin=event)
        self._no_traceback(r)
        # No positively-identified gh pr create -> allow (exit 0), never crash
        assert r.returncode == 0

    @pytest.mark.parametrize("event", ["42", '"hello"', '["x"]', "null",
                                       '{"tool_input": {"file_path": 123}}',
                                       '{"tool_input": {"file_path": ["a.js"]}}'])
    def test_lint_hook_wrong_shape_event_always_exit_0(self, tmp_path, event):
        (tmp_path / ".forgeproof").mkdir()
        (tmp_path / ".forgeproof" / "chain-1.json").write_text("[]", encoding="utf-8")
        r = self._cli(tmp_path, "lint-hook", stdin=event)
        self._no_traceback(r)
        assert r.returncode == 0
        assert r.stdout.strip() == ""

    def test_record_on_corrupt_chain_dies_clean(self, tmp_path):
        cd = tmp_path / ".forgeproof"
        cd.mkdir()
        (cd / "chain-5.json").write_text("{ truncated", encoding="utf-8")
        r = self._cli(tmp_path, "record", "--issue", "5", "--action", "decision",
                      "--context", "a", "--choice", "b", "--rationale", "c")
        self._no_traceback(r)
        assert r.returncode != 0
        assert "not valid JSON" in r.stderr

    # Wrong-SHAPE (well-formed JSON, wrong structure) — the class an
    # independent audit surfaced beyond malformed-JSON. Every one must die
    # cleanly or return a red verdict, never traceback.

    def _make_bundle(self, tmp_path):
        cd = tmp_path / ".forgeproof"
        cd.mkdir()
        shutil.copyfile(FIXTURE_V101 / "issue-999.rpack", cd / "issue-999.rpack")
        shutil.copyfile(FIXTURE_V101 / "chain-999.json", cd / "chain-999.json")
        src = tmp_path / "src"
        src.mkdir()
        shutil.copyfile(FIXTURE_V101 / "src" / "example.py", src / "example.py")
        return cd / "issue-999.rpack", cd / "chain-999.json"

    def test_verify_issue_field_wrong_type_dies_clean(self, tmp_path):
        rpack, _ = self._make_bundle(tmp_path)
        b = json.loads(rpack.read_text(encoding="utf-8"))
        b["issue"] = 7  # an int, not the object verify expects
        rpack.write_text(json.dumps(b), encoding="utf-8")
        r = self._cli(tmp_path, "verify", "--rpack", ".forgeproof/issue-999.rpack")
        self._no_traceback(r)
        assert r.returncode != 0

    def test_verify_null_chain_block_is_red_not_crash(self, tmp_path):
        rpack, chain = self._make_bundle(tmp_path)
        chain.write_text("[null]", encoding="utf-8")
        r = self._cli(tmp_path, "verify", "--rpack", ".forgeproof/issue-999.rpack")
        self._no_traceback(r)
        assert r.returncode == 1
        assert '"verified": false' in r.stdout

    def test_summary_empty_object_bundle_dies_clean(self, tmp_path):
        rpack, _ = self._make_bundle(tmp_path)
        rpack.write_text("{}", encoding="utf-8")
        r = self._cli(tmp_path, "summary", "--issue", "999")
        self._no_traceback(r)
        assert r.returncode != 0
        assert "missing required fields" in r.stderr

    def test_record_dict_chain_dies_clean(self, tmp_path):
        _, chain = self._make_bundle(tmp_path)
        chain.write_text("{}", encoding="utf-8")  # object, not a list of blocks
        r = self._cli(tmp_path, "record", "--issue", "999", "--action", "decision",
                      "--context", "a", "--choice", "b", "--rationale", "c")
        self._no_traceback(r)
        assert r.returncode != 0
        assert "corrupt" in r.stderr


class TestMalformedBundleRobustness:
    """Well-typed JSON of the wrong SHAPE (or pathological nesting) must yield a
    clean verdict or a clean error, never a raw Python traceback — the project's
    clean-error guarantee. Regressions fixed in v1.2.2."""

    def test_non_string_root_digest_is_clean_red(self, tmp_chain_dir, capsys):
        """root_digest as a non-string (e.g. 7) used to crash on
        stored_digest[:16] ('int' object is not subscriptable). It must be a
        clean red verdict instead."""
        rpack = tmp_chain_dir / "issue-1.rpack"
        rpack.write_text(json.dumps({
            "format": fp.RPACK_FORMAT, "version": fp.RPACK_VERSION,
            "issue": {"number": 1, "title": "x", "url": ""},
            "requirements": [], "artifacts": [], "decisions": [],
            "root_digest": 7, "signature": "", "public_key": "",
        }), encoding="utf-8")
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        assert code == 1
        data = json.loads(out)
        assert data["verified"] is False
        assert any("Root digest mismatch" in e for e in data["errors"])

    def test_non_string_root_digest_with_signature_no_traceback(self, tmp_chain_dir, capsys):
        """Second crash path: with a signature present, a non-string digest was
        handed to verify_signature and crashed on write_text(7). The isinstance
        guard short-circuits (so this needs no ssh-keygen) and fails cleanly."""
        rpack = tmp_chain_dir / "issue-1.rpack"
        rpack.write_text(json.dumps({
            "format": fp.RPACK_FORMAT, "version": fp.RPACK_VERSION,
            "issue": {"number": 1, "title": "x", "url": ""},
            "requirements": [], "artifacts": [], "decisions": [],
            "root_digest": 7,
            "signature": "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----",
            "public_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5 test",
        }), encoding="utf-8")
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        assert code == 1
        data = json.loads(out)
        assert data["verified"] is False

    def test_deeply_nested_bundle_verify_dies_cleanly(self, tmp_chain_dir):
        """A deeply nested .rpack makes json raise RecursionError; verify must
        convert it to a clean die(), not leak a traceback."""
        rpack = tmp_chain_dir / "issue-1.rpack"
        rpack.write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
        args = fp.build_parser().parse_args(["verify", "--rpack", str(rpack)])
        with pytest.raises(SystemExit):
            fp.cmd_verify(args)

    def test_read_json_file_catches_recursion_error(self, tmp_path, monkeypatch):
        """read_json_file is the shared reader for every chain/bundle load; if
        json raises RecursionError on pathological input it must die cleanly, not
        leak the traceback. Forced via monkeypatch rather than real deep nesting
        because the depth at which json actually raises is platform/build-
        dependent — 2000 levels trips CPython on Windows/macOS/Ubuntu but parses
        fine on some builds (e.g. Debian's python3), so a real-nesting assertion
        here is flaky. The other deep-JSON tests (verify/gate/lint-hook) stay
        real-nesting: they have a shape fallback (a deep list isn't a dict), so
        they exit cleanly on every build regardless."""
        p = tmp_path / "x.json"
        p.write_text("[]", encoding="utf-8")
        def raise_recursion(*_a, **_k):
            raise RecursionError("maximum recursion depth exceeded")
        monkeypatch.setattr(fp.json, "loads", raise_recursion)
        with pytest.raises(SystemExit):
            fp.read_json_file(p, "bundle")


class TestSignatureCanonical:
    """A bundle signature must be exactly the SSHSIG armor ssh-keygen emitted;
    ssh-keygen -Y verify ignores trailing bytes, so without a canonical check
    the signature field could be altered post-signing and still verify."""

    def test_canonical_accepts_real_signature(self):
        bundle = json.loads((FIXTURE_V101 / "issue-999.rpack").read_text(encoding="utf-8"))
        assert fp.signature_is_canonical(bundle["signature"])

    @pytest.mark.parametrize("mutate", [
        lambda s: s + "x",                       # trailing char after END
        lambda s: s + "\nFORGED-TRAILER",        # trailing junk line
        lambda s: "prefix" + s,                  # leading junk
        lambda s: s.replace("SIGNATURE", "sig"), # broken markers
    ])
    def test_canonical_rejects_trailing_or_altered(self, mutate):
        bundle = json.loads((FIXTURE_V101 / "issue-999.rpack").read_text(encoding="utf-8"))
        assert not fp.signature_is_canonical(mutate(bundle["signature"]))

    @pytest.mark.parametrize("mutate", [
        lambda s: s + "\n",        # trailing newline
        lambda s: s + " ",         # trailing space
        lambda s: s + "\t",        # trailing tab
        lambda s: s + "\n\n",      # trailing blank line
        lambda s: s + "\r\n",      # trailing CRLF
        lambda s: " " + s,         # leading space
        lambda s: "\n" + s,        # leading newline
    ])
    def test_canonical_rejects_whitespace_trailers(self, mutate):
        """Regression (v1.2.2): the canonical check used sig.strip(), so a
        whitespace-only trailer survived it and a whitespace-appended signature
        verified green — violating the promise that ANY post-signing change to
        the signature turns verify red. ssh-keygen -Y verify also ignores
        trailing bytes, so this canonical check is the only thing that catches
        it."""
        bundle = json.loads((FIXTURE_V101 / "issue-999.rpack").read_text(encoding="utf-8"))
        assert not fp.signature_is_canonical(mutate(bundle["signature"]))

    def test_verify_rejects_signature_with_trailing_data(self, tmp_path):
        if not shutil.which("ssh-keygen"):
            pytest.skip("ssh-keygen not available")
        cd = tmp_path / ".forgeproof"
        cd.mkdir()
        (tmp_path / "src").mkdir()
        shutil.copyfile(FIXTURE_V101 / "src" / "example.py",
                        tmp_path / "src" / "example.py")
        shutil.copyfile(FIXTURE_V101 / "chain-999.json", cd / "chain-999.json")
        bundle = json.loads((FIXTURE_V101 / "issue-999.rpack").read_text(encoding="utf-8"))
        bundle["signature"] = bundle["signature"] + "x"
        (cd / "issue-999.rpack").write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        r = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "verify",
             "--rpack", ".forgeproof/issue-999.rpack"],
            cwd=tmp_path, capture_output=True, text=True, timeout=60)
        assert r.returncode == 1
        out = json.loads(r.stdout)
        assert out["verified"] is False
        assert any("trailing or altered" in e for e in out["errors"])


# ---------------------------------------------------------------------------
# Hooks configuration (the loud PR-gate regression test)
# ---------------------------------------------------------------------------

PLUGIN_ROOT = SCRIPT_DIR.parents[2]
HOOKS_JSON = PLUGIN_ROOT / "hooks" / "hooks.json"


class TestHooksConfig:
    """Guards the v1.0.0 silent-failure class: these tests assert the exact
    matcher and handler shape AND spawn the exact configured commands against
    a block-scenario event. A never-fires misconfiguration (wrong matcher,
    wrong path, wrong form) fails loudly here — it cannot pass silently.

    Shape note: entries are single-command SHELL strings, not exec-form
    (command + args array). Exec form is documented, but Claude Code 2.1.128
    silently ignored the args array at runtime (verified live 2026-07-03):
    the manager spawned a bare `python`, which swallowed the stdin event and
    exited 0 — the gate never fired and nothing errored. Keep these tests
    asserting shell-string form until a live plugin-loaded retest proves
    exec form works."""

    _COMMAND_RE = re.compile(
        r'^(python3?) "\$\{CLAUDE_PLUGIN_ROOT\}/skills/[^"]+/forgeproof\.py" (gate-pr|lint-hook)$'
    )

    def _config(self) -> dict:
        return json.loads(HOOKS_JSON.read_text(encoding="utf-8"))

    def _argv(self, handler) -> list[str]:
        """The argv the shell would produce from the configured command, with
        ${CLAUDE_PLUGIN_ROOT} substituted the way Claude Code does."""
        resolved = handler["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(PLUGIN_ROOT))
        return shlex.split(resolved)

    def _real_interpreters(self, handlers):
        """(handler, argv) for each handler whose interpreter is a *working*
        Python — on Windows, `python3` may resolve to the Microsoft Store
        stub, which exists on PATH but is not an interpreter (exactly the
        case the dual-entry design tolerates: its noise is non-blocking while
        the real interpreter delivers the verdict)."""
        available = []
        for handler in handlers:
            argv = self._argv(handler)
            exe = shutil.which(argv[0])
            if not exe:
                continue
            probe = subprocess.run([exe, "--version"], capture_output=True, text=True)
            if probe.returncode == 0 and "Python" in (probe.stdout + probe.stderr):
                available.append((handler, [exe] + argv[1:]))
        return available

    def test_structure(self):
        cfg = self._config()
        hooks = cfg["hooks"]  # top-level wrapper required by the plugin schema
        assert set(hooks) == {"PreToolUse", "PostToolUse"}

        pre = hooks["PreToolUse"]
        assert len(pre) == 1
        assert pre[0]["matcher"] == "Bash|PowerShell"
        post = hooks["PostToolUse"]
        assert len(post) == 1
        assert post[0]["matcher"] == "Edit|Write"

        for event_name, subcommand in (("PreToolUse", "gate-pr"),
                                       ("PostToolUse", "lint-hook")):
            handlers = hooks[event_name][0]["hooks"]
            interpreters = []
            for handler in handlers:
                assert handler["type"] == "command"
                assert isinstance(handler["timeout"], int)
                m = self._COMMAND_RE.match(handler["command"])
                assert m, (
                    f"hook command must be a single quoted engine invocation: "
                    f"{handler['command']}")
                assert m.group(2) == subcommand
                interpreters.append(m.group(1))
                # script path resolves to a real file
                argv = self._argv(handler)
                assert Path(argv[1]).is_file(), f"hook target missing: {argv[1]}"
            # dual interpreter, python3 first
            assert interpreters == ["python3", "python"]

    def test_no_shell_chaining_in_hooks(self):
        """The v1.0.1 fail-open bug lived in shell chaining (`||` converted a
        block into exit 127) and PowerShell 5.1 cannot even parse `||`. Each
        command must stay a single simple invocation."""
        cfg = self._config()
        for event in cfg["hooks"].values():
            for entry in event:
                for handler in entry["hooks"]:
                    cmd = handler["command"]
                    for banned in ("||", "&&", "2>/dev/null", "|", ";", "$(", ">"):
                        assert banned not in cmd, (
                            f"shell syntax crept back into hook command: "
                            f"{banned!r} in {cmd}")

    def test_matcher_semantics(self):
        """Matchers are exact-or-regex against the tool NAME only. The v1.0.0
        bug was permission-rule syntax ('Bash(gh pr create)') here — assert
        exact equality so any drift fails CI."""
        cfg = self._config()
        pre_matcher = cfg["hooks"]["PreToolUse"][0]["matcher"]
        assert pre_matcher == "Bash|PowerShell"
        assert re.fullmatch(pre_matcher, "Bash")
        # Windows sessions expose a first-class PowerShell tool — the gate
        # must fire for it too, or PRs bypass provenance there
        assert re.fullmatch(pre_matcher, "PowerShell")
        assert not re.fullmatch(pre_matcher, "Edit")
        assert pre_matcher != "Bash(gh pr create)"

        post_matcher = cfg["hooks"]["PostToolUse"][0]["matcher"]
        assert re.fullmatch(post_matcher, "Edit")
        assert re.fullmatch(post_matcher, "Write")
        assert not re.fullmatch(post_matcher, "Bash")

    def test_gate_dispatch_blocks_without_bundle(self, tmp_path):
        """Spawn the exact configured command the way the hook manager would:
        event JSON on stdin, cwd without a bundle. Must block via BOTH
        protocols: permissionDecision deny JSON on stdout (shell- and
        exit-code-independent) and exit 2 with the reason on stderr."""
        entry = self._config()["hooks"]["PreToolUse"][0]
        event = json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": "gh pr create --title x"}})
        assert re.fullmatch(entry["matcher"], "Bash")

        available = self._real_interpreters(entry["hooks"])
        assert available, "no working python interpreter found on this machine"
        for handler, argv in available:
            result = subprocess.run(argv, input=event, capture_output=True,
                                    text=True, cwd=tmp_path,
                                    timeout=handler["timeout"])
            assert result.returncode == 2, (
                f"gate must BLOCK (exit 2), got {result.returncode}; "
                f"stderr: {result.stderr}")
            assert ".rpack" in result.stderr
            decision = json.loads(result.stdout)["hookSpecificOutput"]
            assert decision["hookEventName"] == "PreToolUse"
            assert decision["permissionDecision"] == "deny"
            assert ".rpack" in decision["permissionDecisionReason"]

    def test_gate_dispatch_allows_with_bundle(self, tmp_path):
        entry = self._config()["hooks"]["PreToolUse"][0]
        event = json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": "gh pr create --title x"}})
        (tmp_path / ".forgeproof").mkdir()
        (tmp_path / ".forgeproof" / "issue-1.rpack").write_text(
            _shape_valid_bundle_json())

        available = self._real_interpreters(entry["hooks"])
        assert available
        for handler, argv in available:
            result = subprocess.run(argv, input=event, capture_output=True,
                                    text=True, cwd=tmp_path,
                                    timeout=handler["timeout"])
            assert result.returncode == 0, result.stderr
            assert result.stdout.strip() == ""  # silence = defer to normal flow

    def test_lint_hook_dispatch_silent_without_chain(self, tmp_path):
        entry = self._config()["hooks"]["PostToolUse"][0]
        target = tmp_path / "x.py"
        target.write_text("x = 1\n")
        event = json.dumps(
            {"tool_name": "Edit", "tool_input": {"file_path": str(target)}})

        available = self._real_interpreters(entry["hooks"])
        assert available
        for handler, argv in available:
            result = subprocess.run(argv, input=event, capture_output=True,
                                    text=True, cwd=tmp_path,
                                    timeout=handler["timeout"])
            assert result.returncode == 0
            assert result.stdout.strip() == ""


# ---------------------------------------------------------------------------
# Skill contract: SKILL.md examples must parse against the real CLI
# ---------------------------------------------------------------------------

SKILLS_DIR = SCRIPT_DIR.parent.parent

_REDIRECT_TOKENS = {">", ">>", "|", "||", "&&", ";", "2>&1"}


def _candidate_lines(text: str):
    """Every place a SKILL.md can document an engine invocation: lines inside
    fenced code blocks, plus inline code spans in prose (e.g. a numbered-list
    step like: Run: `"$FP_PY" "$FP" issues --assignee @me`)."""
    for fence in re.findall(r"```[^\n]*\n(.*?)```", text, re.DOTALL):
        joined = re.sub(r"\\\n\s*", " ", fence)  # join line continuations
        yield from joined.splitlines()
    without_fences = re.sub(r"```[^\n]*\n.*?```", "", text, flags=re.DOTALL)
    yield from re.findall(r"`([^`\n]+)`", without_fences)


def _extract_engine_argvs(text: str):
    """Yield (line, argv) for each documented engine invocation."""
    for raw in _candidate_lines(text):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "$FP" not in line and "forgeproof.py" not in line:
            continue
        # unwrap VAR=$(engine ...) command substitutions
        m = re.match(r"^(?:export\s+)?[A-Za-z_]\w*=\$\((.+)\)$", line)
        if m:
            line_cmd = m.group(1).strip()
        elif re.match(r"^(?:export\s+)?[A-Za-z_]\w*=", line):
            continue  # plain assignment, e.g. FP=${CLAUDE_PLUGIN_ROOT}/...
        else:
            line_cmd = line
        line_cmd = line_cmd.replace("$(git rev-parse HEAD)", "0" * 40)
        try:
            tokens = shlex.split(line_cmd)
        except ValueError:
            # untokenizable engine line = broken example; surface it
            yield line, ["<<untokenizable>>"]
            continue
        # locate the engine script token
        idx = None
        for i, tok in enumerate(tokens):
            if tok == "$FP" or tok.endswith("forgeproof.py"):
                idx = i
                break
        if idx is None:
            continue
        argv = tokens[idx + 1:]
        for stop in _REDIRECT_TOKENS:
            if stop in argv:
                argv = argv[:argv.index(stop)]
        if not argv:
            continue  # prose mention of `$FP` itself, not an invocation
        if "..." in argv or "<subcommand>" in line_cmd:
            continue  # pseudo-syntax illustration, not a runnable example
        # placeholders and shell variables -> parseable dummies
        argv = [re.sub(r"<[^<>]+>", "1", tok) for tok in argv]
        argv = [re.sub(r"\$\{?\w+\}?", "1", tok) for tok in argv]
        yield line, argv


class TestSkillContract:
    """Every engine invocation documented in any SKILL.md must parse against
    the real argparse surface — a stale example is a loud CI failure, not a
    silent runtime break inside a Claude session."""

    def test_skill_examples_parse(self, capsys, tmp_path, monkeypatch):
        """Two levels: argparse must accept the example, and for `record`
        the per-action runtime validation must accept it too (an example
        that parses but dies in _record_data_from_flags is just as broken)."""
        monkeypatch.chdir(tmp_path)  # documented paths are repo-relative
        stand_in = "example-artifact.py"
        (tmp_path / stand_in).write_text("x = 1\n")
        failures = []
        checked = 0
        for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            for line, argv in _extract_engine_argvs(skill_md.read_text(encoding="utf-8")):
                checked += 1
                try:
                    ns = fp.build_parser().parse_args(argv)
                    if ns.command == "record":
                        if ns.path is not None:
                            ns.path = stand_in
                        fp._record_data_from_flags(ns)
                except SystemExit as e:
                    if e.code not in (0, None):
                        failures.append(f"{skill_md.parent.name}: {line}")
        capsys.readouterr()  # swallow argparse usage noise
        assert checked >= 17, (
            f"only {checked} engine invocations found across SKILL.md files — "
            "the extractor is broken or the skills no longer document the engine"
        )
        assert failures == [], "\n".join(failures)

    def test_push_guard_bundle_filename_matches_engine(self):
        """push Step 2 gates on the literal bundle filename; if the engine
        renames its .rpack output, the guard silently never fires."""
        push_md = (SKILLS_DIR / "push" / "SKILL.md").read_text(encoding="utf-8")
        assert "issue-$ISSUE.rpack" in push_md
        assert "issue-{issue}.rpack" in FORGEPROOF_PY.read_text(encoding="utf-8")

    def test_skill_documented_engine_path_resolves(self):
        """Each SKILL.md states the engine path in prose; a stale path there
        sends Claude to a nonexistent file at runtime."""
        pattern = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/(\S+?forgeproof\.py)")
        for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            text = skill_md.read_text(encoding="utf-8")
            matches = pattern.findall(text)
            assert matches, f"{skill_md.parent.name}: engine path not documented"
            for rel in matches:
                resolved = PLUGIN_ROOT / rel.rstrip("`")
                assert resolved.is_file(), (
                    f"{skill_md.parent.name}: documented engine path does not "
                    f"exist: {rel}")


# ---------------------------------------------------------------------------
# v1.0.x compatibility (forever contract — ROADMAP Principle 1)
# ---------------------------------------------------------------------------


class TestV101Compat:
    """The checked-in fixture bundle was generated by the unmodified v1.0.1
    engine. Any `.rpack` ever signed must verify with every future version of
    the verifier — this test must never be weakened and the fixture must never
    be regenerated. If a change breaks it, the change is wrong.
    """

    def _require_sshkeygen(self):
        # The fixture carries a real Ed25519 signature. In CI this dependency
        # is guaranteed (installed in every job); locally, skip rather than
        # error on machines without OpenSSH.
        if not shutil.which("ssh-keygen"):
            if os.environ.get("CI"):
                pytest.fail("ssh-keygen missing in CI — compat test must not be skipped")
            pytest.skip("ssh-keygen not available")

    def _deploy(self, tmp_path):
        """Lay the fixture out the way a real checkout looks: chain and bundle
        under .forgeproof/, artifact at its recorded relative path."""
        chain_dir = tmp_path / ".forgeproof"
        chain_dir.mkdir()
        shutil.copyfile(FIXTURE_V101 / "chain-999.json", chain_dir / "chain-999.json")
        shutil.copyfile(FIXTURE_V101 / "issue-999.rpack", chain_dir / "issue-999.rpack")
        src = tmp_path / "src"
        src.mkdir()
        shutil.copyfile(FIXTURE_V101 / "src" / "example.py", src / "example.py")
        return chain_dir / "issue-999.rpack"

    def _verify(self, rpack_path, capsys) -> tuple[int, dict]:
        args = MagicMock()
        args.rpack = str(rpack_path)
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        code = exc_info.value.code
        return (0 if code is None else code), json.loads(capsys.readouterr().out)

    def test_fixture_files_present(self):
        assert (FIXTURE_V101 / "chain-999.json").exists()
        assert (FIXTURE_V101 / "issue-999.rpack").exists()
        assert (FIXTURE_V101 / "src" / "example.py").exists()

    def test_fixture_is_byte_exact(self):
        """Guards against EOL conversion or accidental edits. Fixture files are
        stored LF-only (see .gitattributes): the artifact hash covers raw bytes,
        and chain_hash covers the text the engine sees via read_text() — with
        LF bytes on disk the two views are identical on every platform."""
        for rel in ("chain-999.json", "issue-999.rpack", "src/example.py"):
            assert b"\r" not in (FIXTURE_V101 / rel).read_bytes(), (
                f"fixture file {rel} gained CR bytes (EOL conversion?)"
            )
        bundle = json.loads((FIXTURE_V101 / "issue-999.rpack").read_bytes())
        [artifact] = bundle["artifacts"]
        assert artifact["path"] == "src/example.py"
        actual = fp.sha256_file(FIXTURE_V101 / "src" / "example.py")
        assert actual == artifact["sha256"], (
            "fixture artifact bytes changed on disk"
        )
        chain_text = (FIXTURE_V101 / "chain-999.json").read_bytes().decode("utf-8")
        assert fp.sha256_hex(chain_text) == bundle["chain_hash"], (
            "fixture chain file bytes changed on disk"
        )

    def test_v101_bundle_verifies(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["artifacts_checked"] == 1
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0

    def test_v101_tampered_artifact_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        artifact = tmp_path / "src" / "example.py"
        data = bytearray(artifact.read_bytes())
        data[0] ^= 0xFF  # flip one byte
        artifact.write_bytes(bytes(data))
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert output["artifacts_tampered"] == 1

    def test_v101_tampered_chain_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        chain_file = tmp_path / ".forgeproof" / "chain-999.json"
        chain = json.loads(chain_file.read_text())
        chain[2]["data"]["choice"] = "history, rewritten"
        chain_file.write_text(json.dumps(chain, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("hash mismatch" in e.lower() for e in output["errors"])

    def test_v101_tampered_signature_fails(self, tmp_path, monkeypatch, capsys):
        """Exercises the Ed25519 failure branch specifically: the signature
        field is excluded from the root digest, so corrupting it leaves the
        digest intact — only real signature verification can catch it. A
        verify_signature that false-positives makes this test fail."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text())
        # Corrupt the base64 payload inside the SSHSIG armor
        lines = bundle["signature"].splitlines()
        middle = len(lines) // 2
        lines[middle] = lines[middle][::-1]
        bundle["signature"] = "\n".join(lines)
        rpack.write_text(json.dumps(bundle, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("signature verification FAILED" in e for e in output["errors"])

    # -- v1.2.0 additive coverage (strict mode must honor the forever
    #    contract: old bundles with all evidence present pass --strict) -----

    def test_v10x_bundle_passes_strict(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        code = exc_info.value.code
        output = json.loads(capsys.readouterr().out)
        assert (0 if code is None else code) == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["strict"] is True
        assert output["complete"] is True

    def test_v10x_strict_fails_when_artifact_removed(
            self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        [artifact] = bundle["artifacts"]
        (tmp_path / artifact["path"]).unlink()
        monkeypatch.chdir(tmp_path)
        # lenient stays green (forever contract untouched)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_missing"] == 1
        # strict goes red on the missing evidence
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        strict_code = exc_info.value.code
        strict_output = json.loads(capsys.readouterr().out)
        assert (0 if strict_code is None else strict_code) == 1
        assert strict_output["verified"] is False
        assert any(e.startswith("[strict] Artifact not found")
                   for e in strict_output["errors"])
        assert strict_output["complete"] is False

    def test_attestation_skipped_silent_and_format_names_bundle_version(
            self, tmp_path, monkeypatch, capsys):
        """v1.3 forever-contract additions: an absent attestation is SILENT —
        all three attestation checks skipped, zero errors, zero warnings — in
        lenient AND strict mode, and the format check's detail names the
        BUNDLE's version, never the verifier's. Shared across all three frozen
        fixture classes via method aliasing."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        for strict in (False, True):
            args = MagicMock()
            args.rpack = str(rpack)
            args.strict = strict
            with pytest.raises(SystemExit) as exc_info:
                fp.cmd_verify(args)
            code = exc_info.value.code
            output = json.loads(capsys.readouterr().out)
            assert (0 if code is None else code) == 0
            assert output["errors"] == []
            assert output["warnings"] == []
            statuses = {c["name"]: c["status"] for c in output["checks"]}
            assert statuses["attestation"] == "skipped"
            assert statuses["attestation_signature"] == "skipped"
            assert statuses["attestation_subjects"] == "skipped"
            fmt = [c for c in output["checks"] if c["name"] == "format"][0]
            assert fmt["status"] == "ok"
            assert "1.0.0" in fmt["detail"]


# ---------------------------------------------------------------------------
# v1.1.0 compatibility (forever contract — ROADMAP Principle 1)
# ---------------------------------------------------------------------------


class TestV110Compat:
    """The checked-in fixture bundle was generated by the unmodified v1.1.0
    engine. Any `.rpack` ever signed must verify with every future version of
    the verifier — this test must never be weakened and the fixture must never
    be regenerated. If a change breaks it, the change is wrong.
    """

    # Same capability gate and verify driver as TestV101Compat — reused
    # verbatim so both forever contracts stay behaviourally identical.
    _require_sshkeygen = TestV101Compat._require_sshkeygen
    _verify = TestV101Compat._verify
    test_attestation_skipped_silent_and_format_names_bundle_version = (
        TestV101Compat
        .test_attestation_skipped_silent_and_format_names_bundle_version)

    def _deploy(self, tmp_path):
        """Lay the fixture out the way a real checkout looks: chain and bundle
        under .forgeproof/, artifact at its recorded relative path."""
        chain_dir = tmp_path / ".forgeproof"
        chain_dir.mkdir()
        shutil.copyfile(FIXTURE_V110 / "chain-998.json", chain_dir / "chain-998.json")
        shutil.copyfile(FIXTURE_V110 / "issue-998.rpack", chain_dir / "issue-998.rpack")
        src = tmp_path / "src"
        src.mkdir()
        shutil.copyfile(FIXTURE_V110 / "src" / "example2.py", src / "example2.py")
        return chain_dir / "issue-998.rpack"

    def test_fixture_files_present(self):
        assert (FIXTURE_V110 / "chain-998.json").exists()
        assert (FIXTURE_V110 / "issue-998.rpack").exists()
        assert (FIXTURE_V110 / "src" / "example2.py").exists()

    def test_fixture_is_byte_exact(self):
        """Guards against EOL conversion or accidental edits. Fixture files are
        stored LF-only (see .gitattributes): the artifact hash covers raw bytes,
        and chain_hash covers the text the engine sees via read_text() — with
        LF bytes on disk the two views are identical on every platform."""
        for rel in ("chain-998.json", "issue-998.rpack", "src/example2.py"):
            assert b"\r" not in (FIXTURE_V110 / rel).read_bytes(), (
                f"fixture file {rel} gained CR bytes (EOL conversion?)"
            )
        bundle = json.loads((FIXTURE_V110 / "issue-998.rpack").read_bytes())
        [artifact] = bundle["artifacts"]
        assert artifact["path"] == "src/example2.py"
        actual = fp.sha256_file(FIXTURE_V110 / "src" / "example2.py")
        assert actual == artifact["sha256"], (
            "fixture artifact bytes changed on disk"
        )
        chain_text = (FIXTURE_V110 / "chain-998.json").read_bytes().decode("utf-8")
        assert fp.sha256_hex(chain_text) == bundle["chain_hash"], (
            "fixture chain file bytes changed on disk"
        )

    def test_v110_bundle_verifies(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["artifacts_checked"] == 1
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0

    def test_v110_tampered_artifact_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        artifact = tmp_path / "src" / "example2.py"
        data = bytearray(artifact.read_bytes())
        data[0] ^= 0xFF  # flip one byte
        artifact.write_bytes(bytes(data))
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert output["artifacts_tampered"] == 1

    def test_v110_tampered_chain_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        chain_file = tmp_path / ".forgeproof" / "chain-998.json"
        chain = json.loads(chain_file.read_text())
        chain[2]["data"]["choice"] = "history, rewritten"
        chain_file.write_text(json.dumps(chain, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("hash mismatch" in e.lower() for e in output["errors"])

    def test_v110_tampered_signature_fails(self, tmp_path, monkeypatch, capsys):
        """Exercises the Ed25519 failure branch specifically: the signature
        field is excluded from the root digest, so corrupting it leaves the
        digest intact — only real signature verification can catch it. A
        verify_signature that false-positives makes this test fail."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text())
        # Corrupt the base64 payload inside the SSHSIG armor
        lines = bundle["signature"].splitlines()
        middle = len(lines) // 2
        lines[middle] = lines[middle][::-1]
        bundle["signature"] = "\n".join(lines)
        rpack.write_text(json.dumps(bundle, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("signature verification FAILED" in e for e in output["errors"])

    # -- v1.2.0 additive coverage (strict mode must honor the forever
    #    contract: old bundles with all evidence present pass --strict) -----

    def test_v110_bundle_passes_strict(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        code = exc_info.value.code
        output = json.loads(capsys.readouterr().out)
        assert (0 if code is None else code) == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["strict"] is True
        assert output["complete"] is True

    def test_v110_strict_fails_when_artifact_removed(
            self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        [artifact] = bundle["artifacts"]
        (tmp_path / artifact["path"]).unlink()
        monkeypatch.chdir(tmp_path)
        # lenient stays green (forever contract untouched)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_missing"] == 1
        # strict goes red on the missing evidence
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        strict_code = exc_info.value.code
        strict_output = json.loads(capsys.readouterr().out)
        assert (0 if strict_code is None else strict_code) == 1
        assert strict_output["verified"] is False
        assert any(e.startswith("[strict] Artifact not found")
                   for e in strict_output["errors"])
        assert strict_output["complete"] is False


# ---------------------------------------------------------------------------
# v1.2.2 compatibility (forever contract — ROADMAP Principle 1)
# ---------------------------------------------------------------------------


class TestV122Compat:
    """The checked-in fixture bundle was generated by the unmodified v1.2.2
    engine — the last pre-attestation bundle format. Any `.rpack` ever signed
    must verify with every future version of the verifier — this test must
    never be weakened and the fixture must never be regenerated. If a change
    breaks it, the change is wrong.
    """

    # Same capability gate and verify driver as TestV101Compat — reused
    # verbatim so all forever contracts stay behaviourally identical.
    _require_sshkeygen = TestV101Compat._require_sshkeygen
    _verify = TestV101Compat._verify
    test_attestation_skipped_silent_and_format_names_bundle_version = (
        TestV101Compat
        .test_attestation_skipped_silent_and_format_names_bundle_version)

    def _deploy(self, tmp_path):
        """Lay the fixture out the way a real checkout looks: chain and bundle
        under .forgeproof/, artifact at its recorded relative path."""
        chain_dir = tmp_path / ".forgeproof"
        chain_dir.mkdir()
        shutil.copyfile(FIXTURE_V122 / "chain-997.json", chain_dir / "chain-997.json")
        shutil.copyfile(FIXTURE_V122 / "issue-997.rpack", chain_dir / "issue-997.rpack")
        src = tmp_path / "src"
        src.mkdir()
        shutil.copyfile(FIXTURE_V122 / "src" / "example3.py", src / "example3.py")
        return chain_dir / "issue-997.rpack"

    def test_fixture_files_present(self):
        assert (FIXTURE_V122 / "chain-997.json").exists()
        assert (FIXTURE_V122 / "issue-997.rpack").exists()
        assert (FIXTURE_V122 / "src" / "example3.py").exists()

    def test_fixture_is_byte_exact(self):
        """Guards against EOL conversion or accidental edits. Fixture files are
        stored LF-only (see .gitattributes): the artifact hash covers raw bytes,
        and chain_hash covers the text the engine sees via read_text() — with
        LF bytes on disk the two views are identical on every platform."""
        for rel in ("chain-997.json", "issue-997.rpack", "src/example3.py"):
            assert b"\r" not in (FIXTURE_V122 / rel).read_bytes(), (
                f"fixture file {rel} gained CR bytes (EOL conversion?)"
            )
        bundle = json.loads((FIXTURE_V122 / "issue-997.rpack").read_bytes())
        [artifact] = bundle["artifacts"]
        assert artifact["path"] == "src/example3.py"
        actual = fp.sha256_file(FIXTURE_V122 / "src" / "example3.py")
        assert actual == artifact["sha256"], (
            "fixture artifact bytes changed on disk"
        )
        chain_text = (FIXTURE_V122 / "chain-997.json").read_bytes().decode("utf-8")
        assert fp.sha256_hex(chain_text) == bundle["chain_hash"], (
            "fixture chain file bytes changed on disk"
        )

    def test_v122_bundle_verifies(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["artifacts_checked"] == 1
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0

    def test_v122_tampered_artifact_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        artifact = tmp_path / "src" / "example3.py"
        data = bytearray(artifact.read_bytes())
        data[0] ^= 0xFF  # flip one byte
        artifact.write_bytes(bytes(data))
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert output["artifacts_tampered"] == 1

    def test_v122_tampered_chain_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        chain_file = tmp_path / ".forgeproof" / "chain-997.json"
        chain = json.loads(chain_file.read_text())
        chain[2]["data"]["choice"] = "history, rewritten"
        chain_file.write_text(json.dumps(chain, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("hash mismatch" in e.lower() for e in output["errors"])

    def test_v122_tampered_signature_fails(self, tmp_path, monkeypatch, capsys):
        """Exercises the Ed25519 failure branch specifically: the signature
        field is excluded from the root digest, so corrupting it leaves the
        digest intact — only real signature verification can catch it. A
        verify_signature that false-positives makes this test fail."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text())
        # Corrupt the base64 payload inside the SSHSIG armor
        lines = bundle["signature"].splitlines()
        middle = len(lines) // 2
        lines[middle] = lines[middle][::-1]
        bundle["signature"] = "\n".join(lines)
        rpack.write_text(json.dumps(bundle, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("signature verification FAILED" in e for e in output["errors"])

    def test_v122_bundle_passes_strict(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        code = exc_info.value.code
        output = json.loads(capsys.readouterr().out)
        assert (0 if code is None else code) == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["strict"] is True
        assert output["complete"] is True

    def test_v122_strict_fails_when_artifact_removed(
            self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        [artifact] = bundle["artifacts"]
        (tmp_path / artifact["path"]).unlink()
        monkeypatch.chdir(tmp_path)
        # lenient stays green (forever contract untouched)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_missing"] == 1
        # strict goes red on the missing evidence
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        strict_code = exc_info.value.code
        strict_output = json.loads(capsys.readouterr().out)
        assert (0 if strict_code is None else strict_code) == 1
        assert strict_output["verified"] is False
        assert any(e.startswith("[strict] Artifact not found")
                   for e in strict_output["errors"])
        assert strict_output["complete"] is False


# ---------------------------------------------------------------------------
# v1.3.0 compatibility (forever contract — ROADMAP Principle 1)
# ---------------------------------------------------------------------------


class TestV130Compat:
    """The checked-in fixture bundle was generated by the unmodified v1.3.0
    engine — format 1.1.0, the first bundle format with an attestation. Any
    `.rpack` ever signed must verify with every future version of the
    verifier — this test must never be weakened and the fixture must never be
    regenerated. If a change breaks it, the change is wrong.
    """

    # Same capability gate and verify driver as TestV101Compat — reused
    # verbatim so all forever contracts stay behaviourally identical.
    _require_sshkeygen = TestV101Compat._require_sshkeygen
    _verify = TestV101Compat._verify

    def _deploy(self, tmp_path):
        """Lay the fixture out the way a real checkout looks: chain and bundle
        under .forgeproof/, artifact at its recorded relative path."""
        chain_dir = tmp_path / ".forgeproof"
        chain_dir.mkdir()
        shutil.copyfile(FIXTURE_V130 / "chain-996.json", chain_dir / "chain-996.json")
        shutil.copyfile(FIXTURE_V130 / "issue-996.rpack", chain_dir / "issue-996.rpack")
        src = tmp_path / "src"
        src.mkdir()
        shutil.copyfile(FIXTURE_V130 / "src" / "example_v130.py",
                        src / "example_v130.py")
        return chain_dir / "issue-996.rpack"

    def test_fixture_files_present(self):
        assert (FIXTURE_V130 / "chain-996.json").exists()
        assert (FIXTURE_V130 / "issue-996.rpack").exists()
        assert (FIXTURE_V130 / "src" / "example_v130.py").exists()

    def test_fixture_is_byte_exact(self):
        """Guards against EOL conversion or accidental edits. Fixture files are
        stored LF-only (see .gitattributes): the artifact hash covers raw bytes,
        and chain_hash covers the text the engine sees via read_text() — with
        LF bytes on disk the two views are identical on every platform."""
        for rel in ("chain-996.json", "issue-996.rpack", "src/example_v130.py"):
            assert b"\r" not in (FIXTURE_V130 / rel).read_bytes(), (
                f"fixture file {rel} gained CR bytes (EOL conversion?)"
            )
        bundle = json.loads((FIXTURE_V130 / "issue-996.rpack").read_bytes())
        [artifact] = bundle["artifacts"]
        assert artifact["path"] == "src/example_v130.py"
        actual = fp.sha256_file(FIXTURE_V130 / "src" / "example_v130.py")
        assert actual == artifact["sha256"], (
            "fixture artifact bytes changed on disk"
        )
        chain_text = (FIXTURE_V130 / "chain-996.json").read_bytes().decode("utf-8")
        assert fp.sha256_hex(chain_text) == bundle["chain_hash"], (
            "fixture chain file bytes changed on disk"
        )

    def test_v130_bundle_verifies(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["artifacts_checked"] == 1
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0

    def test_attestation_ok_silent_and_format_names_bundle_version(
            self, tmp_path, monkeypatch, capsys):
        """The first frozen fixture that carries an attestation: all three
        attestation checks ok (not skipped), zero errors, zero warnings — in
        lenient AND strict mode, and the format check's detail names the
        BUNDLE's version (1.1.0)."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        for strict in (False, True):
            args = MagicMock()
            args.rpack = str(rpack)
            args.strict = strict
            with pytest.raises(SystemExit) as exc_info:
                fp.cmd_verify(args)
            code = exc_info.value.code
            output = json.loads(capsys.readouterr().out)
            assert (0 if code is None else code) == 0
            assert output["errors"] == []
            assert output["warnings"] == []
            statuses = {c["name"]: c["status"] for c in output["checks"]}
            assert statuses["attestation"] == "ok"
            assert statuses["attestation_signature"] == "ok"
            assert statuses["attestation_subjects"] == "ok"
            fmt = [c for c in output["checks"] if c["name"] == "format"][0]
            assert fmt["status"] == "ok"
            assert "1.1.0" in fmt["detail"]

    def test_v130_tampered_artifact_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        artifact = tmp_path / "src" / "example_v130.py"
        data = bytearray(artifact.read_bytes())
        data[0] ^= 0xFF  # flip one byte
        artifact.write_bytes(bytes(data))
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert output["artifacts_tampered"] == 1

    def test_v130_tampered_chain_fails(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        chain_file = tmp_path / ".forgeproof" / "chain-996.json"
        chain = json.loads(chain_file.read_text())
        chain[2]["data"]["choice"] = "history, rewritten"
        chain_file.write_text(json.dumps(chain, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("hash mismatch" in e.lower() for e in output["errors"])

    def test_v130_tampered_signature_fails(self, tmp_path, monkeypatch, capsys):
        """Exercises the Ed25519 failure branch specifically: the signature
        field is excluded from the root digest, so corrupting it leaves the
        digest intact — only real signature verification can catch it. A
        verify_signature that false-positives makes this test fail."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text())
        # Corrupt the base64 payload inside the SSHSIG armor
        lines = bundle["signature"].splitlines()
        middle = len(lines) // 2
        lines[middle] = lines[middle][::-1]
        bundle["signature"] = "\n".join(lines)
        rpack.write_text(json.dumps(bundle, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        assert any("signature verification FAILED" in e for e in output["errors"])

    def test_v130_tampered_attestation_fails(self, tmp_path, monkeypatch, capsys):
        """The attestation is embedded BEFORE root_digest is computed, so one
        flipped byte inside it turns the root digest red."""
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text())
        env = bundle["attestation"]["dsseEnvelope"]
        payload = env["payload"]
        env["payload"] = ("B" if payload[0] == "A" else "A") + payload[1:]
        rpack.write_text(json.dumps(bundle, indent=2) + "\n")
        monkeypatch.chdir(tmp_path)
        code, output = self._verify(rpack, capsys)
        assert code == 1
        assert output["verified"] is False
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses["root_digest"] == "fail"

    def test_v130_bundle_passes_strict(self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        monkeypatch.chdir(tmp_path)
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        code = exc_info.value.code
        output = json.loads(capsys.readouterr().out)
        assert (0 if code is None else code) == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["strict"] is True
        assert output["complete"] is True

    def test_v130_strict_fails_when_artifact_removed(
            self, tmp_path, monkeypatch, capsys):
        self._require_sshkeygen()
        rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        [artifact] = bundle["artifacts"]
        (tmp_path / artifact["path"]).unlink()
        monkeypatch.chdir(tmp_path)
        # lenient stays green (forever contract untouched)
        code, output = self._verify(rpack, capsys)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_missing"] == 1
        # strict goes red on the missing evidence
        args = fp.build_parser().parse_args(
            ["verify", "--rpack", str(rpack), "--strict"])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        strict_code = exc_info.value.code
        strict_output = json.loads(capsys.readouterr().out)
        assert (0 if strict_code is None else strict_code) == 1
        assert strict_output["verified"] is False
        assert any(e.startswith("[strict] Artifact not found")
                   for e in strict_output["errors"])
        assert strict_output["complete"] is False


# ---------------------------------------------------------------------------
# v1.2.0 verify v2 (bundle-anchored paths, strict/complete, structured output)
# ---------------------------------------------------------------------------


def _deploy_v12_project(proj: Path, issue: str = "1") -> Path:
    """Deploy a minimal validly-signed bundle the way a real checkout looks:
    chain + bundle under proj/.forgeproof/, one artifact at its recorded
    relative path. Mirrors TestCmdVerify._build_minimal_bundle (copied, not
    shared — that class is frozen) but writes a real .forgeproof layout so
    anchoring and strictness can be exercised. Signs for real (v1.2.1 requires
    a valid signature to verify), so callers gate on ssh-keygen via the skip
    below."""
    _skip_without_sshkeygen()
    fdir = proj / ".forgeproof"
    fdir.mkdir(parents=True, exist_ok=True)
    src = proj / "src"
    src.mkdir(parents=True, exist_ok=True)
    artifact = src / "anchored.py"
    artifact.write_text("ANSWER = 42\n", encoding="utf-8")

    genesis = fp.build_block(
        index=0, action="genesis",
        data={"issue": int(issue), "title": "Anchor test",
              "requirements": ["REQ-1: X"]},
        prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
    )
    edit = fp.build_block(
        index=1, action="file-edit",
        data={"path": "src/anchored.py", "operation": "create",
              "sha256": fp.sha256_file(artifact)},
        prev_hash=genesis["hash"], key_path=None,
    )
    fin = fp.build_block(
        index=2, action="finalize",
        data={"commit_sha": "c" * 40, "chain_length": 3},
        prev_hash=edit["hash"], key_path=None,
    )
    chain_file = fdir / f"chain-{issue}.json"
    chain_file.write_text(json.dumps([genesis, edit, fin], indent=2) + "\n",
                          encoding="utf-8")

    bundle = {
        "version": fp.RPACK_VERSION,
        "format": fp.RPACK_FORMAT,
        "issue": {"number": int(issue), "title": "Anchor test", "url": ""},
        "requirements": [{"id": "REQ-1", "text": "X", "status": "covered",
                          "tests": ["t1"]}],
        "artifacts": [{"path": "src/anchored.py", "operation": "create",
                       "sha256": fp.sha256_file(artifact)}],
        "decisions": [{"context": "how to anchor", "choice": "bundle parent",
                       "rationale": "portable verification"}],
        "evaluation": {
            "status": "pass",
            "tests_passed": 1,
            "tests_failed": 0,
            "lint_errors": 0,
            "requirement_coverage": "100%",
            "uncovered_requirements": [],
            "failed_tests": [],
        },
        "chain_hash": fp.sha256_hex(chain_file.read_text(encoding="utf-8")),
    }
    _sign_bundle(bundle)
    rpack = fdir / f"issue-{issue}.rpack"
    rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    return rpack


def _run_verify(argv: list[str], capsys) -> tuple[int, str]:
    """Drive cmd_verify in-process through the real argparse surface,
    returning (exit code, raw stdout)."""
    args = fp.build_parser().parse_args(["verify", *argv])
    with pytest.raises(SystemExit) as exc_info:
        fp.cmd_verify(args)
    code = exc_info.value.code
    return (0 if code is None else code), capsys.readouterr().out


class TestVerifyRequiresSignature:
    """v1.2.1 security fix: a bundle without a present, canonical, valid
    signature (and a present public_key) must NOT verify. Before this, a
    missing/blank signature was only a warning, so an attacker could rewrite
    an artifact, re-record its hash, strip the signature, and recompute the
    (public, keyless) root_digest to get verified:true — a complete forgery.

    These are RED-path tests and deliberately need no ssh-keygen: the whole
    point is that an unsigned-but-digest-consistent bundle is rejected. A
    non-empty placeholder public_key string is used only to steer which branch
    is exercised; it is never cryptographically checked when no signature is
    present. Tamper payloads are inert marker strings — verify only hashes
    artifact bytes, never executes them."""

    DUMMY_PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITESTPLACEHOLDER test"

    def _consistent_bundle(self, tmp_chain_dir, *, artifact=None):
        """Build a bundle whose root_digest is internally consistent (the exact
        thing an attacker can forge with no key), leaving signature/public_key
        for the caller to set. Returns (rpack_path, bundle-dict) NOT yet written
        with sig/pubkey — caller finalizes and writes."""
        issue = "1"
        genesis = fp.build_block(
            index=0, action="genesis",
            data={"issue": 1, "title": "Test", "requirements": ["REQ-1: X"]},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        fp.save_chain(issue, [genesis])
        artifacts = []
        if artifact is not None:
            path, content = artifact
            fpath = tmp_chain_dir / path
            fpath.parent.mkdir(parents=True, exist_ok=True)
            fpath.write_text(content, encoding="utf-8")
            artifacts = [{"path": path, "operation": "create",
                          "sha256": fp.sha256_file(fpath)}]
        bundle = {
            "version": fp.RPACK_VERSION,
            "format": fp.RPACK_FORMAT,
            "issue": {"number": 1, "title": "Test", "url": ""},
            "requirements": [{"id": "REQ-1", "text": "X", "status": "covered",
                              "tests": ["t1"]}],
            "artifacts": artifacts,
            "decisions": [],
            "evaluation": {"status": "pass", "tests_passed": 1, "tests_failed": 0,
                           "lint_errors": 0, "requirement_coverage": "100%",
                           "uncovered_requirements": [], "failed_tests": []},
            "chain_hash": fp.sha256_hex(fp.chain_path(issue).read_text()),
        }
        return tmp_chain_dir / f"issue-{issue}.rpack", bundle

    def _seal_and_write(self, rpack_path, bundle):
        """Recompute root_digest over the bundle as it stands (public_key must
        already be set if present), exactly as the verifier will recompute it,
        then write. This is the attacker's keyless reseal."""
        digest_view = {k: v for k, v in bundle.items()
                       if k not in ("root_digest", "signature")}
        bundle["root_digest"] = fp.sha256_hex(fp.canonical_json(digest_view))
        rpack_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    def test_missing_signature_key_is_red(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._consistent_bundle(tmp_chain_dir)
        bundle["public_key"] = self.DUMMY_PUBKEY  # present, but no signature
        self._seal_and_write(rpack_path, bundle)  # no "signature" key at all
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert any("signature" in e.lower() for e in output["errors"])

    def test_blank_signature_is_red(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._consistent_bundle(tmp_chain_dir)
        bundle["public_key"] = self.DUMMY_PUBKEY
        self._seal_and_write(rpack_path, bundle)
        bundle["signature"] = ""
        rpack_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert any("signature" in e.lower() for e in output["errors"])

    def test_blank_public_key_is_red(self, tmp_chain_dir, capsys):
        # public_key stripped and resealed, a stale signature left in place so
        # the pubkey branch (not the missing-signature branch) is exercised.
        rpack_path, bundle = self._consistent_bundle(tmp_chain_dir)
        bundle["public_key"] = ""
        self._seal_and_write(rpack_path, bundle)
        bundle["signature"] = "-----BEGIN SSH SIGNATURE-----\nAAAA\n-----END SSH SIGNATURE-----"
        rpack_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert any("public key" in e.lower() or "public_key" in e.lower()
                   for e in output["errors"])

    def test_full_forge_is_red_even_lenient(self, tmp_chain_dir, capsys):
        # The exact attack: attacker-controlled artifact content, its hash
        # re-recorded so the artifact check passes, no signature, digest
        # resealed. Even in LENIENT mode (no --strict) this must be red — the
        # signature is the gate, unconditionally. Inert marker payload; verify
        # only SHA-256s the bytes, never runs them.
        rpack_path, bundle = self._consistent_bundle(
            tmp_chain_dir, artifact=("src/evil.py", "INJECTED_TAMPER_MARKER = 1\n"))
        bundle["public_key"] = self.DUMMY_PUBKEY
        self._seal_and_write(rpack_path, bundle)  # consistent digest, no signature
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert output["artifacts_checked"] == 1  # the forged artifact hashes clean...
        assert output["artifacts_tampered"] == 0  # ...digest is consistent; sig is the gate
        assert any("signature" in e.lower() for e in output["errors"])

    def test_forge_renders_verification_failed_not_tamper(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._consistent_bundle(tmp_chain_dir)
        bundle["public_key"] = self.DUMMY_PUBKEY
        self._seal_and_write(rpack_path, bundle)
        code, out = _run_verify(
            ["--rpack", str(rpack_path), "--format", "markdown"], capsys)
        assert code == 1
        assert "VERIFICATION FAILED" in out
        assert "TAMPER" not in out


class TestVerifyAnchoring:
    """Issue #8: verify resolves the chain file and artifacts against the
    bundle's location (anchor), not the caller's cwd — with a cwd fallback
    preserving every pre-v1.2.0 layout."""

    def test_verify_green_from_unrelated_cwd(self, tmp_path, monkeypatch, capsys):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert not any("Chain file not found" in w for w in output["warnings"])
        assert output["artifacts_checked"] == 1
        assert output["artifacts_missing"] == 0

    def test_explicit_project_root_wins(self, tmp_path, monkeypatch, capsys):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        bare = tmp_path / "bare"
        bare.mkdir()
        moved = bare / "issue-1.rpack"
        shutil.copyfile(rpack, moved)
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)
        code, out = _run_verify(
            ["--rpack", str(moved), "--project-root", str(proj)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_checked"] == 1
        assert not any("Chain file not found" in w for w in output["warnings"])
        assert output["anchor"] == str(proj)

    def test_lone_bundle_cwd_fallback_preserved(self, tmp_path, monkeypatch, capsys):
        """Today's behavior: a bundle copied to a bare directory, verified
        with cwd at the project, still finds chain and artifacts via cwd."""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        bare = tmp_path / "bare"
        bare.mkdir()
        moved = bare / "issue-1.rpack"
        shutil.copyfile(rpack, moved)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(moved)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert output["artifacts_checked"] == 1
        assert not any("Chain file not found" in w for w in output["warnings"])

    def test_anchor_field_reported(self, tmp_path, monkeypatch, capsys):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        monkeypatch.chdir(tmp_path)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0
        # bundle sits in proj/.forgeproof -> anchor is proj
        assert output["anchor"] == str(proj)


class TestVerifyStrict:
    """Issue #9: --strict turns missing evidence into errors; `complete`
    reports whether all evidence was present, in both modes."""

    def _deploy(self, tmp_path):
        proj = tmp_path / "proj"
        return proj, _deploy_v12_project(proj)

    def test_missing_artifact_lenient_warns(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / "src" / "anchored.py").unlink()
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert any("Artifact not found" in w for w in output["warnings"])
        assert output["artifacts_missing"] == 1
        assert output["complete"] is False
        assert output["strict"] is False

    def test_missing_artifact_strict_fails(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / "src" / "anchored.py").unlink()
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack), "--strict"], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert any(e.startswith("[strict] Artifact not found")
                   for e in output["errors"])
        assert output["artifacts_missing"] == 1
        assert output["complete"] is False
        assert output["strict"] is True

    def test_missing_chain_lenient_warns(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / ".forgeproof" / "chain-1.json").unlink()
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert any("Chain file not found" in w for w in output["warnings"])
        assert output["complete"] is False

    def test_missing_chain_strict_fails(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / ".forgeproof" / "chain-1.json").unlink()
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack), "--strict"], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert any(e.startswith("[strict] Chain file not found")
                   for e in output["errors"])
        assert output["complete"] is False

    def test_fully_present_strict_green(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack), "--strict"], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert output["errors"] == []
        assert output["complete"] is True
        assert output["strict"] is True


class TestVerifyContract:
    """The seven legacy verify JSON keys are a frozen contract consumed by the
    verify skill, CI, and the future GitHub Action. Snapshot their VALUES for
    a green and a tampered bundle so any drift is a loud failure."""

    LEGACY_KEYS = ["verified", "evaluation_status", "errors", "warnings",
                   "artifacts_checked", "artifacts_missing",
                   "artifacts_tampered"]

    def _build_minimal_bundle(self, tmp_chain_dir, issue="1"):
        """Copied from TestCmdVerify._build_minimal_bundle (frozen class), now
        validly signed (v1.2.1 requires a signature to verify). Gates on
        ssh-keygen via the skip below."""
        _skip_without_sshkeygen()
        genesis = fp.build_block(
            index=0, action="genesis",
            data={"issue": 1, "title": "Test", "requirements": ["REQ-1: X"]},
            prev_hash=fp.GENESIS_PREV_HASH, key_path=None,
        )
        fp.save_chain(issue, [genesis])

        bundle = {
            "version": fp.RPACK_VERSION,
            "format": fp.RPACK_FORMAT,
            "issue": {"number": 1, "title": "Test", "url": ""},
            "requirements": [{"id": "REQ-1", "text": "X", "status": "covered", "tests": ["t1"]}],
            "artifacts": [],
            "decisions": [],
            "evaluation": {
                "status": "pass",
                "tests_passed": 1,
                "tests_failed": 0,
                "lint_errors": 0,
                "requirement_coverage": "100%",
                "uncovered_requirements": [],
                "failed_tests": [],
            },
            "chain_hash": fp.sha256_hex(fp.chain_path(issue).read_text()),
        }
        _sign_bundle(bundle)

        rpack_path = tmp_chain_dir / f"issue-{issue}.rpack"
        rpack_path.write_text(json.dumps(bundle, indent=2))
        return rpack_path, bundle

    def test_green_bundle_legacy_values_snapshot(self, tmp_chain_dir, capsys):
        rpack_path, _ = self._build_minimal_bundle(tmp_chain_dir)
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["verified"] is True
        assert output["evaluation_status"] == "pass"
        assert output["errors"] == []
        assert output["warnings"] == []  # v1.2.1: a valid signature emits no warning
        assert output["artifacts_checked"] == 0
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0
        # legacy keys come first, in their pre-v1.2.0 order
        assert list(output)[:7] == self.LEGACY_KEYS

    def test_tampered_bundle_legacy_values_snapshot(self, tmp_chain_dir, capsys):
        rpack_path, bundle = self._build_minimal_bundle(tmp_chain_dir)
        bundle["evaluation"]["tests_passed"] = 999
        rpack_path.write_text(json.dumps(bundle, indent=2))
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 1
        assert output["verified"] is False
        assert output["evaluation_status"] == "pass"  # sealed claim, key intact
        # root_digest mismatch fires; the signature (over the unchanged stored
        # digest) still validates, so it stays the single error.
        assert len(output["errors"]) == 1
        assert output["errors"][0].startswith("Root digest mismatch: computed ")
        assert output["warnings"] == []
        assert output["artifacts_checked"] == 0
        assert output["artifacts_missing"] == 0
        assert output["artifacts_tampered"] == 0
        assert list(output)[:7] == self.LEGACY_KEYS

    def test_new_keys_shape(self, tmp_chain_dir, capsys):
        rpack_path, _ = self._build_minimal_bundle(tmp_chain_dir)
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert isinstance(output["anchor"], str)
        assert output["strict"] is False
        assert output["complete"] is True
        assert [c["name"] for c in output["checks"]] == [
            "format", "root_digest", "signature", "chain_hash",
            "chain_linkage", "artifacts", "coverage",
            "attestation", "attestation_signature", "attestation_subjects"]
        for c in output["checks"]:
            assert c["status"] in ("ok", "fail", "warn", "skipped")
            assert isinstance(c["detail"], str)
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses["format"] == "ok"
        assert statuses["root_digest"] == "ok"
        assert statuses["signature"] == "ok"  # v1.2.1: minimal bundle is now signed
        assert statuses["chain_hash"] == "ok"
        assert statuses["chain_linkage"] == "ok"
        assert statuses["artifacts"] == "ok"
        assert statuses["coverage"] == "ok"
        # v1.3: absent attestation is SILENT — skipped, no errors, no warnings.
        assert statuses["attestation"] == "skipped"
        assert statuses["attestation_signature"] == "skipped"
        assert statuses["attestation_subjects"] == "skipped"
        assert output["warnings"] == []
        # New result keys stay strictly after the frozen seven + v1.2.0 set.
        assert list(output)[7:] == ["anchor", "strict", "complete", "checks",
                                    "bundle", "attestation"]
        assert output["attestation"] == {
            "present": False, "predicate_type": None, "subject_count": None,
            "key_id": None, "builder": None, "approvals": []}
        b = output["bundle"]
        assert set(b) == {"issue", "title", "root_digest", "public_key",
                          "chain_length", "first_timestamp", "last_timestamp",
                          "commit_sha", "evaluation_status"}
        assert b["issue"] == 1
        assert b["title"] == "Test"
        assert b["chain_length"] == 1
        assert isinstance(b["first_timestamp"], str)
        assert b["first_timestamp"] == b["last_timestamp"]
        assert b["commit_sha"] is None  # minimal chain has no finalize block
        assert b["evaluation_status"] == "pass"

    def test_checks_skipped_without_chain(self, tmp_chain_dir, capsys):
        rpack_path, _ = self._build_minimal_bundle(tmp_chain_dir)
        fp.chain_path("1").unlink()
        code, out = _run_verify(["--rpack", str(rpack_path)], capsys)
        output = json.loads(out)
        assert code == 0
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses["chain_hash"] == "warn"
        assert statuses["chain_linkage"] == "skipped"
        b = output["bundle"]
        assert b["chain_length"] is None
        assert b["first_timestamp"] is None
        assert b["last_timestamp"] is None
        assert b["commit_sha"] is None


class TestVerifyMarkdown:
    """--format markdown renders the same result dict as an audit report:
    identical exit codes to JSON mode, human-readable verdict on stdout."""

    def _deploy(self, tmp_path):
        proj = tmp_path / "proj"
        return proj, _deploy_v12_project(proj)

    def test_green_renders_verified_headline(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        monkeypatch.chdir(proj)
        json_code, _ = _run_verify(["--rpack", str(rpack)], capsys)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 0
        assert code == json_code
        assert "## ✅ VERIFIED" in out
        assert "TAMPER" not in out
        assert "incomplete" not in out.splitlines()[0]
        # the sealed-claims disclaimer must be present verbatim
        assert "claims recorded at signing time" in out
        # markdown, not JSON
        assert not out.lstrip().startswith("{")

    def test_green_report_sections(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        monkeypatch.chdir(proj)
        _, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert "### Checks" in out
        assert "### Provenance timeline" in out
        assert "### Artifacts" in out
        assert "src/anchored.py" in out
        assert "### Decisions" in out
        assert "### Evaluation (recorded claims)" in out
        assert "Strict mode: off" in out

    def test_tampered_renders_tamper_headline(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / "src" / "anchored.py").write_text("ANSWER = 43\n",
                                                  encoding="utf-8")
        monkeypatch.chdir(proj)
        json_code, _ = _run_verify(["--rpack", str(rpack)], capsys)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 1
        assert code == json_code
        assert "## ❌ TAMPER DETECTED" in out
        assert not out.lstrip().startswith("{")

    def test_strict_incomplete_renders_warning_with_failed_note(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / "src" / "anchored.py").unlink()
        monkeypatch.chdir(proj)
        json_code, _ = _run_verify(["--rpack", str(rpack), "--strict"], capsys)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--strict", "--format", "markdown"], capsys)
        assert code == 1
        assert code == json_code
        # missing evidence is not tampering: the wording must not cry wolf
        assert "## ⚠️ VERIFIED (incomplete — evidence missing)" in out
        assert "TAMPER" not in out
        assert "FAILED" in out
        assert not out.lstrip().startswith("{")

    def test_lenient_incomplete_renders_warning_headline(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._deploy(tmp_path)
        (proj / "src" / "anchored.py").unlink()
        monkeypatch.chdir(proj)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 0
        assert "## ⚠️ VERIFIED (incomplete — evidence missing)" in out
        assert "FAILED" not in out

    @staticmethod
    def _reseal(rpack, bundle):
        """Re-sign a mutated bundle so only the mutation under test is visible
        to the verifier. v1.2.1 requires a valid signature, so this signs for
        real with the shared test key rather than blanking the signature.
        Callers reach here via _deploy (→ _skip_without_sshkeygen), so
        ssh-keygen is available."""
        _sign_bundle(bundle)
        rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

    def test_bundle_controlled_markdown_is_neutralized(
            self, tmp_path, monkeypatch, capsys):
        """The report is posted as a PR comment / job summary where bundle
        content is attacker-controlled (fork PRs): links, images, emphasis,
        code spans and HTML smuggled into the issue title, artifact paths or
        decision fields must come out inert."""
        proj, rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        nasty = "`backticks` [link](https://evil.example) **bold** <img>"
        bundle["issue"]["title"] = nasty
        bundle["artifacts"][0]["path"] = f"src/{nasty}.py"
        bundle["decisions"][0]["context"] = nasty
        bundle["decisions"][0]["choice"] = nasty
        bundle["decisions"][0]["rationale"] = nasty
        self._reseal(rpack, bundle)
        monkeypatch.chdir(proj)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 0
        # no active markdown from bundle-controlled strings survives
        assert "[link](" not in out
        assert "**bold**" not in out
        assert "<img>" not in out
        assert "`backticks`" not in out
        # the payload is still present, backslash-escaped and readable
        assert "\\[link\\](" in out
        # verdict and report structure are intact (artifact path was changed
        # to the nasty name, so the recorded file is now "missing")
        assert "## ⚠️ VERIFIED (incomplete — evidence missing)" in out
        assert "### Checks" in out
        assert "### Artifacts" in out
        assert "### Decisions" in out
        assert "| format | ok |" in out

    def test_wrong_format_renders_failed_not_tamper(
            self, tmp_path, monkeypatch, capsys):
        """An unrecognized format is 'cannot verify', not tamper evidence:
        the bundle was never valid, so the report must not cry tamper."""
        proj, rpack = self._deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        bundle["format"] = "not-forgeproof"
        self._reseal(rpack, bundle)
        monkeypatch.chdir(proj)
        json_code, _ = _run_verify(["--rpack", str(rpack)], capsys)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 1
        assert code == json_code
        assert "## ❌ VERIFICATION FAILED" in out
        assert "TAMPER" not in out


# ---------------------------------------------------------------------------
# v1.2.0 record guards (#6, #7)
# ---------------------------------------------------------------------------


class TestRecordGuards:
    """Record-input guards: negative counts and malformed --covers specs die
    with actionable messages (#6); a finalized chain refuses further records
    without mutating the chain file (#7)."""

    def _record(self, *argv):
        with patch.object(fp, "get_key_path", return_value=None), patch("sys.stdout"):
            fp.cmd_record(fp.build_parser().parse_args(["record", *argv]))

    def test_negative_passed_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "-5", "--failed", "0")
        err = capsys.readouterr().err
        assert "--passed" in err
        assert "negative" in err

    def test_negative_passed_with_real_failures_dies(
            self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "-1", "--failed", "3")
        assert "--passed" in capsys.readouterr().err

    def test_negative_failed_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "3", "--failed", "-2")
        assert "--failed" in capsys.readouterr().err

    def test_negative_lint_errors_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "lint-result",
                         "--tool", "ruff", "--errors", "-1", "--warnings", "0")
        err = capsys.readouterr().err
        assert "--errors" in err
        assert "negative" in err

    def test_covers_empty_test_list_dies(self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "1", "--failed", "0",
                         "--covers", "REQ-2=")
        err = capsys.readouterr().err
        assert "--covers" in err
        assert "must not contain '='" in err

    def test_covers_whitespace_test_list_dies(
            self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "1", "--failed", "0",
                         "--covers", "REQ-2=  , ,")
        assert "--covers" in capsys.readouterr().err

    def test_covers_empty_requirement_id_dies(
            self, sample_chain, tmp_chain_dir, capsys):
        issue, _ = sample_chain
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "1", "--failed", "0",
                         "--covers", "=name")
        err = capsys.readouterr().err
        assert "--covers" in err
        assert "must not contain '='" in err

    def test_guard_rejection_leaves_chain_unmodified(
            self, sample_chain, tmp_chain_dir):
        issue, _ = sample_chain
        chain_file = tmp_chain_dir / f"chain-{issue}.json"
        bytes_before = chain_file.read_bytes()
        with pytest.raises(SystemExit):
            self._record("--issue", issue, "--action", "test-result",
                         "--suite", "pytest", "--passed", "-5", "--failed", "0")
        assert chain_file.read_bytes() == bytes_before

    def test_record_after_finalize_dies_chain_untouched(
            self, tmp_chain_dir, tmp_path, monkeypatch, capsys):
        """#7: init -> record -> finalize -> record again must die loudly and
        must not mutate the finalized chain file."""
        issue = "77"
        monkeypatch.chdir(tmp_path)
        priv = tmp_path / "key"
        pub = tmp_path / "key.pub"
        priv.write_text("fake_private")
        pub.write_text("ssh-ed25519 AAAA fake")
        (tmp_path / "art.py").write_text("a = 1\n")
        with patch.object(fp, "generate_ephemeral_keypair", return_value=(priv, pub)), \
             patch.object(fp, "sign_ed25519", return_value="sig"), patch("sys.stdout"):
            fp.cmd_init(fp.build_parser().parse_args(
                ["init", "--issue", issue, "--title", "guard", "--force"]))
        with patch.object(fp, "get_key_path", return_value=priv), \
             patch.object(fp, "sign_ed25519", return_value="sig"), patch("sys.stdout"):
            fp.cmd_record(fp.build_parser().parse_args(
                ["record", "--issue", issue, "--action", "file-edit",
                 "--path", "art.py", "--operation", "create"]))
        with patch.object(fp, "get_key_path", return_value=priv), \
             patch.object(fp, "sign_ed25519", return_value="sig"), \
             patch.object(fp, "delete_private_key"), \
             patch.object(fp.shutil, "which", return_value=None), \
             patch.object(fp, "load_attestation_signer",
                          return_value=fp.EphemeralEd25519Signer(bytes(32))), \
             patch("sys.stdout"):
            fp.cmd_finalize(fp.build_parser().parse_args(
                ["finalize", "--issue", issue, "--commit", "0" * 40]))
        chain_file = tmp_chain_dir / f"chain-{issue}.json"
        bytes_before = chain_file.read_bytes()
        with pytest.raises(SystemExit):
            with patch.object(fp, "get_key_path", return_value=priv), \
                 patch.object(fp, "sign_ed25519", return_value="sig"), \
                 patch("sys.stdout"):
                fp.cmd_record(fp.build_parser().parse_args(
                    ["record", "--issue", issue, "--action", "decision",
                     "--context", "c", "--choice", "x", "--rationale", "r"]))
        assert "already finalized" in capsys.readouterr().err
        assert chain_file.read_bytes() == bytes_before


# ---------------------------------------------------------------------------
# v1.2.0 detect robustness (#5-partial)
# ---------------------------------------------------------------------------


class TestDetectBrokenVenv:
    """A broken venv interpreter (0-byte python executable) must degrade to
    runtime_available: false — `detect` must ALWAYS emit valid JSON, never an
    OSError traceback. Subprocess pattern: the guarantee is process-level
    (exit code + clean stderr)."""

    def test_detect_survives_zero_byte_venv_python(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "broken"\n')
        win_py = tmp_path / ".venv" / "Scripts" / "python.exe"
        posix_py = tmp_path / ".venv" / "bin" / "python"
        for stub in (win_py, posix_py):
            stub.parent.mkdir(parents=True, exist_ok=True)
            stub.write_bytes(b"")
        os.chmod(posix_py, 0o755)  # executable-but-empty on POSIX (ENOEXEC)
        result = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "detect"],
            cwd=tmp_path, capture_output=True, text=True, timeout=60)
        assert "Traceback (most recent call last)" not in result.stderr, (
            f"detect raised on a broken venv interpreter:\n{result.stderr}")
        assert result.returncode == 0, result.stderr
        out = json.loads(result.stdout)
        assert out["detected"] is True
        py = next(l for l in out["languages"] if l["language"] == "python")
        assert py["runtime_available"] is False


# ---------------------------------------------------------------------------
# Integration test (requires ssh-keygen)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestEndToEnd:
    """Full pipeline: init → record → finalize → verify → tamper → verify fails.

    Requires ssh-keygen on PATH. Skip with: pytest -m 'not integration'
    """

    def test_full_pipeline(self, tmp_chain_dir, tmp_path, capsys, monkeypatch):
        if not shutil.which("ssh-keygen"):
            pytest.skip("ssh-keygen not available")

        issue = "42"
        monkeypatch.chdir(tmp_path)  # artifacts are recorded repo-relative

        # Create a source file to reference as an artifact
        src = tmp_path / "src"
        src.mkdir()
        test_file = src / "hello.py"
        test_file.write_text("print('hello')")
        file_hash = fp.sha256_file(test_file)

        # 1. Init
        fp.cmd_init(fp.build_parser().parse_args([
            "init", "--issue", issue, "--force",
            "--title", "Integration test",
            "--requirement", "REQ-1: Print hello",
        ]))
        capsys.readouterr()  # clear output

        def record(*argv):
            fp.cmd_record(fp.build_parser().parse_args(
                ["record", "--issue", issue, *argv]))
            capsys.readouterr()

        # 2. Record branch-create
        record("--action", "branch-create",
               "--branch", "forgeproof/42", "--base", "main", "--base-sha", "abc")

        # 3. Record file-edit (engine hashes the file natively)
        record("--action", "file-edit",
               "--path", "src/hello.py", "--operation", "create")

        # 4. Record test-result
        record("--action", "test-result", "--suite", "pytest",
               "--passed", "1", "--failed", "0", "--covers", "REQ-1=test_hello")

        # 5. Record lint-result
        record("--action", "lint-result", "--tool", "ruff",
               "--errors", "0", "--warnings", "0")

        # 6. Finalize
        fp.cmd_finalize(fp.build_parser().parse_args(
            ["finalize", "--issue", issue, "--commit", "abc123def456"]))
        capsys.readouterr()

        rpack_path = tmp_chain_dir / f"issue-{issue}.rpack"
        assert rpack_path.exists()

        bundle = json.loads(rpack_path.read_text())
        assert bundle["evaluation"]["status"] == "pass"
        assert bundle["root_digest"]
        assert bundle["signature"]
        assert bundle["artifacts"][0]["sha256"] == file_hash

        # 7. Verify — should pass
        ver_args = MagicMock()
        ver_args.rpack = str(rpack_path)
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(ver_args)
        assert exc_info.value.code == 0

        capsys.readouterr()

        # 8. Tamper with an artifact and re-verify — should fail
        test_file.write_text("print('TAMPERED')")

        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(ver_args)
        assert exc_info.value.code == 1

        output = json.loads(capsys.readouterr().out)
        assert output["verified"] is False
        assert output["artifacts_tampered"] == 1


# Need shutil for the integration test
import shutil


# ---------------------------------------------------------------------------
# v1.3.0 Phase 1 — raw Ed25519 (RFC 8032), OpenSSH seed extraction, DSSE and
# Sigstore-bundle encoding primitives. Pure functions; nothing lifecycle-wired.
# ---------------------------------------------------------------------------

import base64  # noqa: E402
import time  # noqa: E402

# RFC 8032 section 7.1 test vectors (TEST 1, 2, 3). The RFC's "SECRET KEY" is
# the 32-byte seed, so each drops straight into the engine's seed-based API.
RFC8032_VECTORS = [
    (
        "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
        "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a",
        "",
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b",
    ),
    (
        "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
        "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c",
        "72",
        "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da"
        "085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00",
    ),
    (
        "c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
        "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025",
        "af82",
        "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
        "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a",
    ),
]

# Group order L, restated independently of the engine (RFC 8032 section 5.1).
ED25519_L_INDEPENDENT = 2**252 + 27742317777372353535851937790883648493
ED25519_P_INDEPENDENT = 2**255 - 19

TEST1_SEED = bytes.fromhex(RFC8032_VECTORS[0][0])
TEST1_PUB = bytes.fromhex(RFC8032_VECTORS[0][1])
TEST1_SIG = bytes.fromhex(RFC8032_VECTORS[0][3])
TEST2_PUB = bytes.fromhex(RFC8032_VECTORS[1][1])


class TestEd25519Primitive:
    """RFC 8032 known-answer vectors plus fixed hostile-encoding vectors."""

    def test_rfc8032_known_answers(self):
        for seed_hex, pub_hex, msg_hex, sig_hex in RFC8032_VECTORS:
            seed = bytes.fromhex(seed_hex)
            msg = bytes.fromhex(msg_hex)
            assert fp.ed25519_public_from_seed(seed).hex() == pub_hex
            assert fp.ed25519_sign(seed, msg).hex() == sig_hex
            assert fp.ed25519_verify(
                bytes.fromhex(pub_hex), msg, bytes.fromhex(sig_hex)
            )

    def test_signing_is_deterministic(self):
        a = fp.ed25519_sign(TEST1_SEED, b"determinism probe")
        b = fp.ed25519_sign(TEST1_SEED, b"determinism probe")
        assert a == b

    def test_verify_rejects_wrong_message(self):
        assert not fp.ed25519_verify(TEST1_PUB, b"x", TEST1_SIG)

    def test_verify_rejects_flipped_signature(self):
        bad = bytearray(TEST1_SIG)
        bad[0] ^= 0x01
        assert not fp.ed25519_verify(TEST1_PUB, b"", bytes(bad))

    def test_verify_rejects_wrong_key(self):
        assert not fp.ed25519_verify(TEST2_PUB, b"", TEST1_SIG)

    def test_malleability_s_plus_l_rejected(self):
        # The exact malleability class this repo patched twice at the SSHSIG
        # tier: s' = s + L verifies under a naive verifier. Must be rejected.
        r_part = TEST1_SIG[:32]
        s = int.from_bytes(TEST1_SIG[32:], "little")
        s_mall = s + ED25519_L_INDEPENDENT
        mall = r_part + s_mall.to_bytes(32, "little")
        assert fp.ed25519_verify(TEST1_PUB, b"", TEST1_SIG)  # sanity
        assert not fp.ed25519_verify(TEST1_PUB, b"", mall)

    def test_truncated_signature_rejected(self):
        assert not fp.ed25519_verify(TEST1_PUB, b"", TEST1_SIG[:63])
        assert not fp.ed25519_verify(TEST1_PUB, b"", b"")
        assert not fp.ed25519_verify(TEST1_PUB, b"", TEST1_SIG + b"\x00")

    def test_wrong_length_public_key_rejected(self):
        assert not fp.ed25519_verify(TEST1_PUB[:31], b"", TEST1_SIG)
        assert not fp.ed25519_verify(TEST1_PUB + b"\x00", b"", TEST1_SIG)
        assert not fp.ed25519_verify(b"", b"", TEST1_SIG)

    def test_noncanonical_y_ge_p_rejected(self):
        # y = p encoded little-endian: numerically 0 mod p but a non-canonical
        # encoding. Rejected as the public key AND as the signature's R point.
        bad_point = ED25519_P_INDEPENDENT.to_bytes(32, "little")
        assert not fp.ed25519_verify(bad_point, b"", TEST1_SIG)
        bad_sig = bad_point + TEST1_SIG[32:]
        assert not fp.ed25519_verify(TEST1_PUB, b"", bad_sig)

    def test_nonsquare_x_rejected(self):
        # y = 2: (y^2-1)/(d*y^2+1) is a quadratic non-residue mod p, so no x
        # exists — decoding must fail (computed independently of the engine).
        bad_point = (2).to_bytes(32, "little")
        assert not fp.ed25519_verify(bad_point, b"", TEST1_SIG)
        bad_sig = bad_point + TEST1_SIG[32:]
        assert not fp.ed25519_verify(TEST1_PUB, b"", bad_sig)

    def test_invalid_sign_bit_x0_rejected(self):
        # y = 1 decodes to x = 0; RFC 8032 5.1.3: "if x = 0 and x_0 = 1,
        # decoding fails". Rejected as public key and as R.
        bad_point = (1 | (1 << 255)).to_bytes(32, "little")
        assert not fp.ed25519_verify(bad_point, b"", TEST1_SIG)
        bad_sig = bad_point + TEST1_SIG[32:]
        assert not fp.ed25519_verify(TEST1_PUB, b"", bad_sig)

    def test_public_from_seed_rejects_bad_length(self):
        with pytest.raises(ValueError):
            fp.ed25519_public_from_seed(b"\x00" * 31)

    def test_signing_timing_floor(self):
        start = time.perf_counter()
        fp.ed25519_sign(TEST1_SEED, b"x" * 100_000)
        assert time.perf_counter() - start < 1.0


# ---------------------------------------------------------------------------
# Hand-built openssh-key-v1 containers, written from the format spec
# independently of the engine parser (the round-trip doubles as a format
# cross-check). Layout: magic, cipher, kdf, kdfoptions, nkeys, public blob(s),
# then the private section (check-int x2, keytype, pub, priv=seed||pub,
# comment, 1,2,3... padding to the 8-byte "none"-cipher block size).
# ---------------------------------------------------------------------------


def _ssh_str(b: bytes) -> bytes:
    return len(b).to_bytes(4, "big") + b


def _openssh_private_key_text(
    seed: bytes,
    pub: bytes,
    cipher: bytes = b"none",
    kdf: bytes = b"none",
    keytype: bytes = b"ssh-ed25519",
    checkints_match: bool = True,
    truncate_at: "int | None" = None,
) -> str:
    check = b"\x12\x34\x56\x78"
    check2 = check if checkints_match else b"\x87\x65\x43\x21"
    private_section = (
        check
        + check2
        + _ssh_str(keytype)
        + _ssh_str(pub)
        + _ssh_str(seed + pub)
        + _ssh_str(b"forgeproof-test@example")
    )
    pad = 1
    private_section = bytearray(private_section)
    while len(private_section) % 8:
        private_section.append(pad)
        pad += 1
    blob = (
        b"openssh-key-v1\x00"
        + _ssh_str(cipher)
        + _ssh_str(kdf)
        + _ssh_str(b"")
        + (1).to_bytes(4, "big")
        + _ssh_str(_ssh_str(keytype) + _ssh_str(pub))
        + _ssh_str(bytes(private_section))
    )
    if truncate_at is not None:
        blob = blob[:truncate_at]
    b64 = base64.b64encode(blob).decode()
    lines = [b64[i:i + 70] for i in range(0, len(b64), 70)]
    return (
        "-----BEGIN OPENSSH PRIVATE KEY-----\n"
        + "\n".join(lines)
        + "\n-----END OPENSSH PRIVATE KEY-----\n"
    )


def _ssh_pub_line(pub: bytes, keytype: bytes = b"ssh-ed25519",
                  comment: str = "User@PC with spaces") -> str:
    blob = _ssh_str(keytype) + _ssh_str(pub)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} {comment}"


class TestOpenSSHKeyParse:
    """openssh_ed25519_seed + ssh_ed25519_pubkey_bytes: happy path against
    hand-built containers and a real ssh-keygen key; every structural surprise
    dies cleanly (no traceback)."""

    def _write(self, tmp_path, text):
        p = tmp_path / "key"
        p.write_text(text, encoding="utf-8", newline="\n")
        return p

    def test_parses_handbuilt_container(self, tmp_path):
        p = self._write(
            tmp_path, _openssh_private_key_text(TEST1_SEED, TEST1_PUB))
        assert fp.openssh_ed25519_seed(p) == TEST1_SEED

    def test_real_sshkeygen_roundtrip(self):
        _skip_without_sshkeygen()
        priv, pub = fp.generate_ephemeral_keypair("katparse")
        try:
            seed = fp.openssh_ed25519_seed(priv)
            derived = fp.ed25519_public_from_seed(seed)
            blob = fp.ssh_ed25519_pubkey_bytes(pub.read_text().strip())
            assert derived == blob
            sig = fp.ed25519_sign(seed, b"cross-check")
            assert fp.ed25519_verify(blob, b"cross-check", sig)
        finally:
            fp.delete_private_key(priv)

    def _assert_dies(self, path, capsys, fragment=""):
        with pytest.raises(SystemExit):
            fp.openssh_ed25519_seed(path)
        err = capsys.readouterr().err
        assert "forgeproof: error:" in err
        assert "Traceback" not in err
        if fragment:
            assert fragment in err

    def test_missing_file_dies(self, tmp_path, capsys):
        self._assert_dies(tmp_path / "absent", capsys)

    def test_garbage_file_dies(self, tmp_path, capsys):
        self._assert_dies(self._write(tmp_path, "not a key\n"), capsys)

    def test_truncated_container_dies(self, tmp_path, capsys):
        text = _openssh_private_key_text(TEST1_SEED, TEST1_PUB, truncate_at=40)
        self._assert_dies(self._write(tmp_path, text), capsys)

    def test_encrypted_key_dies(self, tmp_path, capsys):
        text = _openssh_private_key_text(
            TEST1_SEED, TEST1_PUB, cipher=b"aes256-ctr", kdf=b"bcrypt")
        self._assert_dies(self._write(tmp_path, text), capsys, "encrypted")

    def test_non_ed25519_key_dies(self, tmp_path, capsys):
        text = _openssh_private_key_text(
            TEST1_SEED, TEST1_PUB, keytype=b"ssh-rsa")
        self._assert_dies(self._write(tmp_path, text), capsys)

    def test_checkint_mismatch_dies(self, tmp_path, capsys):
        text = _openssh_private_key_text(
            TEST1_SEED, TEST1_PUB, checkints_match=False)
        self._assert_dies(self._write(tmp_path, text), capsys)

    def test_derived_pub_mismatch_dies(self, tmp_path, capsys):
        # Internally consistent container whose embedded public key is NOT the
        # one derived from the seed — the parse-bug tripwire must die loudly
        # rather than sign with the wrong key.
        text = _openssh_private_key_text(TEST1_SEED, TEST2_PUB)
        self._assert_dies(self._write(tmp_path, text), capsys)

    def test_pub_line_parses_with_spacey_comment(self):
        line = _ssh_pub_line(TEST1_PUB)
        assert fp.ssh_ed25519_pubkey_bytes(line) == TEST1_PUB

    def test_pub_line_rejects_non_ed25519(self):
        line = _ssh_pub_line(TEST1_PUB).replace(
            "ssh-ed25519 ", "ssh-rsa ", 1)
        with pytest.raises(ValueError):
            fp.ssh_ed25519_pubkey_bytes(line)

    def test_pub_line_rejects_bad_base64(self):
        with pytest.raises(ValueError):
            fp.ssh_ed25519_pubkey_bytes("ssh-ed25519 !!notbase64!! c")

    def test_pub_line_rejects_wrong_blob_header(self):
        blob = _ssh_str(b"ssh-rsa") + _ssh_str(TEST1_PUB)
        line = f"ssh-ed25519 {base64.b64encode(blob).decode()} c"
        with pytest.raises(ValueError):
            fp.ssh_ed25519_pubkey_bytes(line)

    def test_pub_line_rejects_wrong_key_length(self):
        blob = _ssh_str(b"ssh-ed25519") + _ssh_str(TEST1_PUB[:31])
        line = f"ssh-ed25519 {base64.b64encode(blob).decode()} c"
        with pytest.raises(ValueError):
            fp.ssh_ed25519_pubkey_bytes(line)

    def test_pub_line_rejects_empty(self):
        with pytest.raises(ValueError):
            fp.ssh_ed25519_pubkey_bytes("")


class TestDSSEEncoding:
    """PAE, SPKI PEM, envelope + Sigstore bundle builders, and the signer seam.
    Wrapper layout is the amendment-v2 contract: keyid-free signature, empty
    publicKey identifier."""

    def test_pae_known_answer(self):
        # Example from the DSSE protocol spec.
        assert fp.dsse_pae("http://example.com/HelloWorld", b"hello world") == (
            b"DSSEv1 29 http://example.com/HelloWorld 11 hello world"
        )

    def test_pae_empty_payload(self):
        assert fp.dsse_pae("t", b"") == b"DSSEv1 1 t 0 "

    def test_spki_pem_golden(self):
        pem = fp.ed25519_spki_pem(TEST1_PUB)
        assert pem == (
            "-----BEGIN PUBLIC KEY-----\n"
            "MCowBQYDK2VwAyEA11qYAYKxCrfVS/7TyWQHOg7hcvPapiMlrwIaaPcHURo=\n"
            "-----END PUBLIC KEY-----\n"
        )

    def test_spki_pem_body_prefix_invariant(self):
        # Every Ed25519 SPKI body starts with the DER prefix's base64 form.
        body = fp.ed25519_spki_pem(TEST2_PUB).splitlines()[1]
        assert body.startswith("MCowBQYDK2VwAyEA")

    def _signer(self):
        return fp.EphemeralEd25519Signer(TEST1_SEED)

    def test_signer_seam_members(self):
        signer = self._signer()
        assert signer.public_bytes == TEST1_PUB
        assert signer.verification_material() == {"publicKey": {}}
        assert signer.sign(b"m") == fp.ed25519_sign(TEST1_SEED, b"m")

    def test_envelope_shape_and_signature(self):
        signer = self._signer()
        payload = json.dumps({"probe": 1}).encode()
        env = fp.build_dsse_envelope(payload, signer)
        assert set(env.keys()) == {"payload", "payloadType", "signatures"}
        assert env["payloadType"] == "application/vnd.in-toto+json"
        assert len(env["signatures"]) == 1
        # Amendment v2: the signature object carries sig ONLY — no keyid.
        assert set(env["signatures"][0].keys()) == {"sig"}
        # Standard base64 WITH padding, byte-identical on round-trip.
        for value in (env["payload"], env["signatures"][0]["sig"]):
            assert base64.b64encode(base64.b64decode(value)).decode() == value
        assert base64.b64decode(env["payload"]) == payload
        pae = fp.dsse_pae(env["payloadType"], payload)
        assert fp.ed25519_verify(
            signer.public_bytes, pae,
            base64.b64decode(env["signatures"][0]["sig"]))

    def test_bundle_shape(self):
        signer = self._signer()
        env = fp.build_dsse_envelope(b"{}", signer)
        bundle = fp.build_sigstore_bundle(env, signer)
        # protojson rejects unknown fields: nothing ForgeProof-specific in the
        # wrapper, dsseEnvelope a SIBLING of verificationMaterial.
        assert set(bundle.keys()) == {
            "mediaType", "verificationMaterial", "dsseEnvelope"}
        assert bundle["mediaType"] == (
            "application/vnd.dev.sigstore.bundle.v0.3+json")
        # Amendment v2: empty publicKey identifier — no hint, no keyid anywhere.
        assert bundle["verificationMaterial"] == {"publicKey": {}}
        assert bundle["dsseEnvelope"] is env


# ---------------------------------------------------------------------------
# v1.3.0 Phase 2 — approval action, builder identity, attestation emission
# ---------------------------------------------------------------------------


class TestApprovalAction:
    """The approval chain action: shape, engine-filled approver, bounded
    decision values, silent-drop guards, and the explicit fallthrough."""

    def _data(self, argv, approver="dev@example.com"):
        args = fp.build_parser().parse_args(["record", "--issue", "7", *argv])
        with patch.object(fp, "_approver_email", return_value=approver):
            return fp._record_data_from_flags(args)

    def test_approval_block_shape(self):
        data = self._data(["--action", "approval", "--gate", "plan",
                           "--decision", "approved", "--note", "LGTM"])
        assert data == {"gate": "plan", "decision": "approved",
                        "note": "LGTM", "approver": "dev@example.com"}

    def test_note_optional_defaults_empty(self):
        data = self._data(["--action", "approval", "--gate", "plan",
                           "--decision", "rejected"])
        assert data["note"] == ""
        assert data["decision"] == "rejected"

    def test_missing_required_flag_dies(self, capsys):
        args = fp.build_parser().parse_args(
            ["record", "--issue", "7", "--action", "approval",
             "--decision", "approved"])
        with pytest.raises(SystemExit):
            fp._record_data_from_flags(args)
        assert "--gate" in capsys.readouterr().err

    def test_cross_action_misuse_rejected(self, capsys):
        # A stray approval flag on another action must be rejected, not
        # silently dropped (the _RECORD_DATA_FLAGS trap).
        args = fp.build_parser().parse_args(
            ["record", "--issue", "7", "--action", "decision",
             "--context", "c", "--choice", "x", "--rationale", "r",
             "--gate", "plan"])
        with pytest.raises(SystemExit):
            fp._record_data_from_flags(args)
        assert "unexpected --gate" in capsys.readouterr().err

    def test_decision_value_is_bounded(self):
        with pytest.raises(SystemExit):
            fp.build_parser().parse_args(
                ["record", "--issue", "7", "--action", "approval",
                 "--gate", "plan", "--decision", "maybe"])

    def test_approver_from_git_config(self):
        result = MagicMock(returncode=0, stdout="dev@example.com\n")
        with patch.object(fp.shutil, "which", return_value="git"), \
                patch.object(fp, "run", return_value=result):
            assert fp._approver_email() == "dev@example.com"

    def test_approver_git_absent_is_empty(self):
        with patch.object(fp.shutil, "which", return_value=None):
            assert fp._approver_email() == ""

    def test_approver_git_failure_is_empty(self):
        result = MagicMock(returncode=1, stdout="")
        with patch.object(fp.shutil, "which", return_value="git"), \
                patch.object(fp, "run", return_value=result):
            assert fp._approver_email() == ""

    def test_approver_no_identity_is_empty(self):
        # git present but no user.email configured: empty stdout, rc 0.
        result = MagicMock(returncode=0, stdout="\n")
        with patch.object(fp.shutil, "which", return_value="git"), \
                patch.object(fp, "run", return_value=result):
            assert fp._approver_email() == ""

    def test_approver_timeout_is_empty(self):
        with patch.object(fp.shutil, "which", return_value="git"), \
                patch.object(fp, "run",
                             side_effect=subprocess.TimeoutExpired("git", 10)):
            assert fp._approver_email() == ""

    def test_unbranched_action_dies_loudly(self, capsys):
        # A future action added to RECORD_FLAG_SPEC without a data-builder
        # branch must fail loudly, never seal a wrong-shaped dict.
        ns = fp.argparse.Namespace(
            action="futureaction",
            **{f: None for f in fp._RECORD_DATA_FLAGS})
        with patch.dict(fp.RECORD_FLAG_SPEC,
                        {"futureaction": {"required": [], "optional": []}}):
            with pytest.raises(SystemExit):
                fp._record_data_from_flags(ns)
        assert "no data builder" in capsys.readouterr().err

    def test_removed_data_flag_mentions_approval(self, capsys):
        with pytest.raises(SystemExit):
            fp.build_parser().parse_args(
                ["record", "--issue", "7", "--action", "approval",
                 "--data", "{}"])
        assert "approval --gate --decision" in capsys.readouterr().err


def _real_attested_run(tmp_path, monkeypatch, capsys, issue="41",
                       with_artifact=True, model=None):
    """Drive the REAL lifecycle (init → records → approval → finalize) with a
    real ssh-keygen key, returning the emitted bundle, paths, and finalize's
    result JSON. shutil.which is nulled during finalize so the gh and claude
    probes stay offline-deterministic (repo_url "", version "unknown")."""
    _skip_without_sshkeygen()
    monkeypatch.setattr(fp, "CHAIN_DIR", tmp_path / ".forgeproof")
    monkeypatch.chdir(tmp_path)
    parse = fp.build_parser().parse_args
    fp.cmd_init(parse(["init", "--issue", issue, "--title", "Attest run",
                       "--requirement", "REQ-1: emit attestation"]))
    if with_artifact:
        src = tmp_path / "src"
        src.mkdir(exist_ok=True)
        (src / "thing.py").write_text("VALUE = 1\n", encoding="utf-8")
        fp.cmd_record(parse([
            "record", "--issue", issue, "--action", "file-edit",
            "--path", "src/thing.py", "--operation", "create"]))
    fp.cmd_record(parse([
        "record", "--issue", issue, "--action", "test-result",
        "--suite", "pytest", "--passed", "1", "--failed", "0",
        "--covers", "REQ-1=test_thing"]))
    with patch.object(fp, "_approver_email", return_value="ryan@example.com"):
        fp.cmd_record(parse([
            "record", "--issue", issue, "--action", "approval",
            "--gate", "plan", "--decision", "approved", "--note", "LGTM"]))
    capsys.readouterr()
    argv = ["finalize", "--issue", issue, "--commit", "a" * 40]
    if model:
        argv += ["--model", model]
    with patch.object(fp.shutil, "which", return_value=None):
        fp.cmd_finalize(parse(argv))
    result = json.loads(capsys.readouterr().out)
    chain_dir = tmp_path / ".forgeproof"
    rpack = chain_dir / f"issue-{issue}.rpack"
    return {
        "bundle": json.loads(rpack.read_text(encoding="utf-8")),
        "rpack": rpack,
        "sidecar": chain_dir / f"issue-{issue}.sigstore.json",
        "pem": chain_dir / f"issue-{issue}.pub.pem",
        "chain": chain_dir / f"chain-{issue}.json",
        "result": result,
        "issue": issue,
    }


class TestFinalizeAttestation:
    """Attestation emission: shapes, byte contracts, subject rules, rollback."""

    def _statement(self, bundle):
        env = bundle["attestation"]["dsseEnvelope"]
        return json.loads(base64.b64decode(env["payload"]))

    def test_emits_three_files_with_contracted_shapes(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys)
        bundle = run["bundle"]
        assert bundle["version"] == "1.1.0"
        att = bundle["attestation"]
        assert att["mediaType"] == (
            "application/vnd.dev.sigstore.bundle.v0.3+json")
        assert att["verificationMaterial"] == {"publicKey": {}}
        env = att["dsseEnvelope"]
        assert env["payloadType"] == "application/vnd.in-toto+json"
        assert len(env["signatures"]) == 1
        assert set(env["signatures"][0]) == {"sig"}
        # Emission invariant: sidecar bytes == canonical embedded copy, no
        # newline bytes of either kind, pure ASCII.
        raw = run["sidecar"].read_bytes()
        assert raw == fp.canonical_json(att).encode("utf-8")
        assert b"\x0a" not in raw and b"\x0d" not in raw
        raw.decode("ascii")
        pem_bytes = run["pem"].read_bytes()
        assert b"\r" not in pem_bytes
        body = run["pem"].read_text(encoding="utf-8").splitlines()[1]
        assert body.startswith("MCowBQYDK2VwAyEA")
        spki = base64.b64decode(body)
        assert spki[12:] == fp.ssh_ed25519_pubkey_bytes(bundle["public_key"])

    def test_finalize_result_lists_sidecar_paths(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="44")
        result = run["result"]
        # The existing six keys are untouched; the two new ones are additive.
        assert set(result) == {
            "rpack_path", "root_digest", "evaluation_status", "chain_length",
            "artifacts_count", "requirements_count",
            "attestation_path", "public_key_path"}
        assert result["attestation_path"].endswith("issue-44.sigstore.json")
        assert result["public_key_path"].endswith("issue-44.pub.pem")

    def test_dsse_signature_verifies_and_binds_to_bundle_key(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="45")
        bundle = run["bundle"]
        env = bundle["attestation"]["dsseEnvelope"]
        payload = base64.b64decode(env["payload"])
        pae = fp.dsse_pae(env["payloadType"], payload)
        pub = fp.ssh_ed25519_pubkey_bytes(bundle["public_key"])
        sig = base64.b64decode(env["signatures"][0]["sig"])
        assert fp.ed25519_verify(pub, pae, sig)

    def test_statement_subjects_equal_artifacts(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="46")
        bundle = run["bundle"]
        stmt = self._statement(bundle)
        assert stmt["_type"] == "https://in-toto.io/Statement/v1"
        assert stmt["predicateType"] == "https://slsa.dev/provenance/v1"
        subjects = {(s["name"], s["digest"]["sha256"])
                    for s in stmt["subject"]}
        artifacts = {(a["path"], a["sha256"]) for a in bundle["artifacts"]}
        assert subjects == artifacts
        assert len(stmt["subject"]) == len(bundle["artifacts"]) > 0
        for s in stmt["subject"]:
            assert "sha256" in s["digest"]

    def test_zero_artifact_run_emits_single_chain_subject(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="47",
                                 with_artifact=False)
        bundle = run["bundle"]
        stmt = self._statement(bundle)
        assert stmt["subject"] == [{
            "name": ".forgeproof/chain-47.json",
            "digest": {"sha256": bundle["chain_hash"]}}]

    def test_predicate_carries_approvals_builder_and_chain_metadata(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="48",
                                 model="claude-fable-5")
        bundle = run["bundle"]
        pred = self._statement(bundle)["predicate"]
        approvals = pred["buildDefinition"]["externalParameters"]["approvals"]
        assert approvals == [{
            "gate": "plan", "decision": "approved", "note": "LGTM",
            "approver": "ryan@example.com", "evidence": "agent-recorded"}]
        builder = pred["buildDefinition"]["internalParameters"]["builder"]
        assert builder["model"] == {"id": "claude-fable-5",
                                    "source": "self-reported"}
        assert builder["claude_code"] == {"version": "unknown",
                                          "source": "measured"}
        assert builder["plugin"] == {"version": fp.PLUGIN_VERSION,
                                     "source": "engine-constant"}
        chain_blocks = json.loads(run["chain"].read_text(encoding="utf-8"))
        meta = pred["runDetails"]["metadata"]
        assert meta["invocationId"] == chain_blocks[0]["hash"]
        assert meta["startedOn"] == chain_blocks[0]["timestamp"]
        assert meta["finishedOn"] == chain_blocks[-1]["timestamp"]
        chain_desc = [b for b in pred["runDetails"]["byproducts"]
                      if b["name"] == ".forgeproof/chain-48.json"]
        assert len(chain_desc) == 1
        # The byproduct digest is the SAME chain_hash the bundle seals —
        # LF-normalized decoded text, never a byte re-hash (finding 8).
        assert chain_desc[0]["digest"]["sha256"] == bundle["chain_hash"]
        # finalize block carries builder; approval block carries approver
        assert chain_blocks[-1]["data"]["builder"] == builder
        approval_blocks = [b for b in chain_blocks
                           if b["action"] == "approval"]
        assert len(approval_blocks) == 1
        assert approval_blocks[0]["data"]["approver"] == "ryan@example.com"

    def test_verify_green_and_attestation_covered_by_root_digest(
            self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="49")
        code, out = _run_verify(["--rpack", str(run["rpack"])], capsys)
        assert code == 0
        assert json.loads(out)["errors"] == []
        # Flip one value INSIDE the embedded attestation: root_digest must go
        # red — the attestation is NOT in the bundle_for_hash denylist.
        bundle = run["bundle"]
        bundle["attestation"]["mediaType"] = "application/x-evil"
        run["rpack"].write_text(json.dumps(bundle, indent=2) + "\n",
                                encoding="utf-8")
        code, out = _run_verify(["--rpack", str(run["rpack"])], capsys)
        output = json.loads(out)
        assert code == 1
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses["root_digest"] == "fail"
        assert any(e.startswith("Root digest mismatch") for e in output["errors"])

    def test_denylist_source_grep(self):
        # The one line that makes the whole design work (finding 1): the
        # root-digest denylist must stay exactly root_digest + signature.
        source = FORGEPROOF_PY.read_text(encoding="utf-8")
        assert 'if k not in ("root_digest", "signature")' in source

    def test_gate_accepts_v13_bundle(self, tmp_path, monkeypatch, capsys):
        run = _real_attested_run(tmp_path, monkeypatch, capsys, issue="50")
        assert run["rpack"].is_file()
        event = json.dumps({"tool_name": "Bash",
                            "tool_input": {"command": "gh pr create --fill"}})
        monkeypatch.setattr("sys.stdin", io.StringIO(event))
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_gate_pr(fp.argparse.Namespace())
        capsys.readouterr()
        assert exc_info.value.code in (0, None)

    # -- failure paths: fake-key fixture, patched signing ---------------------

    def _fake_setup(self, tmp_path, monkeypatch, issue="43"):
        monkeypatch.setattr(fp, "CHAIN_DIR", tmp_path / ".forgeproof")
        monkeypatch.chdir(tmp_path)
        priv = tmp_path / "key"
        pub = tmp_path / "key.pub"
        priv.write_text("fake_private")
        pub.write_text("ssh-ed25519 AAAA fake")
        artifact = tmp_path / "art.py"
        artifact.write_text("a = 1\n")
        with patch.object(fp, "generate_ephemeral_keypair",
                          return_value=(priv, pub)), \
                patch.object(fp, "sign_ed25519", return_value="sig"), \
                patch("sys.stdout"):
            fp.cmd_init(fp.build_parser().parse_args(
                ["init", "--issue", issue, "--title", "x", "--force"]))
            with patch.object(fp, "get_key_path", return_value=priv):
                fp.cmd_record(fp.build_parser().parse_args(
                    ["record", "--issue", issue, "--action", "file-edit",
                     "--path", "art.py", "--operation", "create"]))
        return issue, priv

    def test_unparseable_key_dies_before_chain_mutation(
            self, tmp_path, monkeypatch, capsys):
        issue, priv = self._fake_setup(tmp_path, monkeypatch)
        chain_file = fp.chain_path(issue)
        before = chain_file.read_bytes()
        args = fp.build_parser().parse_args(
            ["finalize", "--issue", issue, "--commit", "0" * 40])
        with patch.object(fp, "get_key_path", return_value=priv), \
                patch.object(fp, "sign_ed25519", return_value="sig"), \
                patch.object(fp.shutil, "which", return_value=None), \
                patch("sys.stdout"):
            with pytest.raises(SystemExit):
                fp.cmd_finalize(args)
        err = capsys.readouterr().err
        assert "Traceback" not in err
        assert chain_file.read_bytes() == before  # chain never mutated
        assert not (fp.CHAIN_DIR / f"issue-{issue}.rpack").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.sigstore.json").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.pub.pem").exists()
        assert priv.exists()  # retryable: key retained

    def test_attestation_failure_rolls_back_chain(
            self, tmp_path, monkeypatch, capsys):
        issue, priv = self._fake_setup(tmp_path, monkeypatch, issue="51")
        chain_file = fp.chain_path(issue)
        before = chain_file.read_bytes()
        args = fp.build_parser().parse_args(
            ["finalize", "--issue", issue, "--commit", "0" * 40])
        with patch.object(fp, "get_key_path", return_value=priv), \
                patch.object(fp, "sign_ed25519", return_value="sig"), \
                patch.object(fp.shutil, "which", return_value=None), \
                patch.object(fp, "load_attestation_signer",
                             return_value=fp.EphemeralEd25519Signer(bytes(32))), \
                patch.object(fp, "build_attestation",
                             side_effect=RuntimeError("injected failure")), \
                patch("sys.stdout"):
            with pytest.raises(SystemExit):
                fp.cmd_finalize(args)
        err = capsys.readouterr().err
        assert "Traceback" not in err
        assert "restored" in err
        assert chain_file.read_bytes() == before  # rolled back byte-for-byte
        assert not (fp.CHAIN_DIR / f"issue-{issue}.rpack").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.sigstore.json").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.pub.pem").exists()
        assert priv.exists()

    def test_sidecar_write_failure_rolls_back(
            self, tmp_path, monkeypatch, capsys):
        issue, priv = self._fake_setup(tmp_path, monkeypatch, issue="52")
        chain_file = fp.chain_path(issue)
        before = chain_file.read_bytes()
        args = fp.build_parser().parse_args(
            ["finalize", "--issue", issue, "--commit", "0" * 40])
        with patch.object(fp, "get_key_path", return_value=priv), \
                patch.object(fp, "sign_ed25519", return_value="sig"), \
                patch.object(fp.shutil, "which", return_value=None), \
                patch.object(fp, "load_attestation_signer",
                             return_value=fp.EphemeralEd25519Signer(bytes(32))), \
                patch.object(fp, "ed25519_spki_pem",
                             side_effect=OSError("disk full")), \
                patch("sys.stdout"):
            with pytest.raises(SystemExit):
                fp.cmd_finalize(args)
        assert chain_file.read_bytes() == before
        # No partial outputs left behind either.
        assert not (fp.CHAIN_DIR / f"issue-{issue}.rpack").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.sigstore.json").exists()
        assert not (fp.CHAIN_DIR / f"issue-{issue}.pub.pem").exists()
        assert priv.exists()

    def test_model_from_magicmock_namespace_is_empty_string(
            self, tmp_path, monkeypatch, capsys):
        # A MagicMock namespace returns a truthy Mock for .model; the
        # cmd_verify:v1.2 discipline (isinstance str) must coerce it to "".
        issue, priv = self._fake_setup(tmp_path, monkeypatch, issue="53")
        args = MagicMock()
        args.issue = issue
        args.commit = "0" * 40
        with patch.object(fp, "get_key_path", return_value=priv), \
                patch.object(fp, "sign_ed25519", return_value="sig"), \
                patch.object(fp.shutil, "which", return_value=None), \
                patch.object(fp, "load_attestation_signer",
                             return_value=fp.EphemeralEd25519Signer(bytes(32))), \
                patch("sys.stdout"):
            fp.cmd_finalize(args)
        chain_blocks = json.loads(fp.chain_path(issue).read_text(encoding="utf-8"))
        assert chain_blocks[-1]["data"]["builder"]["model"]["id"] == ""


class TestVersionAndFormat:
    """Format version 1.1.0: membership-only recognition, manifest sync."""

    def test_plugin_version_syncs_with_manifest(self):
        manifest = json.loads(
            (SCRIPT_DIR.parent.parent.parent / ".claude-plugin" /
             "plugin.json").read_text(encoding="utf-8"))
        assert fp.PLUGIN_VERSION == manifest["version"]

    def test_rpack_version_and_membership_set(self):
        assert fp.RPACK_VERSION == "1.1.0"
        # Append-only, membership-only — NEVER an ordering (finding 12).
        assert fp.KNOWN_RPACK_VERSIONS == frozenset({"1.0.0", "1.1.0"})

    def _reversioned(self, tmp_path, version, issue="1"):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj, issue=issue)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        bundle["version"] = version
        _sign_bundle(bundle)
        rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        return proj, rpack

    def test_known_old_version_verifies_without_warning(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._reversioned(tmp_path, "1.0.0")
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0
        assert output["warnings"] == []
        fmt = [c for c in output["checks"] if c["name"] == "format"][0]
        assert fmt["status"] == "ok"
        # The detail must print the BUNDLE's version, not the engine's.
        assert "1.0.0" in fmt["detail"]

    def test_unknown_version_warns_with_bundle_version(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._reversioned(tmp_path, "9.9.9")
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        assert code == 0  # unknown version alone is a warning, never an error
        assert len(output["warnings"]) == 1
        assert "9.9.9" in output["warnings"][0]
        fmt = [c for c in output["checks"] if c["name"] == "format"][0]
        assert fmt["status"] == "warn"


# ---------------------------------------------------------------------------
# v1.3.0 Phase 3 — verification of the attestation
# ---------------------------------------------------------------------------


def _attested_deploy(tmp_path, issue="1", approvals=None, builder=None):
    """An attested, validly-signed v1.1.0 bundle deployed like a real
    checkout. The DSSE tier signs with the SAME key as the SSHSIG tier — the
    shared test keypair's seed is parsed with the engine's own parser — so
    the key-binding check has a true-positive baseline."""
    proj = tmp_path / "proj"
    rpack = _deploy_v12_project(proj, issue=issue)
    bundle = json.loads(rpack.read_text(encoding="utf-8"))
    priv, _pub_text = _test_signing_key()
    signer = fp.EphemeralEd25519Signer(fp.openssh_ed25519_seed(priv))
    chain = json.loads((proj / ".forgeproof" / f"chain-{issue}.json")
                       .read_text(encoding="utf-8"))
    if builder is not None:
        # Inject a builder identity into the statement's view of the finalize
        # block (the chain FILE is untouched, so chain_hash stays green).
        chain = [dict(b) for b in chain]
        chain[-1] = dict(chain[-1], data=dict(chain[-1]["data"],
                                              builder=builder))
    core = {k: v for k, v in bundle.items()
            if k not in ("root_digest", "signature", "attestation")}
    statement = fp.build_intoto_statement(core, chain, approvals or [], "")
    bundle["attestation"] = fp.build_attestation(statement, signer)
    _sign_bundle(bundle)
    rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    return proj, rpack


def _retamper_attested(rpack, mutate_statement=None, resign_dsse=True,
                       signer_seed=None, mutate_bundle=None):
    """Tamper helper: optionally mutate the decoded statement and/or the
    bundle, optionally re-sign the DSSE tier, then ALWAYS re-sign the SSHSIG
    tier so root_digest stays green — isolating the attestation checks from
    the root-digest check."""
    bundle = json.loads(rpack.read_text(encoding="utf-8"))
    if mutate_statement is not None:
        env = bundle["attestation"]["dsseEnvelope"]
        statement = json.loads(base64.b64decode(env["payload"]))
        mutate_statement(statement)
        if resign_dsse:
            if signer_seed is None:
                priv, _ = _test_signing_key()
                signer_seed = fp.openssh_ed25519_seed(priv)
            bundle["attestation"] = fp.build_attestation(
                statement, fp.EphemeralEd25519Signer(signer_seed))
        else:
            env["payload"] = base64.b64encode(
                fp.canonical_json(statement).encode("utf-8")).decode("ascii")
    elif signer_seed is not None:
        # Re-sign the UNCHANGED statement with a foreign key.
        env = bundle["attestation"]["dsseEnvelope"]
        statement = json.loads(base64.b64decode(env["payload"]))
        bundle["attestation"] = fp.build_attestation(
            statement, fp.EphemeralEd25519Signer(signer_seed))
    if mutate_bundle is not None:
        mutate_bundle(bundle)
    _sign_bundle(bundle)
    rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
    return bundle


class TestVerifyAttestation:
    """The three additive checks: silent when absent, tamper-class on any
    broken invariant, plain FAILED on signed-malformed input."""

    NEW_MARKERS = ("Attestation signature invalid", "Attestation key mismatch",
                   "Attestation subjects", "Attestation chain digest")

    def _marker_hits(self, err):
        return sum(marker in err for marker in fp.TAMPER_ERROR_MARKERS)

    def _attestation_errors(self, output):
        return [e for e in output["errors"] if e.startswith("Attestation")]

    def test_attested_bundle_green_all_checks_ok(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)
        monkeypatch.chdir(proj)
        for strict in (False, True):
            argv = ["--rpack", str(rpack)] + (["--strict"] if strict else [])
            code, out = _run_verify(argv, capsys)
            output = json.loads(out)
            assert code == 0
            assert output["errors"] == []
            assert output["warnings"] == []
            statuses = {c["name"]: c["status"] for c in output["checks"]}
            assert statuses["attestation"] == "ok"
            assert statuses["attestation_signature"] == "ok"
            assert statuses["attestation_subjects"] == "ok"
        att = output["attestation"]
        assert att["present"] is True
        assert att["predicate_type"] == "https://slsa.dev/provenance/v1"
        assert att["subject_count"] == 1
        assert isinstance(att["key_id"], str) and att["key_id"]

    def test_no_attestation_is_silent_in_every_mode(
            self, tmp_path, monkeypatch, capsys):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        monkeypatch.chdir(proj)
        for strict in (False, True):
            argv = ["--rpack", str(rpack)] + (["--strict"] if strict else [])
            code, out = _run_verify(argv, capsys)
            output = json.loads(out)
            assert code == 0
            assert output["errors"] == []
            assert output["warnings"] == []
            statuses = {c["name"]: c["status"] for c in output["checks"]}
            assert statuses["attestation"] == "skipped"
            assert statuses["attestation_signature"] == "skipped"
            assert statuses["attestation_subjects"] == "skipped"
        assert output["attestation"] == {
            "present": False, "predicate_type": None, "subject_count": None,
            "key_id": None, "builder": None, "approvals": []}

    # -- tamper matrix: each invariant broken individually ------------------

    def _assert_tamper(self, output, code, failing_check):
        assert code == 1
        errs = self._attestation_errors(output)
        assert len(errs) == 1
        assert self._marker_hits(errs[0]) == 1  # exactly one marker matches
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses[failing_check] == "fail"
        assert statuses["root_digest"] == "ok"  # isolation: tamper re-signed

    def test_payload_edit_without_resign_is_tamper(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)
        _retamper_attested(
            rpack, resign_dsse=False,
            mutate_statement=lambda s: s["predicate"].update(evil=True))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        self._assert_tamper(output, code, "attestation_signature")
        assert "Attestation signature invalid" in output["errors"][0]
        # And the markdown verdict calls it tampering.
        code_md, out_md = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code_md == 1
        assert "TAMPER DETECTED" in out_md

    def test_signature_byte_flip_is_tamper(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)

        def flip_sig(bundle):
            env = bundle["attestation"]["dsseEnvelope"]
            sig = bytearray(base64.b64decode(env["signatures"][0]["sig"]))
            sig[0] ^= 0x01
            env["signatures"][0]["sig"] = base64.b64encode(
                bytes(sig)).decode("ascii")

        _retamper_attested(rpack, mutate_bundle=flip_sig)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_tamper(json.loads(out), code, "attestation_signature")

    def test_foreign_dsse_key_is_tamper(self, tmp_path, monkeypatch, capsys):
        # A DSSE tier re-signed with a DIFFERENT key than the bundle's own
        # ssh-ed25519 key must fail: the key binding is the payoff of the
        # one-key design.
        proj, rpack = _attested_deploy(tmp_path)
        _retamper_attested(rpack, signer_seed=b"\x01" * 32)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        self._assert_tamper(output, code, "attestation_signature")
        assert "Attestation signature invalid" in output["errors"][0]

    def test_subject_digest_edit_is_tamper(self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)

        def edit_subject(statement):
            statement["subject"][0]["digest"]["sha256"] = "0" * 64

        _retamper_attested(rpack, mutate_statement=edit_subject)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        self._assert_tamper(output, code, "attestation_subjects")
        assert "Attestation subjects" in output["errors"][0]
        code_md, out_md = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert "TAMPER DETECTED" in out_md

    def test_chain_byproduct_edit_is_tamper(self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)

        def edit_byproduct(statement):
            for b in statement["predicate"]["runDetails"]["byproducts"]:
                if b["name"].startswith(".forgeproof/chain-"):
                    b["digest"]["sha256"] = "f" * 64

        _retamper_attested(rpack, mutate_statement=edit_byproduct)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        output = json.loads(out)
        self._assert_tamper(output, code, "attestation_subjects")
        assert "Attestation chain digest" in output["errors"][0]

    # -- malformed matrix: root digest intact => FAILED, never TAMPER --------

    def _assert_malformed(self, output, code):
        assert code == 1
        errs = self._attestation_errors(output)
        assert len(errs) == 1
        assert errs[0].startswith("Attestation malformed")
        assert self._marker_hits(errs[0]) == 0  # matches NO tamper marker
        statuses = {c["name"]: c["status"] for c in output["checks"]}
        assert statuses["attestation"] == "fail"
        assert statuses["attestation_signature"] == "skipped"
        assert statuses["attestation_subjects"] == "skipped"

    def _malform(self, tmp_path, mutate_bundle):
        proj, rpack = _attested_deploy(tmp_path)
        _retamper_attested(rpack, mutate_bundle=mutate_bundle)
        return proj, rpack

    def test_attestation_wrong_type_is_failed_not_tamper(
            self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._malform(
            tmp_path, lambda b: b.update(attestation="not an object"))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)
        code_md, out_md = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code_md == 1
        assert "VERIFICATION FAILED" in out_md
        assert "TAMPER" not in out_md

    def test_payload_not_base64_is_failed(self, tmp_path, monkeypatch, capsys):
        proj, rpack = self._malform(
            tmp_path,
            lambda b: b["attestation"]["dsseEnvelope"].update(payload="!!!"))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_payload_not_json_is_failed(self, tmp_path, monkeypatch, capsys):
        garbage = base64.b64encode(b"not json").decode("ascii")
        proj, rpack = self._malform(
            tmp_path,
            lambda b: b["attestation"]["dsseEnvelope"].update(payload=garbage))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_statement_missing_keys_is_failed(
            self, tmp_path, monkeypatch, capsys):
        payload = base64.b64encode(
            fp.canonical_json({"foo": 1}).encode("utf-8")).decode("ascii")
        proj, rpack = self._malform(
            tmp_path,
            lambda b: b["attestation"]["dsseEnvelope"].update(payload=payload))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_subject_wrong_type_is_failed(self, tmp_path, monkeypatch, capsys):
        proj, rpack = _attested_deploy(tmp_path)
        _retamper_attested(
            rpack, resign_dsse=False,
            mutate_statement=lambda s: s.update(subject="nope"))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_two_signatures_is_failed(self, tmp_path, monkeypatch, capsys):
        def dup_sig(bundle):
            sigs = bundle["attestation"]["dsseEnvelope"]["signatures"]
            sigs.append(dict(sigs[0]))
        proj, rpack = self._malform(tmp_path, dup_sig)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_deeply_nested_payload_fails_cleanly(
            self, tmp_path, monkeypatch, capsys):
        # Real nesting with a shape fallback (per house rule): on builds where
        # json survives 2000 levels the result is a list, not an object — the
        # same clean malformed error either way. The forced-condition variant
        # is the next test.
        deep = base64.b64encode(
            ("[" * 2000 + "]" * 2000).encode("ascii")).decode("ascii")
        proj, rpack = self._malform(
            tmp_path,
            lambda b: b["attestation"]["dsseEnvelope"].update(payload=deep))
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    def test_forced_recursionerror_in_payload_parse_fails_cleanly(
            self, tmp_path, monkeypatch, capsys):
        # Force the condition (never assert platform-dependent natural
        # nesting): RecursionError raised ONLY for the attestation payload
        # parse — the bundle read itself must keep working.
        proj, rpack = _attested_deploy(tmp_path)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        payload_text = base64.b64decode(
            bundle["attestation"]["dsseEnvelope"]["payload"]).decode("utf-8")
        real_loads = fp.json.loads

        def loads_forced(s, *a, **k):
            if isinstance(s, str) and s == payload_text:
                raise RecursionError("forced")
            return real_loads(s, *a, **k)

        monkeypatch.setattr(fp.json, "loads", loads_forced)
        monkeypatch.chdir(proj)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        self._assert_malformed(json.loads(out), code)

    # -- report + marker hygiene --------------------------------------------

    def test_markdown_attestation_section(self, tmp_path, monkeypatch, capsys):
        approvals = [{"gate": "plan", "decision": "approved",
                      "note": "[evil](x)", "approver": "ryan@example.com"}]
        builder = {"model": {"id": "claude-fable-5", "source": "self-reported"},
                   "plugin": {"version": fp.PLUGIN_VERSION,
                              "source": "engine-constant"}}
        proj, rpack = _attested_deploy(tmp_path, approvals=approvals,
                                       builder=builder)
        monkeypatch.chdir(proj)
        code, out = _run_verify(
            ["--rpack", str(rpack), "--format", "markdown"], capsys)
        assert code == 0
        assert "### Attestation" in out
        assert "cosign verify-blob-attestation" in out
        assert "claude-fable-5" in out
        assert "self-reported" in out
        assert "agent-recorded" in out
        # Attacker-controlled note is escaped by md_cell.
        assert "\\[evil\\]" in out
        assert "[evil](x)" not in out
        # The checks table picked up the three new rows automatically.
        assert "| attestation |" in out
        assert "| attestation_signature |" in out
        assert "| attestation_subjects |" in out

    def test_new_tamper_markers_registered_and_clean(self):
        for marker in self.NEW_MARKERS:
            assert marker in fp.TAMPER_ERROR_MARKERS
            # New markers must not collide with the legacy substring traps.
            assert "hash mismatch" not in marker
            assert "prev_hash" not in marker


# ---------------------------------------------------------------------------
# v1.4.0 — format identity: the normative spec, the emission profile, and the
# registration wording discipline
# ---------------------------------------------------------------------------


class TestFormatIdentity:
    """rpack-format.md is the normative specification; these tests keep its
    load-bearing sentences true of the engine and of every frozen fixture."""

    SPEC_PATH = "skills/run/references/rpack-format.md"
    SCHEMA_PATH = "schemas/forgeproof-rpack-1.schema.json"
    MIME_XML = "share/mime/packages/forgeproof-rpack.xml"
    MAGIC_FILE = "share/magic/forgeproof"
    MEDIA_TYPE = "application/vnd.forgeproof.rpack+json"
    MEDIA_TYPE_DOC = PLUGIN_ROOT / "docs" / "media-type.md"
    FIXTURE_BUNDLES = (
        FIXTURE_V101 / "issue-999.rpack",
        FIXTURE_V110 / "issue-998.rpack",
        FIXTURE_V122 / "issue-997.rpack",
        FIXTURE_V130 / "issue-996.rpack",
    )

    def test_spec_anchor_frozen(self):
        """The spec's path and the buildType heading are sealed into every
        attestation (predicate.buildDefinition.buildType) — neither may move,
        and no second heading may take over the anchor slug."""
        assert fp.FORGEPROOF_BUILD_TYPE.endswith(
            f"/{self.SPEC_PATH}#slsa-buildtype-v1")
        lines = (PLUGIN_ROOT / self.SPEC_PATH).read_text(
            encoding="utf-8").splitlines()
        headings = [line for line in lines if line.startswith("#")
                    and line.lstrip("#").strip().lower() == "slsa buildtype v1"]
        assert headings == ["### SLSA buildType v1"]

    def test_canonical_form_matches_spec(self):
        """The spec defines the canonical serialization by one exact
        expression; the engine must agree with it: members sorted by code
        point (not UTF-16 code unit), compact, everything outside printable
        ASCII escaped."""
        spec_text = (PLUGIN_ROOT / self.SPEC_PATH).read_text(encoding="utf-8")
        assert ('`json.dumps(obj, sort_keys=True, separators=(",", ":"))`'
                in spec_text)
        nested = {"b": [2, {"z": 1, "a": "\xe9\U00002713"}],
                  "\U0001f600": None, "\U0000fffd": True,
                  "a": {"d": -1, "c": "\x7f/"}}
        expected = ('{"a":{"c":"\\u007f/","d":-1},'
                    '"b":[2,{"a":"\\u00e9\\u2713","z":1}],'
                    '"\\ufffd":true,"\\ud83d\\ude00":null}')
        assert json.dumps(nested, sort_keys=True,
                          separators=(",", ":")) == expected
        assert fp.canonical_json(nested) == expected

    def test_no_floats_in_fixtures(self):
        """The spec says every number is an integer (float formatting is
        implementation-defined, so it has no place in a canonical form)."""
        for rpack in self.FIXTURE_BUNDLES:
            floats: list[str] = []
            json.loads(rpack.read_text(encoding="utf-8"),
                       parse_float=floats.append)
            assert floats == [], f"{rpack.name} carries non-integer numbers"

    def test_schema_is_structurally_sane(self):
        """The published JSON Schema, checked with the stdlib alone (the
        pinned validator runs in one CI job only, stress/validate_schema.py):
        an immutable identity, the engine's own constants, and the spec's
        tolerances — unknown members at every level, an optional attestation,
        and mediaType / verificationMaterial described but never required or
        constrained ("What binds a verifier")."""
        schema = json.loads((PLUGIN_ROOT / self.SCHEMA_PATH).read_text(
            encoding="utf-8"))
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        schema_id = urlsplit(schema["$id"])
        assert schema_id.scheme == "https" and schema_id.netloc
        assert "#" not in schema["$id"]
        assert schema_id.path.endswith("/" + self.SCHEMA_PATH)
        # The path segment before the schema's own repo path is the TAG the
        # $id is pinned to (immutable), never a branch such as "main".
        tag = schema_id.path[:-len("/" + self.SCHEMA_PATH)].rsplit("/", 1)[1]
        assert re.fullmatch(r"v\d+\.\d+\.\d+", tag), tag

        props = schema["properties"]
        assert props["format"]["const"] == fp.RPACK_FORMAT
        pattern = props["version"]["pattern"]
        for version in sorted(fp.KNOWN_RPACK_VERSIONS):
            assert re.search(pattern, version), version
        assert not re.search(pattern, "2.0.0")
        assert "attestation" not in schema["required"]

        tolerated = {"mediaType", "verificationMaterial"}

        def walk(node):
            if isinstance(node, (dict, list)):
                yield node
                for child in (node.values() if isinstance(node, dict) else node):
                    yield from walk(child)

        for node in walk(schema):
            if isinstance(node, dict):
                assert node.get("additionalProperties") is not False
                assert node.get("unevaluatedProperties") is not False
            else:  # required, dependentRequired, enum: no list may name them
                assert not tolerated & {v for v in node if isinstance(v, str)}

        patterns = [node["pattern"] for node in walk(schema)
                    if isinstance(node, dict)
                    and isinstance(node.get("pattern"), str)]
        assert len(patterns) == 5
        for pattern in patterns:
            outside_classes = re.sub(r"\\.|\[(?:\\.|[^\]\\])*\]", "", pattern)
            assert "$" not in outside_classes, pattern
            assert "." not in outside_classes, pattern

        attestation = props["attestation"]
        if "$ref" in attestation:
            assert attestation["$ref"].startswith("#/")
            target = schema
            for part in attestation["$ref"][2:].split("/"):
                target = target[part]
            attestation = target
        assert attestation["required"] == ["dsseEnvelope"]
        for name in sorted(tolerated):
            assert set(attestation["properties"][name]) <= {
                "$comment", "description", "title"}, name

    def test_format_marker_in_prefix(self, tmp_path, monkeypatch, capsys):
        """Emission profile item 1, which the detection rules key on: `{` at
        byte 0 and the format marker within the first 256 bytes — for every
        frozen fixture and for whatever the writer emits on this platform."""
        markers = (b'"format": "forgeproof-rpack"', b'"format":"forgeproof-rpack"')

        def conforms(data: bytes) -> bool:
            return data[:1] == b"{" and any(m in data[:256] for m in markers)

        for rpack in self.FIXTURE_BUNDLES:
            assert conforms(rpack.read_bytes()), rpack.name
        fresh = _real_attested_run(tmp_path, monkeypatch, capsys)
        assert conforms(fresh["rpack"].read_bytes())

    def test_detection_files_single_sourced(self):
        """The opt-in detection files under share/ name the same type as the
        spec, the schema, and docs/media-type.md — one spelling, everywhere —
        and key on the extension the engine writes. Static checks only: the
        tools that consume these files run in one CI job
        (stress/check_detection.py), never in this suite."""
        for rel in (self.MIME_XML, self.MAGIC_FILE, self.SPEC_PATH,
                    self.SCHEMA_PATH, "docs/media-type.md"):
            text = (PLUGIN_ROOT / rel).read_text(encoding="utf-8")
            spellings = set(re.findall(
                r"application/vnd\.forgeproof(?:[.+-]?\w+)*", text))
            assert spellings == {self.MEDIA_TYPE}, rel

        ns = {"m": "http://www.freedesktop.org/standards/shared-mime-info"}
        mime_types = ET.parse(PLUGIN_ROOT / self.MIME_XML).getroot().findall(
            "m:mime-type", ns)
        assert [t.get("type") for t in mime_types] == [self.MEDIA_TYPE]
        assert [g.get("pattern") for g in mime_types[0].findall(
            "m:glob", ns)] == ["*.rpack"]

        magic = (PLUGIN_ROOT / self.MAGIC_FILE).read_text(encoding="utf-8")
        mimes = re.findall(r"^!:mime\s+(\S+)\s*$", magic, re.M)
        exts = re.findall(r"^!:ext\s+(\S+)\s*$", magic, re.M)
        assert mimes and set(mimes) == {self.MEDIA_TYPE}
        assert len(exts) == len(mimes) and set(exts) == {"rpack"}

    def test_engine_never_mentions_consumer_tools(self):
        """The schema validator and the MIME/magic tools are consumer-side:
        they run in one CI job only. The engine — preflight above all — never
        names them, so none can become a runtime dependency."""
        engine = FORGEPROOF_PY.read_text(encoding="utf-8")
        preflight = inspect.getsource(fp.cmd_preflight)
        for tool in ("jsonschema", "xdg-mime", "update-mime-database", "gio",
                     "file -m"):
            pattern = rf"(?<![\w-]){re.escape(tool)}(?![\w-])"
            assert not re.search(pattern, engine), tool
            assert not re.search(pattern, preflight), tool
        # file(1) in list-form subprocess spelling: ["file", "-m", ...].
        assert not re.search(r"""["']file["']""", engine)
        assert not re.search(r"""["']file["']""", preflight)

    def test_skills_never_write_repo_config(self):
        """Zero footprint: repository, desktop, and editor configuration is
        documented for users (README, docs/media-type.md) and never performed
        — no skill names the files or the tools that would do it."""
        skills = sorted(SKILLS_DIR.glob("*/SKILL.md"))
        assert {"push", "reset", "run", "verify"} <= {
            s.parent.name for s in skills}
        for skill_md in skills:
            text = skill_md.read_text(encoding="utf-8")
            for token in (".gitattributes", "update-mime-database",
                          "xdg-mime", "files.associations",
                          "linguist-language", "settings.json"):
                assert token not in text, f"{skill_md.parent.name}: {token}"

    def test_forbidden_phrases(self):
        """Registration confers no trust, and nothing may claim it happened
        before it has: the status lives on ONE ledger line in
        docs/media-type.md, and that line is the only place the words
        "registered with IANA" may ever appear. The PLAN_v* records and this
        file are skipped — they quote the list in order to define it."""
        forbidden = ("iana-approved", "approved by iana", "iana approved",
                     "iana-registered", "official media type",
                     "standardized media type")
        claim = "registered with iana"
        ledger = [line for line in self.MEDIA_TYPE_DOC.read_text(
            encoding="utf-8").splitlines() if "Registration status:" in line]
        assert len(ledger) == 1, "docs/media-type.md must carry ONE ledger line"
        assert ledger[0].startswith(
            "Media type: `application/vnd.forgeproof.rpack+json` "
            "(vendor tree). Registration status: ")
        offenders = []
        for root, dirs, files in os.walk(PLUGIN_ROOT):
            dirs[:] = [d for d in dirs if d in (".github", ".claude-plugin")
                       or not (d.startswith(".") or d == "__pycache__")]
            for name in files:
                path = Path(root) / name
                if path == Path(__file__).resolve() or (
                        Path(root) == PLUGIN_ROOT and name.startswith("PLAN_v")):
                    continue
                try:
                    text = path.read_text(encoding="utf-8")
                except UnicodeDecodeError:
                    continue  # not a text file
                flat = " ".join(text.lower().split())
                hits = [p for p in forbidden if p in flat]
                allowed = (ledger[0].lower().count(claim)
                           if path == self.MEDIA_TYPE_DOC else 0)
                if flat.count(claim) > allowed:
                    hits.append(claim)
                if hits:
                    offenders.append(f"{path.relative_to(PLUGIN_ROOT)}: {hits}")
        assert offenders == []

    def test_docs_never_describe_unconfined_verify(self):
        """A list of wordings the documents used before v1.4.1 for the old
        path handling and the old OpenSSH floor, searched for in the
        documents that describe verify today. It catches those wordings
        coming back, not every way of saying the same thing. History is not
        searched: PRIVACY.md's Changes table (its 1.4.0 row quotes the old
        behaviour) and every CHANGELOG entry but 1.4.1's."""
        policy, heading, history = (PLUGIN_ROOT / "PRIVACY.md").read_text(
            encoding="utf-8").partition("\n## Changes\n")
        assert heading and "| 1.4.0 |" in history
        _, heading, rest = (PLUGIN_ROOT / "CHANGELOG.md").read_text(
            encoding="utf-8").partition("\n## [1.4.1]")
        entry, older, _ = rest.partition("\n## [1.4.0]")
        assert heading and older
        docs = {rel: (PLUGIN_ROOT / rel).read_text(encoding="utf-8")
                for rel in (self.SPEC_PATH, "docs/media-type.md",
                            "docs/branch-protection.md", "README.md",
                            "skills/verify/SKILL.md")}
        docs["PRIVACY.md"] = policy
        docs["CHANGELOG.md [1.4.1]"] = entry
        offenders = []
        for rel, text in docs.items():
            flat = " ".join(text.lower().split())
            offenders += [f"{rel}: {phrase}" for phrase in (
                "as given", "not confined", "does not confine", "8.0+",
                "opens the paths a bundle records",
                "follows the paths a bundle records", "opens whatever path",
                "openssh 8.0", "openssh >= 8.0")
                if phrase in flat]
        assert offenders == []

    def test_attestation_wrapper_tolerance_matches_spec(
            self, tmp_path, monkeypatch, capsys):
        """The spec's "What binds a verifier": a verifier MUST NOT reject a
        document over extra members of the signature object, the value or
        absence of mediaType, or the absence, type, or contents of
        verificationMaterial — that member is opaque to the format (a later
        producer may populate it)."""
        def add_keyid(b):
            b["attestation"]["dsseEnvelope"]["signatures"][0]["keyid"] = "abc"

        def certificate_material(b):
            b["attestation"]["verificationMaterial"] = {
                "certificate": {"rawBytes": "AAAA"},
                "tlogEntries": [{"logIndex": "1"}]}

        def drop_material(b):
            del b["attestation"]["verificationMaterial"]

        def empty_material(b):
            b["attestation"]["verificationMaterial"] = {}

        def string_material(b):
            b["attestation"]["verificationMaterial"] = "junk"

        def other_media_type(b):
            b["attestation"]["mediaType"] = "application/x-anything"

        def drop_media_type(b):
            del b["attestation"]["mediaType"]

        for i, mutate in enumerate((add_keyid, certificate_material,
                                    drop_material, empty_material,
                                    string_material, other_media_type,
                                    drop_media_type)):
            proj, rpack = _attested_deploy(tmp_path / str(i))
            _retamper_attested(rpack, mutate_bundle=mutate)
            monkeypatch.chdir(proj)
            for mode in ([], ["--strict"]):
                code, out = _run_verify(["--rpack", str(rpack), *mode], capsys)
                output = json.loads(out)
                assert (code, output["errors"]) == (0, []), mutate.__name__
                statuses = {c["name"]: c["status"] for c in output["checks"]}
                assert statuses["attestation_signature"] == "ok", mutate.__name__


# ---------------------------------------------------------------------------
# v1.4.1 verify hardening: path confinement (PLAN_v1.4.1.md D1-D3)
# ---------------------------------------------------------------------------

_OUTSIDE_SECRET = b"outside the project root\n"
_OUTSIDE_SHA256 = fp.sha256_hex(_OUTSIDE_SECRET.decode("ascii"))
_A_DIRECTORY = object()
# What can be at an outside path: a file whose digest matches the recorded
# one, a file whose digest does not, nothing, a directory.
_OUTSIDE_STATES = (_OUTSIDE_SECRET, b"other bytes\n", None, _A_DIRECTORY)
_PROBE_HOST = "forgeproof-probe.invalid"


def _place(path: Path, state) -> None:
    """Put a file with the given bytes, a directory, or nothing at `path`."""
    if path.is_dir():
        path.rmdir()
    else:
        path.unlink(missing_ok=True)
    if state is _A_DIRECTORY:
        path.mkdir()
    elif state is not None:
        path.write_bytes(state)


def _resign(rpack: Path, mutate) -> None:
    """Change a deployed bundle and sign it again with the test key."""
    bundle = json.loads(rpack.read_text(encoding="utf-8"))
    mutate(bundle)
    _sign_bundle(bundle)
    rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")


def _record_one_artifact(rpack: Path, recorded: str) -> None:
    _resign(rpack, lambda b: b.update(artifacts=[{
        "path": recorded, "operation": "modify", "sha256": _OUTSIDE_SHA256}]))


def _verify_four_modes(argv: list[str], capsys) -> list[tuple[int, str, str]]:
    """(exit code, stdout, stderr) of cmd_verify in json lenient, json
    strict, markdown lenient, markdown strict: everything a caller can see."""
    results = []
    for fmt in ("json", "markdown"):
        for strict in ([], ["--strict"]):
            args = fp.build_parser().parse_args(
                ["verify", *argv, "--format", fmt, *strict])
            with pytest.raises(SystemExit) as exc_info:
                fp.cmd_verify(args)
            captured = capsys.readouterr()
            results.append((exc_info.value.code, captured.out, captured.err))
    return results


def _watch_filesystem(monkeypatch, forbidden: str = "") -> list[tuple[str, str]]:
    """Wrap every entry point through which the engine could reach the
    filesystem. Each call is recorded as (entry point, path as text); a call
    whose path contains `forbidden` fails the test before anything is
    touched."""
    seen: list[tuple[str, str]] = []

    def watch(owner, name: str) -> None:
        real = getattr(owner, name)

        def watched(path, *args, **kwargs):
            spelled = str(path)
            if forbidden and forbidden in spelled:
                pytest.fail(f"{name}() was handed {spelled!r}")
            seen.append((name, spelled))
            return real(path, *args, **kwargs)
        monkeypatch.setattr(owner, name, watched)

    # os.path.islink is watched in its own right: on Windows from Python
    # 3.12 it is a builtin that never calls os.lstat.
    for owner, name in ((os, "stat"), (os, "lstat"), (os, "readlink"),
                        (os.path, "islink"), (os.path, "realpath"),
                        (Path, "exists"),
                        (Path, "is_file"), (builtins, "open"), (io, "open")):
        watch(owner, name)
    return seen


def _reaching(seen: list[tuple[str, str]], outside: Path) -> list[tuple[str, str]]:
    """The watched calls that looked at something under `outside`, however
    their path was spelled. lstat, islink and readlink do not follow their
    last component, so they are placed by the directory they were made in.
    Call this after the watch is removed."""
    base = os.path.normcase(os.path.realpath(outside))
    hits = []
    for name, spelled in seen:
        if name in ("lstat", "islink", "readlink"):
            where = os.path.join(os.path.realpath(os.path.dirname(spelled)),
                                 os.path.basename(spelled))
        else:
            where = os.path.realpath(spelled)
        where = os.path.normcase(where)
        if where == base or where.startswith(base + os.sep):
            hits.append((name, spelled))
    return hits


def _one_verdict_in_every_state(argv: list[str], where: Path, states,
                                monkeypatch, capsys, untouched: "Path | None" = None,
                                forbidden: str = "") -> list[tuple[int, str, str]]:
    """Verify once per state of `where` (see _place) and return the verdict,
    which must be the same every time: exit code, stdout and stderr, in the
    four modes. With `untouched`, no watched call may have looked at anything
    under that directory."""
    verdicts = []
    for state in states:
        _place(where, state)
        with monkeypatch.context() as patched:
            seen = _watch_filesystem(patched, forbidden)
            verdicts.append(_verify_four_modes(argv, capsys))
        if untouched is not None:
            assert _reaching(seen, untouched) == [], (argv, state)
    assert all(v == verdicts[0] for v in verdicts), argv
    return verdicts[0]


def _symlink_or_skip(link: Path, target, directory: bool = False) -> None:
    """Windows creates symbolic links only with a privilege most accounts
    lack; everywhere else a failure is a real failure."""
    try:
        os.symlink(target, link, target_is_directory=directory)
    except OSError:
        if os.name != "nt":
            raise
        pytest.skip("symbolic links cannot be created on this Windows account")


def _make_alias(link: Path, target: Path) -> None:
    """Give the directory `target` a second name: a symbolic link on POSIX,
    a junction (which needs no privilege) on Windows."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class TestVerifyConfinement:
    """verify opens a recorded artifact path, and the chain-file path it
    builds from issue.number, only inside the directory that path resolves
    against. A path that leaves it is reported as not checked, and the whole
    verdict (stdout, stderr, exit code, in every mode) is the same whatever
    is at the outside location."""

    ARTIFACT_OUTSIDE = "Artifact path outside the project root, not checked: "
    CHAIN_OUTSIDE = ("Chain file path outside the project root, not checked. "
                     "Cannot verify chain integrity.")
    MD_INCOMPLETE = "## \u26a0\ufe0f VERIFIED (incomplete \u2014 evidence missing)"
    MD_STRICT_FAILED = "**FAILED under --strict:**"

    def _assert_artifact_outside(self, verdicts, recorded: str) -> None:
        msg = self.ARTIFACT_OUTSIDE + recorded
        json_lenient, json_strict, md_lenient, md_strict = verdicts
        assert [v[0] for v in verdicts] == [0, 1, 0, 1], recorded
        lenient = json.loads(json_lenient[1])
        strict = json.loads(json_strict[1])
        assert (lenient["verified"], lenient["errors"],
                lenient["warnings"]) == (True, [], [msg])
        assert (strict["verified"], strict["errors"],
                strict["warnings"]) == (False, ["[strict] " + msg], [])
        for output, status in ((lenient, "warn"), (strict, "fail")):
            assert [output[k] for k in ("artifacts_checked", "artifacts_missing",
                                        "artifacts_tampered")] == [0, 1, 0]
            assert output["complete"] is False
            row = next(c for c in output["checks"] if c["name"] == "artifacts")
            assert (row["status"], row["detail"]) == (status, "1 missing, 0 checked")
        for _, out, _ in (md_lenient, md_strict):
            assert out.splitlines()[0] == self.MD_INCOMPLETE
            rows = [ln for ln in out.splitlines() if ln.startswith("| `")]
            assert len(rows) == 1 and rows[0].endswith("| outside |"), rows
            assert "TAMPER" not in out
        assert self.MD_STRICT_FAILED not in md_lenient[1]
        assert self.MD_STRICT_FAILED in md_strict[1]

    def _assert_chain_outside(self, verdicts) -> None:
        json_lenient, json_strict, md_lenient, md_strict = verdicts
        assert [v[0] for v in verdicts] == [0, 1, 0, 1]
        lenient = json.loads(json_lenient[1])
        strict = json.loads(json_strict[1])
        assert (lenient["verified"], lenient["errors"],
                lenient["warnings"]) == (True, [], [self.CHAIN_OUTSIDE])
        assert (strict["verified"], strict["errors"], strict["warnings"]) == (
            False, ["[strict] " + self.CHAIN_OUTSIDE], [])
        for output, status, detail in (
                (lenient, "warn", self.CHAIN_OUTSIDE),
                (strict, "fail", "[strict] " + self.CHAIN_OUTSIDE)):
            checks = {c["name"]: c for c in output["checks"]}
            assert (checks["chain_hash"]["status"],
                    checks["chain_hash"]["detail"]) == (status, detail)
            assert checks["chain_linkage"]["status"] == "skipped"
            assert output["complete"] is False
            assert [output["bundle"][k] for k in (
                "chain_length", "first_timestamp", "last_timestamp",
                "commit_sha")] == [None, None, None, None]
            # The artifact is still checked: only the chain is refused.
            assert output["artifacts_checked"] == 1
        for _, out, _ in (md_lenient, md_strict):
            assert out.splitlines()[0] == self.MD_INCOMPLETE
            assert "### Provenance timeline" not in out
            assert "Chain file not found" not in out
            assert "TAMPER" not in out
        for _, out, err in verdicts:
            # Nothing of the outside chain is echoed (its finalize block
            # carries this commit id).
            assert "c" * 40 not in out + err

    def test_verify_confines_recorded_paths(self, tmp_path, monkeypatch, capsys):
        """Replaces test_verify_resolves_recorded_paths_as_given, which pinned
        the unconfined behaviour of v1.4.0 and earlier. A recorded path that
        leaves the project is never opened: it is one "not checked" warning
        (an error under --strict), counted as missing, and the verdict is
        byte-identical whether the outside target matches, mismatches, is
        absent, or is a directory."""
        outside = tmp_path / "outside" / "secret.txt"
        outside.parent.mkdir()
        spellings = [outside.as_posix(), "../../outside/secret.txt"]
        if os.name == "nt":
            spellings += [str(outside), "..\\..\\outside\\secret.txt"]
        bare = tmp_path / "bare" / "issue-1.rpack"
        bare.parent.mkdir()
        for i, recorded in enumerate(spellings):
            proj = tmp_path / str(i) / "proj"
            rpack = _deploy_v12_project(proj)
            _record_one_artifact(rpack, recorded)
            # A second copy outside any .forgeproof/, verified from the
            # project: the anchor is the copy's directory, and the cwd
            # fallback has its own root.
            shutil.copyfile(rpack, bare)
            monkeypatch.chdir(proj)
            for argv in (["--rpack", str(rpack)], ["--rpack", str(bare)]):
                self._assert_artifact_outside(_one_verdict_in_every_state(
                    argv, outside, _OUTSIDE_STATES, monkeypatch, capsys,
                    untouched=outside.parent), recorded)

        if os.name == "nt":
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            drive = next(chr(65 + i) for i in range(25, 1, -1)
                         if not mask >> i & 1)
            for i, recorded in enumerate((f"{drive}:x",
                                          f"{drive}:/forgeproof-test/x")):
                proj = tmp_path / f"drive-{i}" / "proj"
                rpack = _deploy_v12_project(proj)
                _record_one_artifact(rpack, recorded)
                monkeypatch.chdir(proj)
                self._assert_artifact_outside(
                    _verify_four_modes(["--rpack", str(rpack)], capsys), recorded)

        # The chain-file leg: the only chain file lives OUTSIDE the project,
        # and a string issue.number steers the path to it. (POSIX resolves
        # "chain-1/.." only if that directory exists; Windows needs nothing.)
        proj = tmp_path / "chain" / "proj"
        rpack = _deploy_v12_project(proj)
        (proj / ".forgeproof" / "chain-1").mkdir()
        stolen = tmp_path / "outside" / "stolen.json"
        chain = proj / ".forgeproof" / "chain-1.json"
        chain_bytes = chain.read_bytes()
        chain.unlink()
        _resign(rpack, lambda b: b["issue"].update(
            number="1/../../../../outside/stolen"))
        monkeypatch.chdir(proj)
        self._assert_chain_outside(_one_verdict_in_every_state(
            ["--rpack", str(rpack)], stolen,
            (chain_bytes, b"[]\n", None, _A_DIRECTORY), monkeypatch, capsys,
            untouched=stolen.parent))

        # The chain file's root is .forgeproof/, not the project: a number
        # that leaves .forgeproof/ and lands in the project root is outside
        # too, whatever is there.
        _resign(rpack, lambda b: b["issue"].update(number="1/../../stolen"))
        self._assert_chain_outside(_one_verdict_in_every_state(
            ["--rpack", str(rpack)], proj / "stolen.json",
            (chain_bytes, b"[]\n", b"not a chain", None, _A_DIRECTORY),
            monkeypatch, capsys, untouched=proj / "stolen.json"))

    def test_confinement_preserves_genuine_paths(
            self, tmp_path, monkeypatch, capsys):
        """A path is judged by where it leads, not by how it is spelled:
        every shape a genuine bundle can carry verifies as it did before, in
        every layout (in .forgeproof/, cwd elsewhere, --project-root, and the
        pre-v1.2.0 cwd fallback)."""
        def green(argv: list[str], label: str) -> None:
            for code, out, _ in _verify_four_modes(argv, capsys)[:2]:
                output = json.loads(out)
                assert (code, output["errors"], output["warnings"]) == (
                    0, [], []), (label, argv)
                assert (output["artifacts_checked"], output["artifacts_missing"],
                        output["complete"]) == (1, 0, True), (label, argv)

        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        artifact = proj / "src" / "anchored.py"
        shapes = [artifact.as_posix(), "./src/anchored.py",
                  "src/../src/anchored.py"]
        if os.name == "nt":
            # The last one climbs above the root and comes back: Windows
            # collapses `..` as text, so nothing outside is ever asked for.
            shapes += [str(artifact), str(artifact)[0].lower() + str(artifact)[1:],
                       str(artifact).upper(), "src\\anchored.py",
                       "../absent/../proj/src/anchored.py"]
        bare = tmp_path / "bare" / "issue-1.rpack"
        bare.parent.mkdir()
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        for recorded in shapes:
            _resign(rpack, lambda b: b["artifacts"][0].update(path=recorded))
            shutil.copyfile(rpack, bare)
            monkeypatch.chdir(proj)
            green(["--rpack", str(rpack)], recorded)
            green(["--rpack", str(bare)], recorded)
            monkeypatch.chdir(elsewhere)
            green(["--rpack", str(rpack)], recorded)
            green(["--rpack", str(bare), "--project-root", str(proj)], recorded)
            green(["--rpack", str(bare), "--project-root",
                   os.path.join("..", "proj")], recorded)

        # A string issue number that stays inside .forgeproof/.
        (proj / ".forgeproof" / "chain-x").mkdir()
        _resign(rpack, lambda b: (
            b["artifacts"][0].update(path="src/anchored.py"),
            b["issue"].update(number="x/../chain-1")))
        monkeypatch.chdir(proj)
        green(["--rpack", str(rpack)], "x/../chain-1")

        # A path no filesystem can represent stays "not found".
        nul = "src/a\x00b"
        _resign(rpack, lambda b: (
            b["artifacts"][0].update(path=nul), b["issue"].update(number=1)))
        lenient, strict = _verify_four_modes(["--rpack", str(rpack)], capsys)[:2]
        assert (lenient[0], json.loads(lenient[1])["warnings"]) == (
            0, ["Artifact not found: " + nul])
        assert (strict[0], json.loads(strict[1])["errors"]) == (
            1, ["[strict] Artifact not found: " + nul])

    def test_outside_messages_are_never_tamper_class(
            self, tmp_path, monkeypatch, capsys):
        """An outside path is missing evidence, never evidence of alteration:
        neither message matches a tamper marker, and a recorded path that
        itself spells one out cannot turn the report into a tamper verdict."""
        for message in (self.ARTIFACT_OUTSIDE, self.CHAIN_OUTSIDE):
            assert [m for m in fp.TAMPER_ERROR_MARKERS if m in message] == []

        proj = tmp_path / "w" / "proj"
        rpack = _deploy_v12_project(proj)
        (proj / ".forgeproof" / "chain-1").mkdir()
        hostile = "../../Artifact tampered hash mismatch"

        def both_outside(bundle: dict) -> None:
            bundle["artifacts"] = [{"path": hostile, "operation": "modify",
                                    "sha256": _OUTSIDE_SHA256}]
            bundle["issue"]["number"] = "1/../../../../stolen"
        _resign(rpack, both_outside)
        monkeypatch.chdir(proj)
        json_lenient, json_strict, md_lenient, md_strict = _verify_four_modes(
            ["--rpack", str(rpack)], capsys)
        messages = [self.CHAIN_OUTSIDE, self.ARTIFACT_OUTSIDE + hostile]
        lenient = json.loads(json_lenient[1])
        strict = json.loads(json_strict[1])
        assert (json_lenient[0], lenient["errors"], lenient["warnings"]) == (
            0, [], messages)
        assert (json_strict[0], strict["errors"], strict["warnings"]) == (
            1, ["[strict] " + m for m in messages], [])
        for _, out, _ in (md_lenient, md_strict):
            assert out.splitlines()[0] == self.MD_INCOMPLETE
            assert "TAMPER DETECTED" not in out

    def test_unc_path_reaches_no_filesystem_call(
            self, tmp_path, monkeypatch, capsys):
        """A recorded path that names a network host is refused on its
        spelling alone. On Windows, merely asking whether such a path exists
        opens a session to the host, so nothing that could open it is ever
        handed that name."""
        spellings = ["//" + _PROBE_HOST + "/share/x"]
        if os.name == "nt":
            spellings.append("\\\\" + _PROBE_HOST + "\\share\\x")
        for i, recorded in enumerate(spellings):
            proj = tmp_path / str(i) / "proj"
            rpack = _deploy_v12_project(proj)
            _record_one_artifact(rpack, recorded)
            monkeypatch.chdir(proj)
            with monkeypatch.context() as patched:
                _watch_filesystem(patched, forbidden=_PROBE_HOST)
                verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
            self._assert_artifact_outside(verdicts, recorded)

    def test_root_spelled_through_an_alias(self, tmp_path, monkeypatch, capsys):
        """A candidate is inside when its spelling is inside the root as
        given OR the root resolved, so a root reached through an alias still
        finds a canonical absolute path (a v1.0.x shape). The opposite
        spelling, an alias path under a canonical root, is outside: it is
        refused on spelling alone and never looked at."""
        proj = tmp_path / "real" / "proj"
        rpack = _deploy_v12_project(proj)
        artifact = proj / "src" / "anchored.py"
        link = tmp_path / "link"
        _make_alias(link, tmp_path / "real")
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)

        _resign(rpack, lambda b: b["artifacts"][0].update(
            path=artifact.as_posix()))
        aliased = link / "proj" / ".forgeproof" / "issue-1.rpack"
        for code, out, _ in _verify_four_modes(["--rpack", str(aliased)],
                                               capsys)[:2]:
            output = json.loads(out)
            assert (code, output["errors"], output["warnings"]) == (0, [], [])
            assert (output["artifacts_checked"], output["complete"]) == (1, True)

        through_alias = (link / "proj" / "src" / "anchored.py").as_posix()
        _resign(rpack, lambda b: b["artifacts"][0].update(path=through_alias))
        self._assert_artifact_outside(_one_verdict_in_every_state(
            ["--rpack", str(rpack)], artifact,
            (b"ANSWER = 42\n", b"ANSWER = 43\n", None, _A_DIRECTORY),
            monkeypatch, capsys, forbidden=str(link)), through_alias)

    def test_link_leaving_the_root_is_refused_before_it_is_followed(
            self, tmp_path, monkeypatch, capsys):
        """A symbolic link inside the project whose target is outside is read
        (os.readlink) and refused; nothing is asked of the target. That
        includes the POSIX shape `link/../file`, which reads as inside when
        `..` is collapsed as text but is opened by the system in the parent
        of the link's target: what is judged is the path that would be
        opened."""
        def cases(outside: Path):
            # (recorded path, [(link under src/, its target, is a directory)])
            secret = outside / "secret.txt"
            climb = os.path.join("..", "..", "outside", "secret.txt")
            yield "src/link.txt", [("link.txt", secret, False)]
            yield "src/rel.txt", [("rel.txt", climb, False)]
            yield "src/dir/secret.txt", [("dir", outside, True)]
            yield "src/a.txt", [("a.txt", "b.txt", False),
                                ("b.txt", secret, False)]
            if os.name != "nt":
                yield "src/sub/../secret.txt", [("sub", outside / "sub", True)]
                # A link to the root itself stays inside; the `..` after it
                # is what leaves.
                yield "src/up/../outside/secret.txt", [
                    ("up", outside.parent / "proj", True)]

        for i in range(len(list(cases(tmp_path)))):
            outside = tmp_path / str(i) / "outside"
            (outside / "sub").mkdir(parents=True)
            recorded, links = list(cases(outside))[i]
            proj = tmp_path / str(i) / "proj"
            rpack = _deploy_v12_project(proj)
            for name, target, directory in links:
                _symlink_or_skip(proj / "src" / name, target, directory)
            _record_one_artifact(rpack, recorded)
            monkeypatch.chdir(proj)
            self._assert_artifact_outside(_one_verdict_in_every_state(
                ["--rpack", str(rpack)], outside / "secret.txt",
                _OUTSIDE_STATES, monkeypatch, capsys, untouched=outside),
                recorded)

        # The chain file itself is a link out of .forgeproof/.
        proj = tmp_path / "chain" / "proj"
        rpack = _deploy_v12_project(proj)
        outside = tmp_path / "chain" / "outside"
        outside.mkdir()
        chain = proj / ".forgeproof" / "chain-1.json"
        chain_bytes = chain.read_bytes()
        chain.unlink()
        _symlink_or_skip(chain, outside / "stolen.json")
        monkeypatch.chdir(proj)
        self._assert_chain_outside(_one_verdict_in_every_state(
            ["--rpack", str(rpack)], outside / "stolen.json",
            (chain_bytes, b"[]\n", None, _A_DIRECTORY), monkeypatch, capsys,
            untouched=outside))

    def test_forgeproof_directory_leading_out_of_the_project_is_outside(
            self, tmp_path, monkeypatch, capsys):
        """The chain file is confined to the project as well as to its
        .forgeproof directory. A .forgeproof that is itself a link to another
        project's would otherwise hand a bundle that project's chain: its
        timeline, its length, its commit id."""
        orig = tmp_path / "orig"
        rpack = _deploy_v12_project(orig)
        chain_bytes = (orig / ".forgeproof" / "chain-1.json").read_bytes()
        other = tmp_path / "other" / ".forgeproof"
        other.mkdir(parents=True)
        site = tmp_path / "site"
        (site / "src").mkdir(parents=True)
        shutil.copyfile(rpack, site / "issue-1.rpack")
        shutil.copyfile(orig / "src" / "anchored.py", site / "src" / "anchored.py")
        _make_alias(site / ".forgeproof", other)
        monkeypatch.chdir(site)
        # The link (a junction on Windows) is read and refused: nothing is
        # asked of the directory it names.
        self._assert_chain_outside(_one_verdict_in_every_state(
            ["--rpack", str(site / "issue-1.rpack")], other / "chain-1.json",
            (chain_bytes, b"[]\n", None, _A_DIRECTORY), monkeypatch, capsys,
            untouched=other))

    def test_forgeproof_directory_link_is_read_before_anything_resolves_it(
            self, tmp_path, monkeypatch, capsys):
        """os.path.realpath on Windows opens what it resolves, so a
        .forgeproof that is a link to a network share has to be refused by
        reading the link, before its path is handed to realpath. The link is
        simulated: no real one may point at a host."""
        orig = tmp_path / "orig"
        rpack = _deploy_v12_project(orig)
        site = tmp_path / "site"
        (site / "src").mkdir(parents=True)
        shutil.copyfile(rpack, site / "issue-1.rpack")
        shutil.copyfile(orig / "src" / "anchored.py", site / "src" / "anchored.py")
        link = os.path.normcase(str(site / ".forgeproof"))
        target = ("\\\\?\\UNC\\" + _PROBE_HOST + "\\share\\x" if os.name == "nt"
                  else "/" + _PROBE_HOST + "/share/x")
        monkeypatch.chdir(site)
        with monkeypatch.context() as patched:
            seen = _watch_filesystem(patched, forbidden=_PROBE_HOST)
            patched.setattr(os.path, "islink", lambda path: (
                os.path.normcase(os.path.abspath(path)) == link))
            patched.setattr(os, "readlink", lambda path: target)
            verdicts = _verify_four_modes(
                ["--rpack", str(site / "issue-1.rpack")], capsys)
        self._assert_chain_outside(verdicts)
        assert [call for call in seen
                if call[0] == "realpath" and ".forgeproof" in call[1]] == []

    def test_resolved_location_is_judged_when_the_walk_sees_no_link(
            self, tmp_path, monkeypatch, capsys):
        """Step 3 stands on its own. With the walk blinded (as it is to a
        reparse point that is neither a symbolic link nor a junction), a
        directory link still cannot lead out, because the resolved location
        of the path is judged before anything is opened."""
        outside = tmp_path / "outside"
        outside.mkdir()
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        _make_alias(proj / "src" / "jn", outside)
        _record_one_artifact(rpack, "src/jn/secret.txt")
        monkeypatch.chdir(proj)
        verdicts = []
        for state in _OUTSIDE_STATES:
            _place(outside / "secret.txt", state)
            with monkeypatch.context() as patched:
                seen = _watch_filesystem(patched)
                patched.setattr(fp, "_is_link", lambda path: False)
                verdicts.append(
                    _verify_four_modes(["--rpack", str(rpack)], capsys))
            # Resolving looks at where the link leads (on Windows it opens a
            # handle there); the engine neither reads the target nor asks
            # whether it exists.
            assert [call for call in _reaching(seen, outside) if call[0] in (
                "open", "stat", "exists", "is_file")] == []
        assert all(v == verdicts[0] for v in verdicts)
        self._assert_artifact_outside(verdicts[0], "src/jn/secret.txt")

    @pytest.mark.skipif(os.name == "nt",
                        reason="Windows collapses `..` as text before it opens a path")
    def test_climb_above_the_root_and_back_is_outside_on_posix(
            self, tmp_path, monkeypatch, capsys):
        """POSIX opens a path one component at a time, so
        `../probe/../proj/src/x` resolves only if the directory `../probe`
        exists: opening it would tell a hostile bundle what is outside the
        project. A recorded path that climbs above its root is outside even
        though its collapsed spelling comes back in, and the verdict is the
        same whatever is at the place it passes through."""
        base = tmp_path / "w"
        proj = base / "proj"
        rpack = _deploy_v12_project(proj)
        (proj / ".forgeproof" / "chain-1").mkdir()
        probe = base / "probe"
        monkeypatch.chdir(proj)

        def verdicts_across_probe_states(where: Path) -> list:
            return _one_verdict_in_every_state(
                ["--rpack", str(rpack)], where,
                (_A_DIRECTORY, None, b"a file\n"), monkeypatch, capsys,
                untouched=where)

        for recorded in ("../probe/../proj/src/anchored.py",
                         f"{base.as_posix()}/probe/../proj/src/anchored.py",
                         "../proj/src/anchored.py"):
            _resign(rpack, lambda b: b["artifacts"][0].update(path=recorded))
            self._assert_artifact_outside(
                verdicts_across_probe_states(probe), recorded)

        # The chain-file name climbs out of .forgeproof/ and comes back.
        _resign(rpack, lambda b: (
            b["artifacts"][0].update(path="src/anchored.py"),
            b["issue"].update(number="1/../../probe/../.forgeproof/chain-1")))
        self._assert_chain_outside(verdicts_across_probe_states(proj / "probe"))

    @pytest.mark.skipif(os.name == "nt",
                        reason="Windows does not let a working directory be removed")
    def test_removed_working_directory_is_not_a_crash(
            self, tmp_path, monkeypatch, capsys):
        """With the working directory gone the cwd fallback has no root, so
        nothing resolves there; the anchored lookup works as it always did."""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        gone = tmp_path / "gone"
        gone.mkdir()
        monkeypatch.chdir(gone)
        gone.rmdir()
        for code, out, _ in _verify_four_modes(["--rpack", str(rpack)],
                                               capsys)[:2]:
            output = json.loads(out)
            assert (code, output["errors"], output["warnings"]) == (0, [], [])
            assert (output["artifacts_checked"], output["complete"]) == (1, True)
        (proj / "src" / "anchored.py").unlink()
        code, out, _ = _verify_four_modes(["--rpack", str(rpack)], capsys)[0]
        assert (code, json.loads(out)["warnings"]) == (
            0, ["Artifact not found: src/anchored.py"])

    def test_link_inside_the_root_is_followed(self, tmp_path, monkeypatch, capsys):
        """Links that stay inside the project are not an escape: an artifact
        reached through two of them is checked as before."""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        _symlink_or_skip(proj / "src" / "alias.py", "anchored.py")
        _symlink_or_skip(proj / "src" / "again.py", "alias.py")
        _resign(rpack, lambda b: b["artifacts"][0].update(path="src/again.py"))
        monkeypatch.chdir(proj)
        for code, out, _ in _verify_four_modes(["--rpack", str(rpack)],
                                               capsys)[:2]:
            output = json.loads(out)
            assert (code, output["errors"], output["warnings"],
                    output["artifacts_checked"]) == (0, [], [], 1)

    @pytest.mark.skipif(os.name != "nt",
                        reason="spellings os.readlink returns on Windows")
    def test_link_walk_reads_windows_target_forms(self, tmp_path, monkeypatch):
        """On Windows os.readlink returns a target in the \\\\?\\ namespace,
        and a link to a share as \\\\?\\UNC\\host\\share. Both are judged as
        the ordinary path they name, and a target on another host is refused
        without any call that could contact it (os.path.realpath on Windows
        opens what it resolves, so the link is read first). The links here
        are simulated: creating real ones needs a privilege."""
        proj = tmp_path / "proj"
        (proj / "src").mkdir(parents=True)
        real = proj / "src" / "real.txt"
        real.write_bytes(_OUTSIDE_SECRET)
        outside = tmp_path / "outside" / "secret.txt"
        outside.parent.mkdir()
        outside.write_bytes(_OUTSIDE_SECRET)
        link = proj / "src" / "link.txt"
        host = _PROBE_HOST + "\\share\\x"
        targets = {
            "\\\\?\\" + str(real): True,
            "real.txt": True,
            "\\\\?\\" + str(outside): False,
            str(outside): False,
            "..\\..\\outside\\secret.txt": False,
            "\\\\" + host: False,
            # Every way a \\?\ target can name a host or a volume. Only a
            # drive letter or UNC (in any case) is read as an ordinary path;
            # the rest is outside without being resolved.
            "\\\\?\\UNC\\" + host: False,
            "\\\\?\\unc\\" + host: False,
            "\\\\?\\Unc\\" + host: False,
            "\\\\?\\GLOBALROOT\\Device\\Mup\\" + host: False,
            "\\\\?\\GLOBALROOT\\Device\\LanmanRedirector\\" + host: False,
            "\\\\?\\GLOBAL\\UNC\\" + host: False,
            "\\\\?\\Volume{00000000-0000-0000-0000-000000000000}\\x": False,
            "\\\\?\\" + str(real)[:2] + "x": False,
            "\\\\.\\UNC\\" + host: False,
            "\\??\\UNC\\" + host: False,
        }
        roots = fp._root_forms(proj)
        for target, expected in targets.items():
            with monkeypatch.context() as patched:
                seen = _watch_filesystem(patched, forbidden=_PROBE_HOST)
                patched.setattr(os.path, "islink", lambda path: (
                    os.path.normcase(path) == os.path.normcase(str(link))))
                patched.setattr(os, "readlink", lambda path, target=target: target)
                assert fp._confined(roots, link, Path("src/link.txt")) is expected, target
            assert _reaching(seen, outside.parent) == [], target
            if not expected:
                # Refused by reading the link: nothing resolved it.
                assert [c for c in seen if c[0] == "realpath"] == [], target

        # A project that itself lives on a share: \\?\UNC\host\share, in any
        # case, is the same place as \\host\share. Nothing here may reach
        # the filesystem.
        share = "\\\\" + _PROBE_HOST + "\\share"
        roots = (os.path.normcase(share + "\\proj\\"),) * 3
        link = share + "\\proj\\src\\link.txt"
        for target, expected in (
                ("\\\\?\\UNC\\" + _PROBE_HOST + "\\share\\proj\\src\\real.txt", True),
                ("\\\\?\\unc\\" + _PROBE_HOST + "\\share\\proj\\src\\real.txt", True),
                ("\\\\?\\UNC\\" + _PROBE_HOST + "\\other\\x", False),
                ("\\\\?\\C:\\proj\\src\\real.txt", False)):
            with monkeypatch.context() as patched:
                _watch_filesystem(patched, forbidden=_PROBE_HOST)
                # The project is fictional, so the engine's own question
                # ("is this component a link?") is answered here.
                patched.setattr(fp, "_is_link", lambda path: (
                    os.path.normcase(path) == os.path.normcase(link)))
                patched.setattr(os, "readlink", lambda path, target=target: target)
                patched.setattr(os.path, "realpath", os.path.abspath)
                assert fp._confined(roots, Path(link),
                                    Path("src/link.txt")) is expected, target

    @pytest.mark.skipif(os.name != "nt", reason="a colon names a drive or a "
                        "stream only on Windows")
    def test_component_that_looks_like_a_drive_is_walked_as_a_name(
            self, tmp_path, monkeypatch):
        """`src\\d:s` is the stream `s` of `src\\d`, and os.path.join would
        take `d:s` for a path on drive D. The walk joins components with the
        separator alone, so a one-letter link is still seen before anything
        resolves it, and nothing is asked of another drive."""
        proj = tmp_path / "proj"
        (proj / "src" / "sub").mkdir(parents=True)
        monkeypatch.chdir(proj)
        roots = fp._root_forms(Path("."))
        inside_proj = os.path.normcase(str(proj)) + "\\"

        # src\d is (simulated) a link to a share; the system reports the
        # link for the plain name and for any stream spelling of it.
        link = os.path.normcase(str(proj / "src" / "d"))

        def is_the_link(path) -> bool:
            spelled = os.path.normcase(os.path.abspath(path))
            return spelled == link or spelled.startswith(link + ":")
        for recorded in ("src/d", "src/d:s", "src/d::$DATA", "src/d:s/more",
                         "src/D::$INDEX_ALLOCATION/x"):
            candidate = Path(recorded)
            with monkeypatch.context() as patched:
                seen = _watch_filesystem(patched, forbidden=_PROBE_HOST)
                patched.setattr(os.path, "islink", is_the_link)
                patched.setattr(os, "readlink", lambda path: (
                    "\\\\?\\UNC\\" + _PROBE_HOST + "\\share\\f"))
                assert fp._confined(roots, candidate, candidate) is False, recorded
            assert [c for c in seen if c[0] == "realpath"] == [], recorded

        # No link at all: every call the walk makes stays under the project.
        for recorded in ("src/d:secret.txt", "src/d:/Windows/win.ini",
                         "src/d:", "src/sub/q:x/y"):
            candidate = Path(recorded)
            with monkeypatch.context() as patched:
                seen = _watch_filesystem(patched)
                fp._confined(roots, candidate, candidate)
            assert [c for c in seen if c[0] in ("lstat", "islink", "readlink")
                    and not os.path.normcase(os.path.abspath(c[1])).startswith(
                        inside_proj)] == [], recorded

    def test_junction_leaving_the_root_is_read_and_refused(
            self, tmp_path, monkeypatch, capsys):
        """A Windows junction is not a symbolic link (os.path.islink says
        no), but it names another place just the same. The walk reads it
        like a link, so nothing is asked of the directory it names. One that
        stays inside the project is followed as before. (Elsewhere the
        directory link is a symbolic link.)"""
        outside = tmp_path / "outside"
        outside.mkdir()
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        _make_alias(proj / "src" / "jn", outside)
        _record_one_artifact(rpack, "src/jn/secret.txt")
        monkeypatch.chdir(proj)
        self._assert_artifact_outside(_one_verdict_in_every_state(
            ["--rpack", str(rpack)], outside / "secret.txt", _OUTSIDE_STATES,
            monkeypatch, capsys, untouched=outside), "src/jn/secret.txt")

        (proj / "lib").mkdir()
        shutil.copyfile(proj / "src" / "anchored.py", proj / "lib" / "anchored.py")
        _make_alias(proj / "src" / "in", proj / "lib")
        _resign(rpack, lambda b: b.update(artifacts=[{
            "path": "src/in/anchored.py", "operation": "create",
            "sha256": fp.sha256_file(proj / "lib" / "anchored.py")}]))
        for code, out, _ in _verify_four_modes(["--rpack", str(rpack)],
                                               capsys)[:2]:
            output = json.loads(out)
            assert (code, output["errors"], output["warnings"],
                    output["artifacts_checked"]) == (0, [], [], 1)

    def test_error_while_judging_means_outside(
            self, tmp_path, monkeypatch, capsys):
        """An OSError from resolving the candidate, or from reading a link,
        means the path is outside: never inside, and never a traceback. The
        file here is the genuine in-project artifact, so "inside" would be
        visible as a checked artifact."""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        artifact = proj / "src" / "anchored.py"
        monkeypatch.chdir(proj)
        roots = fp._root_forms(proj)
        real_realpath = os.path.realpath

        def realpath_refuses(path, *args, **kwargs):
            if os.path.basename(path) == "anchored.py":
                raise PermissionError(13, "Permission denied")
            return real_realpath(path, *args, **kwargs)

        def readlink_refuses(path):
            raise PermissionError(13, "Permission denied")

        for patches in (
                [(os.path, "realpath", realpath_refuses)],
                [(os.path, "islink", lambda path: (
                    os.path.basename(path) == "anchored.py")),
                 (os, "readlink", readlink_refuses)]):
            with monkeypatch.context() as patched:
                for owner, name, fake in patches:
                    patched.setattr(owner, name, fake)
                assert fp._confined(roots, artifact,
                                    Path("src/anchored.py")) is False, patches
                verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
            self._assert_artifact_outside(verdicts, "src/anchored.py")

    @pytest.mark.skipif(os.name != "nt", reason="share roots are a Windows form")
    def test_project_at_a_share_root_or_a_drive_root(
            self, tmp_path, monkeypatch, capsys):
        """A root that is the root of a share, or of a drive, contains its
        children like any other directory. (Only this machine's own
        administrative share is used.)"""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        artifact = proj / "src" / "anchored.py"
        from_root = artifact.relative_to(artifact.anchor)
        bare = tmp_path / "bare" / "issue-1.rpack"
        bare.parent.mkdir()
        _resign(rpack, lambda b: b["artifacts"][0].update(
            path=from_root.as_posix()))
        shutil.copyfile(rpack, bare)
        # cwd = project: the chain is found there, and the recorded path
        # (spelled from the drive root) can only be found at the anchor.
        monkeypatch.chdir(proj)

        drive_root = Path(artifact.anchor)
        assert fp._confined(fp._root_forms(drive_root), drive_root / from_root,
                            from_root) is True
        share = "\\\\localhost\\" + artifact.drive[0] + "$"
        if not os.path.isdir(share):
            pytest.skip(f"the administrative share {share} is not reachable here")
        spellings = (share, share + "\\", share.replace("\\", "/"),
                     "\\\\?\\UNC\\" + share[2:])
        for root in spellings:
            assert fp._confined(fp._root_forms(Path(root)), Path(root) / from_root,
                                from_root) is True, root
        for root in (artifact.anchor, *spellings[:3]):
            for code, out, _ in _verify_four_modes(
                    ["--rpack", str(bare), "--project-root", root], capsys)[:2]:
                output = json.loads(out)
                assert (code, output["errors"], output["warnings"]) == (
                    0, [], []), root
                assert (output["artifacts_checked"],
                        output["complete"]) == (1, True), root

    @pytest.mark.skipif(os.name != "nt", reason="Windows path normalization")
    def test_directory_name_ending_in_a_space_stays_not_found(
            self, tmp_path, monkeypatch, capsys):
        """os.path.realpath can answer in the \\\\?\\ namespace (it does for a
        directory component that ends in a space or a dot when the file is
        absent). That is still a place inside the project, so the artifact
        is "not found" as before, not "outside"."""
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        monkeypatch.chdir(proj)
        for recorded in ("src /anchored.py", "src ./anchored.py",
                         "src/. /anchored.py"):
            _resign(rpack, lambda b: b["artifacts"][0].update(path=recorded))
            lenient, strict = _one_verdict_in_every_state(
                ["--rpack", str(rpack)], proj / "src" / "anchored.py",
                (None, b"ANSWER = 42\n"), monkeypatch, capsys)[:2]
            assert (lenient[0], json.loads(lenient[1])["warnings"]) == (
                0, ["Artifact not found: " + recorded])
            assert (strict[0], json.loads(strict[1])["errors"]) == (
                1, ["[strict] Artifact not found: " + recorded])

    @pytest.mark.skipif(os.name != "nt", reason="Windows case folding")
    def test_look_alike_of_the_root_is_outside(
            self, tmp_path, monkeypatch, capsys):
        """A sibling directory whose name differs from the root's only by a
        character that a case fold maps to an ASCII letter (KELVIN SIGN for
        `K`) is another directory: NTFS keeps the two apart. The resolved
        comparison folds ASCII case only, so a file there is outside even
        when the lexical comparison is taken in (ntpath.normcase falls back
        to str.lower, which folds the sign, where LCMapStringEx is missing).
        ASCII case spellings of the real root still match."""
        proj = tmp_path / "Kit"
        rpack = _deploy_v12_project(proj)
        twin = tmp_path / ("\u212ait")
        twin.mkdir()
        assert sorted(p.name for p in tmp_path.iterdir()) == ["Kit", "\u212ait"]
        monkeypatch.chdir(proj)

        def lower(path) -> str:
            return os.fspath(path).replace("/", "\\").lower()

        for normcase in (os.path.normcase, lower):
            recorded = str(twin / "secret.txt")
            _record_one_artifact(rpack, recorded)
            verdicts = []
            for state in _OUTSIDE_STATES:
                _place(twin / "secret.txt", state)
                with monkeypatch.context() as patched:
                    seen = _watch_filesystem(patched)
                    patched.setattr(os.path, "normcase", normcase)
                    verdicts.append(
                        _verify_four_modes(["--rpack", str(rpack)], capsys))
                assert [c for c in _reaching(seen, twin) if c[0] in (
                    "open", "stat", "exists", "is_file")] == []
            assert all(v == verdicts[0] for v in verdicts)
            self._assert_artifact_outside(verdicts[0], recorded)

            upper = str(proj / "src" / "anchored.py").upper()
            _resign(rpack, lambda b: b.update(artifacts=[{
                "path": upper, "operation": "create",
                "sha256": fp.sha256_file(proj / "src" / "anchored.py")}]))
            with monkeypatch.context() as patched:
                patched.setattr(os.path, "normcase", normcase)
                code, out, _ = _verify_four_modes(
                    ["--rpack", str(rpack)], capsys)[1]
            output = json.loads(out)
            assert (code, output["errors"], output["artifacts_checked"]) == (
                0, [], 1)

    def test_link_walk_stops_after_forty_hops(self, tmp_path, monkeypatch):
        """Forty links in a row are followed, as the Linux kernel does; a
        longer run, or a loop, is outside. The links are simulated so the
        limit is tested on every platform."""
        proj = tmp_path / "proj"
        proj.mkdir()
        roots = fp._root_forms(proj)

        def number(path) -> int:
            name = os.path.basename(path)
            return int(name[1:]) if name[:1] == "l" and name[1:].isdigit() else -1

        with monkeypatch.context() as patched:
            patched.setattr(os, "readlink", lambda path: f"l{number(path) + 1}")
            for length, expected in ((40, True), (41, False)):
                # l0 -> l1 -> ... -> l<length>, the last one not a link.
                patched.setattr(os.path, "islink", lambda path, length=length: (
                    0 <= number(path) < length))
                assert fp._confined(roots, proj / "l0", Path("l0")) is expected, length
            patched.setattr(os.path, "islink",
                            lambda path: os.path.basename(path) == "loop")
            patched.setattr(os, "readlink", lambda path: "loop")
            assert fp._confined(roots, proj / "loop", Path("loop")) is False


# ---------------------------------------------------------------------------
# v1.4.1 verify hardening: clean errors (PLAN_v1.4.1.md D4, Appendix D)
# ---------------------------------------------------------------------------

_MD_FAILED = "## \u274c VERIFICATION FAILED"
_MD_TAMPER = "## \u274c TAMPER DETECTED"
_CHECK_NAMES = ["format", "root_digest", "signature", "chain_hash",
                "chain_linkage", "artifacts", "coverage",
                "attestation", "attestation_signature", "attestation_subjects"]
_NOT_UTF8 = "forgeproof: error: bundle is not UTF-8 text ("
_CHAIN_MISMATCH = ("Chain hash mismatch: chain file has been modified since "
                   "bundle was signed")
_CHAIN_UNDECODABLE = "chain file is not decodable text"
_MALFORMED = {
    "version": "Bundle malformed: version is an array or object",
    "artifacts": "Bundle malformed: artifacts is not an array",
    "entry": "Bundle malformed: artifact entry 0 is not an object",
    "path": "Bundle malformed: artifact entry 0 has no string path",
    "sha256": "Bundle malformed: artifact entry 0 has no sha256",
    "evaluation": "Bundle malformed: evaluation is not an object",
    "uncovered": ("Bundle malformed: evaluation.uncovered_requirements is "
                  "not a list of strings"),
}


def _member(key: str, value):
    return lambda bundle: bundle.update({key: value})


def _uncovered(value):
    return lambda bundle: bundle["evaluation"].update(
        uncovered_requirements=value)


def _one_entry(**entry):
    return _member("artifacts", [{"operation": "create", **entry}])


# Appendix D, unreadable document: what is done to the bundle's bytes.
_UNDECODABLE_BUNDLES = {
    "UTF-16 with BOM": lambda raw: raw.decode("utf-8").encode("utf-16"),
    "UTF-32 with BOM": lambda raw: raw.decode("utf-8").encode("utf-32"),
    "stray 0xFF": lambda raw: raw.replace(b"Anchor test", b"Anchor \xff test", 1),
    "cp1252 0xE9": lambda raw: raw.replace(b"Anchor test", b"Anchor t\xe9st", 1),
}

# Appendix D, malformed member: (row, change to the bundle, key of the one
# error in _MALFORMED, the check row that fails).
_MALFORMED_ROWS = [
    ('version ["1.1.0"]', _member("version", ["1.1.0"]), "version", "format"),
    ('version {"a": 1}', _member("version", {"a": 1}), "version", "format"),
    ('artifacts "x"', _member("artifacts", "x"), "artifacts", "artifacts"),
    ("artifacts 5", _member("artifacts", 5), "artifacts", "artifacts"),
    ("artifacts null", _member("artifacts", None), "artifacts", "artifacts"),
    ('artifacts {"a": 1}', _member("artifacts", {"a": 1}), "artifacts", "artifacts"),
    ("artifact entry 5", _member("artifacts", [5]), "entry", "artifacts"),
    ('artifact entry "x"', _member("artifacts", ["x"]), "entry", "artifacts"),
    ("artifact entry null", _member("artifacts", [None]), "entry", "artifacts"),
    ("artifact entry without path", _one_entry(sha256="0" * 64), "path", "artifacts"),
    ("artifact entry path 5", _one_entry(path=5, sha256="0" * 64), "path", "artifacts"),
    ("no sha256, regular file present", _one_entry(path="src/anchored.py"),
     "sha256", "artifacts"),
    ("evaluation []", _member("evaluation", []), "evaluation", "coverage"),
    ("uncovered_requirements [1]", _uncovered([1]), "uncovered", "coverage"),
]


def _locale_codec(monkeypatch, codec: str) -> None:
    """Make every read_text() that names no encoding decode with `codec`, as
    it does on a machine whose locale codec that is."""
    real = Path.read_text

    def read_text(self, encoding=None, *args, **kwargs):
        return real(self, encoding or codec, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", read_text)


class TestCleanErrors:
    """Every input on which v1.4.0's verify died of an uncaught exception
    (PLAN_v1.4.1.md Appendix D; the ssh-keygen row belongs to another phase)
    gets a clean error and keeps exit code 1. A document that cannot be read
    dies with a message and no stdout; a document that parses but has a
    malformed member gets the whole verdict with one error that is not
    tamper-class. Inputs v1.4.0 answered without a traceback keep their
    answer."""

    def _deploy(self, tmp_path, monkeypatch) -> "tuple[Path, Path]":
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        monkeypatch.chdir(proj)
        return proj, rpack

    def _cli(self, proj: Path) -> "subprocess.CompletedProcess":
        """The same input through the real command line: the exit code and
        the absence of a traceback are properties of the process."""
        r = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "verify", "--rpack",
             ".forgeproof/issue-1.rpack"], cwd=proj, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 1, r.stderr
        assert "Traceback" not in r.stderr
        return r

    @pytest.mark.parametrize("row", list(_UNDECODABLE_BUNDLES))
    def test_undecodable_bundle_dies_with_a_message(
            self, tmp_path, monkeypatch, capsys, row):
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        raw = rpack.read_bytes()
        rpack.write_bytes(_UNDECODABLE_BUNDLES[row](raw))
        assert rpack.read_bytes() != raw
        for code, out, err in _verify_four_modes(["--rpack", str(rpack)], capsys):
            assert (code, out) == (1, "")
            assert err.startswith(_NOT_UTF8) and err.count("\n") == 1, err
            assert "Traceback" not in err
            assert [m for m in fp.TAMPER_ERROR_MARKERS if m in err] == []
        r = self._cli(proj)
        assert r.stdout == "" and r.stderr.startswith(_NOT_UTF8)

    @pytest.mark.parametrize("change,message,failing", [
        pytest.param(*row[1:], id=row[0]) for row in _MALFORMED_ROWS])
    def test_malformed_member_gets_a_verdict(
            self, tmp_path, monkeypatch, capsys, change, message, failing):
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        _resign(rpack, change)
        verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
        assert [v[0] for v in verdicts] == [1, 1, 1, 1]
        assert all("Traceback" not in err for _, _, err in verdicts)
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert list(output)[:7] == TestVerifyContract.LEGACY_KEYS
            assert [c["name"] for c in output["checks"]] == _CHECK_NAMES
            assert (output["verified"], output["errors"], output["warnings"]) == (
                False, [_MALFORMED[message]], [])
            row = next(c for c in output["checks"] if c["name"] == failing)
            assert (row["status"], row["detail"]) == ("fail", _MALFORMED[message])
            if failing == "artifacts":
                assert [output[k] for k in (
                    "artifacts_checked", "artifacts_missing",
                    "artifacts_tampered")] == [0, 0, 0]
            if message == "evaluation":
                assert (output["evaluation_status"],
                        output["bundle"]["evaluation_status"]) == (
                            "unknown", "unknown")
        for _, out, _ in verdicts[2:]:
            assert out.splitlines()[0] == _MD_FAILED
            assert "TAMPER" not in out
        assert json.loads(self._cli(proj).stdout)["errors"] == [_MALFORMED[message]]

    def _assert_chain_undecodable(self, verdicts) -> None:
        assert [v[0] for v in verdicts] == [1, 1, 1, 1]
        assert all("Traceback" not in err for _, _, err in verdicts)
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert list(output)[:7] == TestVerifyContract.LEGACY_KEYS
            assert [c["name"] for c in output["checks"]] == _CHECK_NAMES
            # The existing error, once, whichever read met the bad byte.
            assert (output["verified"], output["errors"], output["warnings"]) == (
                False, [_CHAIN_MISMATCH], [])
            checks = {c["name"]: (c["status"], c["detail"])
                      for c in output["checks"]}
            assert checks["chain_hash"] == (
                "fail", "chain file has been modified since bundle was signed")
            assert checks["chain_linkage"] == ("fail", _CHAIN_UNDECODABLE)
            assert output["bundle"]["chain_length"] is None
            assert output["artifacts_checked"] == 1
        for _, out, _ in verdicts[2:]:
            # The reused error is tamper-class, as it is for any chain file
            # that no longer matches the sealed hash.
            assert out.splitlines()[0] == _MD_TAMPER
            assert f"| chain_linkage | fail | {_CHAIN_UNDECODABLE} |" in out
            assert "### Provenance timeline" not in out

    @pytest.mark.parametrize("byte", [b"\x81", b"\xff"], ids=["0x81", "0xFF"])
    @pytest.mark.parametrize("codec", [None, "cp1252", "utf-8"])
    def test_undecodable_chain_file_gets_a_verdict(
            self, tmp_path, monkeypatch, capsys, byte, codec):
        """verify reads the chain file twice: under the locale codec for the
        hash, then as UTF-8 for the blocks. cp1252 decodes 0xFF and not 0x81;
        UTF-8 decodes neither. So both reads are driven on every platform by
        naming the locale codec (None: this machine's own)."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        chain = proj / ".forgeproof" / "chain-1.json"
        raw = chain.read_bytes()
        chain.write_bytes(raw.replace(b"Anchor test", b"Anchor " + byte + b" test", 1))
        assert chain.read_bytes() != raw
        if codec:
            _locale_codec(monkeypatch, codec)
        self._assert_chain_undecodable(
            _verify_four_modes(["--rpack", str(rpack)], capsys))
        if not codec:
            self._cli(proj)

    def test_chain_file_only_the_locale_codec_decodes_is_one_mismatch(
            self, tmp_path, monkeypatch, capsys):
        """A bundle can seal the hash of the text the locale codec makes of
        an undecodable chain file. The first read then finds nothing wrong
        and the second cannot decode the file: still one mismatch error, and
        never a chain_hash row that says ok."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        chain = proj / ".forgeproof" / "chain-1.json"
        chain.write_bytes(chain.read_bytes().replace(
            b"Anchor test", b"Anchor \xff test", 1))
        _locale_codec(monkeypatch, "cp1252")
        _resign(rpack, _member("chain_hash", fp.sha256_hex(chain.read_text())))
        self._assert_chain_undecodable(
            _verify_four_modes(["--rpack", str(rpack)], capsys))

    def test_read_json_file_dies_on_undecodable_bytes(self, tmp_path, capsys):
        """The shared reader serves every chain and bundle load: bytes that
        are not UTF-8 are a message and exit 1, as invalid JSON already is."""
        path = tmp_path / "chain-5.json"
        path.write_bytes(b"[\xff]")
        with pytest.raises(SystemExit) as exc_info:
            fp.read_json_file(path, "chain for issue 5")
        assert exc_info.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith(
            f"forgeproof: error: chain for issue 5 is not UTF-8 text ({path}): ")

    def test_clean_errors_leave_neighbours_unchanged(
            self, tmp_path, monkeypatch, capsys):
        """The inputs beside the crash rows, which v1.4.0 answered without a
        traceback (PLAN_v1.4.1.md E9), keep that answer: same exit code,
        errors, warnings and counters, lenient and strict."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        (proj / "src" / "adir").mkdir()
        sha = "0" * 64
        unknown = "Unknown bundle version: 5 (known: 1.0.0, 1.1.0)"
        no_chain = ("Chain file not found (None). Cannot verify chain integrity. "
                    "This is normal if verifying a bundle from another repository.")
        nul = "Artifact not found: src/a\x00b"
        absent = "Artifact not found: src/absent.py"
        # (change, errors, warnings, errors under --strict, warnings under
        # --strict, [checked, missing, tampered])
        rows = [
            (_member("version", 5), [], [unknown], [], [unknown], [1, 0, 0]),
            (_member("artifacts", {}), [], [], [], [], [0, 0, 0]),
            (_member("artifacts", ""), [], [], [], [], [0, 0, 0]),
            (_one_entry(path="src/a\x00b", sha256=sha),
             [], [nul], ["[strict] " + nul], [], [0, 1, 0]),
            (_one_entry(path="", sha256=sha),
             ["Artifact is not a file: "], [], ["Artifact is not a file: "], [],
             [0, 0, 1]),
            (_one_entry(path="src/absent.py"),
             [], [absent], ["[strict] " + absent], [], [0, 1, 0]),
            (_one_entry(path="src/adir"),
             ["Artifact is not a file: src/adir"], [],
             ["Artifact is not a file: src/adir"], [], [0, 0, 1]),
            (_one_entry(path="src/anchored.py", sha256=5),
             ["Artifact tampered: src/anchored.py hash mismatch"], [],
             ["Artifact tampered: src/anchored.py hash mismatch"], [], [1, 0, 1]),
            (_member("issue", [1]),
             [], [no_chain], ["[strict] " + no_chain], [], [1, 0, 0]),
            (_uncovered("ab"), [], ["Uncovered requirements: a, b"],
             [], ["Uncovered requirements: a, b"], [1, 0, 0]),
            (_uncovered({"REQ-2": 1}), [], ["Uncovered requirements: REQ-2"],
             [], ["Uncovered requirements: REQ-2"], [1, 0, 0]),
        ]
        pristine = rpack.read_bytes()

        def answers() -> list:
            found = []
            for code, out, err in _verify_four_modes(
                    ["--rpack", str(rpack)], capsys)[:2]:
                assert "Traceback" not in err
                output = json.loads(out)
                found.append((code, output["errors"], output["warnings"],
                              [output[k] for k in (
                                  "artifacts_checked", "artifacts_missing",
                                  "artifacts_tampered")]))
            return found

        for i, (change, errors, warnings, strict_errors, strict_warnings,
                counters) in enumerate(rows):
            rpack.write_bytes(pristine)
            _resign(rpack, change)
            assert answers() == [
                (1 if errors else 0, errors, warnings, counters),
                (1 if strict_errors else 0, strict_errors, strict_warnings,
                 counters)], i

        # No sha256 and a file that cannot be read: still "unreadable", since
        # the digest is only missed once there is one to compare it with.
        rpack.write_bytes(pristine)
        _resign(rpack, _one_entry(path="src/anchored.py"))
        with monkeypatch.context() as patched:
            def locked(path):
                raise OSError("locked")
            patched.setattr(fp, "sha256_file", locked)
            unreadable = ["Artifact unreadable: src/anchored.py (locked)"]
            assert answers() == [(1, unreadable, [], [0, 0, 1])] * 2

    def test_malformed_entry_adds_to_no_counter(
            self, tmp_path, monkeypatch, capsys):
        """checked, missing and tampered count the well-formed entries that
        were looked at. A malformed entry is none of the three."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        (proj / "src" / "adir").mkdir()
        sha = "0" * 64
        _resign(rpack, lambda b: b.update(artifacts=[
            5,
            b["artifacts"][0],
            {"operation": "create", "sha256": sha},
            {"path": "src/absent.py", "operation": "create", "sha256": sha},
            {"path": "src/adir", "operation": "create", "sha256": sha},
            {"path": "src/anchored.py", "operation": "create"}]))
        malformed = ["Bundle malformed: artifact entry 0 is not an object",
                     "Bundle malformed: artifact entry 2 has no string path",
                     "Bundle malformed: artifact entry 5 has no sha256"]
        json_lenient, json_strict, md_lenient, _ = _verify_four_modes(
            ["--rpack", str(rpack)], capsys)
        lenient = json.loads(json_lenient[1])
        strict = json.loads(json_strict[1])
        assert (json_lenient[0], json_strict[0]) == (1, 1)
        assert lenient["errors"] == [
            malformed[0], malformed[1], "Artifact is not a file: src/adir",
            malformed[2]]
        assert lenient["warnings"] == ["Artifact not found: src/absent.py"]
        assert strict["errors"] == [
            malformed[0], malformed[1],
            "[strict] Artifact not found: src/absent.py",
            "Artifact is not a file: src/adir", malformed[2]]
        for output in (lenient, strict):
            assert [output[k] for k in (
                "artifacts_checked", "artifacts_missing",
                "artifacts_tampered")] == [1, 1, 1]
            row = next(c for c in output["checks"] if c["name"] == "artifacts")
            assert (row["status"], row["detail"]) == ("fail", "; ".join(malformed))
        rows = [ln for ln in md_lenient[1].splitlines() if ln.startswith("| `")]
        assert [ln.split(" | ")[-1].rstrip(" |") for ln in rows] == [
            "checked", "missing", "tampered"]

    def test_artifacts_row_names_the_first_three_malformed_entries(
            self, tmp_path, monkeypatch, capsys):
        """Every malformed entry is an error; the `artifacts` row's detail
        stops at three, as the chain_linkage row's does."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        _resign(rpack, lambda b: b.update(
            artifacts=[5, "x", None, 7, b["artifacts"][0]]))
        malformed = [f"Bundle malformed: artifact entry {i} is not an object"
                     for i in range(4)]
        for code, out, _ in _verify_four_modes(["--rpack", str(rpack)], capsys)[:2]:
            output = json.loads(out)
            assert code == 1 and output["errors"] == malformed
            row = next(c for c in output["checks"] if c["name"] == "artifacts")
            assert (row["status"], row["detail"]) == (
                "fail", "; ".join(malformed[:3]))
            assert [output[k] for k in (
                "artifacts_checked", "artifacts_missing",
                "artifacts_tampered")] == [1, 0, 0]

    def test_malformed_artifacts_on_an_attested_bundle_also_fail_the_subjects(
            self, tmp_path, monkeypatch, capsys):
        """With the attestation left in place, the signed statement still
        names the artifact the malformed member no longer lists. The subject
        check says so, and that error is tamper-class: such a bundle reads
        TAMPER DETECTED, not VERIFICATION FAILED (PLAN_v1.4.1.md Step 0b
        decision 10)."""
        proj, rpack = _attested_deploy(tmp_path)
        monkeypatch.chdir(proj)
        _resign(rpack, _member("artifacts", 5))
        subjects = "Attestation subjects do not match the bundle's artifacts"
        verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
        assert [v[0] for v in verdicts] == [1, 1, 1, 1]
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert output["errors"] == [_MALFORMED["artifacts"], subjects]
            checks = {c["name"]: c["status"] for c in output["checks"]}
            assert [name for name, status in checks.items() if status != "ok"] == [
                "artifacts", "attestation_subjects"]
        for _, out, _ in verdicts[2:]:
            assert out.splitlines()[0] == _MD_TAMPER

    @pytest.mark.parametrize("lasting", [True, False], ids=["every time", "once"])
    def test_chain_file_unreadable_on_the_utf8_look(
            self, tmp_path, monkeypatch, capsys, lasting):
        """verify looks at the chain file as UTF-8 before it loads it. A file
        that cannot be read at that moment is left to the load that follows,
        which reports it as v1.4.0 did ("cannot read chain ...", exit 1, no
        traceback), or succeeds if the refusal has passed."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        real = Path.read_text
        refused = []

        def read_text(self, encoding=None, *args, **kwargs):
            if (self.name == "chain-1.json" and encoding == "utf-8-sig"
                    and (lasting or not refused)):
                refused.append(self)
                raise PermissionError(13, "Permission denied")
            return real(self, encoding, *args, **kwargs)
        monkeypatch.setattr(Path, "read_text", read_text)
        args = fp.build_parser().parse_args(["verify", "--rpack", str(rpack)])
        with pytest.raises(SystemExit) as exc_info:
            fp.cmd_verify(args)
        captured = capsys.readouterr()
        if lasting:
            assert (exc_info.value.code, captured.out) == (1, "")
            assert "forgeproof: error: cannot read chain for issue 1 (" in captured.err
            assert len(refused) == 2
        else:
            assert exc_info.value.code == 0
            assert json.loads(captured.out)["errors"] == []
            assert len(refused) == 1

    def test_malformed_messages_embed_nothing_and_are_never_tamper_class(
            self, tmp_path, monkeypatch, capsys):
        """No new string matches a tamper marker, and none carries a value
        from the bundle: a bundle whose malformed member spells out tamper
        markers gets the same fixed error, and its text appears nowhere in
        the output."""
        for message in (*_MALFORMED.values(), _CHAIN_UNDECODABLE,
                        "is not UTF-8 text"):
            assert [m for m in fp.TAMPER_ERROR_MARKERS if m in message] == []

        hostile = "Artifact tampered: hash mismatch, prev_hash, Chain hash mismatch"
        assert [m for m in fp.TAMPER_ERROR_MARKERS if m in hostile]
        rows = [
            (_member("version", [hostile]), "version", "format"),
            (_member("version", {hostile: hostile}), "version", "format"),
            (_member("artifacts", hostile), "artifacts", "artifacts"),
            (_member("artifacts", {hostile: hostile}), "artifacts", "artifacts"),
            (_member("artifacts", [hostile]), "entry", "artifacts"),
            (_member("artifacts", [[hostile]]), "entry", "artifacts"),
            (_one_entry(path=[hostile], sha256=hostile), "path", "artifacts"),
            (_one_entry(sha256=hostile, note=hostile), "path", "artifacts"),
            (_one_entry(path="src/anchored.py", note=hostile), "sha256", "artifacts"),
            (_member("evaluation", hostile), "evaluation", "coverage"),
            (_member("evaluation", [hostile]), "evaluation", "coverage"),
            (_uncovered([[hostile]]), "uncovered", "coverage"),
            (_uncovered([hostile, 1]), "uncovered", "coverage"),
        ]
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        pristine = rpack.read_bytes()
        for i, (change, message, failing) in enumerate(rows):
            rpack.write_bytes(pristine)
            _resign(rpack, change)
            verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
            assert [v[0] for v in verdicts] == [1, 1, 1, 1], i
            for _, out, err in verdicts:
                assert hostile not in out + err, i
            for _, out, _ in verdicts[:2]:
                output = json.loads(out)
                assert output["errors"] == [_MALFORMED[message]], i
                row = next(c for c in output["checks"] if c["name"] == failing)
                assert row["detail"] == _MALFORMED[message], i
            for _, out, _ in verdicts[2:]:
                assert out.splitlines()[0] == _MD_FAILED, i


# ---------------------------------------------------------------------------
# v1.4.1 verify hardening: a missing or too-old ssh-keygen is "not checked",
# not tamper (PLAN_v1.4.1.md D7, Appendix D last row)
# ---------------------------------------------------------------------------

_SIG_FAILED = "Ed25519 signature verification FAILED"
_NO_SSHKEYGEN = ("Signature not checked: ssh-keygen not found "
                 "(OpenSSH 8.1+ required)")
_OLD_SSHKEYGEN = ("Signature not checked: this ssh-keygen does not support "
                  "-Y verify (OpenSSH 8.1+ required)")
_NO_DASH_Y = ("unknown option -- Y\n"
              "usage: ssh-keygen [-q] [-b bits] [-t dsa | ecdsa | ed25519 | rsa]\n")


def _sshkeygen_calls(monkeypatch, answer=None) -> list:
    """Record every ssh-keygen call the engine makes, as (argv, kwargs).
    `answer(cmd, kwargs)` stands in for the process; with None the real one
    runs."""
    real = fp.run
    calls = []

    def run(cmd, **kwargs):
        if cmd[0] != "ssh-keygen":
            return real(cmd, **kwargs)
        calls.append((list(cmd), kwargs))
        return real(cmd, **kwargs) if answer is None else answer(cmd, kwargs)
    monkeypatch.setattr(fp, "run", run)
    return calls


class TestVerifySshKeygenCapability:
    """verify asks ssh-keygen one question, and only a working ssh-keygen
    that answers "no" is evidence of tampering. No ssh-keygen, or one from
    before OpenSSH 8.1 (no -Y), means the signature was not checked: exit 1
    as before, a verdict in place of a traceback or a false TAMPER, and the
    checks that need no ssh-keygen still run. A working ssh-keygen sees no
    change: the capability probe runs only after a signature check failed."""

    def _deploy(self, tmp_path, monkeypatch) -> "tuple[Path, Path]":
        proj, rpack = _attested_deploy(tmp_path)
        monkeypatch.chdir(proj)
        return proj, rpack

    def _assert_not_checked(self, verdicts, message: str) -> None:
        assert [v[0] for v in verdicts] == [1, 1, 1, 1]
        assert all("Traceback" not in err for _, _, err in verdicts)
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert list(output)[:7] == TestVerifyContract.LEGACY_KEYS
            assert [c["name"] for c in output["checks"]] == _CHECK_NAMES
            assert (output["verified"], output["errors"], output["warnings"]) == (
                False, [message], [])
            checks = {c["name"]: (c["status"], c["detail"])
                      for c in output["checks"]}
            assert checks["signature"] == ("fail", message)
            # Everything that needs no ssh-keygen was still evaluated.
            assert [name for name, (status, _) in checks.items()
                    if status != "ok"] == ["signature"]
            assert output["artifacts_checked"] == 1
        for _, out, _ in verdicts[2:]:
            assert out.splitlines()[0] == _MD_FAILED
            assert "TAMPER" not in out
            assert f"| signature | fail | {message} |" in out

    def test_not_checked_messages_are_never_tamper_class(self):
        for message in (_NO_SSHKEYGEN, _OLD_SSHKEYGEN):
            assert [m for m in fp.TAMPER_ERROR_MARKERS if m in message] == []
        assert [m for m in fp.TAMPER_ERROR_MARKERS if m in _SIG_FAILED]

    def test_verify_without_sshkeygen_is_clean(
            self, tmp_path, monkeypatch, capsys):
        """v1.4.0 died of FileNotFoundError with nothing on stdout."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)

        def absent(cmd, kwargs):
            raise FileNotFoundError(2, "No such file or directory", cmd[0])
        calls = _sshkeygen_calls(monkeypatch, absent)
        monkeypatch.setattr(fp.shutil, "which", lambda name: None)
        self._assert_not_checked(
            _verify_four_modes(["--rpack", str(rpack)], capsys), _NO_SSHKEYGEN)
        # One attempt per run: nothing to probe when there is no ssh-keygen.
        assert len(calls) == 4

        # The same through the real command line, with an empty PATH.
        empty = tmp_path / "empty-path"
        empty.mkdir()
        r = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "verify", "--rpack",
             ".forgeproof/issue-1.rpack"], cwd=proj, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env=dict(os.environ, PATH=str(empty)))
        assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
        assert json.loads(r.stdout)["errors"] == [_NO_SSHKEYGEN]

    def test_missing_temp_directory_is_not_a_missing_sshkeygen(
            self, tmp_path, monkeypatch, capsys):
        """FileNotFoundError with an ssh-keygen on PATH has another cause
        (here: no temp directory to write the signature into). It is not
        reported as "ssh-keygen not found"; it surfaces as it did in v1.4.0."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)

        def no_temp(*args, **kwargs):
            raise FileNotFoundError(2, "No usable temporary directory found")
        monkeypatch.setattr(fp.tempfile, "TemporaryDirectory", no_temp)
        args = fp.build_parser().parse_args(["verify", "--rpack", str(rpack)])
        with pytest.raises(FileNotFoundError):
            fp.cmd_verify(args)
        assert capsys.readouterr().out == ""

    @pytest.mark.parametrize("probe", [
        subprocess.TimeoutExpired(["ssh-keygen"], 10),
        OSError(8, "Exec format error"),
        FileNotFoundError(2, "No such file or directory")],
        ids=["timed out", "could not start", "vanished"])
    def test_probe_that_did_not_run_keeps_the_tamper_verdict(
            self, tmp_path, monkeypatch, capsys, probe):
        """ssh-keygen rejected the bundle's signature, and then the known-
        answer probe stalled or could not be started. Nothing says this
        ssh-keygen lacks -Y, so the rejection stands, as in v1.4.0. Only a
        probe that ran and was refused turns it into "not checked"."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)

        def answer(cmd, kwargs):
            if kwargs["input"] == fp._SSHSIG_PROBE_MESSAGE:
                raise probe
            return subprocess.CompletedProcess(
                cmd, 255, "", "Could not verify signature.\n")
        calls = _sshkeygen_calls(monkeypatch, answer)
        verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
        assert [v[0] for v in verdicts] == [1, 1, 1, 1]
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert output["errors"] == [_SIG_FAILED]
            row = next(c for c in output["checks"] if c["name"] == "signature")
            assert (row["status"], row["detail"]) == ("fail", _SIG_FAILED)
        for _, out, _ in verdicts[2:]:
            assert out.splitlines()[0] == _MD_TAMPER
        assert len(calls) == 8

    @pytest.mark.skipif(os.name == "nt", reason=(
        "the wrapper is a POSIX script; a Windows process can only start "
        "ssh-keygen.exe"))
    def test_stalled_probe_as_a_real_process_keeps_the_tamper_verdict(
            self, tmp_path, monkeypatch):
        """The same with real processes: a wrapper named ssh-keygen, alone on
        PATH, hands every call to this machine's ssh-keygen except the
        known-answer probe, on which it sleeps. The real ssh-keygen rejects
        the bundle's signature; ten seconds later the verdict is that
        rejection. (This test waits out the probe's timeout.)"""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        bundle["signature"] = fp.sign_ed25519("0" * 64, _test_signing_key()[0])
        rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        wrapper_dir = tmp_path / "wrapper"
        wrapper_dir.mkdir()
        wrapper = wrapper_dir / "ssh-keygen"
        wrapper.write_text(
            "#!/bin/sh\n"
            "m=$(/bin/cat)\n"
            f'if [ "$m" = {fp._SSHSIG_PROBE_MESSAGE} ]; then exec /bin/sleep 60; fi\n'
            f'printf %s "$m" | {shlex.quote(shutil.which("ssh-keygen"))} "$@"\n',
            encoding="utf-8")
        wrapper.chmod(0o755)
        r = subprocess.run(
            [sys.executable, str(FORGEPROOF_PY), "verify", "--rpack",
             ".forgeproof/issue-1.rpack"], cwd=proj, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, encoding="utf-8", timeout=120,
            env=dict(os.environ, PATH=str(wrapper_dir)))
        assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
        assert json.loads(r.stdout)["errors"] == [_SIG_FAILED]

    def test_verify_old_sshkeygen_is_not_tamper(
            self, tmp_path, monkeypatch, capsys):
        """v1.4.0 reported TAMPER DETECTED on a genuine bundle."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        calls = _sshkeygen_calls(
            monkeypatch,
            lambda cmd, kwargs: subprocess.CompletedProcess(cmd, 1, "", _NO_DASH_Y))
        self._assert_not_checked(
            _verify_four_modes(["--rpack", str(rpack)], capsys), _OLD_SSHKEYGEN)
        # Per run: the bundle's signature, then the known-answer probe, which
        # alone carries a timeout.
        assert len(calls) == 8
        for (_, asked), (_, probe) in zip(calls[::2], calls[1::2]):
            assert asked.get("timeout") is None
            assert asked["input"] != fp._SSHSIG_PROBE_MESSAGE
            assert (probe["input"], probe["timeout"]) == (
                fp._SSHSIG_PROBE_MESSAGE, 10)

    def test_bad_signature_on_a_working_sshkeygen_is_still_tamper(
            self, tmp_path, monkeypatch, capsys):
        """The real verdict is not softened: a signature that this machine's
        ssh-keygen rejects is reported exactly as in v1.4.0, whether it is
        canonical armor over another message or the bundle's own signature
        behind a leading space."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        not_canonical = ("Signature field has trailing or altered data "
                         "(not canonical SSHSIG)")
        shapes = [
            (fp.sign_ed25519("0" * 64, _test_signing_key()[0]), [_SIG_FAILED]),
            (" " + bundle["signature"], [not_canonical, _SIG_FAILED]),
        ]
        for signature, errors in shapes:
            bundle["signature"] = signature
            rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
            with monkeypatch.context() as patched:
                calls = _sshkeygen_calls(patched)
                verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
            assert [v[0] for v in verdicts] == [1, 1, 1, 1]
            for _, out, _ in verdicts[:2]:
                output = json.loads(out)
                assert output["errors"] == errors
                row = next(c for c in output["checks"] if c["name"] == "signature")
                assert (row["status"], row["detail"]) == ("fail", _SIG_FAILED)
            for _, out, _ in verdicts[2:]:
                assert out.splitlines()[0] == _MD_TAMPER
                assert f"| signature | fail | {_SIG_FAILED} |" in out
            assert len(calls) == 8

    def test_good_signature_spawns_no_probe(self, tmp_path, monkeypatch, capsys):
        """A working ssh-keygen and a genuine bundle: one ssh-keygen process
        per run, as in v1.4.0, and no timeout on it."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        digest = json.loads(rpack.read_text(encoding="utf-8"))["root_digest"]
        calls = _sshkeygen_calls(monkeypatch)
        verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
        assert [v[0] for v in verdicts] == [0, 0, 0, 0]
        assert len(calls) == 4
        for argv, kwargs in calls:
            assert argv[:3] == ["ssh-keygen", "-Y", "verify"]
            assert kwargs["input"] == digest and kwargs.get("timeout") is None

    def test_no_probe_when_sshkeygen_was_never_asked(
            self, tmp_path, monkeypatch, capsys):
        """A root_digest that is not a string is never handed to ssh-keygen,
        so there is no failed signature check to explain: v1.4.0's answer,
        and no process at all."""
        proj, rpack = self._deploy(tmp_path, monkeypatch)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        bundle["root_digest"] = 7
        rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        calls = _sshkeygen_calls(monkeypatch)
        code, out = _run_verify(["--rpack", str(rpack)], capsys)
        assert code == 1
        assert _SIG_FAILED in json.loads(out)["errors"]
        assert calls == []

    @pytest.mark.skipif(os.name == "nt", reason=(
        "the stand-in is a POSIX script; a Windows process can only start "
        "ssh-keygen.exe"))
    def test_sshkeygen_without_dash_y_as_a_real_process(self, tmp_path):
        """A stand-in for an ssh-keygen older than 8.1, first on PATH, run
        through the real command line: it prints "unknown option -- Y" and
        its usage and exits 1, as OpenSSH's own getopt does. Preflight fails
        with the reason, verify reports the signature as not checked, and
        both come straight back. The bundle is the frozen v1.3.0 fixture,
        genuine and attested."""
        shim_dir = tmp_path / "old-openssh"
        shim_dir.mkdir()
        shim = shim_dir / "ssh-keygen"
        shim.write_text(
            "#!/bin/sh\n"
            "echo 'unknown option -- Y' >&2\n"
            "echo 'usage: ssh-keygen [-q] [-b bits] [-t dsa | ecdsa | ed25519 "
            "| rsa] [-m format]' >&2\n"
            "exit 1\n", encoding="utf-8")
        shim.chmod(0o755)
        proj = tmp_path / "proj"
        proj.mkdir()
        TestV130Compat()._deploy(proj)

        def cli(*argv) -> "subprocess.CompletedProcess":
            # PATH holds the stand-in only, so preflight finds no gh to call.
            r = subprocess.run(
                [sys.executable, str(FORGEPROOF_PY), *argv], cwd=proj,
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", timeout=60,
                env=dict(os.environ, PATH=str(shim_dir)))
            assert r.returncode == 1 and "Traceback" not in r.stderr, r.stderr
            return r

        [entry] = [c for c in json.loads(cli("preflight").stdout)["checks"]
                   if c["dependency"] == "ssh-keygen"]
        assert entry == {"dependency": "ssh-keygen", "ok": False,
                         "detail": _SSHKEYGEN_TOO_OLD,
                         "install": _SSHKEYGEN_INSTALL}

        rpack = ".forgeproof/issue-996.rpack"
        output = json.loads(cli("verify", "--rpack", rpack, "--strict").stdout)
        assert output["errors"] == [_OLD_SSHKEYGEN]
        assert [(c["name"], c["status"]) for c in output["checks"]
                if c["status"] != "ok"] == [("signature", "fail")]
        report = cli("verify", "--rpack", rpack, "--format", "markdown").stdout
        assert report.splitlines()[0] == _MD_FAILED
        assert "TAMPER" not in report


# ---------------------------------------------------------------------------
# v1.4.1 verify hardening: a key comment outside the ANSI code page
# (PLAN_v1.4.1.md Step 0b, Ryan's decision I)
# ---------------------------------------------------------------------------

# user@host in Cyrillic and Devanagari: no Windows ANSI code page encodes
# both (the East Asian ones have Cyrillic and CJK; none has Devanagari).
_NON_LATIN_COMMENT = ("\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442"
                      "\u0435\u043b\u044c@\u0939\u094b\u0938\u094d\u091f")


def _test_key_with_comment(comment: str) -> str:
    """The test key's public half, carrying `comment` in place of its own."""
    return " ".join([*_test_signing_key()[1].split(" ")[:2], comment])


class TestKeyCommentOutsideAnsiCodePage:
    """The comment of `public_key` is free text (ssh-keygen's default is
    user@host) and is part of what the bundle signs. v1.4.0 wrote the
    allowed-signers file through the locale codec, so on Windows a genuine
    bundle whose comment the ANSI code page cannot encode ended verify in a
    UnicodeEncodeError traceback. The file is written as UTF-8."""

    def test_genuine_bundle_with_non_latin_key_comment_verifies(
            self, tmp_path, monkeypatch, capsys):
        proj = tmp_path / "proj"
        rpack = _deploy_v12_project(proj)
        monkeypatch.chdir(proj)
        bundle = json.loads(rpack.read_text(encoding="utf-8"))
        for key in ("root_digest", "signature"):
            del bundle[key]
        bundle["public_key"] = _test_key_with_comment(_NON_LATIN_COMMENT)
        bundle["root_digest"] = fp.sha256_hex(fp.canonical_json(bundle))
        bundle["signature"] = fp.sign_ed25519(
            bundle["root_digest"], _test_signing_key()[0])
        rpack.write_text(json.dumps(bundle, indent=2), encoding="utf-8")

        verdicts = _verify_four_modes(["--rpack", str(rpack)], capsys)
        assert [v[0] for v in verdicts] == [0, 0, 0, 0]
        for _, out, _ in verdicts[:2]:
            output = json.loads(out)
            assert (output["verified"], output["errors"], output["warnings"]) == (
                True, [], [])
            assert [c["status"] for c in output["checks"]
                    if c["name"] == "signature"] == ["ok"]
        for _, out, _ in verdicts[2:]:
            assert out.splitlines()[0] == "## \u2705 VERIFIED"

        # The same through the real command line, in the three forms. With a
        # UTF-8 locale the allowed-signers file has the same bytes whether or
        # not the write names UTF-8, so on Linux the runs are repeated under
        # the C locale with Python's UTF-8 mode and locale coercion off: the
        # locale codec is ASCII there, and a write that names no encoding
        # fails. Linux only: that environment has not been run on macOS.
        envs = [None]
        if sys.platform == "linux":
            c_locale = dict(os.environ, LC_ALL="C", PYTHONUTF8="0",
                            PYTHONCOERCECLOCALE="0")
            codec = subprocess.run(
                [sys.executable, "-c",
                 "import locale; print(locale.getpreferredencoding(False))"],
                env=c_locale, stdin=subprocess.DEVNULL, capture_output=True,
                text=True, encoding="utf-8", timeout=60).stdout.strip()
            with pytest.raises(UnicodeEncodeError):
                _NON_LATIN_COMMENT.encode(codec)
            envs.append(c_locale)
        for env in envs:
            for form in ([], ["--strict"], ["--format", "markdown"]):
                r = subprocess.run(
                    [sys.executable, str(FORGEPROOF_PY), "verify", "--rpack",
                     ".forgeproof/issue-1.rpack", *form], cwd=proj, env=env,
                    stdin=subprocess.DEVNULL, capture_output=True, text=True,
                    encoding="utf-8", timeout=60)
                assert r.returncode == 0 and "Traceback" not in r.stderr, r.stderr
                if form == ["--format", "markdown"]:
                    assert r.stdout.splitlines()[0] == "## \u2705 VERIFIED"
                else:
                    assert json.loads(r.stdout)["verified"] is True

    def test_allowed_signers_file_is_utf8_whatever_the_locale_codec(
            self, monkeypatch):
        """Every write_text() that names no encoding is made to encode with
        cp1252, as it does on a Windows machine with that ANSI code page. So
        this fails on every platform if the allowed-signers write names no
        encoding, and the bytes ssh-keygen is handed are pinned."""
        _skip_without_sshkeygen()
        with pytest.raises(UnicodeEncodeError):
            _NON_LATIN_COMMENT.encode("cp1252")
        public_key = _test_key_with_comment(_NON_LATIN_COMMENT)
        signature = fp.sign_ed25519("0" * 64, _test_signing_key()[0])

        real_write = Path.write_text

        def write_text(self, data, encoding=None, *args, **kwargs):
            return real_write(self, data, encoding or "cp1252", *args, **kwargs)
        monkeypatch.setattr(Path, "write_text", write_text)

        real_run = fp.run
        handed = []

        def run(cmd, **kwargs):
            handed.append(Path(cmd[cmd.index("-f") + 1]).read_bytes())
            return real_run(cmd, **kwargs)
        monkeypatch.setattr(fp, "run", run)

        assert fp.verify_signature("0" * 64, signature, public_key) is True
        assert [raw.splitlines() for raw in handed] == [
            [f"forgeproof {public_key}".encode("utf-8")]]
