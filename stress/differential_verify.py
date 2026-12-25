"""ForgeProof verify differential harness.

Runs two engines over one corpus and compares what `verify` prints and
returns. The old engine is the oracle: it must be the v1.4.0 engine, pinned
by sha256, and the harness refuses to run against anything else.

Usage:
    python stress/differential_verify.py --old PATH --new PATH
    python stress/differential_verify.py --old PATH --new PATH --json out.json
    python stress/differential_verify.py --old PATH --new PATH --require-zero-pending

How it compares. The corpus is built once in a temporary directory, and both
engines are run as `[sys.executable, engine, "verify", ...]` on the same files
from the same working directory, in four modes (json and markdown, lenient and
`--strict`), with stdin closed and a timeout. So every path either engine
prints is the same path, and nothing is normalized:

- A genuine case (PLAN_v1.4.1.md Appendix A.1) passes only if stdout, stderr
  and the exit code are equal as raw bytes. Any difference is "unlisted" and
  fails the run.
- A ledger case (Appendix A.2 and Appendix D) names the outcome the hardened
  verifier must give. Each run of it is one of:
    holds          the new engine gives the named outcome, and its verdict
                   has exactly v1.4.0's top-level keys and `checks` rows, in
                   v1.4.0's order;
    pending        the new engine still behaves like the old one;
    contradiction  the new engine differs from the old one and does not give
                   the named outcome. Fails.
    vacuous        the old engine already gives the named outcome, so the
                   entry proves nothing. Fails.
  v1.4.0's keys and rows are read from the old engine's own verdict on the
  same input, or, where the old engine crashes, from its verdict on a frozen
  fixture.
  Cases that share a bundle and differ only in what is at the outside path
  are also compared with each other. As soon as the new engine differs from
  v1.4.0 on either, it must print the same bytes for both; if not, the
  verdict tells what is out there, and the later case is a contradiction even
  where its own output still equals v1.4.0's.
  "Behaves like the old one" means equal raw bytes, with one stated
  exception: when both engines die on an uncaught exception, the traceback's
  frame lines (the indented ones, which carry the engine's own path and line
  numbers) are left out of the stderr comparison. The exit code, stdout, and
  every other stderr line, the exception line included, must still be equal.
  Without that, a crash input would stop being pending as soon as any line
  above the crash site moved.

The run prints `differences:` (runs where the two engines differ) and
`pending:` (ledger entries with a pending run). `--require-zero-pending`
makes a pending entry a failure. A case that needs a symbolic link or a
junction the platform will not create, or this machine's administrative
share when it cannot be reached, is not run; it is printed on a `skipped:`
line and counted.

A ledger entry tagged with an RQ (PLAN_v1.4.1.md section 1) exists only
because that proposal was accepted: declining the RQ means deleting its
entries.

Exit code: 0 when there is no unlisted difference, no contradiction and no
vacuous entry (and, with `--require-zero-pending`, nothing pending); 1
otherwise; 2 when the arguments are wrong or `--old` is not the pinned engine.

What it never does. It never writes under the repository: the frozen fixtures
are copied into the temporary corpus. It never points an engine at a remote
host: the UNC cases name `//localhost/<drive>$`, and the other-drive
cases use a drive letter that does not exist on this machine. That a UNC name
reaches no filesystem call at all is proven by a unit test of the new engine,
not here.

Python stdlib only; `ssh-keygen` is needed, as it is for the engine.
"""

from __future__ import annotations

import argparse
import ctypes
import difflib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "skills" / "run" / "scripts" / "fixtures"
MAKE_BUNDLE = REPO / "stress" / "make_bundle.py"
ORACLE_SHA256 = "6601e00ed368f48a59bab7653ad98223de23fcab3dbaa72c9f6c01f24c204830"
TIMEOUT = 180

FROZEN = {"v101": 999, "v110": 998, "v122": 997, "v130": 996}
# The v130 fixture is the template for every re-signed case.
TEMPLATE_L1 = ["--rpack", ".forgeproof/issue-996.rpack"]
TEMPLATE_CHAIN = ".forgeproof/chain-996.json"
TEMPLATE_ARTIFACT = "src/example_v130.py"

MODES = (("json", False), ("json", True), ("markdown", False), ("markdown", True))
LEGACY_KEYS = ["verified", "evaluation_status", "errors", "warnings",
               "artifacts_checked", "artifacts_missing", "artifacts_tampered"]
STRICT = "[strict] "
TRACEBACK = "Traceback (most recent call last)"
CHAIN_OUTSIDE = ("Chain file path outside the project root, not checked. "
                 "Cannot verify chain integrity.")
CHAIN_MISMATCH = ("Chain hash mismatch: chain file has been modified since "
                  "bundle was signed")
NO_SSH_KEYGEN = "Signature not checked: ssh-keygen not found (OpenSSH 8.1+ required)"
# What _render_verify_markdown prints when evidence is missing: the heading
# in both modes, the second line when the only errors are [strict] ones.
MD_INCOMPLETE = "## \u26a0\ufe0f VERIFIED (incomplete \u2014 evidence missing)"
MD_STRICT_FAILED = ("**FAILED under --strict:** required evidence is missing, "
                    "so this verification does not pass.")
MD_VERIFIED = "## \u2705 VERIFIED"
MD_TAMPER = "## \u274c TAMPER DETECTED"
CHAIN_NOT_FOUND = "Chain file not found ("
# user@host in Cyrillic and Devanagari: no Windows ANSI code page encodes
# both (the East Asian ones have Cyrillic and CJK; none has Devanagari).
KEY_COMMENT = ("\u043f\u043e\u043b\u044c\u0437\u043e\u0432\u0430\u0442\u0435\u043b\u044c"
               "@\u0939\u094b\u0938\u094d\u091f")
# Inside cp1252, outside ASCII.
LATIN1_COMMENT = "jos\u00e9@h\u00f6st"

SECRET = b"outside the project root\n"
DIRECTORY = object()
GATE_EVENT = json.dumps({"tool_name": "Bash",
                         "tool_input": {"command": "gh pr create --fill"}})

Output = tuple[int, bytes, bytes]
Expectation = Callable[[str, bool, int, str, str], list[str]]


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------


def tool(argv: list[str], cwd: Path | None = None,
         env: dict[str, str] | None = None) -> str:
    """Run a corpus-building command; any failure stops the harness."""
    p = subprocess.run(argv, cwd=cwd, env=env, capture_output=True,
                       encoding="utf-8", stdin=subprocess.DEVNULL,
                       timeout=TIMEOUT)
    if p.returncode != 0:
        raise SystemExit(f"corpus setup failed (rc={p.returncode}): "
                         f"{' '.join(argv)}\n{p.stdout}{p.stderr}")
    return p.stdout


def spawn(engine: str, argv: list[str], cwd: Path,
          env: dict[str, str] | None, stdin: str | None) -> Output:
    """Run one engine once. Output is captured as raw bytes."""
    feed: dict[str, Any] = ({"stdin": subprocess.DEVNULL} if stdin is None
                            else {"input": stdin.encode("utf-8")})
    p = subprocess.run([sys.executable, engine, *argv], cwd=cwd, env=env,
                       capture_output=True, timeout=TIMEOUT, **feed)
    return p.returncode, p.stdout, p.stderr


def text(raw: bytes) -> str:
    """Engine output as text, for the ledger checks and the report only."""
    return str(raw, encoding="utf-8", errors="replace").replace("\r\n", "\n")


