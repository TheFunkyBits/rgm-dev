# RGM Developer Tooling Agent Guidance

In RGM follow the [shared reading rule](../main/AGENTS.md#shared-workspace-policy).
Standalone use needs no Main checkout. Select the [CLI procedure](README.md) or
[JVM plugin guide](gradle-plugins/README.md).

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
route owns independent roots; sharing an included build shares its outputs. Qualify initial
overlap only within the requested scope. Keep commands on one line and put complex shell work in a script.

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
Use `git diff --check` for local whitespace checks.

## Editing Worktrees

Edit in an owned, registered linked worktree on a unique branch. Verify repository, base
and vacancy; never overwrite another owner. Use [selected worktrees](../main/AGENTS.md#editing-worktrees)
in RGM. No SDK is needed for edits.

## Verification Timing

Run [local checks](README.md#local-verification) without a push; qualify only the host
tested. Format only authorized edits and verify final inputs before delivery.

## Verification And Change Scope

Use focused positive/negative synthetic tests for executable changes. Keep unrun, failed, waived
and passed outcomes distinct. Repair connected references and preserve current consumers,
safeguards, user edits and original custody. Use Git history, not new archives or receipts, for
superseded material.

## Git Source Delivery

Follow [Git Workspace Delivery](README.md#git-workspace-delivery) for reviewed selection,
all-current scope, refusals and recovery. Eligibility, topology and authority belong to the
caller. Keep native protections, no extra Git locks. Dry-run and inspect never fetch or authorize a push.

Commit or sync only when requested or needed for a requested integration. Check the request's
scope before remote writes, repository or runner registration, CI changes, publication,
signing, upload, device mutation, promotion or destructive/external cleanup. Ask only for
missing authority; verification grants none. Do not add GitHub CI or push-triggered Actions in RGM.
Preserve protected refs and independent original legal/source/offer/observation custody. This repo
is not an app snapshot member; tags do not fulfil source offers. No identity/attestation gates.
