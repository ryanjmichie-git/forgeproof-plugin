# ForgeProof Roadmap

**Thesis:** Don't certify the model — attest the work. As AI authors more of the world's code, a verifiable record of *what the AI did, who authorized it, and whether it changed since* stops being a nice-to-have and becomes infrastructure. Every release below advances one layer of that trust stack.

*Last updated: 2026-12-25 · Maintainer: [@ryanjmichie-git](https://github.com/ryanjmichie-git) · Shipped details live in [CHANGELOG.md](CHANGELOG.md)*

This roadmap is directional, not a contract. Order is firm; timing is not. To influence it, open an issue or a discussion.

## Status legend

| Status | Meaning |
|---|---|
| ✅ Shipped | Released and tagged |
| 🔨 Now | Actively being built |
| 🧭 Next | Committed, design underway |
| 🌅 Later | Planned, order may shift |
| 🔬 Exploring | Under research, not committed |

## Guiding principles

1. **Verification is forever.** Any `.rpack` ever signed must verify with every future version of the verifier. Bundle-format changes are additive; the verifier accepts all historical formats. This is a hard compatibility promise.
2. **Zero-dependency verification.** Verifying a bundle requires Python stdlib and nothing else — no pip installs, no API keys, no network. Optional trust tiers (Sigstore) may add tooling for *signing*, never for baseline *verification*.
3. **Honest claims.** Provenance makes code attributable and tamper-evident, not safe. ForgeProof never implies a signed bundle means reviewed or secure code. Features that close the review gap (attested review) record verdicts verifiably; they don't launder trust.
4. **Attest work, not models.** Per-change evidence over per-vendor stamps. No central authority required to verify a ForgeProof bundle. The record belongs to the repository it describes: it verifies without the model that did the work, the vendor that served it, or any service of ForgeProof's.
5. **Algorithms are replaceable; evidence is not.** Every signature algorithm is retired eventually. A bundle names the algorithm of each signature it carries through that signature's key type, the verifier accepts every key type any release ever emitted, and adding a stronger one never invalidates a bundle signed with an older one. ForgeProof never calls an algorithm broken on rumor and never calls one permanent.

---

## Signals behind this update (September–December 2026)

What changed outside the project, and where it lands below. Each item was read at its source on 2026-12-25.

- **Signature algorithms now have retirement dates.** NIST's transition report [IR 8547](https://csrc.nist.gov/pubs/ir/8547/final) became final in October 2026: all quantum-vulnerable signature algorithms (its table lists EdDSA beside ECDSA and RSA) are deprecated after 2030 and disallowed under NIST guidance after 2035. The same report says no quantum computer threatens them today. On 2026-12-05 Anthropic and OpenAI [stated](https://www.anthropic.com/news/joint-statement-cryptography) that unreleased models had found weaknesses in deployed cryptography; the statement names no algorithm and says NIST's post-quantum standards are unaffected. → Principle 5, v1.5.0.
- **A post-quantum signature now fits the one tool ForgeProof already needs.** [OpenSSH 10.6](https://www.openssh.org/releasenotes.html) (2026-10-06) enables a hybrid key type, ML-DSA-44 with Ed25519, and OpenSSH's own tests sign with it through `ssh-keygen -Y sign`. → v1.5.0.
- **Sigstore is redesigning keyless signing.** [Announced 2026-10-02](https://blog.sigstore.dev/pqc-sigstore/): a post-quantum public instance targeted for mid-2027, with no short-lived certificate in the default flow and a new bundle format; the classical instance stays supported until a turndown tentatively set for 2029 or 2030. → the Sigstore tier moves from v1.5.0 to v1.7.0, and v1.5.0 delivers identity without it.
- **Review is being automated, without a verifiable record.** Anthropic's [Claude Ship](https://claude.com/resources/articles/introducing-claude-ship) (2026-11-23) reviews, fixes, and approves pull requests on GitHub; its documentation describes comments and check runs, and no page we read describes a signed record of a review. Anthropic [reported](https://www.anthropic.com/research/redesigning-source-control) merging over 30,000 code changes a day in September 2026, up from about 2,500 in May. → v1.6.0.
- **Valid attestations keep shipping with bad code.** In May 2026 malicious npm packages were [published with valid Sigstore attestations](https://slsa.dev/blog/2026/05/mini-shai-hulud-what-slsa-can-and-cannot-do), and in December a PyPI compromise was [reported](https://socket.dev/blog/pyxcp-compromise) whose malicious releases carried valid publishing attestations. An attestation says who published; it does not say the content is safe. → Principle 3, v1.6.0.
- **Plugin distribution changed.** Anthropic [deprecated its community marketplace repository](https://github.com/anthropics/claude-plugins-community) on 2026-12-08 and now takes third-party plugins through one directory. → v1.4.1, Distribution.
- **No standard for the provenance of AI-written code has been adopted.** Several in-toto predicate proposals are open, [for example](https://github.com/in-toto/attestation/issues/604). → v2.0.0.

---

## Release arc

### ✅ v1.0.0 — Launch
GitHub issue → working code → Ed25519-signed, SHA-256 hash-chained `.rpack` provenance bundle. Stdlib-only Python engine, `gh`-CLI workflow, skills for run/push/verify.

### ✅ v1.0.1 — Hooks actually fire
Fixed the two launch-critical hook bugs: missing top-level `hooks` wrapper in `hooks/hooks.json` (Zod schema violation) and invalid `PreToolUse` matcher syntax that caused the PR gate to silently never fire. Marketplace listing live; direct install available via `/plugin marketplace add ryanjmichie-git/forgeproof-plugin`.

---

### ✅ v1.1.0 — Runs everywhere

**Narrative.** A provenance tool earns nothing if it breaks on the reviewer's machine. v1.0.x works where it was developed; v1.1.0 makes it work where users actually are — macOS, Windows, and minimal Linux — and cleans up the command surface so the plugin feels native to Claude Code. This is the trust floor: every later release assumes this one.

**Major changes**
- **Cross-platform engine.** Hash computation moves into the Python engine (`cmd_record`), removing the `sha256sum` shell dependency that doesn't exist on macOS or Windows.
- **Interpreter portability.** All invocations use `python3` with `python` fallback; no reliance on a `python` symlink.
- **Windows compatibility.** Single-quoted JSON `--data` arguments replaced with discrete CLI flags (cmd.exe cannot pass quoted JSON safely).
- **Hook performance.** PostToolUse no longer runs full-project lint on every file edit during active sessions; linting is scoped to ForgeProof-touched files.
- **Command surface rename.** Skills renamed so slash commands read naturally: `/forgeproof:run`, `/forgeproof:push`, `/forgeproof:verify`, `/forgeproof:reset` (previously `/forgeproof:forgeproof` et al.). Docs updated to match.
- **Manifest hygiene.** `version` field dropped from `marketplace.json` (`plugin.json` is authoritative and silently wins).
- **Triage of remaining review items.** Non-critical findings from the 16-issue review (`FORGEPROOF_REVIEW.md`) resolved or explicitly deferred with rationale.

**Success criteria**
- Full run→push→verify workflow passes on macOS, Ubuntu (no `python` symlink), and Windows (cmd.exe and PowerShell).
- `claude plugin validate .claude-plugin/plugin.json` passes on current CLI.
- Regression test proves the PR gate blocks when the chain is invalid (guarding against the v1.0.0 silent-failure class).
- Every v1.0.x `.rpack` still verifies (Principle 1).
- Zero new dependencies.

**Out of scope:** anything that changes the bundle format or adds new workflow capabilities.

---

### ✅ v1.2.0 — Verification by default

**Narrative.** Provenance nobody checks is theater. Today, verifying a bundle is something a diligent person *can* do; v1.2.0 makes it something that *happens* — a red/green check on every PR, enforceable via branch protection. This is the release where "who's allowed to merge AI-written fixes?" gets a mechanical answer: changes whose provenance verifies.

**Major changes**
- **`forgeproof-verify` GitHub Action** (companion repo / published action): verifies the attached `.rpack` on every PR, posts a status check, comments a human-readable audit summary. Runs the stdlib verifier directly — no Claude Code required in CI.
- **Required-check recipe.** Documented branch-protection setup so orgs can enforce "no AI-authored PR merges without a valid bundle."
- **README badge** advertising verified provenance.
- **Richer verify output.** `/forgeproof:verify` and the CLI emit a structured, human-readable audit report (phases, timestamps, approvals, file digests), not just pass/fail.

**Success criteria:** a tampered bundle turns the PR check red; an untouched one turns it green; a repo with branch protection cannot merge the red case.

---

### ✅ v1.3.0 — Speak the industry's language

**Narrative.** ForgeProof's `.rpack` proves integrity, but only to ForgeProof's own verifier. Supply-chain security has standardized how attestations are expressed — in-toto, SLSA, DSSE — and those formats are the industry's shared language even as the regulation around them shifts (the US federal secure-development attestation mandate was rescinded by OMB M-26-05 in January 2026, leaving NIST's SSDF as the voluntary reference standard; the EU Cyber Resilience Act phases in through 2027 and never mandates these formats). This release makes every bundle *also* a standards-conformant attestation: evidence expressed in the language reviewers and tooling already speak, verifiable with tools the industry already trusts. It does not confer compliance on anyone — the compliance-mapping doc states exactly what the output maps to and where the limits are.

**Major changes**
- **in-toto Statement v1 emission** with a **SLSA Provenance v1 predicate**, in a DSSE envelope inside a Sigstore bundle — embedded in the `.rpack` (covered by the root digest) *and* exported byte-identically as `.forgeproof/issue-N.sigstore.json` with the key as `issue-N.pub.pem`.
- **Builder identity in the predicate:** model identifier, Claude Code CLI version, plugin/skill version, and human approval events — the record shows not just what the AI did, but who authorized it and with what toolchain.
- **`cosign` interop:** documented `cosign verify-blob-attestation` path for the emitted attestation.
- **Compliance mapping doc:** how ForgeProof output maps to secure-development attestation requirements (OMB M-22-18 lineage) and EU CRA expectations.

**Success criteria:** the emitted attestation verifies via cosign with no ForgeProof code present; `.rpack` format remains backward-verifiable.

---

### ✅ v1.4.0 — A name of its own

**Narrative.** Infrastructure has names. The industry's attestation vocabulary — in-toto's and Sigstore's media-type strings, SLSA's predicate URIs — is still conventional, unregistered, and being formed; whatever string tools learn first for a format is what they print for a decade. Today `file` calls a `.rpack` "JSON text data" and a Linux file manager calls it plain text. This release gives the bundle a normative specification, a published schema, detection definitions, and a vendor-tree media type — without changing one bundle byte. A name is not a trust signal: registration confers no endorsement, review, or standardization, and every document here says so.

**Major changes**
- **Normative `.rpack` specification.** `skills/run/references/rpack-format.md` gains a stability statement, an exact definition of the canonical serialization behind `root_digest`, and an emission profile that separates what is normative for *validity* (parsed content, digests, signatures) from what is normative for *emission* (bytes on disk). Verification requirements stated precisely: Python stdlib plus `ssh-keygen`.
- **Published JSON Schema (2020-12)** for format 1.x at an immutable, tag-pinned `$id`; permissive on unknown members; validated in CI only — the engine still imports nothing.
- **Detection definitions shipped, never installed.** shared-mime-info XML and a libmagic rule under `share/`, keyed on the `format` member every bundle has carried since v1.0.0, proven in CI against all four frozen fixtures and a fresh bundle — with their limits stated (plain `file` still says `application/json`; a key-sorted re-serialization is detected by name only).
- **Media type `application/vnd.forgeproof.rpack+json`** (vendor tree). Its status lives in one ledger line in `docs/media-type.md`; nothing else ever claims more than the name. `.rpack` stays; the media type is never embedded in the bundle.
- **Fourth frozen fixture** from the v1.3.0 engine — the first with an attestation.

**Success criteria:** every frozen fixture and a fresh bundle validate against the published schema in CI; the shipped MIME definition detects all of them with no bundle byte changed; all four fixtures verify with zero errors and zero warnings, strict mode included.

**Out of scope:** any change to bundle bytes, `root_digest` input, the engine's behavior, hooks, skills, or the companion Action.

---

### ✅ v1.4.1 — Verify hardening

A security patch to the verifier, in the tradition of v1.2.1 and v1.2.2: no bundle byte, no format change, and no genuine bundle turns red in default mode. Verifying a stranger's bundle has to be safe before anything else on this roadmap matters.

- **Path confinement:** `verify` resolves recorded artifact paths and the chain-file path only inside the project root and never opens anything outside it; an outside path is reported as not checked, a warning (an error under `--strict`), with a verdict that reveals nothing about the file system outside.
- **Gate/verify parity:** the PR gate accepts a UTF-8 byte-order mark like `verify` does.
- **Clean errors:** the malformed and undecodable inputs the changelog lists fail with a message or a verdict where v1.4.0 printed a traceback; exit codes unchanged, apart from two cases the changelog names (a path now refused as outside, and a key comment the verifier's encoding could not encode).
- **OpenSSH 8.1 floor enforced:** preflight proves `ssh-keygen -Y` works rather than only finding the binary.
- **Schema portability:** the JSON Schema's patterns mean the same under Python's `re` as under ECMA-262.
- **Truthful install and gate text:** the README installs from this repository's own marketplace, which tracks `main`, and says what the in-session PR gate cannot see.

**Success criteria:** every frozen fixture and a fresh bundle produce byte-identical verify output against v1.4.0 (JSON and markdown, lenient and strict) on Windows, macOS, and Linux; every difference is on a listed input; the companion Action vendors the new verifier.

---

### 🧭 v1.5.0 — Identity, not just integrity

**Narrative.** A self-generated key proves a bundle has not changed. It does not say who signed it, and the algorithm behind it now has a retirement date. This release answers both with the one tool ForgeProof already needs. A bundle can carry a second signature, from a key its author keeps, checked against a list of keys the verifier chose to trust — the way Git checks SSH-signed commits — and that key can be OpenSSH's hybrid of ML-DSA-44 and Ed25519. No certificate authority, no service, no new dependency. Identity here means exactly this: whoever controls a key you chose to trust. Every document says so, and none says more.

**Major changes**
- **Named signing keys.** Add a signature from an SSH signing key the author keeps, beside the per-run key's; `verify` takes a trusted-signers list and reports which entry signed. Checking such a list needs OpenSSH 8.7 or later. The per-run key stays in every bundle and keeps meaning what it means today: tamper-evidence, not identity.
- **Post-quantum hybrid signatures.** Emit and accept OpenSSH's `ssh-mldsa44-ed25519` key type for that signature, through the same `ssh-keygen -Y` path. OpenSSH 10.6 or later is needed only to check such a signer's signature; the bundle's integrity check is unchanged. Ed25519 bundles verify forever (Principle 1); nothing is re-issued.
- **Identity display in verify output:** which key signed, with which algorithm, and whether the verifier was told to trust it.
- **Measured builder identity.** Record the model that Claude Code reports to the plugin's hooks, where the host provides it, instead of the agent's own account.
- **Key lifecycle docs:** rotation, revocation posture, algorithm retirement, and how per-run and named keys coexist in one history.
- **What stays as it is.** The per-run Ed25519 key keeps signing the bundle and its embedded Sigstore attestation, so released verifiers and `cosign` see nothing they cannot check; the named or hybrid key adds its signature over the whole.

**Success criteria:** a bundle signed with a named key verifies against a trusted-signers list with Python stdlib and `ssh-keygen` alone; a hybrid-signed bundle verifies on OpenSSH 10.6 or later and reports its signer as not checked, never as tampered, on older versions; every Ed25519 bundle ever signed still verifies on every supported OpenSSH.

**Out of scope:** Sigstore. Its keyless flow is being replaced upstream (v1.7.0).

---

### 🌅 v1.6.0 — Attested review

**Narrative.** "Nobody can check code anymore" is the honest problem statement — and provenance alone doesn't fix it; it makes bad code attributable, not detected. Review itself is now being automated: at agent scale the reviewer is usually another model, and the services that run those reviewers report through comments and check runs, not through a record anyone can verify later. This release closes the gap the honest way: an independent review pass (a second, isolated Claude session and/or static analyzers) whose verdict and findings digest are recorded as signed blocks *in the chain*. Not a trust-us stamp on the outside — a verifiable review event on the inside. ForgeProof records what a reviewer concluded; it does not become one.

**Major changes**
- **`/forgeproof:review`:** runs the independent pass, or records the verdict of a review that already ran; reviewer identity, model, tool versions, verdict, and findings hash become chain blocks.
- **Machine and human reviewers, told apart.** The record states whether a person, a model, or an analyzer reached each verdict.
- **Gate integration:** the CI Action can require a passing attested review, not just chain integrity. The required CI check is the enforcement point; the in-session PR gate is a convenience that sees only what runs through the tools it hooks.
- **Honest-limits doc:** what attested review does and does not guarantee.

**Success criteria:** a bundle's verify report distinguishes "integrity verified" from "integrity + review verified"; review blocks are tamper-evident like all others.

---

### 🌅 v1.7.0 — Public transparency

**Narrative.** A trusted-signers list answers "who signed" for people who already know each other. A stranger needs a public witness: an identity bound to a signature in a transparency log anyone can audit. Identity plus transparency substitutes for authority — no NATO-type certifying body required. This is the Sigstore tier, moved here from v1.5.0 because Sigstore is redesigning it: a post-quantum public instance is targeted for mid-2027, its default flow drops the short-lived certificate, and its bundle format changes. A tier built on the classical flow today would have to be rebuilt for the new one.

**Major changes**
- **Optional Sigstore signing tier** on the post-quantum public instance, for signing; the stdlib-and-`ssh-keygen` path remains the default and the only requirement for baseline verification (Principle 2).
- **Attestation follows the tooling:** new bundles carry their attestation in the Sigstore bundle format and algorithm that `cosign` verifies at that point; the attestation format carried since v1.3.0 stays verifiable by ForgeProof's own verifier forever.
- **Log-witnessed time (exploring):** entering an existing bundle's digest in the log, so that its existence at that time no longer rests on the algorithm that first signed it.

**Success criteria:** a log-entered bundle's identity is independently confirmable from the public log; baseline verification still requires nothing but stdlib and `ssh-keygen`.

**Depends on:** Sigstore's post-quantum public instance reaching production.

---

### 🔬 v2.0.0 — Beyond GitHub

**Narrative.** The trust layer shouldn't care which forge you use, which surface you're on, or which agent did the work. v2 expands ForgeProof from a GitHub-and-terminal tool to a provenance layer: GitLab issue→MR workflows, verification available anywhere Claude runs, and a record that survives a change of agent. Major version because the configuration surface and workflow assumptions change.

**Exploring**
- **GitLab support:** issue → merge request with provenance, via an MCP server built to the current MCP revision (2026-07-28: stateless requests, `server/discover`), with a title and a `readOnlyHint` or `destructiveHint` annotation on every tool.
- **MCP verify endpoint** so Claude web/desktop/Cowork can verify any bundle conversationally, exchanging bundles under the `application/vnd.forgeproof.rpack+json` media type (status as recorded in `docs/media-type.md` — never claimed beyond it). A local server ships inside the plugin; a remote one is what a connector directory lists.
- **Multi-agent provenance:** in coordinated-agent workflows, each agent's work is recorded as its own blocks — a chain of custody across a team of AIs. Claude Code now passes an agent identifier to hooks that fire inside subagents, so the record need not rest on an agent's own account. This includes changes another agent makes after a bundle is sealed, such as an automated fix pushed to the pull request: today that correctly fails verification, and the goal is a signed amendment in place of a silent change.
- **Other agents:** Agent Skills, published as an open standard in December 2025 and donated to a neutral foundation in October 2026, is implemented by many agent platforms. The engine is plain Python and the skills are plain instructions, so the same record can be produced under another agent, naming that agent.
- **A shared predicate for AI-written changes:** when an attestation predicate for AI-authored code is adopted (none has been; several in-toto proposals are open), ForgeProof emits it beside the SLSA predicate, additively.

---

## Distribution

Not a release, but it decides whether a release reaches anyone.

- **Supported today:** this repository is its own marketplace (`/plugin marketplace add ryanjmichie-git/forgeproof-plugin`) and tracks `main`.
- **Deprecated by its owner:** Anthropic's community marketplace repository, deprecated on 2026-12-08 and due to be archived and deleted. Its ForgeProof entry stopped updating at v1.2.2.
- **🧭 Next:** a listing in Anthropic's plugin directory, the route Anthropic now names for every plugin submission. Two prerequisites land in this repository first: a listing icon, and a declared list of the network hosts the plugin reaches. Whether a listing carries a verification label is Anthropic's decision; nothing here depends on one.

---

## Non-goals

- **Malware detection.** ForgeProof records and attests; it is not a scanner. Attested review records a reviewer's verdict — it doesn't make ForgeProof one.
- **Hosted service / telemetry.** Local-first. Nothing phones home.
- **Release-artifact signing.** ForgeProof attests the *development* of changes, not binary distribution (use Sigstore/SLSA build tooling for that — we interoperate, we don't replace).
- **Payments or monetization features** of any kind.

## Versioning & compatibility policy

- **SemVer.** Patch = fixes, minor = additive features, major = workflow/config breaking changes.
- **Bundle format:** versioned independently inside the `.rpack`; changes are additive and the verifier accepts all historical formats, forever (Principle 1). The on-disk serialization (member order, indentation, newline convention) is not part of the format — verifiers re-canonicalize — so no consumer, including ForgeProof's own detection rules, may rely on it beyond the spec's emission profile. One media type (`application/vnd.forgeproof.rpack+json`) names every format revision whose `format` member is `forgeproof-rpack`; `format` and `version` are the in-band identity, and the media type is never embedded in the bundle.
- **Signature algorithms:** additive, like the format (Principle 5). Each signature's key type names its algorithm; the verifier accepts every key type any release emitted, forever. A new key type may need a newer `ssh-keygen` to check the signatures that use it, never the ones that do not.
- **Command renames** (as in v1.1.0) ship with doc updates and a migration note; old invocations are removed, not aliased, to keep the surface small.
- **Support:** latest minor release receives fixes; verification of old bundles is supported unconditionally.