def same_behaviour(old: Output, new: Output) -> bool:
    """Equal bytes, or the same uncaught exception (see the module docstring)."""
    if old == new:
        return True
    old_err, new_err = text(old[2]), text(new[2])
    if TRACEBACK not in old_err or TRACEBACK not in new_err:
        return False
    return (old[:2] == new[:2]
            and [ln for ln in old_err.splitlines() if not ln.startswith(" ")]
            == [ln for ln in new_err.splitlines() if not ln.startswith(" ")])


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def deploy(version: str, proj: Path) -> Path:
    """Copy a frozen fixture into a checkout layout: chain and bundle under
    proj/.forgeproof/, the artifact at its recorded relative path."""
    number = FROZEN[version]
    source = FIXTURES / version
    fdir = proj / ".forgeproof"
    fdir.mkdir(parents=True)
    for name in (f"chain-{number}.json", f"issue-{number}.rpack"):
        shutil.copyfile(source / name, fdir / name)
    shutil.copytree(source / "src", proj / "src")
    return fdir / f"issue-{number}.rpack"


def place(path: Path, state: Any) -> None:
    """Put a file with the given bytes, a directory, or nothing at `path`."""
    if path.is_dir():
        path.rmdir()
    else:
        path.unlink(missing_ok=True)
    if state is DIRECTORY:
        path.mkdir()
    elif state is not None:
        path.write_bytes(state)


def unused_drive() -> str:
    """A drive letter with no drive behind it, so nothing can be read there."""
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return next(chr(65 + i) for i in range(25, 1, -1) if not mask >> i & 1)


def make_alias(link: Path, target: Path) -> bool:
    """Give the directory `target` a second name: a symbolic link on POSIX, a
    junction (which needs no privilege) on Windows. False if it cannot be made."""
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except OSError:
        return False
    return True


def verdict_shape(out: str) -> tuple[list[str], list[Any]] | None:
    """A verdict's top-level keys and its `checks` row names, in order."""
    try:
        verdict = json.loads(out)
    except ValueError:
        return None
    if not isinstance(verdict, dict):
        return None
    checks = verdict.get("checks")
    return list(verdict), [row.get("name") if isinstance(row, dict) else row
                           for row in (checks if isinstance(checks, list) else [])]


def printable(line: str) -> str:
    """A line with NUL and other unprintable characters escaped."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in line)


# ---------------------------------------------------------------------------
# Ledger expectations (PLAN_v1.4.1.md Appendix A.2 and Appendix D).
# Each returns the list of ways the given output misses the named outcome.
# ---------------------------------------------------------------------------


def _eq(problems: list[str], what: str, got: Any, want: Any) -> None:
    if got != want:
        problems.append(f"{what}: expected {want!r}, got {got!r}")


def _has(problems: list[str], where: str, haystack: str, needle: str) -> None:
    if needle not in haystack:
        problems.append(f"{where} lacks {needle!r}")


def _lacks(problems: list[str], where: str, haystack: str, needle: str) -> None:
    if needle in haystack:
        problems.append(f"{where} contains {needle!r}")


def _clean_exit(rc: int, want: int, err: str) -> list[str]:
    problems: list[str] = []
    _eq(problems, "exit code", rc, want)
    _lacks(problems, "stderr", err, "Traceback")
    return problems


def _verdict(problems: list[str], out: str) -> dict | None:
    try:
        verdict = json.loads(out)
    except ValueError:
        verdict = None
    if not isinstance(verdict, dict):
        problems.append("stdout is not a verdict JSON object")
        return None
    return verdict


def _check(verdict: dict, name: str) -> dict:
    checks = verdict.get("checks")
    for row in checks if isinstance(checks, list) else []:
        if isinstance(row, dict) and row.get("name") == name:
            return row
    return {}


def expect_artifact_outside(recorded: str) -> Expectation:
    """X1-X9: one artifact, outside its root, not checked."""
    msg = f"Artifact path outside the project root, not checked: {recorded}"

    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1 if strict else 0, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "verified", v.get("verified"), not strict)
                _eq(problems, "errors", v.get("errors"),
                    [STRICT + msg] if strict else [])
                _eq(problems, "warnings", v.get("warnings"),
                    [] if strict else [msg])
                _eq(problems, "artifacts checked/missing/tampered",
                    [v.get(k) for k in LEGACY_KEYS[4:]], [0, 1, 0])
                _eq(problems, "complete", v.get("complete"), False)
                row = _check(v, "artifacts")
                _eq(problems, "artifacts check",
                    [row.get("status"), row.get("detail")],
                    ["fail" if strict else "warn", "1 missing, 0 checked"])
        else:
            rows = [ln for ln in out.splitlines() if ln.startswith("| `")]
            _eq(problems, "artifact rows with status outside",
                [ln.endswith("| outside |") for ln in rows], [True])
            _lacks(problems, "stdout", out, "TAMPER DETECTED")
            _eq(problems, "markdown heading", out.split("\n", 1)[0], MD_INCOMPLETE)
            _eq(problems, "markdown says FAILED under --strict",
                MD_STRICT_FAILED in out.splitlines(), strict)
        return problems
    return check


def expect_chain_outside() -> Expectation:
    """X10: the chain file is outside .forgeproof/, nothing of it is echoed."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1 if strict else 0, err)
        chain_hash = "fail" if strict else "warn"
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "errors", v.get("errors"),
                    [STRICT + CHAIN_OUTSIDE] if strict else [])
                _eq(problems, "warnings", v.get("warnings"),
                    [] if strict else [CHAIN_OUTSIDE])
                _eq(problems, "chain_hash check",
                    _check(v, "chain_hash").get("status"), chain_hash)
                _eq(problems, "chain_linkage check",
                    _check(v, "chain_linkage").get("status"), "skipped")
                summary = v.get("bundle")
                summary = summary if isinstance(summary, dict) else {}
                for key in ("chain_length", "first_timestamp",
                            "last_timestamp", "commit_sha"):
                    _eq(problems, f"bundle.{key}", summary.get(key, "absent"), None)
                _eq(problems, "complete", v.get("complete"), False)
        else:
            _has(problems, "stdout", out, f"| chain_hash | {chain_hash} |")
            _has(problems, "stdout", out, "| chain_linkage | skipped |")
            _lacks(problems, "stdout", out, "Chain file not found")
            _lacks(problems, "stdout", out, "### Provenance timeline")
            _lacks(problems, "stdout", out, "TAMPER DETECTED")
        return problems
    return check


