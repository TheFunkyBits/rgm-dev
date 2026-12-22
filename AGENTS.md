# RGM Developer Tooling Agent Guidance

In a selected RGM workspace, explicitly read its `../main/AGENTS.md` before work. Standalone
developer tooling does not require that workspace. Read [README.md](README.md) before CLI,
check or delivery work and [the Gradle plugin guide](gradle-plugins/README.md) for JVM plugin work.

## Ownership

Own generic developer CLIs, the reusable style action, and the JVM17/JUnit convention plugin.
Consumers own target style/hygiene policies, dependencies, runtime, Profile/content, native/Core,
release, private authoring, device, and retention contracts. Use explicit CLI/plugin boundaries,
not copied engines or cross-repository imported utilities. Keep implementations and synthetic tests here.

## Public Source And Licensing

Keep GPL-2.0-or-later obligations and original licence/source custody. Owner-approved private inputs
remain with their owners; never copy Title data, private fixtures/allowlists, raw installations,
user/operational saves/captures, vault contents, credentials, machine/device/account state, or
operation records into public source, logs, CI, or artifacts. Never upload private material to third
parties or pass secrets through the model. Failure artifacts may contain text, memory values, and
coordinates, not framebuffer images. No vault-capable public runners or unapproved publication.

## Execution

Use Python 3.11+ stdlib and JDK 17 with the [owning wrapper](README.md#jdk-and-wrapper). On Windows
invoke the wrapper main directly, not batch commands in persistent terminals. Validate executables;
use argument arrays, synchronous one-shots without timeout and tracked background exits. No polling,
interactive elevation or acquisition during checks. Serialize Gradle unless an adopted consumer
route owns independent roots; sharing an included build shares its outputs. Initial overlap requires
scoped qualification approval. Keep commands on one line and put complex shell work in a script.

## Tool Contracts

Require explicit target roots independently of tool checkout/cache. Confine resolved paths after
symlink/reparse resolution; reject escapes, ambiguous traversal, and shared source hard links.
Checks/preflight are source-read-only: no install, delete, or fix. Setup is explicit. Mutating tools
stage beside destinations, replace atomically, and use journalled multi-file rollback; refuse concurrent
edits and unresolved replay. Preserve the owner's stdout/stderr interface and `/` serialized paths.

Keep style and hygiene policies separate. Preserve semantic values, encoding, meaningful whitespace,
and one final logical newline on eligible text; protected originals and contractual empty markers
keep their exclusions. Follow local Git configuration/file exceptions and inspect with `git ls-files
--eol` and `git check-attr`, not manual conversions or raw-byte EOL/EOF gates.
Run `git diff --check` only immediately before an authorized push.

## Editing Worktrees

AI edits require an owned, registered linked worktree and a unique feature branch. Validate the
repository, base and vacant destination; never overwrite another owner. In RGM, use only selected
worktrees and follow its create-only setup rule without re-prompting for covered actions.
Editing alone needs no SDK. Consumer run routes own their mutable included builds and outputs.

## Verification Timing

Run the smallest required [developer tool checks](README.md#local-verification), tests, validation builds
and formatters only immediately before an authorized push. Follow the
[shared timing rule](../main/AGENTS.md#verification-timing) in RGM; standalone dev has the same timing.
During development use read-only review. Do not infer cross-host qualification from a single host.

## Verification And Change Scope

Use focused positive/negative synthetic tests for executable changes. Keep unrun, failed, waived
and passed outcomes distinct. Repair connected references and preserve current consumers,
safeguards, user edits and original custody. Use Git history, not new archives or receipts, for
superseded material.

## Git Source Delivery

Read [Git Workspace Delivery](README.md#git-workspace-delivery) before delivery work. Preserve its
reviewed-selection/all-current semantics and refusal/recovery rules. Eligibility, topology and
authority are caller-owned, not project discovery or release actions. Keep Git's native protections;
no extra shared or per-session Git lock. Dry-run and inspect never fetch or authorize a push.

Repository/Git/registration/CI changes, publication, signing, upload, device mutation, promotion, and
destructive/external cleanup need their applicable distinct approvals; verification grants none.
Preserve protected refs and independent original legal/source/offer/observation custody. This repo
is not an app snapshot-tag member; tags do not fulfil source offers. No identity/attestation gates.
