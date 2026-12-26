# Changelog

All notable changes to ForgeProof are documented in this file.

## [1.4.1] - 2026-12-25

"Verify hardening." A security patch to the verifier, in the line of v1.2.1
and v1.2.2. **No bundle byte and no format change**: the format stays at
1.1.0, and the code that writes, canonicalizes, and signs a bundle is
untouched. What changes is what `verify`, the PR gate, and preflight do with
input they should not trust.

No legitimate bundle changes verdict in default mode: a genuine bundle whose
files are unmodified gets the same `verified` and the same exit code as under
v1.4.0, and the four frozen fixtures (v1.0.1, v1.1.0, v1.2.2, v1.3.0 engines)
still verify with zero errors and zero warnings, strict mode included. One
case goes the other way: on Windows, a genuine bundle on which v1.4.0 ended
in a traceback now verifies (the key-comment item under Fixed). Some
genuine bundles are *reported* differently, and under `--strict` they now
fail. They are listed under Compatibility; read that section before
upgrading a strict CI check. **forgeproof-verify v1.1.1 (commit `0a54de6`)
vendors this verifier.** The Action at v1.1.0 runs the v1.3.0 verifier,
which has none of these fixes.

### Security

- **`verify` no longer opens a recorded path that lies outside both the
  project root and the directory it is run from.** A path on a network
  share or another drive, an absolute path elsewhere, and a `..` climb are
  refused before any file-system call. Inside those two directories it
  still reads what a bundle names; what that leaves open is the fourth item
  of this section. Through
  v1.4.0, `verify` opened whatever path a bundle named: an artifact path that
  was absolute, that climbed with `..`, or that (on Windows) named a network
  share, and a chain file whose name is built from `issue.number`. Verifying
  a bundle from an untrusted source therefore disclosed, through the verdict,
  whether a file outside the project exists, whether it is a regular file,
  and whether it matches a digest the bundle's author chose; for the chain
  file the verdict also echoed parts of the content (the block count, each
  block's index, action and timestamp, and the recorded commit). The
  companion Action verifies bundles that pull requests supply. Now a recorded
  path is judged twice before anything is read. First by spelling, with no
  file-system access: its normalized absolute form has to lie inside the
  project root (as the root is spelled, or as it resolves), and a path that
  fails this for the project root and for the working directory is passed to
  no file-system call. Then by location: each symbolic link or Windows
  junction on the way is read as a link before it is followed, a link whose
  target lies outside is not followed, and the resolved location has to lie
  inside the resolved root. An outside artifact is counted in
  `artifacts_missing` and reported as `Artifact path outside the project
  root, not checked: <path>`; an outside chain file as `Chain file path
  outside the project root, not checked. Cannot verify chain integrity.`,
  with no chain length, timestamps, commit, or timeline in the output. Each
  is a warning by default and a `[strict] ` error under `--strict`, neither
  is tamper-class, and `complete` is `false`. The output is identical
  whether the outside path holds a matching file, a different file, a
  directory, or nothing. No JSON key and no `checks` row was added.
- **Three rules are stricter than a plain "inside the root" test.** On POSIX
  a path that climbs above its root with `..` is outside even when the rest
  of it leads back in (otherwise the verdict would depend on whether a
  directory the bundle names exists). The chain file's `.forgeproof/`
  directory has to lie inside its root itself, so a `.forgeproof` that is a
  link out of the project no longer leads the verifier to another project's
  chain. On Windows, device names (`nul`, `con`, and their family) and
  `\\?\` spellings are outside.
- **What "not checked" costs.** Once a recorded path is refused as outside,
  default mode no longer reports tampering of the file behind it: where
  v1.4.0 printed `Artifact tampered` or `Artifact is not a file` (exit 1),
  v1.4.1 prints the "not checked" warning (exit 0, `complete: false`).
  `--strict` fails on the path itself. A plainly spelled in-project path
  keeps its tamper verdict.
- **Two lookups stay, and they are a residual exposure.** A recorded path
  is looked up inside the project root and, when it is not found there,
  inside the directory `verify` runs from (the layout older than v1.2.0).
  So is the chain file, in every layout and with `--project-root` as well.
  Neither directory has to be the project the bundle describes: without
  `--project-root` the project root is taken from the path given to
  `--rpack`, so it is where the bundle was saved (a loose bundle's own
  directory; for `<dir>/.forgeproof/x.rpack`, the directory `<dir>`). A
  bundle from an untrusted source can therefore still name a file under
  either directory, and the verdict shows whether it exists, whether it is
  a regular file, and whether it matches a digest. A chain file found in
  the `.forgeproof/` directory of either one has part of its content shown
  as well: the JSON verdict carries its block count, first and last
  timestamps, and recorded commit, and the markdown report prints each
  block's index, action, and timestamp. The issue number can steer that
  lookup inside the `.forgeproof/` directory: on Windows a number such as
  `x/../sub/other` reaches `.forgeproof/sub/other.json`, and on POSIX it
  does once a directory `.forgeproof/chain-x` exists. Keeping the bundle in
  `.forgeproof/` prevents none of this. Before verifying a bundle from an
  untrusted source, put it in the project it claims to describe or in an
  empty directory, and run `verify` from there. The companion Action runs
  `verify` from the job's workspace. In the default workflow, with one
  checkout and `project-root` left alone, the workspace is the checkout.
  With a second checkout, files generated into the workspace, or another
  `project-root`, the workspace holds more than the project. Where v1.4.0
  had no bound, the bound is now two directories the user chose.

### Fixed

- **A missing or too-old `ssh-keygen` is no longer reported as tampering.**
  With an `ssh-keygen` that has no `-Y` (before OpenSSH 8.1), v1.4.0 printed
  `Ed25519 signature verification FAILED`, and the markdown report read
  TAMPER DETECTED on a genuine bundle; with none on `PATH` it died with a
  traceback. `verify` now prints `Signature not checked: this ssh-keygen
  does not support -Y verify (OpenSSH 8.1+ required)` or `Signature not
  checked: ssh-keygen not found (OpenSSH 8.1+ required)`. Verification still
  fails (exit 1), the other checks still run, and neither message is
  tamper-class. To tell "too old" from "rejected", `verify` asks
  `ssh-keygen` to verify a built-in known-good signature, and only after a
  signature check has failed: a genuine bundle on a working toolchain
  starts no extra process.
  Only a probe that ran and was refused changes the message; if it stalls or
  cannot be started, the `signature verification FAILED` verdict stands. On
  a machine without `-Y`, a forged signature and a genuine one read the
  same, "not checked", because nothing was checked; the root digest, chain,
  artifact, and attestation checks still report what they find.
- **Preflight checks the OpenSSH 8.1 floor.** It used to look for
  `ssh-keygen` on `PATH` and nothing more, and the engine's own strings
  named 8.0 as the floor. The v1.4.0 entry below said those strings would
  wait for v1.5.0;
  this release fixes them early. Preflight now runs one known-answer
  `ssh-keygen -Y verify` (message on stdin through a pipe, a 10-second
  timeout, no key generated), and its `ssh-keygen` entry carries an additive
  `detail`: `ssh-keygen -Y verify works`, `ssh-keygen not found`,
  ``ssh-keygen found but `-Y verify` failed; ForgeProof needs OpenSSH 8.1 or
  later``, `ssh-keygen -Y verify did not finish within 10 seconds`, or
  `ssh-keygen could not be started`. The install hint reads `Install OpenSSH
  8.1+ (included on macOS/Linux; on Windows, run Windows Update or install
  Git for Windows)`.
- **The PR gate reads a UTF-8 byte-order mark the way `verify` does.** A
  valid bundle behind a byte-order mark verified but was blocked by the
  gate. The gate now allows it; a byte-order mark followed by garbage is
  still blocked.
- **An error message or a verdict where v1.4.0 printed a traceback**, for
  these inputs, each still exit 1:
  - a bundle file that is not UTF-8 (UTF-16, UTF-32, a stray byte, a legacy
    code page): `forgeproof: error: bundle is not UTF-8 text (<path>):
    <reason>` on standard error, nothing on standard output;
  - `version` that is an array or object: `Bundle malformed: version is an
    array or object`;
  - `artifacts` that is not an array, an entry that is not an object, an
    entry whose `path` is absent or not a string, and an entry with no
    `sha256` whose file is present: `Bundle malformed: artifacts is not an
    array`, `… artifact entry <i> is not an object`, `… has no string path`,
    `… has no sha256`;
  - `evaluation` that is not an object, and `uncovered_requirements` such as
    `[1]`: `Bundle malformed: evaluation is not an object`, `…
    evaluation.uncovered_requirements is not a list of strings`;
  - a chain file whose bytes are not decodable text: the existing `Chain
    hash mismatch: chain file has been modified since bundle was signed`.

  `Bundle malformed` is not tamper-class: the document was signed in that
  shape, and on its own it reads VERIFICATION FAILED. On a bundle with an
  attestation, a malformed `artifacts` that no longer equals the signed
  subjects also fails the subject check (`Attestation subjects do not match
  the bundle's artifacts`), and then the report reads TAMPER DETECTED. An
  entry that is not an object is left out of that comparison, so on its own
  it does not have this effect. Two things keep v1.4.0's behaviour: a
  `version` that is a scalar or an unknown string (`5`, `null`, `"9.9.9"`)
  is still one warning, and `artifacts` given as `{}` or `""` is still read
  as no artifacts. Every other `artifacts` value that is not an array, and
  every `evaluation` value that is not an object (`5`, `0`, `true`, `null`,
  `"abc"`), went from a traceback to `Bundle malformed`.
- **On Windows, `verify` no longer crashes on a genuine bundle whose key
  comment the ANSI code page cannot encode.** The comment of `public_key` is
  free text inside what the bundle signs (`ssh-keygen` writes `user@host` by
  default), and `verify` wrote it to its temporary allowed-signers file in
  the system's ANSI code page. With a comment that code page cannot encode,
  such as a non-Latin `user@host` under code page 1252, v1.4.0 ended in a
  `UnicodeEncodeError` traceback: exit 1 and nothing on standard output, in
  JSON, `--strict`, and markdown alike. The file is now written as UTF-8,
  and the bundle verifies (exit 0). This is a deliberate change of exit code
  on a genuine bundle, from 1 to 0. Every bundle with such a comment that
  reaches the signature check changes, not only a genuine one: where v1.4.0
  printed the traceback, `verify` now gives the verdict the same bundle gets
  with an ASCII comment. (A bundle whose `signature` is absent, empty, or
  not a string, or whose `root_digest` is not a string, gets its verdict
  before that check, in v1.4.0 as now.)
  One whose artifact was modified, that is signed by another key, or whose
  content was edited reads its usual failure (exit 1); one whose chain file
  is missing verifies with one warning (exit 0, or exit 1 under `--strict`).
  The change applies wherever Python's locale encoding cannot encode the
  comment. On Windows that encoding is the ANSI code page. On POSIX the
  crash was seen only on Linux under the C locale with Python's UTF-8 mode
  and locale coercion switched off (`PYTHONUTF8=0 PYTHONCOERCECLOCALE=0`):
  with `LC_ALL=C` alone Python turns its UTF-8 mode on and v1.4.0 verifies,
  and no legacy locale such as ISO-8859-1 was run. Where the encoding can
  encode the comment, v1.4.0 already gave these verdicts and the output is
  byte-identical; that was run on Linux under WSL with a UTF-8 locale and on
  Windows with Python's UTF-8 mode, and not on macOS.
- **The JSON Schema's patterns mean the same under Python's `re` as under
  ECMA-262.** In the five patterns `$` became `(?![\s\S])`, and the `.` in
  the `public_key` comment became `[^\n\r\u2028\u2029]`. Under ECMA-262 the
  accepted language is unchanged. A Python consumer of the schema now
  rejects what an ECMA-262 validator always rejected: a trailing LF on
  `version`, `public_key`, `signature`, the sha256 members, and the DSSE
  `payload`, and a CR, U+2028, or U+2029 in the `public_key` comment. The
  schema's `$id` moved to the v1.4.1 tag URL, which resolves once that tag
  exists; the v1.4.0 schema stays available, unchanged, at its own tag URL.
  **Open for the maintainer's decision, not settled:** `(?![\s\S])` is a
  look-ahead. It is valid ECMA-262, the dialect JSON Schema names, and it
  works in Python, but a regular-expression engine without look-around
  cannot compile it. That was confirmed for the Rust `regex` engine (through
  ripgrep: "look-around, including look-ahead and look-behind, is not
  supported"), and Go's `regexp` has the same limit per its documentation
  (not run). A validator built on such an engine that could load the v1.4.0
  schema cannot load this one.

### Added

- **`stress/differential_verify.py`**, a harness that runs the v1.4.0 engine
  (pinned by sha256) and the current engine over one corpus, in JSON and
  markdown, lenient and strict. On the genuine cases it requires stdout,
  stderr, and the exit code to be equal byte for byte; every other case has
  to give the outcome a ledger names for it, and an unlisted difference
  fails the run. Run locally before this entry was written: Windows, 100
  cases (52 genuine, 48 ledger), 0 unlisted differences; Linux under WSL,
  93 cases (52 genuine, 41 ledger), 0 unlisted differences. A
  `verify-differential` CI job runs it on Ubuntu, macOS, and Windows. That
  job has not run on a hosted runner yet, and the harness has not been run
  on macOS at all.
- A Node step in the `format-identity` CI job that compares the old and new
  schema patterns as ECMA-262 regular expressions over a fixed corpus, and
  six more invalid documents in the schema driver (11 in all). Not yet run
  on a hosted runner either.
- 79 tests (311 → 390): path confinement, the outside-path outcomes and
  their independence from what is at the path, the malformed-input rows,
  the gate's byte-order mark, the `ssh-keygen` capability checks in
  preflight and `verify`, the schema's pattern forms, the encoding of the
  allowed-signers file, and a phrase list:
  nine wordings the documents used for the old path handling and the old
  OpenSSH floor, searched for in seven documents (this entry among them). It
  catches those wordings coming back, not a new way of saying the same
  thing.

### Changed

- The specification (`skills/run/references/rpack-format.md`) states what
  the reference verifier does with recorded paths, with malformed members,
  and without a usable `ssh-keygen`; "Missing chain files or artifacts
  produce warnings, not errors" now says "(errors under `--strict`)"; the
  version form reads "strings of ASCII decimal digits".
- `docs/media-type.md`: the registration template's paragraph on recorded
  paths describes the confined verifier and what remains, and its "Published
  specification" names the v1.4.1 tag. Nothing has been submitted; the
  ledger line is unchanged.
- `PRIVACY.md`: the read-side exception stated in 1.4.0 is narrowed to two
  directories, the project root and the one `verify` runs from, with what a
  bundle from an untrusted source can still learn there.
- `README.md`: the install section leads with this repository's own
  marketplace (Anthropic deprecated its community marketplace repository on
  2026-12-08, and that listing stopped at v1.2.2); the hooks section says
  what the in-session PR gate cannot see and names the required CI check as
  the enforcement point; OpenSSH wording, troubleshooting entries, and a
  Security Model bullet for the above.
- `skills/verify/SKILL.md` explains the three new message families, so they
  are not reported as tamper. `docs/branch-protection.md` gains guidance for
  the strict outside-path failure.
- The dogfood workflow (`.github/workflows/verify-provenance.yml`) and the
  consumer recipe (`README.md`, `docs/branch-protection.md`) pin
  `forgeproof-verify` **v1.1.1** (commit `0a54de6`), which vendors this
  engine.
- `ROADMAP.md`: opens the v1.4.1 block; v1.5.0 is re-scoped to named SSH
  signing keys and OpenSSH's hybrid post-quantum key type; the Sigstore tier
  moves to v1.7.0.

### Compatibility

- **Genuine bundles that are reported differently.** In default mode each
  still verifies (`verified: true`, exit 0) while its files are unmodified,
  with the file reported as "outside the project root, not checked", one
  warning, `artifacts_missing` +1, and `complete: false`. Under `--strict`
  the exit code goes from 0 to 1, as it already does for any missing
  evidence.
  1. A v1.0.x bundle that recorded an absolute path into its original
     checkout, verified from a different checkout on the same machine while
     the original still exists. (v1.0.x recorded paths as the agent supplied
     them; the producer has refused absolute and escaping paths since
     v1.1.0.)
  2. A bundle recorded on POSIX from a file whose name literally contains a
     backslash climb (`..\x`), verified on Windows, where that name is a
     climb.
  3. A v1.0.x bundle that recorded an absolute path to a file inside the
     project, spelled through an alias of a parent directory (a symbolic
     link, a junction, or a Windows 8.3 short name), when the verifier's
     root is spelled canonically. The opposite case, a root reached through
     an alias with the canonical path recorded, is checked as before.

  The same goes for a recorded path that meets one of the three stricter
  rules above (on POSIX a climb above the root that returns, a `.forgeproof`
  linked out of the project, a `\\?\` spelling) and for one that reaches its
  file through an in-project link to a place outside. There is no flag that
  restores the old behaviour.
- **An input that crashed in v1.4.0 only because of what was at a path now
  refused as outside** no longer exits 1 by default: it is "outside, not
  checked" (exit 0, or 1 under `--strict`). Known members: an artifact entry
  with an outside path, no `sha256`, and a file at that path; a chain file
  reached through a climbing issue number whose bytes are undecodable.
  Keeping exit 1 would make the verdict depend on what is at the outside
  path. On Windows a device name as the recorded path (`nul`) goes from
  `Artifact is not a file` (exit 1) to the same outcome.
- The seven legacy keys of `verify`'s JSON keep their names, order, and
  types; no key and no `checks` row is added. `hooks/hooks.json` is
  byte-identical to v1.4.0. No new runtime dependency. Preflight is stricter:
  it fails on an `ssh-keygen` without `-Y`, on one that does not answer
  within 10 seconds, and on one that cannot be started. v1.4.0's preflight
  passed all three, although signing needs `-Y sign`, also new in OpenSSH
  8.1.

### Known limits

- **"Clean errors" covers the inputs listed above, not every input.** Still
  a traceback, as in v1.4.0: a chain file that exists but cannot be opened;
  a lone surrogate in a member the markdown report prints, or in
  `public_key`, `signature`, or `root_digest`; a character in `signature`
  or `root_digest` that Python's locale encoding cannot encode, which in
  practice means Windows and a character outside the ANSI code page (run
  under code page 1252, and on Linux under the C locale with Python's UTF-8
  mode switched off; no bundle ForgeProof wrote has one, both members being
  ASCII, and the key comment, which a genuine bundle can carry, is fixed
  above); on POSIX a path component over 255 bytes or an over-long
  issue number. `verify` also still ends in a traceback when a file named
  `ssh-keygen` on `PATH` cannot be started (preflight reports that case).
- **Creating a bundle with a key whose comment is not ASCII, where Python's
  locale encoding is not UTF-8 (in practice Windows), goes wrong.**
  Unchanged from v1.4.0 and not fixed in this release. `ssh-keygen` writes
  the comment as UTF-8 and the engine reads the public key file in the
  locale encoding. Under code page 1252, with comments given through
  `ssh-keygen -C`, that read either ended in a `UnicodeDecodeError`
  traceback (a Cyrillic `user@host`) or returned a garbled comment without
  any error (`andré@café` came back as `andrÃ©@cafÃ©`), and what the read
  returns is what the bundle records. With `PYTHONUTF8=1` every comment was
  read correctly. Not tested: the default comment of an account whose name
  has such characters, and a whole run with such a key.
- On Windows the probe's 10-second limit is not a hard bound if
  `ssh-keygen.exe` is a launcher whose child keeps the output pipe open.
- The checks on a recorded path and the read that follows are separate
  steps. A process that rewrites the tree between them is outside what this
  release guards against, which is a hostile document, not a hostile
  machine.

## [1.4.0] - 2026-09-20

"A name of its own." **No bundle byte changed**: the bundle format stays at
1.1.0, no member is added, removed, or re-typed, and the code that writes,
canonicalizes, signs, and verifies a bundle is untouched. (A bundle written
by this release differs from a v1.3.0 one only where the plugin version is
recorded: the attestation's builder fields, the chain's finalize block, and
so `chain_hash`.) What the release adds is around the format, not in it:
a normative specification, a published JSON Schema, opt-in detection files,
and a media type name — `application/vnd.forgeproof.rpack+json` (vendor
tree; status: `docs/media-type.md`). A name is not a trust signal: it
changes nothing about what a bundle proves.

Every prior `.rpack` still verifies with zero errors and zero warnings,
strict mode included, now enforced in CI by **four** frozen fixtures (v1.0.1,
v1.1.0, v1.2.2, v1.3.0 engines). **forgeproof-verify v1.1.0 remains current
— the verifier is unchanged.**

### Added

- **Normative specification.** `skills/run/references/rpack-format.md` — same
  path, same `#slsa-buildtype-v1` anchor, both sealed into every attestation
  — is now the normative description of the format: a stability statement,
  an identity section, what is normative for *validity* (the member table,
  the exact canonical serialization behind `root_digest`, the canonical
  SSHSIG rule, and the four attestation checks that bind a verifier) kept
  apart from what is normative for *emission* (bytes on disk: `version` then
  `format` first, which puts the `format` marker within the first 256 bytes;
  UTF-8 without BOM; LF or CRLF), the verification requirements (Python
  3.11+ stdlib plus `ssh-keygen`), and a format-bump checklist.
- **JSON Schema for format 1.x** at `schemas/forgeproof-rpack-1.schema.json`
  (2020-12), with an immutable tag-pinned `$id`. It describes the
  specification's member table, allows unknown members at every level, and
  never infers a member from `version`; `attestation` is optional, and when
  present only `dsseEnvelope` is required of it. `verify` never reads the
  schema. Proven against the four frozen fixtures and fresh bundles only:
  v1.0.x engines accepted free-form record data, so no claim is made that
  every historical bundle validates.
- **Opt-in detection files**: `share/mime/packages/forgeproof-rpack.xml`
  (shared-mime-info) and `share/magic/forgeproof` (libmagic). **ForgeProof
  never installs them** and never runs `update-mime-database` or `xdg-mime`;
  the manual recipes are in `docs/media-type.md`, with the limits stated
  up front: plain `file` prints `application/json` unless told `-e json`,
  and a key-sorted or BOM-prefixed copy is recognized by its file name only.
- **`docs/media-type.md`**: the one ledger line that records where the media
  type's registration stands, the RFC 6838 §5.6 template as it will be
  submitted, what a registration does and does not
  change (trust, verification, GitHub: nothing), the detection recipes, the
  `.gitattributes` and editor snippets, and the known limits. Every other
  surface uses the bare type name and points there.
- **`format-identity` CI job**, the only place the consumer-side tools run
  (`jsonschema==4.26.0` installed with `--require-hashes`; `shared-mime-info`,
  `gio`, `file` with versions printed). It asserts that the four fixtures, a
  fresh bundle, and two tolerated variants validate against the schema and
  that five invalid documents fail for their intended reason; that the XML
  and the magic rule detect every fixture and a fresh bundle as written, with
  CRLF line endings, and compact; and that the documented limits hold.
- **Fourth frozen compat fixture** (`fixtures/v130/`, v1.3.0 engine, format
  1.1.0) — the first with an attestation: green lenient and strict with zero
  warnings, the three attestation checks `ok`, four tamper cases red.
- `.gitattributes`: `*.rpack linguist-language=JSON`, so bundles in this
  repo render as JSON on GitHub, in the file view and in diffs; the same
  optional line is documented for user repos. ForgeProof never writes it
  for you.
- 21 tests (290 → 311): `TestV130Compat` and `TestFormatIdentity` — spec path
  and anchor frozen, canonical form matches the spec, no floats in any
  fixture, the format marker within the first 256 bytes, schema structure,
  one spelling of the type across the five files that carry it as data (the
  XML, the magic file, the spec, the schema, `docs/media-type.md`),
  consumer-side tools absent from the engine, no skill touches repo or
  desktop configuration, the attestation-wrapper tolerances the spec
  requires of a verifier, the documented limitation that `verify` resolves
  recorded paths as given, and the registration-wording sweep with its
  one-ledger-line rule.

### Changed

- `README.md`: a "Format identity" section, the `verify` requirement stated
  in one sentence, fixture and test counts refreshed.
- The documented OpenSSH floor is 8.1 (README, the specification, and the
  registration template): `ssh-keygen -Y sign` / `-Y verify` first shipped
  in OpenSSH 8.1. The engine's own strings still say 8.0+ until v1.5.0 —
  the engine is untouched in this release.
- `PRIVACY.md` **corrects an omission**: from v1.3.0 the attestation carries
  `startedOn` / `finishedOn` (the first and last chain block times), and the
  chain file has always recorded a time per block. Not a new disclosure —
  the data was already there; the policy now lists it. The "does not" list
  gains the MIME / `.gitattributes` / editor-settings line. File System
  Access now states the one read outside the project: `verify` opens a
  bundle's recorded artifact and chain-file paths as given (the security
  considerations in `docs/media-type.md` say the same).
- `docs/compliance-mapping.md`, `docs/cosign-interop.md`: the keyless-signing
  tier renumbered v1.4 → v1.5.
- `ROADMAP.md`: v1.4.0 is this release; the keyless-signing milestone moves
  to v1.5.0 and attested review to v1.6.0 (order unchanged).

### Compatibility

- `hooks/hooks.json` and every `SKILL.md` byte-identical to v1.3.0; no new
  preflight requirement. Nothing new is run or required; the new files ship
  in the plugin directory and are never copied out of it.
- Engine remains a single stdlib-only file with no new import; the schema
  validator and the MIME tools are CI-only and never named in it.

## [1.3.0] - 2026-08-15

"Speak the industry's language." Every bundle now *also* carries a
standards-conformant attestation — an in-toto Statement v1 with a SLSA
Provenance v1 predicate, DSSE-signed inside a Sigstore bundle by the same
ephemeral Ed25519 key that signs the chain — verifiable with plain cosign and
no ForgeProof code present. Still pure stdlib; cosign is consumer-side only.

The bundle **format version bumped, for the first time, to 1.1.0 —
additively**. Every prior `.rpack` still verifies with zero errors *and zero
warnings*, strict mode included, enforced in CI by three frozen fixtures
(v1.0.1, v1.1.0, v1.2.2 engines). In the reverse direction, a v1.1.0 bundle
verified by a **pre-v1.3 verifier is green with exactly one benign warning**
("Version mismatch: expected 1.0.0, got 1.1.0") — expected behavior, not a
failure.

### Added

- **Pure-stdlib RFC 8032 Ed25519** (sign/verify/public-from-seed), locked to
  the RFC's own test vectors and hardened for hostile input: `s >= L`
  malleability, non-canonical (`y >= p`), non-square, invalid-sign-bit, and
  wrong-length encodings are all rejected without raising. OpenSSH
  `openssh-key-v1` seed extraction dies actionably on encrypted, foreign, or
  truncated keys and refuses to sign if the derived public key does not match
  the embedded blob.
- **Attestation emission in `finalize`.** Subjects are the deduplicated
  artifacts (a zero-edit run attests the chain itself); the predicate carries
  the issue, requirements, **human approval events**, builder identity with
  per-field provenance labels (model `self-reported` via the new `--model`
  flag, Claude Code version `measured`, plugin version `engine-constant`),
  the base branch as a resolved dependency, and the chain byproduct reusing
  the sealed LF-normalized `chain_hash`. Embedded under a new top-level
  `attestation` key — inside `root_digest`, so the SSHSIG covers it — and
  exported byte-identically as `.forgeproof/issue-N.sigstore.json` with the
  key as `issue-N.pub.pem`; the ordinary seal commit stages both. The DSSE
  layout (exactly one keyid-free signature, empty `publicKey` identifier) is
  the one both pinned cosign binaries verify.
- **`approval` chain action** (`--gate`, `--decision
  approved|rejected|changes-requested`, `--note`), recorded by the run skill
  at the plan gate. The engine fills `approver` from `git config user.email`
  itself — never from a flag — degrading to `""` rather than blocking.
  Labeled `evidence: agent-recorded` in the predicate: the AI asserts the
  human approved; it is not cryptographic proof of consent.
- **Three additive verify checks**: `attestation` (statement/envelope
  well-formed, hostile payloads fail cleanly), `attestation_signature` (DSSE
  verifies under the bundle's **own** ssh-ed25519 key — the key binding is
  the point), `attestation_subjects` (signed subjects equal the bundle's
  artifacts; chain byproduct equals the sealed `chain_hash`, compared never
  recomputed). An absent attestation is **silent**: `skipped`, zero errors,
  zero warnings, in every mode including `--strict`. Real alteration is
  tamper-class; a signed-malformed attestation is VERIFICATION FAILED, never
  TAMPER. New additive result key `attestation` and a markdown report
  section with the exact cosign reproduction command.
- **Required `cosign-interop` CI job**: builds a real bundle with the actual
  engine and verifies it with **two exactly-pinned cosign binaries (v2.6.5
  and v3.1.3)** — one run per artifact with cosign hashing the file itself
  (never fed the attestation's own digest, which is vacuous for tamper), a
  `--digest` run recomputed from disk, and tampered-artifact plus
  tampered-envelope cases proven red.
- **`docs/cosign-interop.md`** (the exact tested recipe and its pitfalls) and
  **`docs/compliance-mapping.md`** (SSDF/CISA-form and EU CRA mapping as of
  2026, with the honest limits: fields required at SLSA Build L1 — no level
  claim; approvals agent-recorded; model self-reported; no compliance
  conferred).

### Changed

- **`finalize` is transactional.** The signing seed is parsed and bound to
  the published public key *before* any chain mutation, and everything after
  the chain save runs under a rollback guard: on any failure the chain file
  is restored byte-for-byte, partial outputs are removed, and the ephemeral
  key is retained so the run can simply be re-run.
- **Version recognition is membership, not equality.** `verify` accepts any
  version in `KNOWN_RPACK_VERSIONS` (append-only, membership-only, never an
  ordering) with no warning, and the format check's detail now names the
  *bundle's* version — an audit report describes the bundle, not the
  verifier. Unknown versions warn, exactly as before.
- `reset`, `init --force`, and `summary` know the attestation sidecars
  (cleanup, stale-sidecar removal, and a summary section with the cosign
  command). The PR gate and lint hook are **deliberately unchanged**:
  attestation-unaware, same budgets, same globs — verified by test.
- `PRIVACY.md` **corrects a live inaccuracy**: the bundle has always carried
  `username@hostname` in the ssh-keygen public-key comment, so the "no
  personal information" claim was false before v1.3.0 existed. It now states
  that plainly and documents the new approver-email field and sidecar files.
- **PR gate on the authoritative CI check re-pinned.** The dogfood workflow and
  the consumer recipe (`README.md`, `docs/branch-protection.md`) now pin
  `forgeproof-verify` **v1.1.0** (commit `6101dd7`), which vendors this
  v1.3.0 engine — so the authoritative PR check runs the three attestation
  checks and exposes an additive `attestation` output, while frozen v1.0.x,
  v1.1.x, and v1.2.x bundles still pass it with zero warnings.

### Compatibility

- Hooks (`hooks/hooks.json`) byte-identical; no new preflight requirements —
  cosign is never required for anything.
- Engine remains a single stdlib-only file; the only new import is `base64`.

## [1.2.2] - 2026-07-17

Hardening follow-up to v1.2.1's require-signature fix, from a second independent
review. No legitimate bundle changes verdict; both frozen compat fixtures
(v1.0.1, v1.1.0) still verify.

### Security

- **Whitespace signature malleability closed.** `signature_is_canonical` called
  `sig.strip()` before checking the SSHSIG armor, so appending whitespace (a
  newline, space, tab, or blank line) to a valid signature survived the check
  and — because `ssh-keygen -Y verify` ignores trailing bytes — still verified
  green. That violated the promise that *any* post-signing change to the
  signature turns verify red. The canonical check no longer strips; a stored
  signature is already stripped at signing time, so pristine bundles are
  unaffected while any added whitespace now turns verification red.
- **PR gate on the authoritative CI check re-pinned.** The dogfood workflow and
  the consumer recipe (`README.md`, `docs/branch-protection.md`) pinned
  `forgeproof-verify@v1.0.0`, whose vendored verifier predates the
  require-signature fix and still passed unsigned bundles. All three now pin
  **v1.0.2** (commit `0bd8aae`), which vendors this v1.2.2 engine — so the
  authoritative PR check rejects unsigned *and* whitespace-tampered bundles.
- **PR gate fails closed on crafted input.** `gate-pr` caught only
  `(OSError, ValueError)` around its bundle parse, so a deeply nested `.rpack`
  raised an uncaught `RecursionError` → exit 1 with no deny payload, which Claude
  Code treats as non-blocking (a fail-open gate bypass). It now swallows any
  parse failure and falls through to a clean block (exit 2).
- **Gate shape check tightened.** The gate accepted any non-empty
  `signature`/`public_key`/`root_digest` strings, so "a signed bundle is present"
  overstated what it checked. It now requires SSHSIG armor, an `ssh-*` public
  key, and a 64-char hex digest (still no cryptography — full verification
  remains CI's job under the 10s hook budget).

### Fixed

- **`verify` no longer tracebacks on a non-string `root_digest`.** A bundle with
  e.g. `"root_digest": 7` crashed on `stored_digest[:16]` (and, when a signature
  was present, on handing a non-string to `verify_signature`). Both paths now
  produce a clean red verdict, honoring the wrong-shape clean-error guarantee.
- **`summary` no longer tracebacks on a non-string `root_digest`.** It sliced
  `bundle['root_digest'][:16]` directly; a non-string digest now fails through
  the command's existing required-field guard like any other malformed field.
- **Deeply nested JSON dies cleanly at every entry point.** `read_json_file`
  (the shared chain/bundle reader) and the *separate* stdin-event parses in
  `gate-pr` and `lint-hook` all caught only `(json.JSONDecodeError, ValueError)`,
  so deeply nested input raised an uncaught `RecursionError`. All three now
  catch it — file reads die with an actionable error; the hooks exit cleanly
  (the gate's fail-safe is allow, lint-hook no-ops) — instead of tracebacking.

## [1.2.1] - 2026-07-17

Security patch. `verify` now requires a signature — closing a forgery hole in
which an unsigned bundle verified green. No legitimate bundle is affected:
every `.rpack` finalize produces is signed, and both frozen compat fixtures
(v1.0.1, v1.1.0) still verify, enforced in CI.

### Security

- **`verify` rejects an unsigned bundle.** A missing or blank `signature` (or a
  missing/blank `public_key`) was previously only a warning, so verification
  still passed. Because the signature is excluded from the `root_digest` (it is
  what gets signed), an attacker could rewrite a recorded artifact, re-record
  its hash, strip the signature, and recompute the keyless, public `root_digest`
  to forge `verified: true` — and the GitHub Action, which verifies with
  `--strict` by default, would show that forged PR green. `verify` now treats an
  absent signature or public key as a hard failure in every mode (not gated on
  `--strict`); the signature lives inside the `.rpack` and always travels with
  it, so its absence is never legitimate. The verdict reads `VERIFICATION
  FAILED` (not `TAMPER DETECTED`): stripping cannot be distinguished from
  never-signed, so the claim stays honest.
- **The PR gate requires a structurally valid signed bundle.** `gate-pr`
  previously allowed `gh pr create` when `.forgeproof/` held *any* file named
  `*.rpack`, so a garbage file satisfied it. It now parses each candidate and
  requires the `format`, `signature`, `public_key`, and `root_digest` fields to
  be present and non-empty. This is a fast structural check only — no
  cryptographic verification runs in the hook; that remains CI's job.

### Tests

- New `TestVerifyRequiresSignature`: deleted signature, blank signature, blank
  public key, and a full content-forge all verify red; markdown renders
  `VERIFICATION FAILED`. New `gate-pr` cases for garbage and wrong-shape
  bundles. Test fixtures that build bundles for verification now sign for real.

## [1.2.0] - 2026-07-12

"Verification by default": every PR that carries a ForgeProof bundle can now
be mechanically verified — a companion GitHub Action turns tamper or missing
evidence into a red check, and the run/push skills now guarantee the sealed
bundle is actually in the branch being verified. Bundle format unchanged —
every v1.0.x and v1.1.x `.rpack` still verifies, enforced by two frozen
fixtures in CI (v1.0.1 and v1.1.0).

### Fixed

- **The signed bundle never landed in the pushed branch.** The run skill
  committed the working tree *before* finalize produced the `.rpack`, so the
  bundle only ever existed locally — the workflow hole that would have made
  PR verification vacuous. The run skill now makes a post-finalize seal
  commit, and push refuses to proceed unless the bundle is committed at HEAD.
- `record` rejects negative `--passed`/`--failed`/`--errors`/`--warnings`
  counts and malformed `--covers` specs instead of sealing nonsense into the
  chain (issue #6).
- `record` refuses to append to a finalized chain instead of silently
  extending evidence that was already signed (issue #7).
- `detect` no longer crashes on a broken virtualenv interpreter — it falls
  back past a venv whose Python is missing or non-executable (issue #5,
  partial).

### Added

- **`verify --strict` and the `complete` output key** — verification now
  answers two questions separately: *integrity* (was anything that could be
  checked tampered with?) and *completeness* (is the chain and every recorded
  artifact actually present?). Lenient mode warns on missing evidence;
  `--strict` makes it red (issue #9).
- **`verify --project-root` and bundle-anchored path resolution** — artifact
  paths resolve relative to the bundle's location first, so a bundle
  verifies from any working directory (issue #8).
- **Structured verify JSON**: per-check `checks` array and a `bundle`
  metadata object alongside the legacy keys.
- **`verify --format markdown`** — a human audit report suitable for PR
  display, hardened against markdown/HTML injection from bundle-controlled
  strings.
- **forgeproof-verify GitHub Action** (companion repo:
  [ryanjmichie-git/forgeproof-verify](https://github.com/ryanjmichie-git/forgeproof-verify)) —
  verifies the bundle in a checked-out PR, writes the audit report to the job
  summary and as an upserted PR comment, red on tamper or missing evidence.
  This repo dogfoods it (`.github/workflows/verify-provenance.yml`), and
  `docs/branch-protection.md` is the consumer recipe: required-check setup
  (rulesets and classic), the `forgeproof/*` head-branch selectivity pattern,
  and fork-PR behavior.
- **v1.1.0 compatibility fixture** frozen in the repo with `TestV110Compat` —
  the forever contract now has two enforcement points (v1.0.1 and v1.1.0).
- README badges for CI and the companion Action.

### Changed

- `verify` JSON output gains new keys (`complete`, `checks`, `bundle`,
  `anchor`, `strict`). The legacy seven keys are byte-identical and all exit
  codes are unchanged; the new keys are purely additive, so consumers reading
  specific keys are unaffected, but whole-output comparisons will see the
  new keys.
- The push skill's PR template now mentions that bundles are verified
  automatically on PRs via the forgeproof-verify Action.

## [1.1.0] - 2026-07-03

"Runs everywhere": macOS, Windows (Git Bash and PowerShell), and minimal
Linux with no `python` symlink. Bundle format unchanged — every v1.0.x
`.rpack` still verifies, enforced by a frozen v1.0.1 fixture in CI.

### Breaking

- **Command surface renamed** (old names removed, not aliased):

  | v1.0.x | v1.1.0 |
  |--------|--------|
  | `/forgeproof <issue>` | `/forgeproof:run <issue>` |
  | `/forgeproof-push` | `/forgeproof:push` |
  | `/forgeproof-verify <path>` | `/forgeproof:verify <path>` |
  | `/forgeproof-reset <issue\|--all>` | `/forgeproof:reset <issue\|--all>` |

  No state migration needed; the `.forgeproof/` layout is unchanged.

- **`--data` removed from `init` and `record`** — quoted JSON broke on any
  shell whenever a value contained a quote character. Discrete flags replace
  it (the produced chain data is shape-identical):

  | v1.0.x | v1.1.0 |
  |--------|--------|
  | `init --data '{"title": ..., "requirements": [...]}'` | `init --title TEXT --requirement "REQ-1: text"` (repeatable) |
  | `record --action branch-create --data '{...}'` | `--branch NAME --base BASE --base-sha SHA` |
  | `record --action file-edit --data '{...}'` | `--path FILE --operation create\|modify` (engine computes the SHA-256) |
  | `record --action decision --data '{...}'` | `--context TEXT --choice TEXT --rationale TEXT` |
  | `record --action test-result --data '{...}'` | `--suite NAME --passed N --failed N [--covers "REQ-1=test_a,test_b"]... [--failed-test NAME]...` |
  | `record --action lint-result --data '{...}'` | `--tool NAME --errors N --warnings N` |

  Passing `--data` now fails with this mapping in the error message.

### Fixed

- **Signature-field malleability.** `ssh-keygen -Y verify` ignores bytes after
  the SSHSIG END marker, so the `signature` field could be altered (junk
  appended) while still verifying. Verify now also requires the signature to be
  canonical SSHSIG armor, so any post-signing change to it turns verification
  red. (Content was always protected by the root digest; no forgery was ever
  possible — this closes the cosmetic malleability.)
- **Wrong-shape (not just malformed) chain/bundle files no longer traceback.**
  A bundle whose `issue` is not an object, a chain that is `[null]` or a JSON
  object instead of a list, and an empty-object bundle passed to `summary` now
  produce a clean error or a red verdict instead of a raw AttributeError /
  TypeError / KeyError. Complements the earlier malformed-JSON hardening.
- **`preflight` could hang forever.** It probed ssh-keygen with
  `ssh-keygen -h`, which is not a help flag — it starts *interactive key
  generation* and blocks on a stdin prompt (observed freezing live sessions
  for minutes). The probe is removed (availability is a PATH lookup) and
  every engine subprocess now runs with stdin closed, so no child can ever
  block waiting for interactive input.
- **PR gate now covers the PowerShell tool.** Claude Code on Windows exposes
  a first-class PowerShell tool alongside Bash; the v1.0.x matcher (`Bash`)
  and the gate's tool check let `gh pr create` through PowerShell bypass the
  gate entirely. The matcher is now `Bash|PowerShell` and the gate accepts
  both tool names.
- **PR gate failed open on python3-only systems.** The v1.0.1 hook command
  `python3 ... gate-pr 2>/dev/null || python ... gate-pr` converted a
  legitimate block (exit 2) into `python: not found` (exit 127 —
  non-blocking) precisely on the systems the fallback targeted. Hooks are
  now two independent single-command entries (`python3` and `python`); the
  gate additionally blocks via a structured permission denial on stdout, so
  it fails closed regardless of shell exit-code translation.
- **Hook command was a PowerShell parse error.** On Windows without Git
  Bash, hooks run under PowerShell 5.1, which cannot parse `||`. No hook
  command uses shell chaining anymore.
- **Engine broke on Windows**: toolchain detection shelled out to `which`,
  `2>/dev/null`, and `| head -20`. Detection and lint now use list-form
  subprocess calls and Python-side truncation exclusively; `shell=True` no
  longer appears in the engine.
- **README pointed `claude plugin validate` at the repo root**, which
  triggers marketplace validation instead of plugin validation.
- **README overstated hook scoping** ("neither fires during normal
  sessions"); the hooks section now documents the honest per-call cost.

### Added

- **Finalize artifact recheck**: `finalize` re-hashes every recorded file
  before signing and refuses (naming the stale paths) if any changed on
  disk after recording — a signed bundle now provably matches disk at
  signing time. Bundle artifacts are deduplicated per path (latest record
  wins) so re-edited files verify correctly.
- **`lint-hook` subcommand** (new PostToolUse handler): lints only the
  edited file, only during an active run, surfaces up to 20 lines of
  findings as context, always exits 0. Replaces the full-project lint that
  previously ran on every edit.
- **Portable toolchain detection**: prefers the project's virtualenv Python
  over the engine's interpreter; JS tools are found filesystem-first in
  `node_modules/.bin` with `npx --no-install` only (never a bare `npx`
  probe, which could hit the npm registry); `detect` emits an `argv` array
  alongside each command string.
- **v1.0.1 compatibility fixture** generated with the unmodified v1.0.1
  engine and frozen in the repo; `TestV101Compat` is the forever contract
  from the roadmap's Principle 1.
- **CI platform matrix**: Ubuntu, macOS, Windows (default shell, Git Bash,
  and cmd.exe), a python3-only Debian container, and
  `claude plugin validate` against the plugin manifest (`--strict` is
  documented but not implemented on current CLI 2.1.x; CI adds it back
  once the flag exists).
- **Hook regression tests** that spawn the exact configured hook commands
  against block/allow scenarios, and a **skill-contract test** that parses
  every documented engine invocation against the real CLI.

### Changed

- Skills detect the Python interpreter once (`python3`, then `python`) and
  adapt invocation syntax to the active shell; no bare `python` assumptions
  remain anywhere.
- `lint` gained `--file` for single-file scope.
- `marketplace.json` no longer carries version fields; `plugin.json` is the
  single source of version truth (it wins anyway, so the copies were dead
  weight that could only mislead).

### Removed

- `--data` (see Breaking), `shell_run()` (the engine's last `shell=True`
  path), the `sha256sum` instruction from the skill, and both
  `marketplace.json` version fields.

### Known caveat for plugin developers

Claude Code 2.1.128 silently ignores the documented exec form for hooks
(`command` + `args` array) — the args are dropped at spawn time and
`claude plugin validate` does not flag it. ForgeProof's hooks deliberately
use single-command shell strings; do not convert them to exec form without
a live plugin-loaded retest (see the note inside `hooks/hooks.json`).

## [1.0.1] - 2026-05-12

### Fixed
- **Plugin failed to load.** `hooks/hooks.json` was missing the top-level `"hooks"` wrapper expected by Claude Code's Zod schema, producing a validation error on install (reported via `/doctor`). The events are now nested under `hooks` and the file references `https://json.schemastore.org/claude-code-settings.json` for editor validation.
- **PreToolUse PR gate never fired.** The matcher `Bash(gh pr create)` is permission-rule syntax, not hook-matcher syntax (matchers are regex against the tool name only). The gate is now a regex match on `Bash`, with the command inspection handled by a new `gate-pr` subcommand in `forgeproof.py` that parses the hook event JSON from stdin and exits with code 2 (block + surface stderr to Claude) when no `.rpack` bundle is present.
- Hook command falls back from `python3` to `python` so the gate works on Linux installs that ship only `python3` and Windows installs that ship only `python`.

### Tests
- Added `TestCmdGatePr` covering allow/block paths, unrelated commands, non-Bash tools, and malformed stdin. 44 tests pass.

## [1.0.0] - 2026-04-15

Initial public release.

### Skills
- `/forgeproof <issue>` — Full 4-phase pipeline: parse & plan, generate, evaluate, package
- `/forgeproof-push` — Push branch and create PR with provenance metadata
- `/forgeproof-verify <path>` — Verify .rpack bundle integrity (signature, chain, artifacts)
- `/forgeproof-reset <issue|--all>` — Clean up provenance state, branches, and ephemeral keys

### Provenance Engine
- Ed25519-signed SHA-256 hash chain with tamper-evident block linkage
- Ephemeral keypair generation per bundle (private key deleted after signing)
- Multi-language toolchain detection (Python, TypeScript/JavaScript, Go)
- Explicit file staging (no `git add -A`) to prevent committing generated artifacts
- Re-run handling: `--force` flag on init, graceful branch/PR detection
- `reset` subcommand for cleaning up chains, bundles, and keys

### Hooks
- PreToolUse: blocks `gh pr create` without a signed .rpack bundle
- PostToolUse: runs project linter during active ForgeProof runs (scoped to sessions with an active chain)

### Testing
- 38 automated tests covering all subcommands, chain integrity, verification, and E2E pipeline
- `claude plugin validate` passes with 0 errors
- Validated end-to-end across 4 GitHub issues on a real Python project

### Security
- No external network calls beyond `gh` CLI and `ssh-keygen`
- No telemetry, analytics, or credential persistence
- All provenance data stored locally in `.forgeproof/`