def expect_verified() -> Expectation:
    """X17: a genuine bundle, verified in every mode."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 0, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "verified", v.get("verified"), True)
                _eq(problems, "errors", v.get("errors"), [])
                _eq(problems, "warnings", v.get("warnings"), [])
                _eq(problems, "artifacts checked/missing/tampered",
                    [v.get(k) for k in LEGACY_KEYS[4:]], [1, 0, 0])
                _eq(problems, "complete", v.get("complete"), True)
                _eq(problems, "signature check",
                    _check(v, "signature").get("status"), "ok")
        else:
            _eq(problems, "markdown heading", out.split("\n", 1)[0], MD_VERIFIED)
        return problems
    return check


def expect_tampered(recorded: str) -> Expectation:
    """X17, the artifact modified after signing: the tamper verdict."""
    msg = f"Artifact tampered: {recorded} hash mismatch"

    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "verified", v.get("verified"), False)
                _eq(problems, "errors", v.get("errors"), [msg])
                _eq(problems, "warnings", v.get("warnings"), [])
                _eq(problems, "artifacts checked/missing/tampered",
                    [v.get(k) for k in LEGACY_KEYS[4:]], [1, 0, 1])
                _eq(problems, "signature check",
                    _check(v, "signature").get("status"), "ok")
        else:
            _eq(problems, "markdown heading", out.split("\n", 1)[0], MD_TAMPER)
        return problems
    return check


def expect_chain_missing() -> Expectation:
    """X17, no chain file: verified with one warning, an error under --strict."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1 if strict else 0, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                said, silent = ("errors", "warnings") if strict else (
                    "warnings", "errors")
                _eq(problems, "verified", v.get("verified"), not strict)
                _eq(problems, silent, v.get(silent), [])
                messages = v.get(said)
                _eq(problems, f"{said} that begin with {CHAIN_NOT_FOUND!r}",
                    [str(m).startswith((STRICT if strict else "") + CHAIN_NOT_FOUND)
                     for m in (messages if isinstance(messages, list) else [])],
                    [True])
                _eq(problems, "chain_hash check",
                    _check(v, "chain_hash").get("status"),
                    "fail" if strict else "warn")
                _eq(problems, "artifacts checked/missing/tampered",
                    [v.get(k) for k in LEGACY_KEYS[4:]], [1, 0, 0])
                _eq(problems, "signature check",
                    _check(v, "signature").get("status"), "ok")
        else:
            _eq(problems, "markdown heading", out.split("\n", 1)[0], MD_INCOMPLETE)
            _eq(problems, "markdown says FAILED under --strict",
                MD_STRICT_FAILED in out.splitlines(), strict)
        return problems
    return check


def expect_die(fragment: str) -> Expectation:
    """Appendix D, unreadable document: a message, exit 1, no stdout."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1, err)
        _eq(problems, "stdout", out, "")
        _has(problems, "stderr", err, fragment)
        return problems
    return check


def expect_malformed(msg: str, row: str | None = None, counters: bool = False,
                     unknown_evaluation: bool = False) -> Expectation:
    """Appendix D, malformed member: a verdict with one non-tamper error."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "first seven keys", list(v)[:7], LEGACY_KEYS)
                _eq(problems, "verified", v.get("verified"), False)
                _eq(problems, "errors", v.get("errors"), [msg])
                if row:
                    _eq(problems, f"{row} check",
                        _check(v, row).get("status"), "fail")
                if counters:
                    _eq(problems, "artifacts checked/missing/tampered",
                        [v.get(k) for k in LEGACY_KEYS[4:]], [0, 0, 0])
                if unknown_evaluation:
                    summary = v.get("bundle")
                    summary = summary if isinstance(summary, dict) else {}
                    _eq(problems, "evaluation_status",
                        [v.get("evaluation_status"),
                         summary.get("evaluation_status")],
                        ["unknown", "unknown"])
        else:
            _has(problems, "stdout", out, "VERIFICATION FAILED")
            _lacks(problems, "stdout", out, "TAMPER")
        return problems
    return check


def expect_chain_undecodable() -> Expectation:
    """Appendix D, chain file with undecodable bytes: a verdict, no traceback."""
    detail = "chain file is not decodable text"

    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "errors", v.get("errors"), [CHAIN_MISMATCH])
                _eq(problems, "chain_hash check",
                    _check(v, "chain_hash").get("status"), "fail")
                row = _check(v, "chain_linkage")
                _eq(problems, "chain_linkage check",
                    [row.get("status"), row.get("detail")], ["fail", detail])
        else:
            _has(problems, "stdout", out, f"| chain_linkage | fail | {detail} |")
        return problems
    return check


