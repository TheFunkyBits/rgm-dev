# RGM Dev

Public shared developer tooling for `TheFunkyBits/rgm-dev`. Consumers
retain their configuration and invoke CLI tools or the included Gradle plugin. Runtime,
private operator and release contracts retain their
owners; this repository is not an app snapshot member.

| To do this                                             | Start here                                                                   |
| ------------------------------------------------------ | ---------------------------------------------------------------------------- |
| Change developer tooling                               | [Repository agent guide](AGENTS.md)                                          |
| Format or scan another checkout                        | [Style and EOF](#style-and-eof), [Repository Hygiene](#repository-hygiene)   |
| Select Java or use the included build                  | [JDK and Wrapper](#jdk-and-wrapper), [Gradle Convention](#gradle-convention) |
| Deliver approved source or inspect an interrupted push | [Git Workspace Delivery](#git-workspace-delivery)                            |
| Verify developer tooling                               | [Local Verification](#local-verification)                                    |

## Style And EOF

Use [the selected Python 3.11+](#host-command-bindings). Provision the pinned dev-only cache
explicitly on first use, then pass the actual target Git root independently of this checkout:

```text
python -B scripts/style_setup.py --tool-root <absolute-tool-cache>
python -B scripts/style.py inventory --root <absolute-target-root>
python -B scripts/style.py check --root <absolute-target-root> --tool-root <absolute-tool-cache>
python -B scripts/style.py apply --root <absolute-target-root> --tool-root <absolute-tool-cache>
```

The target owns `config/style.json` version 1 (`protectedPaths`, `binaryExtensions`) and its
formatter configurations. Check is offline and source-read-only. Apply stages confined changes,
refuses concurrent edits/unresolved transactions and journals rollback. Retention exclusions,
encoding/BOM, LF/CRLF and significant whitespace are preserved; eligible text has one final
logical newline. Kotlin needs JDK 17 and ktfmt; ktlint is not used. The formatter reuses
ordered batches until consecutive staged outputs agree, refusing nonconvergence before
any source replacement. Detekt stays with consumers.
Run `check` as needed. Use `apply` only when its changes are confined to authorized edits.
`RGM_STYLE_TOOLS` selects the cache. Reuse an already qualified cache. Inspect unresolved
transactions; never delete a journal to force replay.

## Repository Hygiene

```text
python -B scripts/repository_files.py check --root <absolute-target-root> --policy <target-policy>
```

The target's `config/repository-files.json` version 1 selects `bannedExtensions`,
`skipDirectoryNames` and optional `exactAllowlistFile`. This full filesystem scan includes ignored,
untracked and production inputs under hygiene policy, not style exclusions. Allowlist membership
is exact and case-sensitive; malformed, duplicate, stale, non-banned and unsafe entries fail closed.
JSON results go to stdout, diagnostics to stderr; exits are 0 clean, 1 offenders and 2 refused input.
There is no remediation, Git/JDK/cache or network prerequisite. Private allowlists never move here.

## JDK And Wrapper

```text
python -B scripts/preflight.py --contract 1 --java-lookup java-home --project-root <project> --wrapper gradle/wrapper/gradle-wrapper.jar
```

Java lookup modes are `explicit`, `java-home`, `java-home-or-path` and `path`. Explicit mode
requires `--java`; an invalid configured Java home never falls back. Executables use repeated
`--executable NAME=PATH` or `--path-executable NAME`. The fixed Java identity probe requires JDK 17.
Only a successful versioned JSON result is accepted. No Gradle task, installation, device or
vault discovery occurs; callers construct and execute their own argument arrays.

### Host command bindings

In shared examples, `python` means the selected Python 3.11+ executable (`python3` if that is
the installed name), and `java` means the selected JDK 17 executable. Follow the owning
procedure's lookup mode; an example does not permit PATH fallback. Use native absolute paths
where required. Replace angle-bracket placeholders before running, and quote each whole
argument that contains spaces, including a `-Pname=value` argument.

From the owning checkout, use its checked-in wrapper JAR. Replace the sample paths with the
selected paths, and replace `--version` with the owner's task and flags. The `RGM_DEV_ROOT` setting applies only
to consuming builds and must point to the selected developer checkout. For no-acquisition work,
use an already provisioned wrapper distribution and dependencies.

**Windows (PowerShell)**

```powershell
$env:JAVA_HOME = 'C:\Tool Cache\jdk-17'
$env:RGM_DEV_ROOT = 'C:\RGM Work\dev'
$java = Join-Path $env:JAVA_HOME 'bin\java.exe'
$wrapper = Join-Path $PWD 'gradle\wrapper\gradle-wrapper.jar'
& $java -classpath $wrapper org.gradle.wrapper.GradleWrapperMain --version
```

Invoke the selected Java executable directly, not the batch wrapper in a persistent terminal.

**Linux (POSIX shell)**

```sh
export JAVA_HOME='/opt/Tool Cache/jdk-17'
export RGM_DEV_ROOT='/srv/RGM Work/dev'
java="$JAVA_HOME/bin/java"
wrapper="$PWD/gradle/wrapper/gradle-wrapper.jar"
"$java" -classpath "$wrapper" org.gradle.wrapper.GradleWrapperMain --version
```

## Gradle Convention

[gradle-plugins/README.md](gradle-plugins/README.md) describes
`dev.thefunkybits.rgm.dev.jvm17-junit`: Java toolchain/source/target 17 and JUnit Platform,
including late Test tasks. Consuming settings require absolute `RGM_DEV_ROOT` and use the
included build; convention dependencies substitute `dev.thefunkybits.rgm.dev:rgm-dev-gradle`.
Kotlin application, dependencies, logging, forks and task policy remain local. Client source
packets retain usable plugin source/licence/build inputs under `rgm-dev/`, not unrelated tools.

## Git Workspace Delivery

[scripts/git_workspace.py](scripts/git_workspace.py) delivers approved source changes across independent
worktrees. Use Python 3.11+, an absolute Git executable and an explicit workspace Git root. A caller-owned
trusted policy supports one-call all-current delivery without a manually authored selection:

```text
python -B scripts/git_workspace.py apply --workspace <root> --policy <caller-policy.json> --git <absolute-git> --message "Update source" --confirm-all-current
```

The strict policy contains `repositories` and `protected`. Repository records declare `label`, relative
`root`, credential-free canonical `remote` and `branch`; a final parent adds `pinManifest` or
legacy `gitlinks`, and explicit `allowedPaths`. A manifest parent is a direct child of the
workspace and holds the policy and operation controls. Protected records declare a selected
`root` and exact `paths`. Topology, destinations
and eligibility are private/caller-owned; this generic tool does not discover a project layout.
Initial policy/launcher installation and protected authority updates use reviewed selection. All-current
approval captures exact nonignored paths and HEADs internally, preserves staged-only content, and explicitly
approves whole-current content for partial staging. It never absorbs later paths or unapproved outgoing
commits. A safe no-op creates no empty commits, pushes or transaction control. Normal success reports
verified current commits directly; separate review, dry-run and follow-up inspection are not prerequisites.

The alternative reviewed-selection route keeps its per-operation JSON outside the workspace and Git:

```text
python -B scripts/git_workspace.py review --workspace <root> --selection <external-json> --git <git-executable>
python -B scripts/git_workspace.py apply --dry-run --workspace <root> --selection <external-json> --git <git-executable>
python -B scripts/git_workspace.py apply --confirm --workspace <root> --selection <external-json> --git <git-executable>
python -B scripts/git_workspace.py inspect --workspace <root> --selection <external-json> --git <git-executable>
python -B scripts/git_workspace.py apply --continue --confirm --workspace <root> --selection <external-json> --git <git-executable>
```

The selection has exactly a `repositories` array in delivery order. Each entry supplies `label`,
workspace-relative `root` (`.` for a legacy Git workspace), credential-free canonical `remote`, `branch`,
full reviewed `head`, approved oldest-first `outgoing` commit IDs, exact `paths` and `message`.
Each path entry is `{"path":"relative/file","stage":"worktree"}`. `index` preserves already-staged
content and any separate unstaged edits; `whole` explicitly approves replacing a partially staged
path with its whole worktree file. Both rename endpoints need approval. No directory-wide,
ignored-file or blanket staging is supported; an approved index-only deletion never reads the
retained worktree path.

The final parent can declare `pinManifest: {"path":"relative/file.json","children":["child"]}`.
The tracked regular JSON file has `version: 1` and a `pins` map of exactly those registered sibling
labels to full SHAs. Include its path with `stage: "worktree"` in a reviewed selection, but not
in policy `allowedPaths`: the engine rejects hand edits and writes pins from observed commits.
A legacy parent instead names every registered child in `gitlinks`, mapping each parent-relative
leaf to its earlier selected label. Include unchanged children with empty
`paths` and `outgoing` arrays; they are skipped without empty commits. A one-time extra repository
may be explicitly selected before the parent without becoming a registered child. The parent
waits for all selected targets, then stages only approved pins selecting their observed pushed
commits. Repository topology, path selections and messages remain caller-owned, never hardcoded here.

All targets are preflighted before Git source/index/ref mutation. Refuse unexpected staged paths,
conflicts, detached/drifting branches, shared indexes, unsafe links, noncanonical/multiple push
destinations and unknown remote ancestry. Review uses live remote refs, not stale tracking counts.
There is no implicit fetch, pull, rebase, reset, force push, tag push or deployment dispatch.
Normal Git line-ending handling remains in force. Dry-run is read-only and cannot prove hook
success or future remote acceptance.

One request can authorize both commit and push for the selected paths and destination.
Reviewed apply requires `--confirm`; policy apply uses `--confirm-all-current`. These flags
enforce the selection, not permission to expand it. Pushes select the original commit
with a non-force branch refspec and `--no-follow-tags`. Stop on rejection, changed scope or lost
acknowledgement; retain successful partial work and local commits. The original selection,
commit/push intent, and captured source/index state live in `git-workspace-delivery.json`
in the workspace's Git administration directory. Do not delete or alter this control to force a restart. Inspect
first, resolve the reported condition, then explicitly continue with the unchanged selection.
Policy recovery uses `inspect --policy <original-policy>` and, after inspection, `apply --continue
--confirm-all-current --policy <original-policy>`, with no replacement message. Original selection and
captured source/index state are retained; controls without sufficient captured state are inspect-only
for any remaining commit creation. An already-observed original push is accepted without replay.
Completion removes this operation's
control, not independent records, tags or history. JSON outcomes go to stdout; sanitized failures
go to stderr. Native Git hooks retain their owning behavior and approvals.

### Direct Session Publish

An optional `sessionPublish` array in the trusted caller policy lists eligible repository labels;
absent or empty means disabled. Select one registered linked worktree of that repository and an
already committed, reviewed feature tip. The selection is one external JSON object with `label`,
absolute `source`, local `branch`, full `head`, policy `remote` and `destination`, full observed
`remoteBefore`, exact oldest-first `outgoing` commit IDs, and a `pins` object (empty for a child).

```text
python -B scripts/git_workspace.py publish-session --workspace <trusted-root> --policy <caller-policy.json> --git <absolute-git> --source-worktree <source> --repository <label> --selection <external-json> --confirm
```

Use `--dry-run` instead of `--confirm` for optional read-only review. The route checks exact ancestry,
outgoing history, approved destination, and protected paths. For a parent, `pins` maps every changed
manifest child label (or legacy gitlink path) to its exact full SHA; other pins stay unchanged.
Each approved SHA must be observed at
or be locally provable as an ancestor of its registered child branch's live tip. No implicit fetch
fills missing Git history. Select the parent independently after the child work has landed.

For session-scoped callers, `--store-root <registered-root>` tells the engine to verify linked
checkout identities against their common Git stores. In this mode `--workspace` is the selected
session workspace, with the source and any changed-pin repositories at their policy-named sibling
paths. Supply the trusted policy outside the selected source workspace. Git commands run from the selected
worktrees, not the checkouts at the store root.

The actual push uses a command-scoped endpoint without a tracking refspec, ordinary fast-forward
rules and normal hooks. It never advances canonical local branches, commits or stages source, updates
tracking refs, pushes tags/submodules, or rewrites history. Do not select protected authority changes.
Remote branch rules still apply. The last remote observation is not a reservation: concurrent
divergent pushes to the same branch cannot both succeed.

This command reports `session-published` only after observing the intended remote tip. It does not
fetch. A caller that refreshes top-level tracking should do so separately after that success, without
moving any local branch or retrying the push if its fetch fails.

The session publish intent lives only in the source worktree's Git administration and is
created without replacing an earlier intent. It records recovery state, not a reservation.
Different session worktrees can publish concurrently even when they share one Git common store.

On an interrupted attempt, use `--inspect-session` instead of `--confirm` on the same selection.
`observed` reports the exact intended tip, `unchanged` the original baseline, and `drifted` a different
tip. Explicit `--continue --confirm` verifies or continues only the original intent and never repeats
an observed push. For incompatible drift, `--close-drift <exact-observed-tip> --confirm` closes only
that intent without claiming delivery. Reconcile in the owned worktree and review a new selection
separately. Do not remove another worktree's controls or bypass hooks/remote rules.
Resolve retained checkout operations with their original tooling before starting an overlapping
delivery. Do not rewrite or delete an earlier operation to make the new route start.

Focused tests: `python -B -m unittest discover -s scripts/tests -p test_git_workspace.py`.
They use only synthetic worktrees and local bare remotes; host qualification requires actual execution.

## Local Verification

Follow [verification timing](AGENTS.md#verification-timing). From this checkout, select the
relevant Python suites (or `python -B -m unittest discover -s scripts/tests` when needed). Use the
[local style commands](#style-and-eof) for source style and the checked-in wrapper under
`gradle-plugins` with `-p gradle-plugins test` for affected JDK 17/JUnit or TestKit behavior. A run
qualifies only the host and inputs actually exercised. Local checks need no push and acquire
no tools.

### Reusable style action

[actions/style/action.yml](actions/style/action.yml) accepts only `target-root`, `tool-cache`,
target-relative `smoke-root` and strict `kotlin` (`true`/`false`). It derives its owner root from
the action path, validates distinct confined roots, explicitly provisions tools, runs target
`test_style_routing.py` smokes and performs a complete read-only check. No apply/upload step exists.
This public interface does not trigger a workflow. RGM does not use it to run GitHub CI or
push-triggered checks. Consumers own their separately checked out target and pinned dev revision.

See [AGENTS.md](AGENTS.md) for ownership and verification boundaries and [NOTICE.md](NOTICE.md)
for compatible source licensing. Tests use only generic public/synthetic inputs.
