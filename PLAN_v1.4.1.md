# PLAN_v1.4.1.md — ForgeProof "Verify hardening" (security patch)

> **Executor instructions:** Self-contained. Assumes this document, the plugin repo at `c:\Dev\FORGEPROOF_SKILL2` (github.com/ryanjmichie-git/forgeproof-plugin), and the companion Action repo at `c:\Dev\forgeproof-verify`. **Two repos.** The Action is re-vendored because the verifier changes (release checklist item 5). Work on branch `release/v1.4.1` with one commit per phase and a single release PR at the end. This file is committed in Phase 0. Follow superpowers:executing-plans / subagent-driven-development. Nothing is submitted to IANA: the submission is on hold by Ryan's decision. Every push, tag, and release in either repo is Ryan's action or needs his explicit go.

**Status:** Proposed 2026-09-29. **Approved by Ryan 2026-12-25**, by the ten decisions recorded in Step 0b ("Ryan's decisions"): he answered A and B himself and instructed that C to J follow the recommendation recorded for each. Phases 0–5 were built before that approval, earlier on 2026-12-25, in one unattended session on the local branch `release/v1.4.1` that took the recommendation in every RQ row of §1; `git log` on the branch shows which phases exist. The decisions confirm that work as built, add one work item (decision I: the Windows code-page crash in `verify_signature` is fixed in this patch, before Phase 6), and leave one known residual for a v1.4.2 (decision G). The approval covers no push, merge, tag, or version bump: each needs Ryan's explicit go when it is due. Phases 6–8 are not started. The re-validation and the decisions taken during execution are in Step 0b.
**Target versions:** plugin `1.4.1`, a patch (RQ1). Bundle format **unchanged at 1.1.0**. The engine changes **only in `verify`, `gate-pr`, `preflight`, `read_json_file`, and two strings**; `finalize`, `record`, `canonical_json`, and `KNOWN_RPACK_VERSIONS` are untouched. `forgeproof-verify` Action → **v1.1.1** (RQ13).
**Baseline:** `main` @ `881e636` = `origin/main` = annotated tag `v1.4.0`. `plugin.json` 1.4.0. `PLUGIN_VERSION = "1.4.0"`, `RPACK_VERSION = "1.1.0"`, `KNOWN_RPACK_VERSIONS = frozenset({"1.0.0", "1.1.0"})`, `RPACK_FORMAT = "forgeproof-rpack"` (`forgeproof.py:44-50`). HEAD engine sha256 `6601e00ed368f48a59bab7653ad98223de23fcab3dbaa72c9f6c01f24c204830`.

---

## Step 0 — Prerequisite gate outcome (run 2026-09-29)

| Check | Result |
|---|---|
| `git status -sb` / `git fetch origin` | `## main...origin/main`. HEAD `881e636` == `origin/main`. Tracked tree clean. Ignored only: `.claude/`, `.fpdev/`, `CLAUDE.local.md`, `.ruff.toml`, caches. Not behind. |
| Tag | `v1.4.0` is annotated and points at `881e636`. |
| `plugin.json` | `"version": "1.4.0"` |
| Engine constants | `PLUGIN_VERSION = "1.4.0"` (`:44`), `RPACK_VERSION = "1.1.0"` (`:45`), `KNOWN_RPACK_VERSIONS` (`:49`), `RPACK_FORMAT` (`:50`) |
| **Premise "v1.4.0 engine = v1.3.0 bytes + constant/docstring"** | **Confirmed.** `git diff v1.3.0 v1.4.0 -- skills/run/scripts/forgeproof.py` has exactly two hunks: `:44` (`PLUGIN_VERSION` 1.3.0 → 1.4.0) and `:530` (docstring "v1.4 seam" → "v1.5 seam"). Both are same-length replacements, so **every line number in the 2026-09-20 engine-findings memo holds at HEAD** (re-checked one by one, §3.1). |
| CHANGELOG top | `## [1.4.0] - 2026-09-20` |
| Tests | `python -m pytest skills/run/scripts/test_forgeproof.py --collect-only -q` → **311 collected** |
| Companion Action | `origin/main` @ `6101dd7`. `verifier/UPSTREAM` has `ref=ac9da9b8…` and `sha256=f713f3e9…`, which is the v1.3.0 engine. The plugin's three pins point at `6101dd7` (v1.1.0). |

**Gate: PASS.** The premise corrections are in §2.

---

## Step 0b — Re-validation (run 2026-12-25, 87 days after the draft)

| Check | Result |
|---|---|
| Baseline | `main` == `origin/main` == `881e636` == tag `v1.4.0`. Engine sha256 still `6601e00e…`, so every line number in this plan holds. `pytest` → **311 passed**. No open PR. Open issues #4, #5, #12: none in scope. |
| CI on `main` | Last runs 2026-09-22, green. Nothing has run since. |
| **Runner images (OQ4, resolved by time)** | `ubuntu-latest` is now Ubuntu 26.04, `macos-latest` is macOS 26 arm64, `windows-latest` is Windows Server 2025 (actions/runner-images README, checked 2026-12-25). This repository's CI has never run on any of them. The first push of this branch is that first run: a red job there may be image drift and not this release. Nothing is pinned to an older image without evidence of a failure. |
| Companion Action | Unchanged. `origin/main` @ `6101dd7`, `UPSTREAM` `ref=ac9da9b8…`, latest release v1.1.0, no open PR. |
| **Community marketplace** | `anthropics/claude-plugins-community` README (commit 2026-12-08): "This repository is deprecated. It will be archived and then deleted." Its forgeproof pin is still `b8db908` (v1.2.2) and its bump workflow is still `disabled_manually`. `README.md:15-16` and `:25-26` tell users to install from it. Phase 5 gains item **F7** (below). |
| **OQ1 (resolved by source, not by probe)** | `os.symlink` fails on this box with WinError 1314 (no privilege), so the localhost probe cannot run here. CPython 3.11 `ntpath.realpath` calls `_getfinalpathname`, which opens the final target, so an in-checkout symbolic link to a UNC path would contact the named host. **The fallback applies: D1 step 2 is preceded by a link walk** that reads each link with `os.readlink` and refuses a target outside the root before anything follows it (D1, amended below). The walk runs on every platform, so real symbolic links exercise it on Linux and on the CI Windows runner. |
| Local toolchain | Git for Windows `ssh-keygen` 10.2p1, in-box 9.5p2, WSL 8.9p1 (WSL `python3` 3.10.12, uv CPython 3.11.16). Node v24.14.1. Docker CLI present, daemon not running. |

**Scope of the 2026-12-25 session:** Phases 0–5. The ROADMAP edit of Phase 0 step 3 lands in a separate commit before Phase 0 (a wider roadmap refresh that contains the Appendix C changes). Phase 6 (version bump), Phase 7 (companion repo), and Phase 8 (release) need Ryan.

**F7 (added 2026-12-25, Phase 5): README install section.** Lead with the direct-install marketplace this repository already ships (`/plugin marketplace add ryanjmichie-git/forgeproof-plugin`, then `/plugin install forgeproof@forgeproof-plugin`), which tracks `main`. State that the community marketplace listing is deprecated by its owner and frozen at v1.2.2. Claim no listing anywhere else.

**F8 (added 2026-12-25, Phase 5): README gate text.** `README.md:225` says the gate "fails **closed** regardless" and `:229` says "never a silently disabled gate". Both are true of the two block protocols and false as general statements. Add what the gate cannot see, each fact as Claude Code's documentation states it (fetched 2026-12-25; neither was live-tested): the gate runs only when Claude calls the Bash or PowerShell tool; Claude Code's `/ship` command "runs `/ship`'s own commit, push, and pull request commands itself" and for them tool hooks such as `PreToolUse` "don't run" (code.claude.com/docs/en/ship-command, Claude Code 2.1.333 or later); and "On most events, when a hook fails or times out, Claude Code still carries out the action" (code.claude.com/docs/en/hooks). Conclusion to state: the gate is a convenience inside a session, and the required CI check is the enforcement point. No hook, engine, or `hooks/hooks.json` byte changes.

**Roadmap numbering after the 2026-12-25 refresh.** v1.5.0 is still "Identity, not just integrity", re-scoped to named SSH signing keys and OpenSSH's hybrid `ssh-mldsa44-ed25519` key type. The Sigstore keyless tier moves to v1.7.0 because Sigstore is replacing that flow (blog.sigstore.dev/pqc-sigstore, 2026-10-02). Where this plan says "keyless stays v1.5.0" or "v1.5.0 candidate", read "out of scope for this patch" and "next minor".