def expect_no_ssh_keygen() -> Expectation:
    """Appendix D, ssh-keygen absent: a verdict; attestation still checked."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 1, err)
        if fmt == "json":
            v = _verdict(problems, out)
            if v is not None:
                _eq(problems, "errors", v.get("errors"), [NO_SSH_KEYGEN])
                _eq(problems, "signature check",
                    _check(v, "signature").get("status"), "fail")
                _eq(problems, "attestation_signature check",
                    _check(v, "attestation_signature").get("status"), "ok")
        else:
            _has(problems, "stdout", out, "VERIFICATION FAILED")
            _lacks(problems, "stdout", out, "TAMPER")
        return problems
    return check


def expect_gate_allows() -> Expectation:
    """B1: the PR gate lets the call through, printing no deny decision."""
    def check(fmt: str, strict: bool, rc: int, out: str, err: str) -> list[str]:
        problems = _clean_exit(rc, 0, err)
        _eq(problems, "stdout", out, "")
        return problems
    return check


# ---------------------------------------------------------------------------
# Corpus (PLAN_v1.4.1.md Appendix A)
# ---------------------------------------------------------------------------


@dataclass
class Case:
    name: str
    # (format, strict, argv after the engine path, cwd, env, stdin text)
    runs: list[tuple[str, bool, list[str], Path, dict[str, str] | None, str | None]]
    expect: Expectation | None = None      # None: genuine, bytes must be equal
    prepare: Callable[[], None] | None = None
    same_as: str | None = None             # must print the same bytes as this case
    rq: str | None = None                  # the RQ this entry depends on


class Corpus:
    def __init__(self, root: Path, new_engine: str) -> None:
        self.root = root
        self.new_engine = new_engine
        self.cases: list[Case] = []
        self.skipped: list[str] = []
        self.elsewhere = root / "elsewhere"
        self.elsewhere.mkdir()
        self.keydir = root / "key"
        self.keydir.mkdir()
        # "id" seals the re-signed cases; "other" signs for a key the bundle
        # does not name.
        for key in ("id", "other"):
            tool(["ssh-keygen", "-t", "ed25519", "-f", str(self.keydir / key),
                  "-N", "", "-q", "-C", "forgeproof-differential"])
        self.public_key = (self.keydir / "id.pub").read_text(
            encoding="utf-8").strip()
        self.frozen_fixtures()
        self.fresh_bundles()
        self.reserialized()
        self.genuine_path_shapes()
        self.evidence_and_tamper()
        self.outside_artifacts()
        self.outside_chain()
        self.key_comment()
        self.gate_bom()
        self.crash_rows()

    def verify(self, name: str, args: list[str], cwd: Path,
               expect: Expectation | None = None,
               prepare: Callable[[], None] | None = None,
               same_as: str | None = None,
               env: dict[str, str] | None = None,
               rq: str | None = None) -> None:
        runs = [(fmt, strict,
                 ["verify", *args, "--format", fmt, *(["--strict"] if strict else [])],
                 cwd, env, None)
                for fmt, strict in MODES]
        self.cases.append(Case(name, runs, expect, prepare, same_as, rq))

    def skip(self, name: str, why: str | None = None) -> None:
        self.skipped.append(name)
        why = why or ("cannot create a "
                      f"{'junction' if os.name == 'nt' else 'symbolic link'} here")
        print(f"skipped: {name} ({why})", flush=True)

    def sign(self, digest: str, key: str = "id") -> str:
        """`ssh-keygen -Y sign -n forgeproof` over the digest string, stripped."""
        message = self.keydir / "digest"
        message.write_text(digest, encoding="ascii")
        tool(["ssh-keygen", "-Y", "sign", "-f", str(self.keydir / key),
              "-n", "forgeproof", str(message)])
        signature = self.keydir / "digest.sig"
        armor = signature.read_text(encoding="ascii").strip()
        signature.unlink()
        return armor

    def seal(self, bundle: dict) -> bytes:
        """Sign with the harness key and drop the attestation, so no other
        check interferes. Mirrors cmd_finalize: public_key is set first, the
        root digest is sha256 over canonical_json of everything except
        root_digest and signature, and the signature is over that digest
        string."""
        for key in ("attestation", "root_digest", "signature"):
            bundle.pop(key, None)
        bundle["public_key"] = self.public_key
        digest = sha256_bytes(json.dumps(
            bundle, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        bundle["root_digest"] = digest
        bundle["signature"] = self.sign(digest)
        return json.dumps(bundle, indent=2).encode("utf-8")

    def template(self, slug: str,
                 mutate: Callable[[dict, Path], None] | None = None) -> Path:
        """A copy of the v130 fixture at <slug>/w/proj, mutated and re-signed.
        The two directory levels let `../../outside` name <slug>/outside."""
        proj = self.root / slug / "w" / "proj"
        rpack = deploy("v130", proj)
        bundle = json.loads(rpack.read_bytes())
        if mutate:
            mutate(bundle, proj)
        rpack.write_bytes(self.seal(bundle))
        return proj

    def outside_file(self, slug: str) -> Path:
        outside = self.root / slug / "outside" / "secret.txt"
        outside.parent.mkdir(parents=True)
        outside.write_bytes(SECRET)
        return outside

    # -- A.1 genuine corpus -------------------------------------------------

    def frozen_fixtures(self) -> None:
        elsewhere = self.elsewhere
        for version, number in FROZEN.items():
            proj = self.root / f"fx-{version}" / "proj"
            rpack = deploy(version, proj)
            loose = self.root / f"fx-{version}" / "loose" / rpack.name
            loose.parent.mkdir()
            shutil.copyfile(rpack, loose)
            self.verify(f"{version} L1 (in .forgeproof, cwd = project)",
                        ["--rpack", f".forgeproof/issue-{number}.rpack"], proj)
            self.verify(f"{version} L2 (cwd elsewhere, anchor inferred)",
                        ["--rpack", str(rpack)], elsewhere)
            self.verify(f"{version} L3 (bundle outside, --project-root)",
                        ["--rpack", str(loose), "--project-root", str(proj)], proj)
            self.verify(f"{version} L4 (bundle outside, cwd fallback)",
                        ["--rpack", str(loose)], proj)

    def fresh_bundles(self) -> None:
        # The writers keep their ephemeral keys in the corpus, not in the
        # machine's temp directory.
        keys = self.root / "writer-tmp"
        keys.mkdir()
        env = dict(os.environ, TMPDIR=str(keys), TEMP=str(keys), TMP=str(keys))

        proj = self.root / "fresh" / "proj"
        made = json.loads(tool([sys.executable, str(MAKE_BUNDLE), str(proj)],
                               env=env))
        rpack = Path(made["rpack"])
        loose = self.root / "fresh" / "loose" / rpack.name
        loose.parent.mkdir()
        shutil.copyfile(rpack, loose)
        self.verify("fresh bundle L1", ["--rpack", f".forgeproof/{rpack.name}"], proj)
        self.verify("fresh bundle L3",
                    ["--rpack", str(loose), "--project-root", str(proj)], proj)

        empty = self.root / "fresh-empty" / "proj"
        empty.mkdir(parents=True)
        for args in (["init", "--issue", "322", "--force", "--title",
                      "zero artifacts", "--requirement", "REQ-1: nothing to build"],
                     ["finalize", "--issue", "322", "--commit", "0" * 40,
                      "--model", "differential"]):
            tool([sys.executable, self.new_engine, *args], cwd=empty, env=env)
        self.verify("fresh zero-artifact bundle L1",
                    ["--rpack", ".forgeproof/issue-322.rpack"], empty)

    def reserialized(self) -> None:
        forms: dict[str, Callable[[bytes], bytes]] = {
            "BOM-prefixed": lambda raw: b"\xef\xbb\xbf" + raw,
            "CRLF": lambda raw: raw.replace(b"\n", b"\r\n"),
            "key-sorted": lambda raw: json.dumps(
                json.loads(raw), indent=2, sort_keys=True).encode("utf-8"),
            "compact": lambda raw: json.dumps(
                json.loads(raw), separators=(",", ":")).encode("utf-8"),
        }
        for label, form in forms.items():
            proj = self.root / f"reserialized-{label}" / "proj"
            rpack = deploy("v130", proj)
            rpack.write_bytes(form(rpack.read_bytes()))
            self.verify(f"v130 re-serialized, {label}", TEMPLATE_L1, proj)

    def genuine_path_shapes(self) -> None:
        def recorded_as(spelling: Callable[[Path], str]) -> Callable[[dict, Path], None]:
            def mutate(bundle: dict, proj: Path) -> None:
                bundle["artifacts"][0]["path"] = spelling(proj)
            return mutate

        shapes: dict[str, Callable[[Path], str]] = {
            "absolute path inside the project":
                lambda proj: (proj / TEMPLATE_ARTIFACT).as_posix(),
            "./src/x": lambda proj: "./" + TEMPLATE_ARTIFACT,
            "src/../src/x": lambda proj: "src/../" + TEMPLATE_ARTIFACT,
        }
        if os.name == "nt":
            def lower_drive(proj: Path) -> str:
                spelled = (proj / TEMPLATE_ARTIFACT).as_posix()
                return spelled[0].lower() + spelled[1:]
            shapes["absolute path inside the project, backslashes"] = (
                lambda proj: str(proj / TEMPLATE_ARTIFACT))
            shapes["absolute path inside the project, lower-case drive letter"] = (
                lower_drive)
        for i, (label, spelling) in enumerate(shapes.items()):
            proj = self.template(f"shape-{i}", recorded_as(spelling))
            self.verify(f"path shape: {label}", TEMPLATE_L1, proj)

        # The anchor is spelled through an alias of the directory that holds
        # the project; the bundle records the canonical absolute path. cwd is
        # elsewhere, so only the anchored lookup can find the file.
        name = "alias root: --rpack through an alias, canonical absolute path recorded"
        proj = self.template("alias-root", recorded_as(shapes[
            "absolute path inside the project"]))
        link = proj.parent.parent / "link"
        if make_alias(link, proj.parent):
            self.verify(name, ["--rpack", str(link / "proj" / TEMPLATE_L1[1])],
                        self.elsewhere)
        else:
            self.skip(name)

        def inside_chain(bundle: dict, proj: Path) -> None:
            bundle["issue"]["number"] = "x/../chain-996"
            (proj / ".forgeproof" / "chain-x").mkdir()
        self.verify('path shape: issue number "x/../chain-996"', TEMPLATE_L1,
                    self.template("shape-chain", inside_chain))

        # .forgeproof is a link to a directory inside the project.
        name = "path shape: .forgeproof linked to a directory inside the project"
        proj = self.template("shape-forgeproof-link")
        shutil.move(str(proj / ".forgeproof"), str(proj / "provenance"))
        if make_alias(proj / ".forgeproof", proj / "provenance"):
            self.verify(name, TEMPLATE_L1, proj)
        else:
            self.skip(name)

        if os.name != "nt":
            return

        # The project root is the root of a share (this machine's own
        # administrative share); the path is recorded from the drive root.
        # cwd is the project, where the chain file is found.
        name = "share root: --project-root //localhost/<drive>$"
        proj = self.template("shape-share-root", recorded_as(
            lambda proj: (proj / TEMPLATE_ARTIFACT).relative_to(
                proj.anchor).as_posix()))
        share = f"//localhost/{proj.drive[0]}$"
        if os.path.isdir(share):
            self.verify(name, [*TEMPLATE_L1, "--project-root", share], proj)
        else:
            self.skip(name, f"{share} is not reachable here")

        # A directory component ending in a space, the file absent: os.path
        # .realpath answers in the \\?\ namespace; still "Artifact not found".
        proj = self.template("shape-trailing-space", recorded_as(
            lambda proj: TEMPLATE_ARTIFACT.replace("/", " /", 1)))
        (proj / TEMPLATE_ARTIFACT).unlink()
        self.verify("path shape: src /x with the file absent", TEMPLATE_L1, proj)

    def evidence_and_tamper(self) -> None:
        def after(slug: str, edit: Callable[[Path], None]) -> Path:
            proj = self.template(slug)
            edit(proj)
            return proj

        def flip(proj: Path) -> None:
            artifact = proj / TEMPLATE_ARTIFACT
            data = bytearray(artifact.read_bytes())
            data[0] ^= 1
            artifact.write_bytes(bytes(data))

        def edit_chain(proj: Path) -> None:
            chain = proj / TEMPLATE_CHAIN
            chain.write_bytes(chain.read_bytes().replace(
                b"v130 fixture", b"v130 fixtures", 1))

        def edit_bundle(change: Callable[[dict], None]) -> Callable[[Path], None]:
            def edit(proj: Path) -> None:
                rpack = proj / TEMPLATE_L1[1]
                bundle = json.loads(rpack.read_bytes())
                change(bundle)
                rpack.write_bytes(json.dumps(bundle, indent=2).encode("utf-8"))
            return edit

        def directory_at_artifact(proj: Path) -> None:
            place(proj / TEMPLATE_ARTIFACT, DIRECTORY)

        edits: dict[str, Callable[[Path], None]] = {
            "artifact byte flipped": flip,
            "chain edited": edit_chain,
            "bundle field edited": edit_bundle(
                lambda b: b["issue"].update(title="edited after signing")),
            "signature + trailing LF": edit_bundle(
                lambda b: b.update(signature=b["signature"] + "\n")),
            "artifact missing": lambda proj: (proj / TEMPLATE_ARTIFACT).unlink(),
            "chain missing": lambda proj: (proj / TEMPLATE_CHAIN).unlink(),
            "directory at the artifact path": directory_at_artifact,
            # Two signatures a working ssh-keygen rejects: the verdict is
            # v1.4.0's, never "not checked".
            "signature by another key": edit_bundle(
                lambda b: b.update(signature=self.sign(b["root_digest"], "other"))),
            "signature behind a leading space": edit_bundle(
                lambda b: b.update(signature=" " + b["signature"])),
        }
        for i, (label, edit) in enumerate(edits.items()):
            self.verify(f"evidence: {label}", TEMPLATE_L1,
                        after(f"evidence-{i}", edit))

        def member(key: str, value: Any) -> Callable[[dict, Path], None]:
            return lambda bundle, proj: bundle.update({key: value})

        def artifact_path(value: str) -> Callable[[dict, Path], None]:
            def mutate(bundle: dict, proj: Path) -> None:
                bundle["artifacts"][0]["path"] = value
            return mutate

        resigned: dict[str, Callable[[dict, Path], None]] = {
            'version "9.9.9"': member("version", "9.9.9"),
            "version 5": member("version", 5),
            "artifacts {}": member("artifacts", {}),
            'artifacts ""': member("artifacts", ""),
            "NUL in path": artifact_path("src/a\x00b"),
            "empty path": artifact_path(""),
            "no sha256, file absent": member(
                "artifacts", [{"path": "src/absent.py", "operation": "create"}]),
            "no sha256, a directory at the path": member(
                "artifacts", [{"path": "src", "operation": "create"}]),
            "issue a list": member("issue", [996]),
        }
        for i, (label, mutate) in enumerate(resigned.items()):
            self.verify(f"neighbour: {label}", TEMPLATE_L1,
                        self.template(f"neighbour-{i}", mutate))

    # -- A.2 adversarial path inputs ---------------------------------------

    def outside_artifacts(self) -> None:
        def entry(recorded: str) -> Callable[[dict, Path], None]:
            return lambda bundle, proj: bundle.update(artifacts=[{
                "path": recorded, "operation": "modify",
                "sha256": sha256_bytes(SECRET)}])

        def states(slug: str, recorded: str,
                   rows: list[tuple[str, Any]]) -> None:
            # One bundle; only what is at the outside path changes between
            # rows, so the hardened verdicts must be the same bytes.
            outside = self.outside_file(slug)
            proj = self.template(slug, entry(recorded(outside)))
            first = None
            for name, state in rows:
                self.verify(name, TEMPLATE_L1, proj,
                            expect=expect_artifact_outside(recorded(outside)),
                            prepare=partial(place, outside, state),
                            same_as=first)
                first = first or name

        states("x-absolute", lambda outside: outside.as_posix(), [
            ("X1 absolute outside, file present, digest matches", SECRET),
            ("X2 absolute outside, digest mismatches", b"other bytes\n"),
            ("X3 absolute outside, absent", None),
            ("X4 absolute outside, a directory", DIRECTORY),
        ])
        states("x-climb", lambda outside: "../../outside/secret.txt", [
            ("X5 ../../outside, file present, digest matches", SECRET),
            ("X5 ../../outside, digest mismatches", b"other bytes\n"),
            ("X5 ../../outside, absent", None),
        ])

        # The entry has no sha256 and a file is at the outside path: v1.4.0
        # died of KeyError (exit 1). Not opened, so as X1 (Step 0b decision 10).
        outside = self.outside_file("x-no-sha256")
        self.verify("X16 absolute outside, no sha256, file present", TEMPLATE_L1,
                    self.template("x-no-sha256", lambda bundle, proj: bundle.update(
                        artifacts=[{"path": outside.as_posix(),
                                    "operation": "modify"}])),
                    expect=expect_artifact_outside(outside.as_posix()))

        # RQ4 case (iii): the root is canonical, the recorded absolute path
        # reaches a file inside the project through an alias of a parent.
        name = "X11 absolute path inside the project, spelled through an alias"
        recorded = (self.root / "x-alias" / "link" / "proj"
                    / TEMPLATE_ARTIFACT).as_posix()

        def spelled(recorded: str) -> Callable[[dict, Path], None]:
            def mutate(bundle: dict, proj: Path) -> None:
                bundle["artifacts"][0]["path"] = recorded
            return mutate

        def as_signed_then_modified(name: str, proj: Path, recorded: str,
                                    rq: str | None = None) -> None:
            # The recorded path leads to the project's own artifact, which
            # v1.4.0 opened. One bundle, two rows: the file as signed, then
            # modified. Not checked means not checked: both are as X1.
            artifact = proj / TEMPLATE_ARTIFACT
            for label, state in (("", artifact.read_bytes()),
                                 (", file modified", b"modified after signing\n")):
                self.verify(name + label, TEMPLATE_L1, proj,
                            expect=expect_artifact_outside(recorded),
                            prepare=partial(place, artifact, state),
                            same_as=name if label else None, rq=rq)

        proj = self.template("x-alias", spelled(recorded))
        if make_alias(proj.parent.parent / "link", proj.parent):
            as_signed_then_modified(name, proj, recorded, rq="RQ4")
        else:
            self.skip(name)

        backslash = "..\\..\\outside\\secret.txt"
        if os.name == "nt":
            for i, recorded in enumerate(("src/nul", "nul", "con")):
                self.verify(f"X14 device name {recorded}", TEMPLATE_L1,
                            self.template(f"x-device-{i}", entry(recorded)),
                            expect=expect_artifact_outside(recorded))
            recorded = "\\\\?\\" + str(self.root / "x-namespace" / "w" / "proj"
                                        / TEMPLATE_ARTIFACT)
            as_signed_then_modified(
                "X15 the in-project file spelled \\\\?\\<drive>:\\...",
                self.template("x-namespace", spelled(recorded)), recorded)
            states("x-backslash", lambda outside: backslash, [
                ("X6 ..\\..\\outside (a climb on Windows)", SECRET)])
            states("x-unc", lambda outside: "//localhost/{}$".format(
                outside.drive[0]) + outside.as_posix()[2:], [
                ("X7 //localhost/<drive>$/... to the outside file", SECRET)])
            drive = unused_drive()
            for i, recorded in enumerate((f"{drive}:x",
                                          f"{drive}:/forgeproof-differential/x")):
                label = "drive-relative" if i == 0 else "absolute"
                self.verify(f"X8 {label} path on another drive", TEMPLATE_L1,
                            self.template(f"x-drive-{i}", entry(recorded)),
                            expect=expect_artifact_outside(recorded))
        else:
            # On POSIX the same recorded path is a legal file name inside
            # the project: a genuine case.
            def literal(bundle: dict, proj: Path) -> None:
                (proj / backslash).write_bytes(SECRET)
                entry(backslash)(bundle, proj)
            self.verify("path shape: a file literally named ..\\..\\outside\\secret.txt",
                        TEMPLATE_L1, self.template("shape-backslash", literal))

            outside = self.outside_file("x-symlink")

            def link(bundle: dict, proj: Path) -> None:
                os.symlink(outside, proj / "src" / "link.txt")
                entry("src/link.txt")(bundle, proj)
            self.verify("X9 in-project symlink to the outside file", TEMPLATE_L1,
                        self.template("x-symlink", link),
                        expect=expect_artifact_outside("src/link.txt"))

            # POSIX takes `..` from wherever the path has arrived, so a path
            # that climbs above the root and returns resolves only if every
            # directory it names exists.
            recorded = "../proj/" + TEMPLATE_ARTIFACT
            as_signed_then_modified(
                "X12 ../proj/... climbs to the root's parent and returns",
                self.template("x-climb-back", spelled(recorded)), recorded)
            recorded = "../probe/../proj/" + TEMPLATE_ARTIFACT
            proj = self.template("x-climb-probe", spelled(recorded))
            present = "X12 ../probe/../proj/..., the directory ../probe present"
            for name, state in ((present, DIRECTORY),
                                ("X12 ../probe/../proj/..., ../probe absent", None)):
                self.verify(name, TEMPLATE_L1, proj,
                            expect=expect_artifact_outside(recorded),
                            prepare=partial(place, proj.parent / "probe", state),
                            same_as=None if name == present else present)

    def outside_chain(self) -> None:
        stolen = self.root / "x-chain" / "outside" / "stolen.json"
        stolen.parent.mkdir(parents=True)

        def climb(bundle: dict, proj: Path) -> None:
            bundle["issue"]["number"] = "1/../../../../outside/stolen"
            (proj / ".forgeproof" / "chain-1").mkdir()
            shutil.move(str(proj / TEMPLATE_CHAIN), str(stolen))
        proj = self.template("x-chain", climb)
        present = "X10 chain file climbs out, outside file present"
        self.verify(present, TEMPLATE_L1, proj, expect=expect_chain_outside())
        self.verify("X10 chain file climbs out, outside file absent",
                    TEMPLATE_L1, proj, expect=expect_chain_outside(),
                    prepare=partial(place, stolen, None), same_as=present)

        # .forgeproof is a link out of the project, to a directory that holds
        # a chain file. The bundle sits beside it, so the anchor is the
        # project and only the chain lookup goes through the link.
        present = "X13 .forgeproof is a link out of the project, chain file behind it"
        absent = "X13 .forgeproof is a link out of the project, no chain file behind it"
        proj = self.template("x-forgeproof-link")
        other = self.root / "x-forgeproof-link" / "other" / ".forgeproof"
        other.parent.mkdir()
        shutil.move(str(proj / ".forgeproof"), str(other))
        shutil.copyfile(other / "issue-996.rpack", proj / "issue-996.rpack")
        chain = other / Path(TEMPLATE_CHAIN).name
        if make_alias(proj / ".forgeproof", other):
            argv = ["--rpack", "issue-996.rpack"]
            self.verify(present, argv, proj, expect=expect_chain_outside(),
                        prepare=partial(place, chain, chain.read_bytes()))
            self.verify(absent, argv, proj, expect=expect_chain_outside(),
                        prepare=partial(place, chain, None), same_as=present)
        else:
            self.skip(present)
            self.skip(absent)

    def key_comment(self) -> None:
        # The comment of public_key is free text inside what the bundle signs
        # (ssh-keygen's default is user@host). v1.4.0 wrote it to the
        # allowed-signers file through the locale codec and died of
        # UnicodeEncodeError (exit 1) where that codec cannot encode it: on
        # Windows with an ANSI code page; on Linux seen only under the C
        # locale with Python's UTF-8 mode and locale coercion switched off.
        # The file is now UTF-8 (Step 0b, Ryan's decision I), so every bundle
        # with such a comment gets the verdict it would get with an ASCII
        # comment: verified, tampered, or incomplete. Where the codec can
        # encode the comment (a UTF-8 locale; on Windows code page 65001 or
        # Python's UTF-8 mode; cp1252 for the Latin-1 comment) v1.4.0 gave
        # that verdict too and the case is genuine: the bytes handed to
        # ssh-keygen may have changed (cp1252 before, UTF-8 now), the output
        # may not. The engines inherit this process's environment but not its
        # -X options, so a child is asked.
        codec = tool([sys.executable, "-c", "import locale; "
                      "print(locale.getpreferredencoding(False))"]).strip()

        def modify(proj: Path) -> None:
            (proj / TEMPLATE_ARTIFACT).write_bytes(b"modified after signing\n")

        both = "Cyrillic and Devanagari"
        rows: list[tuple[str, str, str, Callable[[Path], None] | None,
                         Expectation]] = [
            (both, KEY_COMMENT, "", None, expect_verified()),
            (both, KEY_COMMENT, ", artifact modified", modify,
             expect_tampered(TEMPLATE_ARTIFACT)),
            (both, KEY_COMMENT, ", chain file missing",
             lambda proj: (proj / TEMPLATE_CHAIN).unlink(), expect_chain_missing()),
            ("Latin-1", LATIN1_COMMENT, "", None, expect_verified()),
        ]
        plain = self.public_key
        for i, (script, comment, state, edit, expect) in enumerate(rows):
            self.public_key = " ".join([*plain.split(" ")[:2], comment])
            proj = self.template(f"x-key-comment-{i}")
            self.public_key = plain
            if edit:
                edit(proj)
            try:
                comment.encode(codec)
            except UnicodeEncodeError:
                self.verify(f"X17 key comment in {script}, which the locale "
                            f"codec ({codec}) cannot encode{state}",
                            TEMPLATE_L1, proj, expect=expect)
            else:
                self.verify(f"key comment in {script} (locale codec {codec})"
                            f"{state}", TEMPLATE_L1, proj)

    def gate_bom(self) -> None:
        proj = self.root / "gate-bom" / "proj"
        rpack = deploy("v130", proj)
        rpack.write_bytes(b"\xef\xbb\xbf" + rpack.read_bytes())
        self.cases.append(Case(
            "B1 gate-pr, BOM-prefixed valid bundle",
            [("gate", False, ["gate-pr"], proj, None, GATE_EVENT)],
            expect_gate_allows()))

    # -- Appendix D crash rows ---------------------------------------------

    def crash_rows(self) -> None:
        undecodable: dict[str, Callable[[bytes], bytes]] = {
            "UTF-16 with BOM": lambda raw: raw.decode("utf-8").encode("utf-16"),
            "UTF-32 with BOM": lambda raw: raw.decode("utf-8").encode("utf-32"),
            "stray 0xFF": lambda raw: raw.replace(
                b"v130 fixture", b"v130 \xff fixture", 1),
            "cp1252 0xE9": lambda raw: raw.replace(
                b"v130 fixture", b"v130 fixtur\xe9", 1),
        }
        for i, (label, form) in enumerate(undecodable.items()):
            proj = self.root / f"d-undecodable-{i}" / "proj"
            rpack = deploy("v130", proj)
            rpack.write_bytes(form(rpack.read_bytes()))
            self.verify(f"D bundle undecodable: {label}", TEMPLATE_L1, proj,
                        expect=expect_die("bundle is not UTF-8 text"))

        def member(key: str, value: Any) -> Callable[[dict, Path], None]:
            return lambda bundle, proj: bundle.update({key: value})

        def evaluation(key: str, value: Any) -> Callable[[dict, Path], None]:
            return lambda bundle, proj: bundle["evaluation"].update({key: value})

        sha = sha256_bytes((FIXTURES / "v130" / TEMPLATE_ARTIFACT).read_bytes())
        not_array = expect_malformed(
            "Bundle malformed: artifacts is not an array", "artifacts", True)
        not_object = expect_malformed(
            "Bundle malformed: artifact entry 0 is not an object", "artifacts", True)
        no_path = expect_malformed(
            "Bundle malformed: artifact entry 0 has no string path", "artifacts", True)
        version = expect_malformed(
            "Bundle malformed: version is an array or object", "format")
        malformed: list[tuple[str, Callable[[dict, Path], None], Expectation]] = [
            ('version ["1.1.0"]', member("version", ["1.1.0"]), version),
            ('version {"a": 1}', member("version", {"a": 1}), version),
            ('artifacts "x"', member("artifacts", "x"), not_array),
            ("artifacts 5", member("artifacts", 5), not_array),
            ("artifacts null", member("artifacts", None), not_array),
            ('artifacts {"a": 1}', member("artifacts", {"a": 1}), not_array),
            ("artifact entry 5", member("artifacts", [5]), not_object),
            ('artifact entry "x"', member("artifacts", ["x"]), not_object),
            ("artifact entry null", member("artifacts", [None]), not_object),
            ("artifact entry without path", member("artifacts", [
                {"operation": "create", "sha256": sha}]), no_path),
            ("artifact entry path 5", member("artifacts", [
                {"path": 5, "operation": "create", "sha256": sha}]), no_path),
            ("no sha256, regular file present", member("artifacts", [
                {"path": TEMPLATE_ARTIFACT, "operation": "create"}]),
             expect_malformed("Bundle malformed: artifact entry 0 has no sha256",
                              "artifacts", True)),
            ("evaluation []", member("evaluation", []),
             expect_malformed("Bundle malformed: evaluation is not an object",
                              unknown_evaluation=True)),
            ("uncovered_requirements [1]",
             evaluation("uncovered_requirements", [1]),
             expect_malformed("Bundle malformed: evaluation.uncovered_requirements "
                              "is not a list of strings")),
        ]
        rq7 = ("evaluation []", "uncovered_requirements [1]")
        for i, (label, mutate, expect) in enumerate(malformed):
            self.verify(f"D malformed: {label}", TEMPLATE_L1,
                        self.template(f"d-malformed-{i}", mutate), expect=expect,
                        rq="RQ7" if label in rq7 else None)

        for i, byte in enumerate((b"\x81", b"\xff")):
            proj = self.template(f"d-chain-{i}")
            chain = proj / TEMPLATE_CHAIN
            chain.write_bytes(chain.read_bytes().replace(
                b"v130 fixture", b"v130 " + byte + b" fixture", 1))
            self.verify(f"D chain file byte 0x{byte.hex().upper()}", TEMPLATE_L1,
                        proj, expect=expect_chain_undecodable(), rq="RQ7")

        proj = self.root / "d-no-ssh-keygen" / "proj"
        deploy("v130", proj)
        nothing = self.root / "d-no-ssh-keygen" / "empty-path"
        nothing.mkdir()
        self.verify("D ssh-keygen absent", TEMPLATE_L1, proj,
                    expect=expect_no_ssh_keygen(),
                    env=dict(os.environ, PATH=str(nothing)), rq="RQ9")


# ---------------------------------------------------------------------------
# Run and report
# ---------------------------------------------------------------------------

FAILING = ("unlisted", "contradiction", "vacuous")


def run_case(case: Case, old: str, new: str,
             shape: tuple[list[str], list[Any]]) -> list[dict]:
    if case.prepare:
        case.prepare()
    rows = []
    for fmt, strict, argv, cwd, env, stdin in case.runs:
        o = spawn(old, argv, cwd, env, stdin)
        n = spawn(new, argv, cwd, env, stdin)
        mode = fmt if fmt == "gate" else f"{fmt}/{'strict' if strict else 'lenient'}"
        row: dict[str, Any] = {"mode": mode, "old": o, "new": n, "problems": []}
        if case.expect is None:
            row["differs"] = o != n
            row["status"] = "unlisted" if row["differs"] else "same"
        else:
            row["differs"] = not same_behaviour(o, n)
            missed = case.expect(fmt, strict, o[0], text(o[1]), text(o[2]))
            problems = case.expect(fmt, strict, n[0], text(n[1]), text(n[2]))
            got = verdict_shape(text(n[1])) if fmt == "json" else None
            if got is not None:
                want = verdict_shape(text(o[1])) or shape
                _eq(problems, "top-level keys", got[0], want[0])
                _eq(problems, "checks rows", got[1], want[1])
            if not missed:
                row["status"] = "vacuous"
                row["problems"] = ["the old engine already gives this outcome"]
            elif not problems:
                row["status"] = "holds"
            elif not row["differs"]:
                row["status"] = "pending"
            else:
                row["status"] = "contradiction"
                row["problems"] = problems
        rows.append(row)
    return rows


def case_status(case: Case, rows: list[dict]) -> str:
    statuses = [row["status"] for row in rows]
    for status in (*FAILING, "pending"):
        if status in statuses:
            return status
    return "same" if case.expect is None else "holds"


def show_failure(row: dict) -> None:
    print(f"      {row['mode']}: {row['status']}; exit "
          f"{row['old'][0]} (old) -> {row['new'][0]} (new)")
    for problem in row["problems"]:
        print(f"        {printable(problem)}")
    base, label = row.get("reference", (row["old"], "old"))
    for stream, index in (("stdout", 1), ("stderr", 2)):
        diff = list(difflib.unified_diff(
            text(base[index]).splitlines(),
            text(row["new"][index]).splitlines(),
            f"{label} {stream}", f"new {stream}", lineterm="", n=0))
        for line in diff[:12]:
            print(f"        {printable(line)}")
        if len(diff) > 12:
            print(f"        ... {len(diff) - 12} more diff lines")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Differential of `verify` between the pinned v1.4.0 "
                    "engine and another engine.")
    parser.add_argument("--old", required=True,
                        help="the v1.4.0 engine (sha256-pinned oracle)")
    parser.add_argument("--new", required=True, help="the engine under test")
    parser.add_argument("--json", metavar="OUT", help="write the full report here")
    parser.add_argument("--require-zero-pending", action="store_true",
                        help="fail while any ledger entry is still pending")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")

    for path in (args.old, args.new):
        if not Path(path).is_file():
            parser.error(f"not a file: {path}")
    old, new = str(Path(args.old).resolve()), str(Path(args.new).resolve())
    old_sha = sha256_bytes(Path(old).read_bytes())
    new_sha = sha256_bytes(Path(new).read_bytes())
    if old_sha != ORACLE_SHA256:
        print(f"refusing to run: --old is not the v1.4.0 engine\n"
              f"  expected sha256 {ORACLE_SHA256}\n"
              f"  got             {old_sha}", file=sys.stderr)
        return 2

    print(f"old: {old}\n     sha256 {old_sha}")
    print(f"new: {new}\n     sha256 {new_sha}")
    print(f"platform: os.name={os.name}, {platform.platform()}, "
          f"Python {platform.python_version()}")

    report = []
    results: dict[str, list[dict]] = {}
    with tempfile.TemporaryDirectory(prefix="fp-differential-") as tmp:
        # Resolved, so recorded absolute paths are spelled the way the
        # engines' own working directory is (no short names, no /var alias).
        corpus = Corpus(Path(tmp).resolve(), new)
        skipped = corpus.skipped
        fmt, strict, argv, cwd, env, stdin = corpus.cases[0].runs[0]
        shape = verdict_shape(text(spawn(old, argv, cwd, env, stdin)[1]))
        if shape is None:
            raise SystemExit("the old engine printed no verdict on a frozen fixture")
        print(f"verdict shape (v1.4.0 on a frozen fixture): {len(shape[0])} "
              f"top-level keys, {len(shape[1])} checks rows")
        for case in corpus.cases:
            rows = results[case.name] = run_case(case, old, new, shape)
            if case.same_as:
                for row, first in zip(rows, results[case.same_as]):
                    if ((row["differs"] or first["differs"])
                            and row["status"] not in FAILING
                            and row["new"] != first["new"]):
                        row["status"] = "contradiction"
                        row["problems"] = [
                            f"output differs from {case.same_as!r}: the verdict "
                            "depends on what is at the outside path"]
                        row["reference"] = (first["new"], "that case's new")
            status = case_status(case, rows)
            tag = f" [{case.rq}]" if case.rq else ""
            print(f"  [{status}] {case.name}{tag}", flush=True)
            for row in rows:
                if row["status"] in FAILING:
                    show_failure(row)
            report.append({
                "name": case.name,
                "kind": "genuine" if case.expect is None else "ledger",
                "rq": case.rq,
                "status": status,
                "runs": [{
                    "mode": row["mode"], "status": row["status"],
                    "differs": row["differs"],
                    "old_exit": row["old"][0], "new_exit": row["new"][0],
                    "problems": row["problems"],
                    **({"old_stdout": text(row["old"][1]),
                        "old_stderr": text(row["old"][2]),
                        "new_stdout": text(row["new"][1]),
                        "new_stderr": text(row["new"][2])}
                       if row["differs"] else {}),
                } for row in rows],
            })

    runs = [run for case in report for run in case["runs"]]
    count = {status: sum(1 for run in runs if run["status"] == status)
             for status in ("holds", *FAILING)}
    # The same counts over the runs where the engines differ: these add up
    # to `differences`. A contradiction can also be a run that still equals
    # v1.4.0's while a case sharing its bundle does not.
    differing = {status: sum(1 for run in runs
                             if run["differs"] and run["status"] == status)
                 for status in ("holds", *FAILING)}
    genuine = [case for case in report if case["kind"] == "genuine"]
    ledger = [case for case in report if case["kind"] == "ledger"]
    pending = sum(1 for case in ledger if case["status"] == "pending")
    by_rq: dict[str, int] = {}
    for case in ledger:
        if case["rq"]:
            by_rq[case["rq"]] = by_rq.get(case["rq"], 0) + 1
    summary = {
        "cases": len(report), "runs_per_engine": len(runs),
        "genuine_cases": len(genuine), "ledger_entries": len(ledger),
        "differences": sum(differing.values()),
        "allowed_by_ledger": differing["holds"], "unlisted": differing["unlisted"],
        "contradictions_differing": differing["contradiction"],
        "contradictions_equal_to_old": count["contradiction"] - differing["contradiction"],
        "vacuous": count["vacuous"],
        "ledger_holding": sum(1 for case in ledger if case["status"] == "holds"),
        "ledger_entries_by_rq": by_rq,
        "pending": pending, "skipped": skipped,
    }
    failed = bool(count["unlisted"] or count["contradiction"] or count["vacuous"]
                  or (args.require_zero_pending and pending))

    print(f"\ncorpus: {summary['cases']} cases, {summary['runs_per_engine']} "
          f"runs per engine ({len(genuine)} genuine cases, {len(ledger)} "
          f"ledger entries)")
    print(f"differences: {summary['differences']} (allowed by the ledger: "
          f"{differing['holds']}, unlisted: {differing['unlisted']}, contradicting "
          f"the ledger: {differing['contradiction']}"
          + (f", vacuous: {differing['vacuous']}" if differing["vacuous"] else "")
          + ")")
    if summary["contradictions_equal_to_old"]:
        print(f"contradictions that still print v1.4.0's output: "
              f"{summary['contradictions_equal_to_old']} (a case sharing their "
              f"bundle prints something else)")
    if count["vacuous"]:
        print(f"vacuous ledger runs: {count['vacuous']}")
    print(f"ledger: {summary['ledger_holding']} of {len(ledger)} entries hold")
    print("ledger entries that depend on an RQ: "
          + ", ".join(f"{rq} {by_rq[rq]}" for rq in sorted(by_rq)))
    print(f"pending: {pending}"
          + (" (failing: --require-zero-pending)"
             if args.require_zero_pending and pending else ""))
    print(f"skipped: {len(skipped)}")
    print("RESULT: " + ("FAIL" if failed else "PASS"))

    if args.json:
        Path(args.json).write_text(json.dumps({
            "old": old, "old_sha256": old_sha, "new": new, "new_sha256": new_sha,
            "os_name": os.name, "platform": platform.platform(),
            "python": platform.python_version(),
            "summary": summary, "passed": not failed, "cases": report,
        }, indent=2), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