**Execution decisions (2026-12-25; each was the orchestrator's, taken for Ryan to confirm or reverse; his answers are in "Ryan's decisions" below).**

1. **RQ4 gains a third residue case, found by the Phase 0 reviewer: an absolute in-project path spelled through an alias.** A v1.0.x bundle may record an absolute path whose spelling reaches the project through a symbolic link in a parent directory (POSIX), a directory junction, or an 8.3 short name (Windows). v1.4.0 opens it and reports it checked. D1's lexical step judges spelling, so such a path is lexically outside. Decision: **D1 step 1 accepts a candidate that is lexically inside either `abspath(root)` or `realpath(root)`** (resolving the root is safe: the user chose it). That keeps the common alias case byte-identical: the verifier's root is spelled through an alias and the bundle recorded the canonical path. The opposite case (canonical root, alias-spelled recorded path) stays **outside, not checked**: RQ4 case (iii), same class as (i), default mode still verifies, exit 0 → 1 under `--strict` only. The alternative, resolving a lexically-outside absolute path before judging it, was rejected for this patch: on Windows `realpath` opens what it resolves, so an in-checkout link reached through an alias spelling would be followed before any check. Appendix A gains both cases (A.1 "alias root", A.2 X11).
2. **Chain byte `0xFF` (Phase 0 handoff).** D4(i) and D4(v) taken literally leave one case out: on Windows the locale codec decodes `0xFF` in step 4, and step 5's `read_json_file` would then die with no verdict. Appendix D governs: inside `cmd_verify` an undecodable chain file always gives a verdict (the existing `Chain hash mismatch` error once; `chain_linkage` fail "chain file is not decodable text"), whichever read meets the bad byte.
3. **Strict markdown heading for an outside artifact.** D2's "VERIFICATION FAILED" was loose. The renderer keeps what it prints today for a strict-only error ("VERIFIED (incomplete — evidence missing)" and "FAILED under --strict:"), exactly as for `[strict] Artifact not found`. Only the row status `outside` is new.
4. **The `verify-differential` CI job (RQ18) had no phase.** It lands in Phase 4 with the other `ci.yml` change. It cannot run before the branch is pushed, so Phase 6 is its first real run.
5. **The differential ledger pins the verdict's shape.** On every ledger case where v1.4.0 emits a verdict, the new verdict's top-level key list and `checks` row names must equal v1.4.0's (constraint 3). Rows that share a bundle are compared with each other as soon as either differs from v1.4.0.

6. **Phase 1 went further than D1 and D3 in three places; all three are kept** (each was reproduced by the Phase 1 evaluator and reviewer, who agree with the reasoning for the first two and with keeping the third).
   - **POSIX: a `..` at or above the root is refused, even when the spelling comes back inside.** POSIX resolves `../probe/../proj/src/x` only if `../probe` exists, so D1's text-collapse made the verdict depend on whether a directory the bundle names exists. Cost: on POSIX a recorded path, chain name, or in-project link target that climbs above its root and returns goes from checked to "outside, not checked". Windows collapses `..` before opening and is byte-identical. Ledger row X12.
   - **`.forgeproof` must itself lie inside its root.** D3 resolved `anchor/.forgeproof` and judged the chain file against that, so a `.forgeproof` that is a link out of the project led the verifier to another project's chain. Ledger row X13. A `.forgeproof` linked to a directory inside the project is unchanged.
   - **Windows device and namespace spellings are outside** (risk register row 2 said "unchanged"; it was wrong). `abspath` maps `nul`, `con` and their family to `\\.\` names, and `\\?\C:\…` spellings are lexically outside. Ledger rows X14 and X15.
7. **"Not checked" means not checked: RQ4's sentence "in lenient mode the verdict is unchanged" holds only while the file is unmodified.** Once a path is refused as outside, default mode no longer reports tampering of the file behind it (exit 1 `Artifact tampered` or `Artifact is not a file` becomes exit 0 with the "not checked" warning and `complete: false`); `--strict` fails on it. This applies to every outside row (X2 and X4 already showed it) and to the residue cases (i)–(iii) and X12–X15. No plainly spelled in-project path loses a tamper verdict (evaluator: byte-identical in the tampered state on both platforms). The CHANGELOG says this in so many words.
8. **RQ19 understated the working-directory residual; its mitigation sentence is false.** D1 judges the cwd candidate against the working directory in every layout, not only "with the bundle outside any `.forgeproof/`". With the bundle in `proj/.forgeproof/` and `verify` run from another directory, a recorded relative path, or an absolute path under that directory, is looked up there when it is not found in the project. Keeping the bundle in `.forgeproof/` does not prevent it; running `verify` from the project (or an empty directory) does. The companion Action runs with the checkout as its working directory, so its exposure is the checkout it already reads. **Kept as planned for this patch** (the fallback is what makes cross-checkout verification work, and removing it changes genuine outcomes); Appendix B.1 and B.2 below are superseded on this point: write "inside the project root or, when not found there, inside the directory `verify` runs from", never the `.forgeproof/` mitigation. **Recommended for the next minor:** use the working-directory candidate only for a bare bundle with no `--project-root`.
   **Widened again by the fresh review of the Phase 5 texts (2026-12-25):** the residual is not only the working directory. The first lookup root is derived from how `--rpack` is spelled, so for a loose bundle it is the directory the bundle was saved in, and for `<dir>/.forgeproof/x.rpack` it is `<dir>`. An untrusted bundle saved beside private files and verified from an empty directory still gets a verdict that depends on those files. A chain file found through either lookup is echoed (length, timestamps, commit id, the markdown timeline), not only detected. The shipped advice is therefore: put an untrusted bundle in the project it claims to describe, or in an empty directory, and run `verify` from there. A v1.4.2 that limits both lookups is the recommended follow-up.
9. **A project at the root of a network share, and three more Windows forms, are fixed in Phase 1's fix pass:** share-root projects were reported "outside" (a genuine regression found by the reviewer); a link target spelled `\\?\unc\…`, `\\?\GLOBALROOT\…` or `\\?\Volume{…}\…` and a path component that looks like a drive (`d:s`) could reach `realpath`; `realpath` could return a `\\?\`-prefixed form that made an absent in-project path read as "outside"; the walk now reads junctions as well as symbolic links; the resolved comparison folds ASCII case only, so a look-alike directory name (KELVIN SIGN for `K`) is not taken for the root.

10. **Findings of the Phase 2 and Phase 3 evaluations, and what was done with each** (both phases passed; fixes are one follow-up commit).
   - **RQ6's rule has one inherited class of exceptions: an input that crashed in v1.4.0 only because of what was at a path that is now refused as outside.** Two members are confirmed: an artifact entry that names an outside path and has no `sha256`, with a file at that path (`KeyError`; ledger row X16); and a chain file reached through a climbing issue number whose bytes are undecodable (`UnicodeDecodeError`; found by the reviewer of the fix commit, no ledger row). An outside chain file that cannot be opened should behave the same (not run). v1.4.0 exited 1 on each; from Phase 1 on they are "outside, not checked" (exit 0 by default, 1 under `--strict`). Restoring exit 1 would make the verdict depend on what is at the outside path, which RQ5 forbids. A second, deliberate exception was added by Ryan's decision I (below): a bundle whose key comment Python's locale encoding cannot encode crashed in v1.4.0 once `verify` reached the signature check (`UnicodeEncodeError`, exit 1) and now gets the verdict it would get with an ASCII comment, so a genuine one verifies, exit 1 to exit 0 (ledger row X17). That encoding is the ANSI code page on Windows; on POSIX the crash was seen only on Linux under the C locale with Python's UTF-8 mode and locale coercion switched off (`PYTHONUTF8=0 PYTHONCOERCECLOCALE=0`), no legacy locale was run, and with a UTF-8 locale nothing changes.
   - **"Clean errors" covers the inputs Appendix D lists, not every input.** Still a traceback, as in v1.4.0: a chain file that exists but cannot be opened; a lone surrogate in a member the markdown report prints, or in `public_key`, `signature` or `root_digest`; on Windows a character outside the ANSI code page in those three members (a key comment such as a non-Latin `user@host`, which makes a genuine bundle crash there); on POSIX a path component over 255 bytes or an over-long issue number. The CHANGELOG names what was fixed and never says "no tracebacks". The Windows code-page case affects real users and has a one-line fix (write the temporary files as UTF-8); it is outside this plan and is left for Ryan. (Superseded by Ryan's decision I, below: the key-comment case is fixed in this patch, row X17; `signature` and `root_digest` stay as described, and not only on Windows: the same traceback occurs wherever Python's locale encoding cannot encode the character.)
   - **With an attestation present, a malformed `artifacts` member also fails the subject check**, so such a bundle reads TAMPER DETECTED, not VERIFICATION FAILED. That is truthful (the signed statement and the bundle disagree) and is kept; one test pins it.
   - **D7 narrowed: only a probe that ran and was refused means "this ssh-keygen does not support -Y verify".** If the probe times out or cannot be started after `ssh-keygen` rejected the bundle's signature, the verdict keeps v1.4.0's `Ed25519 signature verification FAILED`. Before the fix, a stalled probe turned a real rejection into "not checked" (reviewer, reproduced with a wrapper).
   - **"ssh-keygen not found" is reported only when no `ssh-keygen` is on PATH**, not for any `FileNotFoundError` (a missing temporary directory raised the same exception).
   - **Preflight no longer dies when a file named `ssh-keygen` cannot be started** (empty file, wrong format, a directory): the entry reads `ok: false` with a detail. `verify` keeps v1.4.0's behaviour for that case.
   - **Not fixed, stated here:** on Windows the 10-second limit is not a hard bound if `ssh-keygen.exe` is a launcher whose child keeps the output pipe open (`subprocess.run` waits for the pipe after killing the launcher).

**Ryan's decisions (2026-12-25).** Ryan was taken through the ten open decisions of the session handoff (IDs A to J). He answered A and B himself. For C to J his instruction was to follow the researched guidance, that is, the recommendation recorded for each; they are entered here as his decisions on that instruction. Together they are the approval in the status line. They authorize no push, merge, tag, or version bump.

| ID | Subject (where it is in this plan) | Decision |
|---|---|---|
| A | A recorded path the verifier refuses (RQ4; decision 7) | **Yes, as built.** "Not checked": a warning by default, an error under `--strict`. Default mode no longer reports tampering for a refused path. No flag restores v1.4.0's behaviour. |
| B | Three rules stricter than D1 and D3 (decision 6) | **Yes, all three kept:** the POSIX climb-above-and-return refusal, `.forgeproof` inside its root, and Windows device and `\\?\` spellings outside. |
| C | Malformed input (RQ6, RQ7; decision 10) | **Yes, as built.** Exit code 1 is kept; a one-line error or a `Bundle malformed` verdict replaces the traceback, for the inputs Appendix D lists. |
| D | The `ssh-keygen` probe (RQ8, RQ9; decision 10) | **Yes, as built.** Preflight runs one known-answer `ssh-keygen -Y verify`; `verify` reports "Signature not checked" for a missing or too-old `ssh-keygen`; the rewritten "never spawn" test stands. |
| E | Wording deferred earlier (RQ15, RQ16) | **Yes, as built.** The template and the spec sentence stay as updated. Nothing is submitted; the IANA submission stays on hold. |
| F | Roadmap order | **Yes.** The Sigstore tier is v1.7.0; v1.5.0 is named SSH signing keys with the optional hybrid key type; Principle 5 and the Distribution section stay. This replaces the order approved 2026-09-19. |
| G | The lookup residual (RQ19; decision 8) | **Not fixed in v1.4.1.** It ships as documented. A v1.4.2 that limits both lookups (the bundle's directory and the working directory) follows. |
| H | The schema's end-of-string construct `(?![\s\S])` | **Keep.** The CHANGELOG states the limit: a regex engine without look-ahead cannot compile the pattern. |
| I | The Windows code-page crash on a genuine bundle (decision 10) | **Fix in v1.4.1.** `verify_signature` must not depend on the Windows ANSI code page for a key comment (the recorded fix: write its temporary files as UTF-8). A test covers it; the differential harness gains the allowed-difference row for the input that crashed and must show everything else byte-identical. This supersedes "outside this plan" in decision 10 and adds one work item, built before Phase 6. |
| J | Where the version bump lands (RQ12) | **Yes.** In the dedicated freeze phase (Phase 6), before the Action re-vendor. |

**D1 amendment (2026-12-25): the link walk.** Between the lexical step and the `realpath` step, for a lexically-inside candidate: walk its components below the root; for each component that `os.path.islink` reports as a link, read the target with `os.readlink` (no handle to the target is opened), join a relative target to the link's directory, strip a leading `\\?\` (and map `\\?\UNC\` to `\\`), normalize lexically, and require the result to lie inside the root, where "the root" is either its lexical form or its `realpath`. A target outside means **outside**: nothing is opened. A target inside restarts the walk on the rewritten path, with a hop limit of 40 (beyond it: outside). Only a candidate that survives the walk reaches `realpath`.

---

## 1. Resolved questions (proposals, to be decided with Ryan) and Open questions

The recommendation comes first in each row. **BLOCKER-CLASS** marks a proposal that touches the forever contracts (the seven-key verify JSON, exit codes, or genuine-bundle verdicts). Each one carries an alternative.

| # | Question | Recommendation | Alternatives considered | Why |
|---|---|---|---|---|
| RQ1 | **Version / milestone** | **Patch `v1.4.1` on `release/v1.4.1`**: security hardening with no format change. Move the ROADMAP "Verify hardening" bullet (`ROADMAP.md:115`, currently under v1.5.0) into a new v1.4.1 block (RQ17). Keyless signing stays v1.5.0. | (a) fold into v1.5.0 with keyless; (b) minor v1.5.0 now and renumber keyless to v1.6.0 | SemVer policy: "Patch = fixes, minor = additive features" (`ROADMAP.md:155`). Every item here fixes a defect: an unconfined read, a gate/verify disagreement, tracebacks, a wrong version floor, and a validator quirk. None adds a feature, a key, a flag, or a format member (RQ5 rejects the additive key). The precedent is v1.2.1 and v1.2.2: both were patches that changed `verify`'s verdict on forged or adversarial input with "No legitimate bundle changes verdict" (`CHANGELOG.md:209-211, :258-261`). The Action verifies PR-supplied bundles today with `--strict` by default (`forgeproof-verify/action.yml:16`, `run_verify.py:302`), so the fix should not wait on keyless, which is the least certain milestone on the roadmap (Fulcio/Rekor). "latest minor release receives fixes" (`ROADMAP.md:158`) describes exactly a v1.4.x patch. Folding in costs nothing technically but couples a small hardening release to a large identity release. The cost of a separate patch is one extra Action re-vendor cycle, about an hour by the v1.2.1/v1.2.2 record. |
| RQ2 | **Phase 0 compat fixture** (house rule: freeze the previous engine's output when the engine changed since the last freeze) | **Do not freeze a `fixtures/v140/`.** Instead, Phase 0 freezes the v1.4.0 engine's **verify output** as the oracle of a differential harness (`stress/differential_verify.py`), pinned to the v1.4.0 engine by sha256 `6601e00e…`. | (a) freeze `v140` for cadence; (b) nothing | The rule protects *writer* output. The v1.4.0 writer is the v1.3.0 writer: the only differences are the `PLUGIN_VERSION` string (the finalize block's `builder.plugin.version`, the attestation builder fields, and so `chain_hash`) and a docstring. `fixtures/v130/` already freezes that writer at format 1.1.0. A `v140` fixture would exercise no verifier code path that `v130` does not, and would cost something. `stress/validate_schema.py:141` and `stress/check_detection.py` hard-code **four** fixtures as an anti-vacuity guard (errata item 29). The four-fixture claims in README `:48`/`:240`, CHANGELOG, and the ROADMAP v1.4.0 success criteria would also all move. This release changes *verify*, so the output worth freezing is verify's, and the differential proves byte-identity against it (§10). The rule's intent (never lose a witness of a shipped writer) is met: v1.4.1's writer is also unchanged, so v1.5.0's Phase 0 freezes the v1.4.x writer as usual. |
| RQ3 | **Confinement rule for recorded paths** (item A) | **Lexical check, then resolved check, per candidate root** (D1). Each lookup has a root: the anchor for the anchored candidate and the current directory for the pre-v1.2.0 cwd fallback. A candidate is opened only if (1) its lexically normalized absolute path (`os.path.normcase(os.path.abspath(...))`, no filesystem access) lies inside that root, **and then** (2) its `os.path.realpath` lies inside the root's `realpath`. The chain file's root is `<root>/.forgeproof`. A lexically-outside path is never passed to any filesystem call. | (a) anchor-only root: drops the cwd fallback and breaks pre-v1.2.0 layouts that `resolve_verify_anchor`'s docstring promises (`:1800-1815`); (b) lexical only: an in-checkout symlink to `/home/runner/.ssh/...` would still be followed, and the Action checks out attacker-controlled trees; (c) reject any recorded path that is absolute or contains `..`: turns genuine v1.0.x absolute-*inside* paths into "not checked" (E6); (d) opt-in `--confine`: leaves the default oracle open for everyone who runs `/forgeproof:verify` on a PR bundle | This mirrors the producer's own rule. `record` resolves and refuses anything whose resolved location leaves the root (`forgeproof.py:1045-1052`). Checking lexically first means no UNC path, other drive, or `..` climb ever reaches `exists()`, so no SMB session is opened (finding 8). Checking resolved second closes symlink escapes. Judging "inside" by location, not spelling, keeps every genuine layout the probe exercised byte-identical (E6). |
| RQ4 | **BLOCKER-CLASS: the genuine-bundle residue of confinement** | **Accept, with no escape flag.** Two genuine cases change. (i) A v1.0.x bundle recorded an absolute path into its *original* checkout and is verified from a *different* checkout on the same machine while the original still exists. (ii) A ≥v1.1.0 bundle produced on POSIX from a file literally named `..\x` is verified on Windows. In lenient mode the verdict is unchanged (`verified: true`, exit 0), but the file becomes "not checked" (one warning, `artifacts_missing` +1, `complete: false`) where it used to be checked. Under `--strict`, exit goes 0 → 1, as it already does for any missing evidence. | (a) `--allow-outside-paths` flag restoring v1.4.0 behaviour (a knob for a hypothetical user); (b) confinement only under `--strict`; (c) keep v1.4.0 behaviour and document it (status quo) | Principle 1 is "Any .rpack ever signed must verify". In default mode both cases still verify. `--strict` means "all evidence must be checked here" (`skills/verify/SKILL.md:46-48`), and a file outside the verifying checkout is evidence this verifier will not check, the same class as `[strict] Artifact not found` for a cross-repo bundle (`README.md:208`). No genuine bundle turns red in default mode. The four frozen fixtures, fresh bundles, and v1.0.x-style absolute-*inside* paths stay byte-identical (E6; Appendix A). Neither case can be told apart from the attack by anything inside the document, because keys are self-attested. **Ryan decides**: this is a behaviour change on a genuine bundle in strict mode. |
| RQ5 | **What verify outputs for an outside path** | **No new JSON key, no new check row.** An outside artifact is counted in `artifacts_missing`. Lenient mode adds the warning `Artifact path outside the project root, not checked: <path>`; strict mode adds the same text as an error behind `[strict] `. The markdown row status is `outside`. An outside chain file gives `Chain file path outside the project root, not checked. Cannot verify chain integrity.` (warning, or `[strict] ` error), sets `chain_hash` to `warn`/`fail`, sets `chain_linkage` to `skipped`, and sets `chain_blocks` to `None`, so `chain_length`/timestamps/`commit_sha` are `null` and the markdown timeline is absent. The verdict is **identical whether or not a file exists at the outside path**. | (a) additive top-level `artifacts_outside` counter; (b) a new `confinement` check row; (c) reuse "Artifact not found" verbatim | (b) changes the `checks` name list for *every* bundle, genuine included. `TestVerifyContract.test_new_keys_shape` pins that list (`test_forgeproof.py:3041-3044`), so byte-identity would be lost. (a) is additive but serves no consumer: the Action keys on `verified`/`complete`/`attestation` (`run_verify.py:164-170`). (c) would be dishonest (Principle 3): "not found" claims the verifier looked. `checked + missing + tampered = len(artifacts)` keeps holding. The new strings contain no `TAMPER_ERROR_MARKERS` substring, and the `[strict] ` prefix keeps strict errors out of the tamper verdict (`:1677-1678`). |
| RQ6 | **BLOCKER-CLASS: item C's exit codes and output form** | **Every input that tracebacks in v1.4.0 keeps exit code 1; every input that does not traceback keeps its output byte-for-byte.** Two forms of clean error. (i) A document that cannot be **read as UTF-8** goes through the existing unparseable-document path, `die()` (stderr message, exit 1, **no stdout JSON**), exactly like "is not valid JSON" today (`:88-94`). (ii) A document that **parses but has a malformed member** gets the full verdict JSON with a non-tamper error `Bundle malformed: …`, then `verified: false` and exit 1. This follows the "Signature field is not a string" (`:1885-1887`) and "Attestation malformed" (`:2092-2093`) precedent. A `version` that is a JSON array or object becomes such an error. Scalars keep today's behaviour: `"version": 5` stays one warning. `"artifacts": {}` stays "treated as empty". Error strings never embed bundle-controlled values. | (Z) treat an array/object `version` like any unrecognized version (one warning). That is uniform with `"version": 5`, but a validly signed bundle with `"version": ["1.1.0"]` would go from **exit 1 to exit 0** (probe E9 shows the scalar twin exits 0). (Y) `die()` for everything, with no verdict JSON: the Action then shows "VERIFICATION ERROR" (`run_verify.py:143-162`) instead of a report. | Today's exit code for every crash input is 1 (probe E8: 25 inputs × lenient/strict/markdown), and `die()` also exits 1, so "exit codes byte-identical" holds per input under this rule. Z is the only option that changes an exit code, and it loosens the verdict. The v1.2.1/v1.2.2 direction is tighten-never-loosen. The spec's "an unrecognized `version` is one warning, never an error" (`rpack-format.md:11`) gains one qualifier: "a `version` that is an array or object makes the document malformed". **Ryan decides** because the contract wording is per-input. |
| RQ7 | **Crash sites the brief did not list** (found by probe) | **Include them in item C under the same RQ6 rule.** They are: `evaluation` that is not an object (`:2059-2060`, `AttributeError`), `uncovered_requirements` whose join raises (`:2063`, `TypeError`), and a chain file with undecodable bytes (`:1939`, locale codec; `:1952` via `read_json_file`, which catches only `OSError` at `:84-87`). For the chain case the error is the existing `Chain hash mismatch: chain file has been modified since bundle was signed`, which is true. Every chain file any engine ever wrote is pure ASCII: `json.dumps` with the default `ensure_ascii` at `:579` and at v1.0.1 `skills/forgeproof/scripts/forgeproof.py:193`, and the four fixture chains have 0 non-ASCII bytes. `chain_linkage` becomes `fail` with "chain file is not decodable text". | defer to v1.5.0 | Same class, same function, same rule. A "clean errors" release that leaves three known tracebacks in `cmd_verify` would be false by its own CHANGELOG line. Each stays exit 1. |
| RQ8 | **Preflight `-Y` capability probe** (item D) | **A known-answer `ssh-keygen -Y verify`.** Embed three constants: a fixed message, a throwaway ed25519 public key with the comment `forgeproof-preflight` (never `user@host`), and its SSHSIG signature. The probe runs the existing `verify_signature` path with `input=` (the child gets a closed pipe, never a TTY) and `timeout=10`. `ok` means exit 0 within the timeout. The ssh-keygen check gains an additive `detail` string, and the `install` hint says 8.1+. **Rewrite** `test_preflight_never_spawns_sshkeygen` (`test_forgeproof.py:207-226`, commit `1472cf1`) into a test that pins the only permitted argv shape (`["ssh-keygen", "-Y", "verify", "-f", …, "-I", "forgeproof", "-n", "forgeproof", "-s", …]`), `input=` present, and `timeout` set. The test must also assert that `-h`, key generation, or a bare `ssh-keygen` are never spawned. | (a) sign+verify round trip: 3 processes, and it generates key material; (b) parse `ssh -V` from the directory beside ssh-keygen: a different binary that may be absent, with build-specific strings (`OpenSSH_for_Windows_9.5p2, LibreSSL 3.8.2`; `OpenSSH_8.9p1 Ubuntu-3ubuntu0.17`); (c) parse the stderr of `ssh-keygen -Y bogus`: it differs by build (E13) | A capability probe answers exactly the question: does this `ssh-keygen` do what `verify_signature` (`:182-203`) needs. Cost is 17-29 ms on this box (E13). OpenSSH 7.7p1's getopt has no `Y`, and an unknown option goes to `usage()` then `exit(1)` (R3), so an old client fails fast and never prompts. `-Y sign` and `-Y verify` shipped together in 8.1 (R1), so verifying proves signing is present too. The existing test's intent (never hang a session on an interactive prompt) is kept and made stronger. Its letter (never spawn) has to change, so **Ryan decides**. |
| RQ9 | **Verify-side `ssh-keygen` capability** (beyond the brief's letter) | **Include.** (i) `ssh-keygen` absent → today `FileNotFoundError` traceback, exit 1, no stdout (E11, re-probed). New: `signature` check `fail` with the non-tamper error `Signature not checked: ssh-keygen not found (OpenSSH 8.1+ required)`, exit 1, verdict JSON, and the stdlib attestation checks still run. (ii) `ssh-keygen` present but without `-Y` → today `Ed25519 signature verification FAILED`, a tamper marker, so the markdown says **TAMPER DETECTED on a genuine bundle** (`:196-203`, `:1589-1606`). New: only when the signature check fails, run the RQ8 probe. If the probe fails, emit `Signature not checked: this ssh-keygen does not support -Y verify (OpenSSH 8.1+ required)` instead. Exit stays 1. Healthy toolchains see byte-identical output, because the probe runs only on the failure path and passes. | defer to v1.5.0, as `PLAN_v1.4.0.md` triage deferred E5 | (i) is item C's class ("clean errors instead of tracebacks"). (ii) is item D's class: it is the same floor, and a false TAMPER claim is a Principle 3 defect on exactly the Windows 10 clients item D targets. It touches `errors` text for genuine bundles, but only on a broken toolchain, with exit unchanged. That is why it is listed as a proposal. |
| RQ10 | **Schema `$id`** (item E) | **Move it to `…/v1.4.1/schemas/forgeproof-rpack-1.schema.json`.** Also update README `:172` and `docs/media-type.md:301`. | keep the v1.4.0 `$id` because under ECMA-262 the accepted language is unchanged | The schema's own `$comment` says "The $id pins the release that last changed this schema; an unchanged schema keeps its $id across releases." Bytes change here, so the rule's letter moves it. More importantly, the `$id` URL is resolvable: keeping `v1.4.0` would leave the `$id` naming a file whose bytes differ from the file that carries it, and a Python consumer that fetches the `$id` would keep the quirk. Under ECMA-262 (R4, R5) the two documents accept the same language, so nothing breaks for ECMA validators (VS Code, ajv) still pointed at v1.4.0. The v1.4.0 URL stays immutable at its tag. Spec checklist item 3 ("re-issue the JSON Schema under a new `$id` if the schema changes", `rpack-format.md:213`) agrees. |
| RQ11 | **Version-form wording vs the pattern** (item F) | **Fix the words, not the pattern.** The spec's `:16` "(decimal integers, as in `1.0.0` and `1.1.0`)" becomes "(`<minor>` and `<patch>` are strings of ASCII decimal digits, as in `1.0.0` and `1.1.0`)". The pattern `^1\.[0-9]+\.[0-9]+` stays and accepts `1.01.0`. | tighten the pattern to `(0\|[1-9][0-9]*)` | Item E's invariant is "the ECMA-262 language is unchanged". A tightening is a semantic schema change, and it would reject documents the v1.4.0 schema accepts. Nothing needs it: versions are recognized by set membership (`:1852`), never parsed. |
| RQ12 | **Where the version bump lands** | **In a dedicated engine-freeze phase (Phase 6), before the Action re-vendor.** `plugin.json` and `PLUGIN_VERSION` both go to `1.4.1` there, and **no engine byte changes afterwards**. The release commit (Phase 8) touches docs, ROADMAP, and pins only. This departs from v1.4.0's constraint 5. | release commit last (v1.4.0 order) with a post-tag re-vendor, then a docs-only commit on `main` to move the plugin's pins | The Action's `sync-check` compares vendored bytes to the engine at `UPSTREAM.ref` (`forgeproof-verify/.github/workflows/ci.yml:15-35`), so the vendored engine must be the final engine, `PLUGIN_VERSION` included. This is the v1.3.0 precedent: the engine was final at `ac9da9b`, the Action vendored `ac9da9b`, the plugin re-pinned in `e61a7d8`, and the release landed at `ccadf13` (`git log v1.2.2..v1.3.0`). The alternative ships v1.4.1 with its own dogfood workflow and docs pinned to an Action that vendors the *unfixed* v1.3.0 verifier until a follow-up commit. |
| RQ13 | **Action versioning and the stale branch** | **forgeproof-verify v1.1.1** (patch), with `v1` moved to it. The plugin's three pins (`.github/workflows/verify-provenance.yml:24`, `README.md:119`, `docs/branch-protection.md:50`) go to the v1.1.1 commit **inside the release PR** (v1.2.2's `a063178` and v1.3.0's `e61a7d8` precedent). After the plugin tag, a readability PR re-pins `UPSTREAM.ref` to `v1.4.1` (the v1.2.2 `93d50ed` precedent). The pushed-but-never-PR'd `chore/upstream-v1.3.0-tag` (`b581336`) is superseded; Ryan deletes it. | v1.2.0 (minor) | Action history: v1.0.1 and v1.0.2 were patch re-vendors of the v1.2.1/v1.2.2 security fixes, and v1.1.0 was a minor because it added an output (`attestation`). v1.4.1 adds no Action input or output. |
| RQ14 | **Verify skill text** | **Two bullets in `skills/verify/SKILL.md`** (the error list at `:104-117` and the warnings note at `:81-88`). One says "Artifact path outside the project root, not checked" / "Chain file path outside …" is not tamper: the bundle names a location this verifier will not open (a v1.0.x bundle with an absolute path, or a hostile bundle). The other says "Bundle malformed: …" is a document signed in a broken shape, not tamper (mirroring "Attestation malformed"). | no skill change (v1.4.0's "skills untouched") | The skill tells the model to explain each error "in plain language". Without the bullets it would misread the new strings. The `[strict]` bullet at `:116-117` says "absent chain or artifacts" and would become incomplete. `TestSkillContract`'s floor is unaffected (lines added). |
| RQ15 | **IANA template text and its spec URL** (submission on hold) | **Update the template's path paragraph** (`docs/media-type.md:89-106`) to the new behaviour (draft in Appendix B.1). Point "Published specification" (`:152-155`) at `…/blob/v1.4.1/skills/run/references/rpack-format.md`. The ledger line stays "not yet submitted". Nothing is submitted. From v1.4.1 on, `docs/media-type.md` alone is the submission text; `PLAN_v1.4.0.md` Appendix A is frozen history (no test binds them, §3.1 E19). | leave the template untouched until the hold lifts | Left alone, the template on `main` says "At the time of this registration the reference verifier does not confine them", which becomes false the moment v1.4.1 ships. The template cites the spec by tag, so the tag it cites must describe the verifier the template describes. The spec text changes in v1.4.1 (F1), so the citation moves with it. v1.4.0's URL stays valid and immutable. It just describes the older verifier. |
| RQ16 | **Spec normativity for confinement, and one owner-deferred sentence** | Keep **SHOULD** for other consumers ("Consumers that resolve them SHOULD confine resolution…"). Add a plain statement of what the reference verifier does (D1/D2), stated as fact rather than as MUST. Also, **with Ryan's OK** (owner-deferred per `.fpdev/errata-sweep.md:95-96`): since the edit touches `rpack-format.md:201` anyway, "Missing chain files or artifacts produce warnings, not errors" gains "(errors under `--strict`)" and the new outside-root outcome. | MUST for all verifiers; leave `:201` as is | A MUST would bind second implementers to our exact root rule, including the cwd fallback, which is a compatibility artefact and not a design. The `:201` sentence is false under `--strict` (errata "Decisions deliberately deferred") and sits in the exact paragraph this release rewrites. |
| RQ17 | **ROADMAP edits** | **A new short `v1.4.1 — Verify hardening` block** (the v1.0.1 precedent: a patch with its own entry), 🔨 in Phase 0 and ✅ at release. It holds the moved `:115` bullet, extended to the other items. **Drop the `:98` clause "to be submitted to IANA after the tag"** because the submission is on hold. The sentence already says status lives in the ledger. Diff in Appendix C. | delete `:115` and let CHANGELOG carry it (the v1.2.1/v1.2.2 had no ROADMAP block) | The brief asks to move the bullet. A block makes "Order is firm" visible. A future-tense claim about a submission that is on hold is a status claim outside the ledger (the v1.4.0 plan's D11 rule). |
| RQ18 | **Differential harness: where it runs, and does it stay** | **`stress/differential_verify.py` (stdlib), run locally (Windows, WSL) and in a new non-required `verify-differential` CI job** on ubuntu/macos/windows. The job fetches the v1.4.0 engine (`git fetch --depth=1 origin tag v1.4.0`, then `git show`) and **asserts its sha256 is `6601e00e…`** before use. Keep it in the repo for every future engine release. Ryan decides whether it becomes a required check. | local-only evidence attached to the PR | Byte-identity on 3 OS is the release's central claim. A CI job makes it reproducible, and it is the house "differential/byte-snapshot evidence for contract-touching changes" (`CLAUDE.local.md`, working style). Pinning the oracle by hash is the Action's sync-check pattern. |
| RQ19 | **The cwd-fallback residual** | **Keep the fallback and document it.** Relative paths resolve inside the project root and, when not found there, inside the directory `verify` runs from (pre-v1.2.0 layouts). An untrusted bundle verified from a sensitive directory with the bundle outside any `.forgeproof/` can still probe files *under that directory*. Docs say: run `verify` from the project, or keep the bundle in `.forgeproof/`. | disable the cwd fallback when `--project-root` is explicit | Disabling changes genuine outcomes for anyone who passes `--project-root` and relies on the fallback. The v1.2.0 plan kept the fallback for pre-v1.2.0 layouts. The residual is bounded to a directory the user chose, where v1.4.0 had no bound at all. Filed in triage for v1.5.0. |

### Open questions (not decidable from evidence; each has a test or a fallback)

| # | Question | How it resolves |
|---|---|---|
| OQ1 | On Windows, does `os.path.realpath` on an *in-checkout* symlink or junction whose target is a UNC path contact the host? The lexical step already refuses UNC paths *spelled* in the bundle. | Phase 1 probe against `\\localhost\C$` only (never a remote host). If it does contact the host, step (2) switches to an `lstat` walk that refuses any link whose target is outside before following it. That is a one-function change, and the test stays the same. |
| OQ2 | Can CI run a **real** pre-8.1 `ssh-keygen`? The candidate is `docker run ubuntu:18.04` (OpenSSH 7.6p1; `-Y` arrived in 8.1, R1/R3) with uv-installed Python 3.11, invoked from a plain ubuntu job step. `actions/checkout` is not used inside the container. | Phase 3 tries it. Fallback: a POSIX shim named `ssh-keygen` first on `PATH` that prints `unknown option -- Y` plus usage and exits 1, matching the 7.7p1 code path quoted in R3. The shim proves the no-hang path, not the real binary. |
| OQ3 | How many genuine v1.0.x bundles in the wild carry absolute paths? | Unknowable (no telemetry, Principle "Nothing phones home"). Mitigated by RQ4: in default mode they still verify. |
| OQ4 | GitHub's `ubuntu-latest` moves to 26.04 between 2026-10-19 and 2026-11-19 (R7c), which brings Node 24, Python 3.14.4, and new apt tool versions, possibly mid-release. | Every job already pins `setup-python` 3.11. Node is used only as the ECMA-262 oracle in E3, and any Node ≥ 12 is fine. Phase 4 decides whether `format-identity` pins `ubuntu-24.04`. Printed tool versions make drift visible. |
| OQ5 | No first-party page says in one sentence "Windows 10 1809 shipped OpenSSH 7.7p1" (R2 caveat). | README wording claims only what R2a/R2b/R2e state: in-box builds "such as 7.7p1 or 8.1p1", available "Beginning with Windows 10 build 1809", 8.1p1 via Windows Update for 20H1+. The preflight probe makes the exact version irrelevant at runtime. |

---

## 2. Context: summary and strategic framing

**Thesis link.** "Don't certify the model — attest the work." A verification tool is part of the trust stack only if verifying a stranger's work is safe. Today `verify` opens whatever path a bundle names. On a CI runner or a reviewer's laptop, a hostile bundle can make it hash a file outside the project (an existence and digest oracle), open a network share on Windows, and echo parts of another project's chain file (findings 1, 7, 8, 13; re-probed in §3.1). The PR gate rejects a BOM that `verify` accepts. A malformed document produces a Python traceback instead of a verdict. And the engine still claims an OpenSSH floor (8.0) below the one it needs (8.1), so the Windows 10 clients it tells users to rely on can produce a false **TAMPER DETECTED**. v1.4.1 fixes all of it in the verifier. **It changes no bundle byte and no digest input, and it turns no genuine bundle red in default mode.** A differential proves the last point: the v1.4.0 and v1.4.1 verifiers produce byte-identical output on every non-adversarial input, on three OSes.

**What does not change:** the format (1.1.0), `finalize`/`record`/`canonical_json`, `KNOWN_RPACK_VERSIONS`, the frozen fixtures, the seven legacy keys' names and order and types, the `checks` row list, `hooks/hooks.json`, and the IANA ledger ("not yet submitted").

**Premise corrections** (the brief's statements checked against the files):
1. **ROADMAP "proposed" at :92/:98 is already gone.** The v1.4.0 pre-tag sweep removed it (`.fpdev/errata-sweep.md:15`, commit `a12d084`). What remains at `:98` is the clause "to be submitted to IANA after the tag", which is future tense, and the submission is now on hold. RQ17 drops it.
2. **PRIVACY.md :80/:100 (errata item 38) were rewritten in the same sweep.** The sentences that now describe verify following recorded paths are `PRIVACY.md:5` (Summary), `:80` (File System Access lead), `:87` (Reads), `:101` (does-not list), and the `:193` Changes row. All four live sentences change in F3.
3. **The Action's v1.3.0-tag re-pin never merged.** The memory has it "in flight", but `chore/upstream-v1.3.0-tag` (`b581336`, `ref=v1.3.0`) is pushed with no PR (`gh pr list` shows #9 as the last one), and `origin/main` still pins the commit `ac9da9b8`. It is superseded by the v1.4.1 re-vendor (RQ13).
4. **An existing regression test forbids item D as briefed.** `test_preflight_never_spawns_sshkeygen` (`test_forgeproof.py:207-226`) asserts that preflight spawns no `ssh-keygen` at all. RQ8 rewrites it to keep its anti-hang intent.
5. **The v1.4.0 CHANGELOG promised** "The engine's own strings still say 8.0+ until v1.5.0" (`CHANGELOG.md:86-87`). v1.4.1 fixes them early, and its CHANGELOG says so.
6. **WSL Ubuntu-22.04's `python3` is 3.10.12**, below the engine's 3.11 floor. WSL legs run under uv's CPython 3.11.16 (`~/.local/share/uv/python/cpython-3.11-…`), as the v1.4.0 sweep did (`.fpdev/eval-report-sweep-31058ca.md:16`). The python3-only-Linux proof is CI's `debian:stable-slim` job, not WSL.
7. The engine-findings memo numbers its items 1-14 with item 6 filed last. This plan cites them by number.

---

## 3. Research findings (verified 2026-09-29)

### 3.1 Engine, repos, and probes (each confirmed directly; probes ran the HEAD engine read-only on copies in the session scratchpad)

| # | Fact | Evidence | Consequence |
|---|---|---|---|
| E1 | HEAD engine = v1.3.0 engine + `:44` + `:530`. The v1.3.0 engine sha256 is `f713f3e9…`, the Action's vendored bytes. HEAD's is `6601e00e…`. | `git diff v1.3.0 v1.4.0`; `sha256sum` of both, and of `forgeproof-verify/verifier/forgeproof.py`. | The Action vendors the v1.3.0 verifier today. Every findings line number holds. |
| E2 | The artifact loop resolves as given: `recorded_path = Path(artifact["path"])` (`:2002`); `anchored = anchor / recorded_path`; `anchored if anchored.exists() else recorded_path` (`:2007`); `is_file()` → `sha256_file` (`:2009-2011`); mismatch → `Artifact tampered` (`:2021-2024`); `exists()` but not a file → `Artifact is not a file` (`:2026-2030`); else `Artifact not found` (`:2032-2037`). | Probe (lenient/strict): absolute outside with a matching digest → **exit 0, checked 1, no warning**; mismatching → exit 1 `Artifact tampered`; absent → warning `Artifact not found`; outside directory → exit 1 `Artifact is not a file`; `../../outside/secret.txt` → exit 0 checked; **`..\..\outside\secret.txt` on Windows → exit 0 checked**. | This is the oracle: the verdict differs by existence, type, and digest of an outside file. |
| E3 | The chain path is built from `str(issue.number)` (`:1929-1934`) via `chain_path()` (`:560-562`), anchored, with a cwd fallback. | Probe: `"number": "1/../../../../outside/stolen"` with the only chain file moved outside → **exit 0 lenient and strict, `chain_hash ok`, `chain_length 7` echoed**. | Second unconfined read. It discloses content through the verdict. |
| E4 | Chain metadata echo: `chain_length`, first/last `timestamp`, `commit_sha` (`:2224-2237`). The markdown timeline prints each block's `index`/`action`/`timestamp` (`:1708-1716`). | Code read, plus the E3 probe (`clen=7`). | Confining the chain file removes the echo (RQ5). |
| E5 | The producer has refused absolute and escaping `--path` values since `3175efb` (`:1045-1052`: resolve + `relative_to`). The v1.0.1 producer stored `d.get("path", "")` unvalidated (`skills/forgeproof/scripts/forgeproof.py:545` @ `v1.0.1`), fed from agent-supplied `<filepath>` (`skills/forgeproof/SKILL.md:120` @ `v1.0.1`). v1.0.1 stored `issue.number` as `int(issue)` (`:419`, `:628` @ `v1.0.1`). | `git show v1.0.1:…` | Genuine v1.0.x bundles may carry absolute paths (Claude Code edits by absolute path). Genuine bundles always carry an *integer* issue number. |
| E6 | Genuine-shaped paths that must keep working: an absolute path *inside* the project (the v1.0.x shape) and `src/../src/x.py`. | Probe: both **exit 0 lenient and strict, checked 1, no warning** at HEAD. | This is why RQ3 judges location, not spelling. |
| E7 | The gate reads candidates with `encoding="utf-8"` (`:2625`). `read_json_file` uses `utf-8-sig` (`:85`). | Probe: `gate-pr` on the v130 fixture → exit 0. The same bytes behind `EF BB BF` → **exit 2 (blocked)**, while `verify` on that copy → exit 0. | Item B is a one-token fix. The gate's exit contract (0 allow / 2 block) is unchanged. |
| E8 | **Item C crash inventory. Every case exits 1 with no stdout, in lenient, strict, and markdown.** Undecodable document: UTF-16 with BOM, UTF-32 with BOM, a stray `0xFF`, cp1252 `0xE9` → `UnicodeDecodeError` from `read_text` (`:85`; only `OSError` caught, `:86`). Unhashable `version` (list, dict) → `TypeError` at `:1852`. Non-array `artifacts` (`"x"`, `5`, `null`, `{"a":1}`) → `TypeError` at `:2001-2002`. Non-object entries (`5`, `"x"`, `null`) → `TypeError`. An entry without `path` → `KeyError`; `path` not a string → `TypeError` (`:2002`). No `sha256` with the file present → `KeyError` at `:2021`. **Beyond the brief:** `evaluation` not an object → `AttributeError` (`:2060`); `uncovered_requirements` `[1]` → `TypeError` (`:2063`); chain byte `0x81` → `'charmap'` `UnicodeDecodeError` at `:1939` (Windows locale codec), and `0xFF` → `UnicodeDecodeError` at `:1952`. | Scratch probes `probe_c.py` / `probe_a.py`. Rows are in Appendix D. | RQ6/RQ7. The exit code today is 1 everywhere, and so is `die()`'s. |
| E9 | **Non-crashing neighbours that must stay byte-identical** (signed, attestation removed so no other error interferes). `"version": 5` → exit 0 with one warning `Unknown bundle version: 5 (known: 1.0.0, 1.1.0)`. `"artifacts": {}` → exit 0, treated as empty. Path with NUL → `Artifact not found: src/a\x00b` (warning / `[strict]` error). Path `""` → `Artifact is not a file: ` (exit 1). No `sha256` with the file absent → not found. No `sha256` with a directory → `Artifact is not a file`. Issue as a list → `Chain file not found (None)`. | `probe_a.py` | The RQ6 rule must reproduce each exactly. Note: POSIX `os.path.realpath` raises `ValueError` on NUL (WSL 3.11), and Windows does not (probe), so D1 must fall through on `ValueError`. |
| E10 | The UTF-8 verify path: `utf8-bom-valid` → exit 0 JSON. | `probe_c.py` | The BOM tolerance the gate must match. |
| E11 | `verify` with no `ssh-keygen` on PATH → **exit 1, 0 bytes stdout, `FileNotFoundError: [WinError 2]`** (re-probed). `verify_signature` returns `returncode == 0` (`:203`). A client without `-Y` fails there, and `"signature verification FAILED"` is a `TAMPER_ERROR_MARKERS` entry (`:1589-1606`), so the markdown verdict reads "TAMPER DETECTED". | `probe_e`; code read | RQ9 |
| E12 | Preflight checks ssh-keygen by PATH lookup only (`:651-661`, comment on the `-h` hang). `"install": "Install OpenSSH 8.0+ …"` (`:660`). Docstring `:5` says "OpenSSH 8.0+". | Code; `test_forgeproof.py:207-226` | RQ8 |
| E13 | ssh-keygen on this box: Git for Windows `/usr/bin/ssh-keygen` (OpenSSH 10.2p1) and in-box `C:\Windows\System32\OpenSSH\ssh-keygen.exe` (`OpenSSH_for_Windows_9.5p2`); WSL has 8.9p1. `-Y` with no argument prints `ssh-keygen: option requires an argument -- Y` (Git) vs `option requires an argument -- Y` (in-box), so stderr is build-specific. A known-answer `-Y verify` returns rc 0 in **29 ms** (Git) and **17 ms** (in-box). | `probe_d.py` | RQ8 (a capability probe, not stderr parsing) |
| E14 | The schema has five `pattern`s ending in `$`: `version` (`:25`), `public_key` (`:111`, also `( .*)?`), `signature` (`:121`), `$defs.sha256hex` (`:125`), `payload` (`:146`). Under `jsonschema` 4.26.0: **each accepts one trailing LF, and `public_key` accepts a CR in the comment**. With `$` → `(?![\s\S])` and `.` → `[^\n\r\u2028\u2029]`, Python `re` rejects `+LF`, `+CR`, and `+U+2028`, and still accepts the valid forms. | Probe with the pinned validator and with `re` | Item E. The replacements are the ECMA-262 meanings (R4). |
| E15 | `$id` = `…/v1.4.0/schemas/forgeproof-rpack-1.schema.json` (`:3`); cited at `README.md:172` and `docs/media-type.md:301`. `test_schema_is_structurally_sane` pins the *form* of the tag, not its value (`test_forgeproof.py:4733-4740`). | grep | RQ10 costs three edits. |
| E16 | The Action runs `verify --rpack … --project-root <root> --format json|markdown [--strict]` (`run_verify.py:121-130`), with `strict` defaulting to `"true"` (`:302`). An unparseable stdout renders "VERIFICATION ERROR" and fails closed (`:143-162`). CI `sync-check` compares the fetched, recorded, and vendored sha256 (`ci.yml:15-35`); `self-test` runs 3 OSes on its own fixtures `v101`–`v130`. | Action repo read | RQ6 (a verdict JSON beats "ENGINE ERROR"), RQ13 |
| E17 | Precedents for ordering: v1.3.0 `ac9da9b` (engine final) → Action vendors `ac9da9b` → `e61a7d8` plugin re-pin → `ccadf13` release; v1.2.2 `a063178` re-pin inside the PR; Action `93d50ed` readability re-pin to the tag after release. | `git log`, Action `git log` | RQ12/RQ13 |
| E18 | Tests: 311. `test_verify_resolves_recorded_paths_as_given` (`:4929-4981`) pins the unconfined behaviour and says "When verify is hardened, change this test and that text together." `TestVerifyContract` (`:2953-3073`) pins the seven keys, the order, and the `checks` list. The compat classes assert `[strict] Artifact not found` (`:2053`, `:2244`, `:2404`, `:2607`). | grep | The test to replace; the contracts to keep. |
| E19 | Shipped sentences describing the old behaviour or floor: `docs/media-type.md:89-106` (template), `:152-155` (spec URL); `PRIVACY.md:5,:80,:87,:101,:193`; spec `rpack-format.md:11` (version warning), `:16` (version form), `:131` (check-3 parenthetical: "stops with an error … on an absent `sha256` … when the file is on disk"), `:195-201` (verification list and "warnings, not errors"); `README.md:32`, `:200`, `:208-212`; `skills/verify/SKILL.md:81-117`; `CHANGELOG.md:84-87`. No test binds the template to `PLAN_v1.4.0.md` Appendix A. | grep | Item F scope |
| E20 | ROADMAP: `:5` "Last updated: 2026-09-22"; `:98` "to be submitted to IANA after the tag"; `:115` is the Verify-hardening bullet under v1.5.0. | read | RQ17 |
| E21 | CI: `format-identity` (`ci.yml:171-190`, ubuntu-latest, `setup-python` 3.11, `jsonschema==4.26.0` hash-pinned); `stress.yml` runs 3 OSes plus `debian:stable-slim` python3-only on pushes touching `skills/**` or `stress/**`. Required checks on `main` (set 2026-09-22): `format identity`, `cosign interop` ×2, `claude plugin validate`, `pytest` ×3. | files; `.fpdev/errata-sweep.md:303-306` | Where the new proofs go |

### 3.2 External facts (fetched by fp-researcher 2026-09-29; verbatim)

| # | Source (URL, checked 2026-09-29) | Verbatim | Use |
|---|---|---|---|
| R1 | https://www.openssh.com/txt/release-8.1 ; https://www.openssh.com/txt/release-8.0 | 8.1: "OpenSSH 8.1 was released on 2019-10-09." … "ssh-keygen(1): add an experimental lightweight signature and verification ability." 8.0 (released 2019-04-17): the full text contains no `-Y`, "signature and verification", or "lightweight" entry. The nearest match is the `ssh-add -T` option. | The 8.1 floor (D, F) |
| R2 | Microsoft Learn, "upgrade in-box OpenSSH" (https://learn.microsoft.com/en-us/troubleshoot/windows-server/system-management-components/upgrade-in-box-openssh-to-latest-openssh-release); Learn "OpenSSH overview"; Win32-OpenSSH issues #1646, #1693 | "the built-in (in-box) version that ships as part of the Windows and Windows Server installation media, such as 7.7p1 or 8.1p1, often lags behind…"; "Beginning with Windows 10 build 1809 and Windows Server 2019, OpenSSH is available as a feature on demand."; #1646 reporter's in-box output "OpenSSH_for_Windows_7.7p1, LibreSSL 2.6.5" (20H1); #1693 (Microsoft collaborator, 2021-04-29): "version 8.1p1 should be available for any machine on 20H1 or newer, specifically in KB5001391". Learn install page: "Microsoft supports and services this version through Windows Update". **Caveat:** no single first-party sentence says "1809 shipped 7.7p1" (OQ5). Today's in-box version (9.5p2 on this box) is a local observation only. **UNVERIFIED** as a published fact. | README `:32` wording (F4), preflight `install` hint |
| R3 | https://raw.githubusercontent.com/openssh/openssh-portable/V_7_7_P1/ssh-keygen.c ; …/V_8_1_P1/ssh-keygen.c | 7.7p1 getopt: `"ABHLQUXceghiklopquvxy" "C:D:E:F:G:I:J:K:M:N:O:P:R:S:T:V:W:Z:" "a:b:f:g:j:m:n:r:s:t:z:"` (no `Y`); `case '?': default: usage();`; `usage()` ends `exit(1);`. 8.1p1 adds `W:Y:Z:` and `case 'Y': sign_op = optarg;`. | An old client exits 1 at once, with no prompt (RQ8, OQ2 shim) |
| R4 | https://tc39.es/ecma262/ (2027 draft) | "LineTerminator :: <LF> <CR> <LS> <PS>"; `$`: "If e = inputLength, or if regexpRecord.[[Multiline]] is true and the character input[e] is matched by LineTerminator, then … Return continue(matchState). … Return failure."; `.`: "If regexpRecord.[[DotAll]] is not true, then Remove from charSet all characters corresponding to a code point on the right-hand side of the LineTerminator production." (The `$` section notes an Annex B.1.2.6 amendment, not fetched.) | Item E equivalences |
| R5 | https://json-schema.org/draft/2020-12/json-schema-validation §6.3.3; …/json-schema-core §6.4 | "This string SHOULD be a valid regular expression, according to the ECMA-262 regular expression dialect."; "Recall: regular expressions are not implicitly anchored."; core: "These regular expressions SHOULD be valid according to the regular expression dialect described in ECMA-262, section 21.2.1". | The schema's patterns mean ECMA-262 |
| R6 | https://docs.python.org/3.11/library/re.html ; …/3/library/re.html (3.14.7) | `$`: "Matches the end of the string or just before the newline at the end of the string"; `.`: "In the default mode, this matches any character except a newline."; `\Z`: "Matches only at the end of the string." `\z` is absent from 3.11 (and `re.error: bad escape \z` locally); 3.14: "\z … Added in version 3.14." | Why `(?![\s\S])`: portable to both engines, whereas `\Z` is Python-only and `\z` is 3.14+ |
| R7 | https://raw.githubusercontent.com/actions/runner-images/main/images/ubuntu/Ubuntu2404-Readme.md ; runner-images README; issue #14748 | "Node.js 22.23.2" (image 20260920.314.1); `ubuntu-latest` = Ubuntu 24.04; migration to 26.04 "beginning October 19, 2026" … "complete the migration by November 19, 2026"; the 26.04 image lists "Node.js 24.21.0", "Python 3.14.4". | Node as the ECMA oracle in CI (E3); OQ4 |
| R8 | https://docs.python.org/3.11/library/pathlib.html | "Changed in version 3.8: exists(), is_dir(), is_file(), … now return False instead of raising an exception for paths that contain characters unrepresentable at the OS level." | Why the NUL path is "not found" today (E9) and must stay so |

---

## 4. Hard constraints

1. **No new runtime dependency** (Principle 2). The engine stays stdlib-only. `ssh-keygen` is the existing requirement. Node is CI-only in one job, as an oracle (the cosign/jsonschema precedent).
2. **Bundle compatibility is forever** (Principle 1). The four frozen fixtures verify with zero errors and zero warnings, `--strict` included, on every CI platform. **No change to bundle bytes, `root_digest` input, `canonical_json`, the writer (`cmd_finalize`), `cmd_record`, the chain format, or `KNOWN_RPACK_VERSIONS`.** `fixtures/v101`–`v130` are never regenerated, and the drivers still expect four.
3. **Verify output contract.** For every input in the genuine corpus (Appendix A.1), `verify`'s stdout, stderr, and exit code are **byte-identical** to v1.4.0's in json/markdown × lenient/strict, on Windows, macOS, and Linux. The seven legacy keys keep their names, order, and types, and **no key and no `checks` row is added**. Differences are allowed only on the listed adversarial inputs (Appendix A.2), and **every input that tracebacks in v1.4.0 keeps exit code 1**, except the bundles of row X17 (Ryan's decision I, Step 0b; some of them genuine) and the class Step 0b decision 10 names (row X16). Anything else is a blocker.
4. **Honest claims** (Principle 3). No outside-root or malformed message is tamper-class. No document claims more than the verifier does. The IANA ledger stays "not yet submitted", and `test_forbidden_phrases` stays green.
5. **Subprocess rules.** No `shell=True` anywhere. List-form argv. stdin closed or `input=`. **Every new `ssh-keygen` spawn has a timeout.** Everything runs on python3-only Linux and on Windows PowerShell 5.1. `hooks/hooks.json` stays byte-identical. `test_engine_source_has_no_shell_isms` is unchanged.
6. **Spec path and anchor frozen**: `skills/run/references/rpack-format.md`, `### SLSA buildType v1` (`#slsa-buildtype-v1`).
7. **Engine freeze before re-vendor** (RQ12). After Phase 6 no engine byte changes. An evaluator finding that needs an engine change reopens Phase 6 and then Phase 7.
8. **Surgical.** `cmd_verify` changes only at steps 1, 3, 4, 6, and 7 as specified. No refactor, no reformatting (the local `.ruff.toml` keeps the global hook off the engine), no new docstrings beyond what a changed function already carries.
9. **Plan mode.** Nothing here is implemented in this session.
10. **Out of scope:** keyless signing, identity display, key lifecycle, attested review, the IANA submission (on hold), and the community marketplace pin.

---

## 5. Summary

v1.4.1 is a security patch to ForgeProof's verifier, and it leaves the bundle format alone. **`verify` stops following recorded paths out of the project.** An artifact path or the chain-file path built from `issue.number` is opened only if it lies inside the directory it resolves against. That is judged first lexically, with no filesystem access, so a UNC or other-drive path is never touched, and then after resolving symlinks. Anything outside is reported as "not checked" (a warning, or an error under `--strict`) with a verdict that is identical whether or not a file exists there. The existence/digest oracle and the chain-content echo are gone. Genuine layouts, including v1.0.x absolute paths *inside* the project, verify byte-identically. **The PR gate reads a UTF-8 BOM like `verify` does.** **Malformed or undecodable documents get a clean error instead of a traceback**: an unreadable document dies with a message, and a malformed member yields a verdict with a non-tamper `Bundle malformed:` error. The exit code stays 1 for every input that crashes today. **The OpenSSH floor becomes 8.1 everywhere, and preflight proves it** with a 20-ms known-answer `ssh-keygen -Y verify`, with stdin closed and a timeout. **The JSON Schema's patterns now mean the same under Python's `re` as under ECMA-262**, under a new tag-pinned `$id`. Every shipped sentence about path handling and the OpenSSH floor is brought in line. A differential harness pinned to the v1.4.0 engine proves byte-identity on three OSes and lists every allowed difference. The companion Action re-vendors the new verifier as v1.1.1.

---

## 6. Design decisions (chosen option, alternatives, rationale, governing principle)

**D1: Confinement (item A).** A new engine helper, `_confined(root: Path, candidate: Path) -> bool | None`:
1. **Lexical:** `r = normcase(abspath(root))`, `c = normcase(abspath(candidate))`, inside iff `commonpath([r, c]) == r`. A `ValueError` from `commonpath` (different drives, or UNC vs drive) means outside. `abspath` only joins with `getcwd()` and normalizes. **No filesystem call happens for a lexically-outside path.**
2. **Resolved** (only if lexically inside): the same test on `realpath(root)` and `realpath(candidate)`. This catches an in-checkout symlink whose target is outside.
3. **`ValueError` from either step** (POSIX `realpath` on an embedded NUL, E9) returns `None`, meaning "unrepresentable". The caller then keeps v1.4.0's path unchanged: every filesystem call on such a path already returns `False` (R8), so the outcome stays "not found", byte-identical.

Artifact lookup (step 6, replacing `:2002-2007`): the anchored candidate `anchor / p` is judged against `anchor`, and the cwd candidate `p` against `Path.cwd()`. The order keeps v1.4.0's fallback exactly:
- use the anchored candidate if confined and it `exists()`;
- else the cwd candidate if confined;
- else the anchored candidate if confined, which gives "not found";
- else **outside** (D2).

When every candidate is confined, the code path is v1.4.0's. Differences arise only for a candidate that leaves its root. The platform decides what "outside" means: on POSIX, `..\..\x` is a legal *inside* filename, and on Windows it is a climb. Principle 1, 2.

**D2: Outcome of an outside path** (RQ5). The table below applies to artifacts. Chain-file outcomes follow D3.

| Mode | Legacy keys | `checks` | markdown |
|---|---|---|---|
| lenient | `warnings += "Artifact path outside the project root, not checked: <path>"`; `artifacts_missing += 1`; `verified` unaffected | `artifacts`: `warn` with v1.4.0's `"N missing, M checked"` detail | row status `outside`; verdict "VERIFIED (incomplete)" |
| `--strict` | `errors += "[strict] Artifact path outside the project root, not checked: <path>"`; `artifacts_missing += 1` | `artifacts`: `fail` | row status `outside`; "VERIFICATION FAILED" (never tamper; `STRICT_PREFIX` filter `:1677-1678`) |

`complete` becomes `false`. A new unit test asserts the strings match no `TAMPER_ERROR_MARKERS` entry. Principle 3.

**D3: Chain-file confinement.** The candidate `anchor / chain_path(n)` is judged against `anchor / CHAIN_DIR`, and `chain_path(n)` against `Path.cwd() / CHAIN_DIR`, with the same D1 helper and the same order as v1.4.0 (`is_file()` in place of `exists()`). A genuine integer issue number always gives `chain-<int>.json` directly in `.forgeproof/`, which is inside. Outside gives `Chain file path outside the project root, not checked. Cannot verify chain integrity.` as a lenient warning or a `[strict] ` error, sets `chain_hash` to `warn`/`fail` and `chain_linkage` to `skipped`, and sets `chain_blocks = None`, so no metadata is echoed. The message embeds no bundle value. The attestation subject/byproduct comparison (`:2178-2216`) is string-only and is unchanged. Principle 1, 3.

**D4: Clean errors (item C), per RQ6/RQ7.**
- (i) `read_json_file` also catches `UnicodeDecodeError` around `read_text` and dies with `{what} is not UTF-8 text ({path}): {e}`. This covers `verify`'s bundle read and every `load_chain` caller. Exit 1 as before, no stdout.
- (ii) Step 1: if `version` is a `list` or `dict`, add the error `Bundle malformed: version is an array or object` and set `format` to `fail`. Otherwise the code is v1.4.0's `:1850-1864` unchanged.
- (iii) Step 6: if `artifacts` is present and is neither a list nor `{}`, add the error `Bundle malformed: artifacts is not an array` and check no artifacts. Per entry i: not a dict → `Bundle malformed: artifact entry i is not an object`; `path` missing or not a string → `… entry i has no string path`; file at the path with no `sha256` → `… entry i has no sha256`. A malformed entry adds to none of the three legacy counters, so they keep meaning checked/missing/tampered. The `artifacts` row is `fail`.
- (iv) Step 7: `evaluation` present and not a dict → `Bundle malformed: evaluation is not an object`, with `eval_status` `"unknown"`. The `uncovered_requirements` join raising `TypeError` → `Bundle malformed: evaluation.uncovered_requirements is not a list of strings`.
- (v) Step 4: `UnicodeDecodeError` from `chain_file.read_text()` → the existing `Chain hash mismatch: …` string, `chain_linkage` `fail` "chain file is not decodable text", and step 5 skipped.

No new string embeds a bundle-controlled value, and none contains a tamper marker except (v)'s deliberate reuse. Principle 1, 3.

**D5: Gate BOM (item B).** `:2625` `encoding="utf-8"` becomes `"utf-8-sig"`. Nothing else in `cmd_gate_pr` changes. Principle 1.

**D6: OpenSSH floor and probe (item D), per RQ8.** `:5` and `:660` go to "8.1+". There are three constants, `_SSHSIG_PROBE_{MESSAGE,PUBLIC_KEY,SIGNATURE}`. They are generated once at implementation with `ssh-keygen -t ed25519 -C forgeproof-preflight -N ""` in a scratch temp dir, and the private key is deleted. `verify_signature` gains a keyword `timeout: float | None = None` passed to `run()`, and existing callers are unchanged. `sshsig_supported() -> tuple[bool, str]` catches `FileNotFoundError` and `subprocess.TimeoutExpired`. Preflight's ssh-keygen entry is `{"dependency", "ok", "detail", "install"}`, with `detail` additive (`gh-auth` already has one). For a 7.7 client the detail is "ssh-keygen found but `-Y verify` failed; ForgeProof needs OpenSSH 8.1 or later", and the install hint names Windows Update or Git for Windows (R2). Principle 2.

**D7: Verify-side capability (RQ9).** Step 3 catches `FileNotFoundError` from `verify_signature` → `signature` `fail`, `Signature not checked: ssh-keygen not found (OpenSSH 8.1+ required)`. On `sig_ok is False` only, `sshsig_supported()` runs. If it fails, the error becomes `Signature not checked: this ssh-keygen does not support -Y verify (OpenSSH 8.1+ required)`. Neither string matches a tamper marker. A healthy toolchain sees v1.4.0's exact strings. Principle 3.

**D8: Schema portability (item E), per RQ10/RQ11.** In all five patterns, `$` → `(?![\s\S])`. In `public_key`, `( .*)?` → `( [^\n\r\u2028\u2029]*)?`. `$id` → v1.4.1, and `$comment` is unchanged (its rule still holds). The version pattern and all descriptions are unchanged, except the `version` description if RQ11's wording is mirrored. The driver gains six negatives (`+LF` on the five patterned members, and CR in the `public_key` comment), each expected as exactly one `pattern` error at its path. A stdlib test asserts no pattern ends in `$` and none contains an unescaped `.` outside a class. The CI job adds a Node step that evaluates old and new patterns under `new RegExp(p)` and `new RegExp(p, "u")` over a fixed corpus (valid values, `+LF`, `+CR`, `+U+2028`, `+U+2029`, `CR` mid-comment, empty) and **asserts identical verdicts old vs new**. That is the machine proof that the ECMA-262 language is unchanged. Principle 1.

**D9: Truthful text (item F).** Every sentence in E19 changes in the same release as the behaviour. The template draft, the PRIVACY sentences, and README `:32` are in Appendix B. The rule is RQ15's: the template's cited spec tag must describe the verifier the template describes. Principle 3.

**D10: Release mechanics** (RQ12/RQ13): engine freeze → Action v1.1.1 → pins inside the PR → release commit → tag → readability re-pin. Principle 1 (the authoritative CI check runs the hardened verifier from the day v1.4.1 ships).

---

## 7. Work items

**Whose repo:** everything is in the plugin repo, except R1 (the Action repo). Nothing is written into a user's repo.

### T0: Differential harness and baseline (Phase 0)
| | |
|---|---|
| Rationale | RQ2/RQ18. The oracle has to exist before any engine change, so every later phase can be measured against v1.4.0. |
| Files | `stress/differential_verify.py` (new, stdlib). `--old PATH --new PATH [--json OUT]`. It refuses to run unless `sha256(--old) == 6601e00e…`. It builds Appendix A's corpus in a `TemporaryDirectory` (four fixtures × layouts L1–L4, a fresh bundle via `stress/make_bundle.py`, a fresh zero-artifact bundle via the CLI, re-serializations, re-signed genuine shapes, and the adversarial and crash corpus). It runs both engines as `[sys.executable, engine, "verify", …]` with `stdin=DEVNULL`, `encoding="utf-8"`, and a timeout. It compares stdout, stderr, and exit code byte-for-byte and checks every difference against the Appendix A.2 ledger (expected outcome per case). Anything unlisted fails. POSIX-only and Windows-only cases are gated by `os.name`. The old engine is **never** run on a remote UNC host: Windows UNC cases use `//localhost/C$/…` for the old engine, and the new engine additionally runs `//forgeproof-probe.invalid/share/x` under a unit test that fails if any filesystem call sees it. ROADMAP 🔨 block (Appendix C). |
| Acceptance | `python stress/differential_verify.py --old <v1.4.0 engine> --new <v1.4.0 engine>` gives **0 differences on the full corpus** (self-consistency). With `--new` = HEAD in Phase 0 that is the same engine, so the adversarial ledger entries report "expected difference absent" as **pending**. The mode must not pass vacuously: it prints the count of pending entries, and Phase 6 requires zero pending. |
| Principle / milestone | 1 / v1.4.1 |

### A1: Artifact path confinement (Phase 1)
| | |
|---|---|
| Rationale | Findings 1, 8, 12; E2; RQ3–RQ5. |
| Files / functions | `forgeproof.py`: new `_confined` (D1) beside `resolve_verify_anchor` (`:1800`); `cmd_verify` step 6 (`:2001-2037`) lookup and outcome (D2); `_render_verify_markdown` row status `outside` (`:1719-1725`). `test_forgeproof.py`: **replace** `test_verify_resolves_recorded_paths_as_given` with `test_verify_confines_recorded_paths`, and add `test_confinement_preserves_genuine_paths` and `test_outside_messages_are_never_tamper_class`. |
| Acceptance | See §10 Unit. Most important: for each outside case, the verdict JSON is identical with the outside file present, absent, a directory, or with a matching or mismatching digest (**oracle closed**). A UNC candidate never reaches `os.stat` (monkeypatched to fail on `\\`/`//` arguments). Absolute-inside, `src/../src/x`, L3, and L4 layouts give v1.4.0's exact output. |
| Principle / milestone | 1, 3 / v1.4.1 |

### A2: Chain-file confinement (Phase 1)
| | |
|---|---|
| Rationale | Findings 7, 13; E3/E4. |
| Files / functions | `cmd_verify` step 4 (`:1929-1934`, `:1984-1991`) per D3. |
| Acceptance | A string number climbing out gives the D3 outcome in both modes, `bundle.chain_length`/timestamps/`commit_sha` = `null`, and no markdown timeline, whether or not the outside file exists. Integer numbers are unchanged. `"x/../chain-996"` behaves exactly as v1.4.0 (inside `.forgeproof/`). |
| Principle / milestone | 1, 3 / v1.4.1 |

### B1: Gate BOM (Phase 2)
| | |
|---|---|
| Files | `cmd_gate_pr` `:2625`; `test_gate_accepts_bom_prefixed_bundle` (the E7 probe as a test: exit 0 with a BOM, and a BOM + garbage file still blocks). |
| Acceptance | E7 flips to exit 0. Every existing gate test is unchanged and green. |
| Principle / milestone | 1 / v1.4.1 |

### C1–C3: Clean errors (Phase 2)
| | |
|---|---|
| Rationale | Findings 3, 14; E8/E9; RQ6/RQ7. |
| Files / functions | `read_json_file` (`:77-94`), and `cmd_verify` steps 1, 4, 6, 7 per D4. `test_forgeproof.py`: `TestCleanErrors`, parametrized over Appendix D's crash rows (exit 1, no `Traceback` in stderr, stdout empty for die rows or a verdict JSON whose first seven keys are `LEGACY_KEYS` for malformed rows, markdown verdict "VERIFICATION FAILED" and never "TAMPER"), plus `test_clean_errors_leave_neighbours_unchanged` over E9's rows. `stress/run_stress.py`: extend `fn_malformed_rpack` (`:719-726`) with UTF-16-BOM, `version: []`, and `artifacts: 5`. |
| Acceptance | Appendix D: every "v1.4.1" cell holds, and the differential shows no change on E9 rows. |
| Principle / milestone | 1, 3 / v1.4.1 |

### C4: Verify-side ssh-keygen capability (Phase 3, only if RQ9 is accepted)
| | |
|---|---|
| Files / functions | `cmd_verify` step 3 (`:1885-1924`) per D7. Tests: `test_verify_without_sshkeygen_is_clean` (PATH emptied via monkeypatched `run` raising `FileNotFoundError`), `test_verify_old_sshkeygen_is_not_tamper` (fake `run`: rc 1 for `-Y verify`). |
| Acceptance | Both give exit 1, a verdict JSON, a non-tamper markdown verdict, and attestation checks still evaluated. A healthy toolchain is byte-identical (differential). |
| Principle / milestone | 2, 3 / v1.4.1 |

### D1–D2: OpenSSH floor and preflight probe (Phase 3)
| | |
|---|---|
| Files / functions | `forgeproof.py:5`, `:660`, the constants, `verify_signature(…, timeout=None)`, `sshsig_supported`, `cmd_preflight` (`:651-661`). Tests: rewritten `test_preflight_sshkeygen_probe_is_non_interactive` (argv shape, `input=`, `timeout`; never `-h`, `-t`, or a bare call); `test_preflight_reports_old_sshkeygen` (rc 1 → `ok: false` with detail; exit 1); `test_preflight_probe_timeout` (`TimeoutExpired` → `ok: false`); `test_probe_constants_verify` (the real KAT under `_skip_without_sshkeygen`, so it runs on every CI OS); `test_engine_states_openssh_8_1` (no `8.0+` in the engine). |
| Acceptance | Preflight on this box: Git Bash PATH (10.2p1) and PowerShell 5.1 PATH (in-box 9.5p2) both give `ok: true`, and WSL (8.9p1) too. Old client: OQ2's real 7.6p1 in CI, or the shim fallback, gives `ok: false` with detail, the process exits within the timeout, and nothing prompts. |
| Principle / milestone | 2 / v1.4.1 |

### E1–E3: Schema portability (Phase 4)
| | |
|---|---|
| Files | `schemas/forgeproof-rpack-1.schema.json` (five patterns, `$id`); `stress/validate_schema.py` (six negatives; the CI step name "five negatives" → "eleven negatives"); `.github/workflows/ci.yml` `format-identity` gains a Node ECMA-equivalence step (`node -e` with the corpus inline or in `stress/ecma_patterns.js`; no npm install); `test_schema_is_structurally_sane` gains the no-bare-`$`/no-bare-`.` assertion; README `:172` and `docs/media-type.md:301` `$id` URL. |
| Acceptance | Driver: 11 positives valid, 11 negatives each fail with exactly one `pattern` (or its original keyword) error at the expected path, 0 mismatches under `jsonschema==4.26.0`. Node step: old ≡ new on every corpus string, with and without `u`. Detection driver unchanged, 109/0. |
| Principle / milestone | 1 / v1.4.1 |

### F1–F6: Truthful text (Phase 5)
| | |
|---|---|
| Files | **F1 spec** `rpack-format.md`: `:11` (version qualifier, RQ6), `:16` (RQ11), `:131` (check-3 parenthetical rewritten to v1.4.1's behaviour: a non-object entry, a missing or non-string `path`, or a `sha256` missing while a regular file is at the path each fail with `Bundle malformed`; a directory at the path fails as not a file; an unreadable file fails as unreadable; nothing at the path follows the missing-evidence rule), `:195-201` (verification items 4 and 6 gain "inside the project root", plus the outside-root outcome and RQ16's `--strict` clause). **F2** `docs/media-type.md:89-106` (Appendix B.1), `:152-155` (v1.4.1 URL), `:301`. **F3** `PRIVACY.md` `:3` date, `:5`, `:80`, `:87`, `:101`, and a new Changes row (Appendix B.2). **F4** `README.md:32` (Appendix B.3), `:200`, troubleshooting gains one entry for the outside-root warning and one for `Bundle malformed`, the test count, and the Security Model gains one bullet ("`verify` never opens a path outside the project root"). **F5** `skills/verify/SKILL.md` (RQ14). **F6** `CHANGELOG.md` `## [1.4.1]` draft (a Security section in the v1.2.1 house format, "No legitimate bundle changes verdict in default mode" with RQ4's residue stated, the Action line, and the test count); `docs/branch-protection.md:140-146` guidance line for `[strict] Artifact path outside…`. |
| Acceptance | `test_docs_never_describe_unconfined_verify` (new; greps the spec, `docs/media-type.md`, PRIVACY, README, and the verify skill for "as given", "not confined", "does not confine", and "8.0+"); `test_forbidden_phrases` green; ledger line unchanged; `claude plugin validate` clean. A reviewer checks every E19 sentence against the Phase 1–3 behaviour. |
| Principle / milestone | 3 / v1.4.1 |

### R1: Action re-vendor (Phase 7, companion repo)
| | |
|---|---|
| Files (forgeproof-verify) | Branch `revendor/v1.4.1`: `verifier/forgeproof.py` = the plugin engine at the **Phase 6 commit SHA**, and `verifier/UPSTREAM` `ref=<that SHA>`, `sha256=<new>`. Action README version references. |
| Acceptance | Action CI green: `sync-check`, `unit` ×3, `self-test` ×3 on its `v101`–`v130` fixtures (including its CRLF v130). PR merged by Ryan, annotated tag `v1.1.1`, `v1` moved. |
| Principle / milestone | 1 / v1.4.1 release checklist item 5 |

### R2: Plugin pins (Phase 8)
| | |
|---|---|
| Files | `.github/workflows/verify-provenance.yml:24`, `README.md:119`, `docs/branch-protection.md:50` → `forgeproof-verify@<v1.1.1 SHA> # v1.1.1`. |
| Acceptance | All three identical (grep). Dogfood on a scratch `forgeproof/*` PR in `forgeproof-test-project` (§10 User). |
| Principle / milestone | 1 / v1.4.1 |

---

## 8. Roadmap mapping table

| Work item | Target | Rationale | Blocking dependency | Principle | ROADMAP edit |
|---|---|---|---|---|---|
| T0 differential + ROADMAP 🔨 | v1.4.1 Phase 0 | The oracle before any change | none | 1 | Yes: new block (Appendix C) |
| A1/A2 confinement | v1.4.1 | Moved from v1.5.0 (`:115`); security fix → patch | T0 | 1, 3 | In the new block |
| B1 gate BOM | v1.4.1 | Same bullet | T0 | 1 | Same |
| C1–C3 clean errors | v1.4.1 | Same bullet | T0 | 1, 3 | Same |
| C4 verify-side ssh-keygen | v1.4.1 (if RQ9) | Same class as C and D | D2 | 2, 3 | Same (one clause) |
| D1/D2 OpenSSH floor + probe | v1.4.1 | errata v1.5.0-backlog lines 22-25; finding 4 | none | 2 | Same |
| E1–E3 schema portability | v1.4.1 | errata 15, 22 | none | 1 | Same (one clause) |
| F1–F6 text | v1.4.1 | errata backlog lines 26-33, item 38; RQ15 | A–E | 3 | `:98` clause dropped; `:5` date |
| R1/R2 Action + pins | v1.4.1 release | Checklist item 5 | Phase 6 freeze | 1 | No |
| Keyless, identity display, key lifecycle | v1.5.0 (unchanged) | Out of scope | — | 4 | `:115` bullet removed from the v1.5.0 block |
| Producer refuses `\` in recorded paths on POSIX | v1.5.0 candidate | Closes finding 12 at the source. Out of the brief's scope; verify-side confinement already makes it harmless | — | 1 | No |
| No cwd fallback with explicit `--project-root` | v1.5.0 candidate (RQ19) | Genuine-behaviour change; needs its own review | — | 1 | No |

---

## 9. Phases

Dependency order: oracle (0) → A (1) → B+C (2) → D (3) → E (4) → F (5) → freeze (6) → Action (7) → release (8). Each phase is one commit, runs the full pytest suite, and ends with the differential. The ledger's pending count must fall monotonically.

### Phase 0: Branch, plan, differential harness, roadmap
1. `git checkout main` (must be `881e636`); `git checkout -b release/v1.4.1`; `git add PLAN_v1.4.1.md`.
2. T0: `stress/differential_verify.py`; the self-consistency run on Windows and on WSL (uv 3.11.16).
3. ROADMAP Appendix C diff with 🔨 (the `:115` move, the `:98` clause, `:5` date).
4. Verification: pytest 311 green; `differential --old v140 --new v140` → 0 differences with N pending ledger entries printed.

Commit: `test: add the verify differential harness pinned to the v1.4.0 engine; open v1.4.1 on the roadmap`

### Phase 1: Path confinement (A1, A2)
1. D1–D3; replace and add the tests; the OQ1 localhost probe on Windows (record the result in the handoff).
2. Verification: pytest green on Windows and WSL; differential → **genuine corpus 0 differences**; A.2 artifact and chain entries now hold.

Commit: `fix(verify): confine recorded artifact paths and the chain-file path to the project root`

### Phase 2: Gate BOM and clean errors (B1, C1–C3)
1. D4, D5; tests; stress additions.
2. Verification: pytest green; `python stress/run_stress.py` green; differential → genuine 0 differences, Appendix D rows hold.

Commit: `fix: gate accepts a UTF-8 BOM like verify; clean errors instead of tracebacks on malformed input`

### Phase 3: OpenSSH floor, preflight probe (D1, D2), and C4 if RQ9
1. Generate the probe constants (comment `forgeproof-preflight`; private key deleted; the command is recorded in the handoff). D6/D7; tests; OQ2's CI job `preflight (OpenSSH 7.6, ubuntu:18.04)`, or the shim fallback in the pytest matrix.
2. Verification: preflight live under Git Bash, PowerShell 5.1, and WSL (§10 User); pytest green; differential → genuine 0 differences.

Commit: `fix(preflight): enforce the OpenSSH 8.1 floor with a non-interactive ssh-keygen -Y probe`

### Phase 4: Schema portability (E1–E3)
1. D8. `$id` → v1.4.1 (RQ10). The OQ4 decision on `ubuntu-24.04`.
2. Verification: the driver in a throwaway `uv venv` in the scratchpad with the hashed requirements (never the system Python, which has `jsonschema` installed system-wide: errata item 18); the Node step run locally (`node` on Windows or WSL); pytest green; the job green on the pushed branch.

Commit: `fix(schema): make the patterns mean the same under Python re as under ECMA-262; re-issue the $id at v1.4.1`

### Phase 5: Truthful text (F1–F6)
1. Appendix B texts; spec; template; PRIVACY; README; verify skill; CHANGELOG draft; branch-protection guidance.
2. Verification: pytest green (new docs test); `claude plugin validate .claude-plugin/plugin.json` clean; a fresh-context review of every E19 sentence against the Phase 1–3 behaviour (fp-reviewer); `test_forbidden_phrases` green.

Commit: `docs: path confinement, clean errors, and the OpenSSH 8.1 floor across spec, template, privacy policy, README, and the verify skill`

### Phase 6: Engine freeze and version bump
1. `.claude-plugin/plugin.json` → `1.4.1` and `PLUGIN_VERSION = "1.4.1"` together (sync test). This is the **last engine byte change** (constraint 7).
2. Full proof: push the branch (Ryan). All CI jobs green: pytest ×3, windows shells, debian python3-only, cosign ×2, format-identity, validate, `verify-differential` ×3, stress ×3 + debian. WSL local run: pytest + differential. `/fpdev:smoke` 3/3 PASS. Differential ledger **0 pending**.
3. Record the commit SHA and the engine's sha256 for Phase 7.

Commit: `release-prep: v1.4.1 engine freeze (plugin.json and PLUGIN_VERSION)`

### Phase 7: forgeproof-verify v1.1.1 (companion repo; Ryan pushes, merges, and tags)
1. In `c:\Dev\forgeproof-verify`: `git checkout main && git pull`; branch `revendor/v1.4.1`; copy the engine from the Phase 6 SHA; UPSTREAM `ref=<SHA>`, `sha256=<…>`; README references.
2. Action CI green (R1). PR (compare URL handed over: the in-session gate blocks `gh pr create`; route any gate-trigger text through `--body-file`). Merge; annotated `v1.1.1`; move `v1`.
3. Ryan deletes the stale `chore/upstream-v1.3.0-tag` branch (RQ13).

### Phase 8: Release
1. R2 pins → v1.1.1 SHA; CHANGELOG final (date, test count from `pytest --collect-only -q`); ROADMAP 🔨 → ✅ and "Last updated". **No engine byte changes** (a sha256 check against Phase 6).
2. CI green; compare URL handed to Ryan; **merge commit**; annotated tag `v1.4.1`; GitHub Release from the CHANGELOG section.
3. Post-tag: an Action readability PR re-pins `UPSTREAM.ref` to `v1.4.1` (sync-check stays green, since the same bytes are at the tag).

Commit: `release: v1.4.1 — verify hardening`

---

## 10. Test plan (four layers)

| Layer | What proves it | Where it runs |
|---|---|---|
| **Unit** (stdlib + pytest) | **A:** `test_verify_confines_recorded_paths`: absolute outside, `../` outside, Windows `..\..\x`, Windows `C:x` and other-drive, UNC spelled `//h/s/x` and `\\h\s\x` (a monkeypatched `os.stat`/`Path.exists` fails on any UNC argument, proving no filesystem touch), POSIX symlink-out (skipped where symlinks are unsupported), and the chain climb. Each case is run in lenient and strict and in json and markdown, **and with the outside target present, absent, a directory, matching, and mismatching: verdicts identical**. `test_confinement_preserves_genuine_paths` covers absolute-inside, `./src/x`, `src/../src/x`, L3 `--project-root`, the L4 cwd fallback, and a NUL path. `test_outside_messages_are_never_tamper_class`. **B:** `test_gate_accepts_bom_prefixed_bundle`. **C:** `TestCleanErrors` (Appendix D) and `test_clean_errors_leave_neighbours_unchanged`. **C4:** the two verify ssh-keygen tests. **D:** the five preflight tests. **E:** the structural pattern assertion. **F:** `test_docs_never_describe_unconfined_verify`. The expected count is about 311 → 335; the exact number is re-measured at release. | plugin CI matrix (ubuntu/macos/windows, windows git-bash + cmd, debian python3-only) via `FP_TESTS`; local Windows; WSL under uv 3.11.16 |
| **Functional** | **The differential** (`stress/differential_verify.py`): Appendix A's corpus, 4 modes each, old = v1.4.0 (sha256-pinned), new = HEAD. It asserts byte-identical stdout, stderr, and exit on A.1 and exactly the A.2/D outcomes on the rest, with 0 unlisted differences and 0 pending at Phase 6. It runs in the `verify-differential` CI job ×3 OS, locally on Windows (PowerShell 5.1 and Git Bash), and on WSL. **Stress:** `run_stress.py` with the new malformed and BOM cases, ×3 OS + debian. **format-identity:** 11 positives / 11 negatives / 0 mismatches; Node ECMA old≡new; detection 109/0. **Old OpenSSH:** OQ2's 7.6p1 job or the shim. **Action CI:** sync-check, unit ×3, self-test ×3 with the vendored v1.4.1 engine. | `.github/workflows/ci.yml`, `stress.yml`; forgeproof-verify CI |
| **User** | `/fpdev:smoke`: 3/3 PASS (hooks and skills from the working tree, the gate included). In a scratch repo, `/forgeproof:verify` on (i) a genuine bundle → unchanged report, (ii) an adversarial bundle naming `C:\Windows\win.ini` and a `..` climb → "not checked" rows and no timeline, (iii) a UTF-16 bundle → one-line error. Preflight run live under Git Bash (Git 10.2p1 first on PATH), PowerShell 5.1 (in-box 9.5p2), and WSL (8.9p1): all `ok: true` in under a second. WSL with the 7.7-style shim first on PATH → `ok: false`, returns within the timeout. **Action dogfood:** in `forgeproof-test-project`, a `forgeproof/*` PR carrying (a) a genuine bundle → green check and report, (b) a re-signed bundle with an outside path → red under the default `strict: true`, the report says "not checked", and no outside content appears. The findings go in the release PR. | manual, recorded in the release PR |
| **Regression** | Four frozen fixtures green everywhere, `--strict` included, zero warnings. `TestVerifyContract` (seven keys, order, the `checks` list) is unchanged and green. All `[strict] Artifact not found` assertions are unchanged. `hooks/hooks.json` byte-identical. `test_engine_source_has_no_shell_isms`, `TestSkillContract` floor, and the `PLUGIN_VERSION` ↔ `plugin.json` sync all hold. `claude plugin validate` clean. The drivers still expect four fixtures. The IANA ledger line is unchanged. | plugin CI, every push |

**Success-criteria mapping (Appendix C block):**
- "no genuine bundle changes verdict in default mode" = Appendix A.1 byte-identity ×3 OS + the four compat classes.
- "outside paths never opened" = the A1/A2 unit tests (UNC no-touch, verdict invariance) + the A.2 ledger.
- "clean errors, exit codes unchanged" = `TestCleanErrors` + Appendix D + the differential.
- "8.1 floor enforced" = D tests + the old-OpenSSH job.
- "schema means the same" = Node old≡new + driver negatives.
- "Action vendors the new verifier" = Action sync-check at the Phase 6 SHA.

---

## 11. Risk register (top 5)

| # | Risk | Mitigation |
|---|---|---|
| 1 | **A genuine bundle changes outcome** (forever contract). Examples: a layout the corpus missed, a Windows path spelling (8.3 short names, case, `\\?\`, subst or mapped drives) judged outside although physically inside, or `realpath` differences on macOS `/tmp` → `/private/tmp`. | Containment compares normalized **absolute** forms of both sides (`normcase`, then `realpath` on both). The genuine corpus covers four layouts × four fixtures × 4 modes on 3 OSes, the v1.0.x absolute-inside shape, and `..`-inside. RQ4 names the only known residue. Any unlisted difference fails the differential (constraint 3). A short-name absolute path in a v1.0.x bundle would be refused lexically but still verify in default mode (RQ4's class). |
| 2 | **Confinement bypass.** Examples: a symlink or junction resolved during step 2 contacting a remote host (OQ1), a TOCTOU swap between check and open in an attacker-controlled checkout, or Windows device names (`CON`, `NUL`). | The lexical step runs before any filesystem call, so a spelled UNC path is never touched (unit-tested with a failing `os.stat`). OQ1 is probed against localhost, with the `lstat`-walk fallback. TOCTOU needs a concurrent attacker process on the verifying machine, which is outside the threat model (hostile *document*, not hostile *host*), and this is stated in the docs. Device names are inside the root, and `is_file()` is false for them, so they read as "Artifact is not a file" (unchanged). |
| 3 | **The preflight probe hangs or gives false negatives.** Examples: an `ssh-keygen` variant that prompts, antivirus latency on Windows, or bad constants. | `input=` gives a closed pipe, and `timeout=10` applies. The argv shape is pinned by test. The real KAT runs on every CI OS (`test_probe_constants_verify`) and live on Git 10.2p1, in-box 9.5p2, WSL 8.9p1, and debian stable. A false negative stops `/forgeproof:run` at preflight with a detail naming the fix, never mid-run. The probe runs only in preflight and, under RQ9, on verify's failure path. |
| 4 | **Cross-repo sequencing.** Examples: the Action vendors non-final bytes, a plugin release pins an Action that verifies with the old engine, or the stale `chore/upstream-v1.3.0-tag` branch gets merged by mistake. | The Phase 6 freeze with a sha256 recorded; Phase 8 checks the engine hash is unchanged; `sync-check` catches drift; the pins are updated inside the release PR (v1.3.0 precedent); the stale branch is deleted in Phase 7. |
| 5 | **Contract interpretation or CI drift.** Ryan may read "exit codes byte-identical" differently from RQ6. `ubuntu-latest` moves to 26.04 mid-release (R7c). | RQ4/RQ6/RQ8/RQ9 are explicit decisions with alternatives, and nothing merges before they are decided. All jobs pin Python 3.11. Node is used only as a version-agnostic ECMA oracle. OQ4 decides a `ubuntu-24.04` pin for `format-identity`. Tool versions are printed. |

---

## 12. Triage table

| Item | Decision | Rationale |
|---|---|---|
| Verify path confinement: artifacts + chain file (A) | **Include**, Phase 1 | Brief; findings 1, 7, 8, 12, 13 |
| Gate BOM parity (B) | **Include**, Phase 2 | Brief; finding 2 |
| Clean errors for the listed inputs (C) | **Include**, Phase 2 | Brief; findings 3, 14 |
| Clean errors for `evaluation`, `uncovered_requirements`, undecodable chain | **Include if RQ7 accepted** | Same class, found by probe |
| `ssh-keygen` absent / without `-Y` in `verify` | **Include if RQ9 accepted** | E5 deferred from v1.4.0; a false TAMPER claim |
| OpenSSH 8.1 strings + preflight probe (D) | **Include**, Phase 3 | Brief; finding 4 |
| Schema pattern portability, errata 15 + 22 (E) | **Include**, Phase 4 | Brief |
| Docs tail (F), incl. IANA template items 1-3 | **Include**, Phase 5 | Brief; items 1-3 are resolved by the new behaviour |
| `fixtures/v140/` | **Reject** (RQ2) | No new writer path; the drivers pin four |
| New `confinement` check row | **Reject** | Breaks `checks`-list byte-identity for every bundle |
| Additive `artifacts_outside` key | **Reject** (RQ5) | No consumer |
| Outside path = error in lenient mode | **Reject** | Turns genuine v1.0.x bundles red (Principle 1) |
| `--allow-outside-paths` / `--confine` flag | **Reject** (RQ3, RQ4) | Knobs for hypothetical users; an opt-in leaves the oracle open |
| Tighten the version pattern (no leading zeros) | **Reject** (RQ11) | A semantic schema change nothing needs |
| Producer refuses `\` in recorded paths on POSIX (finding 12) | **Defer, v1.5.0 candidate** | Outside the brief; confinement already neutralizes it on Windows verifiers |
| No cwd fallback when `--project-root` is explicit (RQ19) | **Defer, v1.5.0 candidate** | Changes genuine behaviour |
| Writer hardening (`encoding`/`newline` at `:1535`, `:579`) | **Defer** (unchanged from v1.4.0) | Writer untouched in a verify patch |
| Finding 10 (subject `str()` coercion, `NaN` payload, base64 trailing bits) | **Defer** | Not tracebacks, not in the brief, documented in the spec |
| Keyless / identity display / key lifecycle / attested review | **Out of scope**: v1.5.0 / v1.6.0 | Brief |
| IANA submission | **On hold (Ryan)**; template text updated only (RQ15) | Brief |
| Community marketplace pin | **Out of scope** | Brief |
| CHANGELOG dating policy | **Note only** | Authoring date as before |

---

## 13. Release checklist (conditional on RQ1 = patch v1.4.1)

- [ ] RQ1–RQ19 decided by Ryan (blocker-class: RQ4, RQ6, RQ8, RQ9)
- [ ] `release/v1.4.1` from `881e636`; `PLAN_v1.4.1.md` committed (Phase 0)
- [ ] Differential harness committed, oracle pinned to sha256 `6601e00e…`; self-consistency 0 differences
- [ ] ROADMAP v1.4.1 block 🔨; `:115` moved; `:98` clause dropped; "Last updated"
- [ ] Confinement: lexical-before-filesystem proven (UNC no-touch test); verdict invariance proven; genuine corpus byte-identical
- [ ] Gate accepts BOM; every crash input exits 1 with no traceback (Appendix D); neighbours unchanged
- [ ] Engine says 8.1+; preflight probe non-interactive with a timeout; the regression test rewritten, not deleted; old-OpenSSH proof recorded (real 7.6p1 or shim, stated which)
- [ ] Schema patterns portable; `$id` = v1.4.1; driver 11/11/0; Node old≡new
- [ ] Spec, template (security paragraph + v1.4.1 spec URL), PRIVACY (date + Changes row), README (`:32`, `:200`, troubleshooting, test count, `$id`), verify skill, branch-protection guidance, CHANGELOG `[1.4.1]`; ledger line **unchanged**
- [ ] Phase 6 freeze: `plugin.json` + `PLUGIN_VERSION` → 1.4.1 together; all CI green, including `verify-differential` ×3 and stress ×3 + debian; WSL pytest + differential; `/fpdev:smoke` 3/3; differential **0 pending, 0 unlisted**
- [ ] forgeproof-verify: `revendor/v1.4.1` vendors the Phase 6 SHA; CI green; merged; tag `v1.1.1`; `v1` moved; stale `chore/upstream-v1.3.0-tag` deleted
- [ ] Plugin pins (3 files) → v1.1.1 SHA; engine sha256 unchanged since Phase 6
- [ ] Four frozen fixtures green on every platform, `--strict` included; `TestVerifyContract` green; `hooks/hooks.json` byte-identical; `claude plugin validate` clean
- [ ] Action dogfood recorded (genuine green; outside-path bundle red with "not checked", nothing disclosed)
- [ ] Release PR (compare URL; own-gate landmine; `--body-file` for gate-trigger text); **merge commit**; annotated tag `v1.4.1`; GitHub Release from the CHANGELOG section
- [ ] Post-tag: Action readability re-pin of `UPSTREAM.ref` → `v1.4.1`
- [ ] Not done, by decision: the IANA submission (on hold), the community pin (out of scope)

---

## Appendix A: Differential corpus and allowed-difference ledger

Layouts: **L1** bundle in `proj/.forgeproof/`, cwd = `proj`. **L2** cwd = an unrelated temp directory, anchor inferred. **L3** bundle copied outside the project, `--project-root proj` (the Action's layout), cwd = `proj`. **L4** bundle copied to a temp directory, cwd = `proj` (the pre-v1.2.0 cwd fallback). Modes: json/markdown × lenient/strict. "Re-signed" means signed with a harness key and `attestation` removed, so no other check interferes (the E9 method).

### A.1 Genuine corpus: stdout, stderr, and exit code byte-identical to v1.4.0

| Group | Cases |
|---|---|
| Frozen fixtures | v101, v110, v122, v130 × L1–L4 |
| Fresh | `stress/make_bundle.py` bundle (L1, L3); fresh zero-artifact bundle (L1) |
| Re-serialized v130 | BOM-prefixed, CRLF, key-sorted, compact |
| Genuine path shapes (re-signed) | absolute path *inside* the project (v1.0.x shape); `./src/x`; `src/../src/x`; `"x/../chain-996"` issue number; on POSIX, a file literally named `..\x` inside the project |
| Alias and spelling (re-signed; Step 0b decision 1) | root reached through an alias of a parent directory (`--rpack` given through a POSIX symbolic link or a Windows junction) with the canonical absolute path recorded; on Windows, the absolute-inside path in backslash spelling and with a lower-case drive letter |
| Share root and other Windows forms (re-signed; Step 0b decision 9) | Windows: project root given as a share root (`--project-root //localhost/<drive>$`, relative path recorded from the drive root); a directory component ending in a space with the file absent (`src /x`: stays `Artifact not found`); both platforms: `.forgeproof` linked to a directory *inside* the project |
| Key comment outside ASCII (re-signed; Ryan's decision I) | where Python's locale encoding can encode the comment: `user@host` in Cyrillic and Devanagari (genuine; artifact modified; chain file missing) and `josé@höst` (genuine). Where it cannot, the same cases are row X17 |
| Evidence and tamper (not path-related) | artifact byte flipped; chain edited; bundle field edited; signature + trailing LF; artifact missing; chain missing; directory at the artifact path; `version` `"9.9.9"`; `version` `5`; `artifacts` `{}`; NUL in path; empty path; no `sha256` with the file absent; no `sha256` with a directory; `issue` a list |

### A.2 The only permitted differences: adversarial path inputs, and rows X17, B1, and C*

| # | Input | v1.4.0 | v1.4.1 (lenient / strict) |
|---|---|---|---|
| X1 | absolute outside, file present, digest matches | exit 0/0; checked 1; no warning | exit 0/1; warning / `[strict]` error "Artifact path outside the project root, not checked: …"; `artifacts_missing` 1; `complete` false; md row `outside` |
| X2 | same, digest mismatches | exit 1/1 `Artifact tampered` | as X1 (identical to X1: oracle closed) |
| X3 | same, absent | warning / `[strict]` "Artifact not found: …" | as X1 |
| X4 | same, a directory | exit 1/1 `Artifact is not a file` | as X1 |
| X5 | `../../outside/…` (present/absent) | as X1–X3 | as X1 |
| X6 | Windows: `..\..\outside\…` | as X1 | as X1 (on POSIX this is A.1, byte-identical) |
| X7 | Windows: `//localhost/C$/…` (old engine); `//forgeproof-probe.invalid/s/x` (new engine only) | opened | as X1, with **no filesystem call** (unit test) |
| X8 | Windows: `C:x` drive-relative; absolute path on another drive | opened | as X1 |
| X9 | POSIX: in-project symlink → outside file | followed, checked | as X1 |
| X10 | chain: `"number": "1/../../../../outside/stolen"` | exit 0/0, `chain_hash ok`, `chain_length 7`, timeline printed | exit 0/1; "Chain file path outside the project root, not checked. …"; `chain_linkage skipped`; `chain_length`/timestamps/`commit_sha` null; no timeline |
| X11 | absolute path to a file *inside* the project, spelled through an alias of a parent directory (POSIX symbolic link; Windows junction), root spelled canonically | exit 0/0; checked 1 | as X1 (RQ4 case iii, Step 0b decision 1) |
| X12 | POSIX: a path that climbs to or above the root and returns (`../proj/src/x`), file present (Step 0b decision 6) | exit 0/0; checked 1 (and `Artifact not found` when a named directory is absent) | as X1, whatever exists along the climb |
| X13 | `.forgeproof` is a link (POSIX symbolic link; Windows junction) to a directory outside the project that holds a chain file (decision 6) | the outside chain is read; `chain_length` echoed | as X10 |
| X14 | Windows: device names as the recorded path (`src/nul`, `nul`, `con`) (decision 6) | exit 1/1 `Artifact is not a file` | as X1 where `abspath` maps the name to a device (exit 0/1); never a tamper verdict |
| X15 | Windows: the in-project file spelled `\\?\C:\…` (decision 6) | exit 0/0; checked 1 | as X1 |
| X16 | an artifact entry with an outside path and no `sha256`, a file present at that path (decision 10) | `KeyError` traceback, exit 1 | as X1 (exit 0/1): one of the inputs that crashed in v1.4.0 and no longer exit 1 by default (decision 10 names the class) |
| X17 | a bundle, genuine or not, whose `public_key` comment has a character Python's locale encoding cannot encode: the ANSI code page on Windows; on POSIX seen only on Linux under the C locale with Python's UTF-8 mode and locale coercion switched off (`PYTHONUTF8=0 PYTHONCOERCECLOCALE=0`), no legacy locale was run (the harness uses `user@host` in Cyrillic and Devanagari) (Ryan's decision I) | `UnicodeEncodeError` traceback, exit 1/1, no stdout, whatever the state of the bundle, as long as `verify` reaches the signature check (a bundle whose `signature` is absent, empty or not a string, or whose `root_digest` is not a string, gets its verdict before that check, byte-identical in both engines) | the verdict the same bundle gets with an ASCII comment. Genuine: exit 0/0; `verified` true, no error, no warning, checked 1, `complete` true; md heading `VERIFIED`. Artifact modified: exit 1/1 `Artifact tampered`; md `TAMPER DETECTED`. Chain file missing: exit 0/1; one warning / `[strict]` error "Chain file not found …". The harness pins these three. Signed by another key, or content edited after signing: the usual failure, exit 1/1 (run by hand, not in the harness). The harness asks a child process for the locale encoding and applies the row where it cannot encode the comment; where it can (POSIX with a UTF-8 locale; Windows with Python's UTF-8 mode, and by the same reasoning code page 65001, which was not run; code page 1252 for the harness's second comment, `josé@höst`) the cases are A.1, byte-identical |
| X1–X16 | the same input with the file behind the path modified (decision 7) | exit 1/1 `Artifact tampered` where v1.4.0 opened it | as X1: exit 0/1, not checked |
| B1 | `gate-pr` with a BOM-prefixed valid bundle | exit 2 (block) | exit 0 (allow) |
| C* | Appendix D rows | traceback, exit 1 | clean error, exit 1 |

---

## Appendix B: Draft texts (wording finalized in Phase 5; the facts they must state are fixed here)

### B.1 `docs/media-type.md` template, replacing lines 89-106

```
   The recorded artifact paths, and the issue number from which the
   chain file's name is built, are untrusted input too: nothing in a
   document prevents an artifact path that is absolute or that names a
   network share, nor either value from climbing out of the project with
   "..". Consumers that resolve them SHOULD confine resolution to the
   intended project root. The reference producer has refused to record
   such an artifact path, as the producing platform interprets it, since
   plugin version 1.1.0; documents from earlier versions may carry one.
   From plugin version 1.4.1 the reference verifier confines both: a
   path that, as the verifying platform interprets it, lies outside the
   directory it is resolved against (the project root, or for a
   document kept outside any project the directory the verifier runs
   in), whether absolute, climbing with "..", naming a network share,
   or reaching outside through a symbolic link, is never opened; the
   verdict reports it as not checked and is the same whether or not a
   file exists there. Earlier versions of the reference verifier
   resolve each path as given, so verifying a document from an
   untrusted source with one of them can open a file outside the
   project and disclose, through the verdict, whether it exists,
   whether it is a regular file, whether it matches the recorded
   digest, and, for the chain file, parts of its content.
```

The "Published specification" line becomes `…/blob/v1.4.1/skills/run/references/rpack-format.md`.

### B.2 `PRIVACY.md`
- `:5` Summary: the exception clause becomes "…and does not access files outside your project directory and the system temp directory. (`verify` reads the files a bundle records only inside the project it verifies, or inside the directory you run it from when the bundle sits outside any project; see File System Access.)"
- `:80`: "reads and writes only within your project directory and the system temp directory" loses "with one read-side exception…" and gains the cwd qualifier above.
- `:87` Reads: "When you run `verify` on a bundle: the files at the artifact paths and the chain-file path the bundle records, **only if they lie inside the project root** (or the directory you run `verify` from, for a bundle kept outside any project). A path outside is never opened; the verdict reports it as not checked. Nothing is written there."
- `:101`: "(beyond the `verify` read stated above)" is removed, or reduced to the cwd qualifier.
- Changes row: `| <date> | 1.4.1 | verify no longer opens recorded paths outside the project root (the one read-side exception stated in 1.4.0 is closed); the bundle-outside-any-project case reads within the directory verify runs in |`; "Last Updated" is refreshed.

### B.3 `README.md:32`
"**OpenSSH 8.1+** (provides `ssh-keygen`; ForgeProof uses `ssh-keygen -Y sign`/`-Y verify`, which first shipped in 8.1). Included on macOS and Linux. On Windows it ships as the "OpenSSH Client" feature, available from Windows 10 build 1809. Early in-box builds were OpenSSH 7.7, which lacks `-Y`. `/forgeproof:run`'s preflight detects this and stops with a message. Update it through Windows Update, or install [Git for Windows](https://gitforwindows.org/), which bundles a current ssh-keygen."

---

## Appendix C: Proposed `ROADMAP.md` diff (Phase 0 applies it with 🔨; Phase 8 flips it to ✅)

```diff
@@ -5 +5 @@
-*Last updated: 2026-09-22 · Maintainer: …*
+*Last updated: <date Phase 0 lands> · Maintainer: …*
@@ -98 +98 @@
-- **Media type `application/vnd.forgeproof.rpack+json`** (vendor tree), to be submitted to IANA after the tag. Its status lives in one ledger line in `docs/media-type.md`; …
+- **Media type `application/vnd.forgeproof.rpack+json`** (vendor tree). Its status lives in one ledger line in `docs/media-type.md`; …
@@ after line 104 (the v1.4.0 block's closing ---) @@
+### 🔨 v1.4.1 — Verify hardening
+
+A security patch to the verifier, in the tradition of v1.2.1 and v1.2.2: no bundle byte, no format change, and no genuine bundle turns red.
+- **Path confinement:** `verify` resolves recorded artifact paths and the chain-file path only inside the project root and never opens anything outside it; an outside path is reported as not checked, a warning (an error under `--strict`), with a verdict that reveals nothing about the file system outside.
+- **Gate/verify parity:** the PR gate accepts a UTF-8 byte-order mark like `verify` does.
+- **Clean errors:** malformed or undecodable input fails with a message or a verdict, never a traceback; exit codes unchanged.
+- **OpenSSH 8.1 floor enforced:** preflight proves `ssh-keygen -Y` works rather than only finding the binary.
+- **Schema portability:** the JSON Schema's patterns mean the same under Python's `re` as under ECMA-262.
+
+**Success criteria:** every frozen fixture and a fresh bundle produce byte-identical verify output against v1.4.0 (JSON and markdown, lenient and strict) on Windows, macOS, and Linux; every difference is on a listed adversarial input; the companion Action vendors the new verifier.
+
+---
+
@@ -115 @@ (v1.5.0 block)
-- **Verify hardening:** confine recorded artifact paths and the chain-file path to the project root without turning any genuine v1.0.x bundle red (compatibility is forever); the PR gate accepts a UTF-8 byte-order mark like `verify` does; clean errors instead of tracebacks on undecodable input.
```

---

## Appendix D: Item C outcome table (v1.4.0 probed 2026-09-29; the v1.4.1 column is the proposal)

v1.4.0 exits 1 with **no stdout** in lenient, strict, and markdown for every row.

| Input | v1.4.0 (stderr tail) | v1.4.1 |
|---|---|---|
| UTF-16 with BOM; UTF-32 with BOM; stray `0xFF`; cp1252 `0xE9` | `UnicodeDecodeError` | `die`: "bundle is not UTF-8 text (…)", exit 1, no stdout |
| `version` `["1.1.0"]` / `{"a":1}` | `TypeError: unhashable type` | verdict JSON; error `Bundle malformed: version is an array or object`; `format` fail; exit 1 |
| `artifacts` `"x"` / `5` / `null` / `{"a":1}` | `TypeError` | verdict; `Bundle malformed: artifacts is not an array`; exit 1 |
| entry `5` / `"x"` / `null` | `TypeError` | verdict; `Bundle malformed: artifact entry 0 is not an object`; exit 1 |
| entry without `path`; `path` `5` | `KeyError: 'path'`; `TypeError` | verdict; `Bundle malformed: artifact entry 0 has no string path`; exit 1 |
| no `sha256`, regular file present | `KeyError: 'sha256'` | verdict; `Bundle malformed: artifact entry 0 has no sha256`; exit 1 |
| `evaluation` `[]` (RQ7) | `AttributeError` | verdict; `Bundle malformed: evaluation is not an object`; `evaluation_status` `"unknown"`; exit 1 |
| `uncovered_requirements` `[1]` (RQ7) | `TypeError` | verdict; `Bundle malformed: evaluation.uncovered_requirements is not a list of strings`; exit 1 |
| chain byte `0x81` / `0xFF` (RQ7) | `UnicodeDecodeError` (`'charmap'` / `'utf-8'`) | verdict; `Chain hash mismatch: chain file has been modified since bundle was signed`; `chain_linkage` fail "chain file is not decodable text"; exit 1 |
| `ssh-keygen` absent (RQ9) | `FileNotFoundError` | verdict; `Signature not checked: ssh-keygen not found (OpenSSH 8.1+ required)`; exit 1 |
