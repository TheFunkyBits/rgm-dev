"""Explicit, source-only Git delivery across independent worktrees."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

REVISION = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*\Z")
DELIVERY_CONTROL = "git-workspace-delivery.json"
INTEGRATION_CONTROL = "git-workspace-integration.json"
SESSION_CONTROL = "git-workspace-session-publish.json"


class DeliveryError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise DeliveryError(message)


def unique_object(pairs):
    document = {}
    for key, value in pairs:
        require(key not in document, "Selection/control repeats a JSON field")
        document[key] = value
    return document


def encode_baseline(snapshot):
    return {
        "head": snapshot["head"],
        "index": base64.b64encode(snapshot["index"]).decode("ascii"),
        "sources": {
            path: base64.b64encode(source).decode("ascii") if source is not None else None
            for path, source in snapshot["sources"].items()
        },
    }


def decode_baseline(document):
    require(
        type(document) is dict and set(document) == {"head", "index", "sources"},
        "Malformed captured source/index state",
    )
    require(
        isinstance(document["head"], str) and REVISION.fullmatch(document["head"]), "Captured HEAD is invalid"
    )
    require(
        isinstance(document["index"], str) and type(document["sources"]) is dict,
        "Malformed captured index/source",
    )
    sources = {}
    for path, source in document["sources"].items():
        portable(path)
        require(source is None or isinstance(source, str), "Captured source is malformed")
        sources[path] = base64.b64decode(source, validate=True) if source is not None else None
    return {
        "head": document["head"],
        "index": base64.b64decode(document["index"], validate=True),
        "sources": sources,
    }


def canonical(path: Path, *, directory=False, exclusive=False):
    require(path.is_absolute(), "Selected roots and executables must be absolute")
    info = path.lstat()
    require(
        not path.is_symlink()
        and path.resolve(strict=True) == path
        and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)),
        "Selected input is linked, nonregular or noncanonical",
    )
    if exclusive and not directory:
        require(info.st_nlink == 1, "Selected input has shared hard links")
    return path


def read_document(path):
    return json.loads(
        canonical(path, exclusive=True).read_text(encoding="utf-8"), object_pairs_hook=unique_object
    )


def write_control(path, document, *, create=False):
    if not create and os.path.lexists(path):
        canonical(path, exclusive=True)
    descriptor, name = tempfile.mkstemp(prefix=".git-delivery-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(document, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        if create:
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise DeliveryError("An original Git operation exists; inspect before continuing") from None
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    if os.name != "nt":
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def portable(value, *, root=False):
    require(isinstance(value, str) and value, "Selection requires portable relative paths")
    if root and value == ".":
        return value
    require(
        not PurePosixPath(value).is_absolute()
        and "\\" not in value
        and ":" not in value
        and "\0" not in value
        and all(part not in ("", ".", "..") and part.casefold() != ".git" for part in value.split("/")),
        "Selection path is unsafe",
    )
    return value


def safe_remote(value):
    require(isinstance(value, str) and value.strip() == value and value, "Remote must be explicit")
    if Path(value).is_absolute():
        canonical(Path(value), directory=True)
        return value
    parsed = urlsplit(value)
    require(
        parsed.scheme == "https"
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
        and not parsed.query
        and not parsed.fragment,
        "Remote must be credential-free HTTPS or an explicit local bare repository",
    )
    return value


@dataclass(frozen=True)
class Change:
    path: str
    index: str
    worktree: str
    original: str | None = None


def parse_status(output: bytes):
    fields = output.decode("utf-8", errors="strict").split("\0")
    changes = []
    position = 0
    while position < len(fields) and fields[position]:
        record = fields[position]
        require(len(record) >= 4 and record[2] == " ", "Git status has an invalid record")
        index, worktree = record[:2]
        require("U" not in (index, worktree) and record[:2] not in ("AA", "DD"), "Index conflicts remain")
        name = portable(record[3:])
        position += 1
        original = None
        if index in "RC" or worktree in "RC":
            require(position < len(fields) and fields[position], "Git rename record is incomplete")
            original = portable(fields[position])
            position += 1
        changes.append(Change(name, index, worktree, original))
    require(position == len(fields) - 1 and fields[-1] == "", "Git status lacks its NUL terminator")
    require(len({change.path for change in changes}) == len(changes), "Git status repeats a source path")
    return changes


class Git:
    def __init__(self, executable: Path, *, runner=subprocess.run):
        self.executable = canonical(executable)
        self.runner = runner

    def call(self, root, *arguments, allowed=(0,), stdin=None, config=()):
        environment = dict(os.environ)
        environment.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"})
        literal_paths = [] if arguments[0] == "check-ignore" else ["--literal-pathspecs"]
        result = self.runner(
            [
                str(self.executable),
                "--no-optional-locks",
                *literal_paths,
                "-c",
                "core.fsmonitor=false",
                *(argument for setting in config for argument in ("-c", setting)),
                "-C",
                str(root),
                *arguments,
            ],
            cwd=root,
            env=environment,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
        )
        require(result.returncode in allowed, f"Git {arguments[0]} failed; inspect before continuing")
        return result

    def text(self, root, *arguments, config=()):
        return self.call(root, *arguments, config=config).stdout.decode("utf-8", errors="strict").rstrip("\n")

    def remote_head(self, repository, *, endpoint="origin", config=()):
        reference = f"refs/heads/{repository.branch}"
        output = self.text(
            repository.root, "ls-remote", "--exit-code", "--refs", endpoint, reference, config=config
        )
        fields = output.split("\t")
        require(
            len(fields) == 2 and fields[1] == reference and REVISION.fullmatch(fields[0]),
            "Remote ref is ambiguous",
        )
        return fields[0]

    def outgoing(self, root, baseline, head):
        self.call(root, "cat-file", "-e", f"{baseline}^{{commit}}")
        self.call(root, "merge-base", "--is-ancestor", baseline, head)
        return self.text(root, "rev-list", "--reverse", f"{baseline}..{head}").splitlines()

    def require_origin(self, repository):
        for arguments in (
            ("remote", "get-url", "--all", "origin"),
            ("remote", "get-url", "--push", "--all", "origin"),
        ):
            require(
                self.text(repository.root, *arguments) == repository.remote,
                "Git destination differs or has multiple URLs",
            )
        mirror = self.call(
            repository.root, "config", "--get", "--bool", "remote.origin.mirror", allowed=(0, 1)
        )
        require(
            mirror.returncode == 1
            and not mirror.stdout
            or mirror.returncode == 0
            and mirror.stdout == b"false\n",
            "Mirror Git destinations are prohibited",
        )


@dataclass
class Repository:
    label: str
    root: Path
    remote: str
    branch: str
    head: str
    outgoing: list[str]
    paths: dict[str, str]
    message: str
    gitlinks: dict[str, str] = field(default_factory=dict)
    pin_manifest: "PinManifest | None" = None


@dataclass(frozen=True)
class PinManifest:
    path: str
    children: tuple[str, ...]

    def parse(self, value):
        document = json.loads(value, object_pairs_hook=unique_object)
        require(
            type(document) is dict and set(document) == {"version", "pins"}
            and type(document["version"]) is int and document["version"] == 1
            and type(document["pins"]) is dict and document["pins"].keys() == set(self.children)
            and all(isinstance(pin, str) and REVISION.fullmatch(pin) for pin in document["pins"].values()),
            "Malformed version 1 pin manifest",
        )
        return document["pins"]

    def committed(self, git, root, revision):
        tree = git.text(root, "ls-tree", "-r", "-z", revision)
        entries = [record.split("\t", 1) for record in tree.split("\0") if record]
        require(
            all(path != ".gitmodules" and not metadata.startswith("160000 ") for metadata, path in entries),
            "A manifest parent cannot also track submodule registration",
        )
        matches = [meta for meta, path in entries if path == self.path]
        require(
            len(matches) == 1 and matches[0].startswith("100644 blob "),
            "Pin manifest is not a committed regular file",
        )
        return self.parse(git.text(root, "show", f"{revision}:{self.path}"))


def pin_manifest(entry):
    if "pinManifest" not in entry:
        return None
    value = entry["pinManifest"]
    require(
        "gitlinks" not in entry and type(value) is dict and set(value) == {"path", "children"},
        "Pin manifest registration cannot mix formats",
    )
    path = portable(value["path"])
    children = value["children"]
    require(
        type(children) is list and children
        and all(isinstance(label, str) and LABEL.fullmatch(label) and label != entry["label"] for label in children)
        and len(set(children)) == len(children),
        "Pin manifest requires distinct registered child labels",
    )
    return PinManifest(path, tuple(children))


def operation_root(workspace, entries):
    require(type(entries) is list and all(type(entry) is dict for entry in entries), "Malformed repository list")
    parents = [entry for entry in entries if "pinManifest" in entry]
    if not parents:
        return workspace
    require(len(parents) == 1 and parents[0] is entries[-1], "Parent must be the last selected repository")
    relative = portable(parents[0].get("root"))
    require("/" not in relative, "Manifest parent must be an immediate workspace child")
    return canonical(workspace / relative, directory=True)


def git_identity(git, root):
    canonical(root, directory=True)
    require(
        Path(git.text(root, "rev-parse", "--show-toplevel")) == root,
        "Selected path is not a Git worktree root",
    )
    common = canonical(
        Path(git.text(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True),
        directory=True,
    )
    registered = git.call(root, "worktree", "list", "--porcelain", "-z").stdout.decode("utf-8").split("\0")
    require(
        sum(field == "worktree " + root.as_posix() for field in registered) == 1,
        "Selected worktree has no unique registration",
    )
    return common


def require_policy(document):
    require(
        type(document) is dict
        and {"repositories", "protected"} <= set(document) <= {"repositories", "protected", "sessionPublish"},
        "Malformed source-delivery policy",
    )
    require(type(document["repositories"]) is list and document["repositories"], "No policy repositories")
    enabled = document.get("sessionPublish", [])
    require(
        type(enabled) is list
        and all(isinstance(label, str) and LABEL.fullmatch(label) for label in enabled)
        and len(set(enabled)) == len(enabled),
        "Malformed session publish eligibility",
    )


def require_policy_roots(root, document):
    require_policy(document)
    for specification in document["repositories"]:
        require(type(specification) is dict and "root" in specification, "Malformed policy repository")
        relative = portable(specification["root"], root=True)
        selected = root if relative == "." else root / relative
        require(selected.resolve(strict=True).is_relative_to(root), "Policy repository escapes workspace")
        canonical(selected, directory=True)


class Workspace:
    def __init__(self, workspace: Path, selection: dict, git: Git):
        self.root = canonical(workspace, directory=True)
        self.selection = selection
        self.git = git
        self.policy = None
        self.policy_path = None
        self.captured_baselines = None
        require(
            type(selection) is dict and set(selection) == {"repositories"}, "Malformed workspace selection"
        )
        require(
            type(selection["repositories"]) is list and selection["repositories"], "No selected repositories"
        )
        self.owner = operation_root(self.root, selection["repositories"])
        self.repositories = []
        required = {"label", "root", "remote", "branch", "head", "outgoing", "paths", "message"}
        for entry in selection["repositories"]:
            require(
                type(entry) is dict and required <= set(entry) <= required | {"gitlinks", "pinManifest"},
                "Malformed repository selection",
            )
            require(
                isinstance(entry["label"], str) and LABEL.fullmatch(entry["label"]),
                "Repository label is invalid",
            )
            relative = portable(entry["root"], root=True)
            root = canonical(self.root if relative == "." else self.root / relative, directory=True)
            require(root.is_relative_to(self.root), "Repository escapes the workspace")
            require(
                isinstance(entry["branch"], str) and entry["branch"] and not entry["branch"].startswith("-"),
                "Branch is invalid",
            )
            require(
                isinstance(entry["head"], str) and REVISION.fullmatch(entry["head"]),
                "Selected HEAD is invalid",
            )
            require(
                type(entry["outgoing"]) is list
                and all(isinstance(value, str) and REVISION.fullmatch(value) for value in entry["outgoing"]),
                "Outgoing commit selection is invalid",
            )
            require(
                isinstance(entry["message"], str) and entry["message"].strip(), "Commit message is required"
            )
            require(type(entry["paths"]) is list, "Approved paths must be explicit")
            paths = {}
            for selected in entry["paths"]:
                require(
                    type(selected) is dict and set(selected) == {"path", "stage"},
                    "Malformed staging selection",
                )
                path = portable(selected["path"])
                require(
                    path not in paths and selected["stage"] in ("index", "worktree", "whole"),
                    "Duplicate path or invalid staging mode",
                )
                paths[path] = selected["stage"]
            links = entry.get("gitlinks", {})
            manifest = pin_manifest(entry)
            require(
                manifest is None or paths.get(manifest.path) == "worktree",
                "Parent manifest needs explicit managed worktree staging",
            )
            require(type(links) is dict, "Gitlink mapping is invalid")
            for path, label in links.items():
                portable(path)
                require(isinstance(label, str) and LABEL.fullmatch(label), "Gitlink target label is invalid")
                require(
                    path in paths and paths[path] == "worktree",
                    "Parent gitlinks need explicit worktree staging",
                )
            self.repositories.append(
                Repository(
                    entry["label"],
                    root,
                    safe_remote(entry["remote"]),
                    entry["branch"],
                    entry["head"],
                    entry["outgoing"],
                    paths,
                    entry["message"],
                    links,
                    manifest,
                )
            )
        self.by_label = {repository.label: repository for repository in self.repositories}
        require(len(self.by_label) == len(self.repositories), "Repository labels must be unique")
        require(
            len({repository.root for repository in self.repositories}) == len(self.repositories),
            "Repository roots must be distinct",
        )
        for position, repository in enumerate(self.repositories):
            if repository.pin_manifest:
                require(
                    repository.root == self.owner
                    and all(
                        label in self.by_label and self.by_label[label].root.parent == self.root
                        for label in repository.pin_manifest.children
                    ),
                    "Manifest pin targets must be registered sibling checkouts",
                )
            if repository.gitlinks:
                require(position == len(self.repositories) - 1, "Parent must be the last selected repository")
                for path, label in repository.gitlinks.items():
                    require(
                        label in self.by_label and self.by_label[label].root == repository.root / path,
                        "Parent gitlink target differs from its selected child",
                    )

    @classmethod
    def from_policy(cls, workspace, document, git, message, policy_path=None):
        require(isinstance(message, str) and message.strip(), "All-current delivery requires a message")
        require_policy(document)
        require(type(document["repositories"]) is list and document["repositories"], "No policy repositories")
        selection = {"repositories": []}
        eligibility = {}
        for specification in document["repositories"]:
            required = {"label", "root", "remote", "branch"}
            require(
                type(specification) is dict
                and required <= set(specification) <= required | {"allowedPaths", "gitlinks", "pinManifest"},
                "Malformed policy repository",
            )
            require(
                isinstance(specification["label"], str) and LABEL.fullmatch(specification["label"]),
                "Policy repository label is invalid",
            )
            require(
                isinstance(specification["branch"], str) and specification["branch"],
                "Policy branch must be explicit",
            )
            relative = portable(specification["root"], root=True)
            root = canonical(workspace if relative == "." else workspace / relative, directory=True)
            entry = {name: specification[name] for name in required}
            entry.update(
                head=git.text(root, "rev-parse", "--verify", "HEAD"),
                outgoing=[],
                paths=[],
                message=message,
            )
            if "gitlinks" in specification:
                require(type(specification["gitlinks"]) is dict, "Malformed policy gitlinks")
                entry["gitlinks"] = specification["gitlinks"]
                entry["paths"] = [{"path": path, "stage": "worktree"} for path in entry["gitlinks"]]
                require("allowedPaths" in specification, "Parent source eligibility must be explicit")
            manifest = pin_manifest(specification)
            if manifest:
                entry["pinManifest"] = specification["pinManifest"]
                entry["paths"] = [{"path": manifest.path, "stage": "worktree"}]
                require(
                    type(specification.get("allowedPaths")) is list
                    and manifest.path not in specification["allowedPaths"],
                    "The engine-managed manifest cannot be an ordinary eligible path",
                )
            allowed = specification.get("allowedPaths")
            require(allowed is None or type(allowed) is list, "Malformed source eligibility")
            if allowed is not None:
                for path in allowed:
                    portable(path)
                require(len(allowed) == len(set(allowed)), "Repeated source eligibility path")
            eligibility[specification["label"]] = allowed
            selection["repositories"].append(entry)
        route = cls(workspace, selection, git)
        route.policy = document
        route.policy_path = policy_path
        route.require_policy_inputs()
        baselines = {}
        for entry, repository in zip(selection["repositories"], route.repositories):
            for change in route.status(repository):
                for path in (change.path, change.original):
                    if path is None or path in repository.gitlinks:
                        continue
                    require(
                        not repository.pin_manifest or path != repository.pin_manifest.path,
                        "The engine-managed pin manifest was edited",
                    )
                    allowed = eligibility[repository.label]
                    require(allowed is None or path in allowed, "Current parent/source path is not eligible")
                    mode = (
                        "index"
                        if change.index not in (" ", "?") and change.worktree == " "
                        else "whole"
                        if change.index not in (" ", "?")
                        else "worktree"
                    )
                    repository.paths[path] = mode
            entry["paths"] = [{"path": path, "stage": mode} for path, mode in repository.paths.items()]
            route.validate_paths(repository, route.status(repository))
            baselines[repository.label] = route.snapshot(repository)
        route.captured_baselines = baselines
        return route

    def require_policy_inputs(self):
        if self.policy_path is not None:
            canonical(self.policy_path, exclusive=True)
            current = json.loads(
                self.policy_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object
            )
            require(current == self.policy, "Source policy changed from its captured selection")
        require(type(self.policy["protected"]) is list, "Malformed protected source inputs")
        guarded = {}
        for item in self.policy["protected"]:
            require(type(item) is dict and set(item) == {"root", "paths"}, "Malformed protected source")
            relative = portable(item["root"], root=True)
            root = self.root if relative == "." else self.root / relative
            require(root in {repository.root for repository in self.repositories}, "Unknown protected owner")
            require(type(item["paths"]) is list, "Malformed protected paths")
            guarded.setdefault(root, set()).update(portable(path) for path in item["paths"])
        for repository in self.repositories:
            if repository.gitlinks:
                guarded.setdefault(repository.root, set()).add(".gitmodules")
            if self.policy_path is not None and self.policy_path.is_relative_to(repository.root):
                guarded.setdefault(repository.root, set()).add(
                    self.policy_path.relative_to(repository.root).as_posix()
                )
            changed = {
                path for change in self.status(repository) for path in (change.path, change.original) if path
            }
            require(
                not changed & guarded.get(repository.root, set()),
                "Policy/registration/source authority changed; use reviewed selection",
            )

    def require_destination(self, repository):
        self.git.require_origin(repository)
        require(
            self.git.text(repository.root, "symbolic-ref", "--quiet", "--short", "HEAD") == repository.branch,
            "Selected branch changed or is detached",
        )

    def require_registration(self, repository):
        configured = self.git.call(
            repository.root,
            "config",
            "--file",
            ".gitmodules",
            "-z",
            "--get-regexp",
            r"^submodule\..*\.(path|url)$",
        ).stdout.decode("utf-8")
        modules = {}
        for record in configured.split("\0"):
            if not record:
                continue
            key, value = record.split("\n", 1)
            name, kind = key.rsplit(".", 1)
            fields = modules.setdefault(name, {})
            require(kind not in fields, "Registration repeats a path or URL")
            fields[kind] = value
        require(
            all(set(fields) == {"path", "url"} for fields in modules.values()),
            "Registration requires a path and canonical URL",
        )
        registered = {fields["path"]: fields["url"] for fields in modules.values()}
        expected = {path: self.by_label[label].remote for path, label in repository.gitlinks.items()}
        require(
            len(registered) == len(modules) and registered == expected,
            "Parent selection does not match registered child paths and destinations",
        )
        tracked = self.git.call(repository.root, "ls-files", "--stage", "-z").stdout.decode("utf-8")
        modes = {
            record.split("\t", 1)[1]: record.split(" ", 1)[0] for record in tracked.split("\0") if record
        }
        require(
            all(modes.get(path) == "160000" for path in expected), "Registered child is not a tracked gitlink"
        )

    def status(self, repository):
        return parse_status(
            self.git.call(
                repository.root,
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=all",
                "--ignore-submodules=dirty",
            ).stdout
        )

    def validate_paths(self, repository, changes):
        index_deletions = {
            change.path
            for change in changes
            if change.index == "D" and repository.paths.get(change.path) == "index"
        }
        ignored_candidates = []
        for path in repository.paths:
            if path in index_deletions:
                continue
            candidate = repository.root / path
            require(
                candidate.resolve(strict=False).is_relative_to(repository.root),
                "Approved source escapes its repository",
            )
            if os.path.lexists(candidate):
                canonical(candidate, directory=path in repository.gitlinks, exclusive=True)
            if path not in repository.gitlinks:
                ignored_candidates.append(path)
        if ignored_candidates:
            ignored = self.git.call(
                repository.root,
                "check-ignore",
                "--stdin",
                "-z",
                allowed=(0, 1),
                stdin="".join(path + "\0" for path in ignored_candidates).encode("utf-8"),
            )
            require(
                ignored.returncode == 1 and not ignored.stdout,
                "Ignored source is not eligible for Git delivery",
            )
        for change in changes:
            if change.index not in (" ", "?"):
                require(
                    change.path in repository.paths
                    and (change.original is None or change.original in repository.paths),
                    "Unapproved staged source is present",
                )
            if change.path not in repository.paths:
                continue
            require(
                change.original is None or change.original in repository.paths,
                "Both rename endpoints require approval",
            )
            if change.index not in (" ", "?") and change.worktree != " ":
                require(
                    repository.paths[change.path] in ("index", "whole"),
                    "Partially staged source needs index preservation or explicit whole-file approval",
                )

    def verify_manifest(self, repository, revision, *, clean=False):
        manifest = repository.pin_manifest
        committed = manifest.committed(self.git, repository.root, revision)
        if clean:
            path = canonical(repository.root / manifest.path, exclusive=True)
            require(
                manifest.parse(path.read_bytes()) == committed
                and all(manifest.path not in (change.path, change.original) for change in self.status(repository))
                and self.git.text(repository.root, "rev-parse", f":{manifest.path}")
                == self.git.text(repository.root, "rev-parse", f"{revision}:{manifest.path}"),
                "The engine-managed pin manifest was edited",
            )
        return committed

    def stage_manifest(self, repository, pins, sources):
        manifest = repository.pin_manifest
        path = canonical(repository.root / manifest.path, exclusive=True)
        original = path.read_bytes()
        require(original == sources[manifest.path], "Captured pin manifest changed")
        if manifest.parse(original) == pins:
            return sources
        document = {"version": 1, "pins": pins}
        write_control(path, document)
        return sources | {manifest.path: (json.dumps(document, sort_keys=True) + "\n").encode("utf-8")}

    def expected_pins(self, repository, control):
        return {label: control["repositories"][label]["commit"] for label in repository.pin_manifest.children}

    def preflight(self, repository, recorded=None):
        root = repository.root
        expected_head = recorded.get("commit") or repository.head if recorded else repository.head
        require(
            Path(self.git.text(root, "rev-parse", "--show-toplevel")) == root,
            "Selected path is not its Git worktree root",
        )
        self.git.call(root, "check-ref-format", "--branch", repository.branch)
        require(
            self.git.text(root, "symbolic-ref", "--quiet", "--short", "HEAD") == repository.branch,
            "Selected branch changed or is detached",
        )
        require(
            self.git.text(root, "rev-parse", "--verify", "HEAD") == expected_head, "Selected HEAD drifted"
        )
        self.require_destination(repository)
        require(not self.git.call(root, "ls-files", "--unmerged", "-z").stdout, "Index conflicts remain")
        operation_names = (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
        )
        paths = self.git.text(
            root,
            "rev-parse",
            "--path-format=absolute",
            *(argument for name in operation_names for argument in ("--git-path", name)),
        ).splitlines()
        require(
            len(paths) == len(operation_names) and all(Path(path).is_absolute() for path in paths),
            "Git operation paths are ambiguous",
        )
        require(not any(os.path.lexists(path) for path in paths), "Another Git operation is in progress")
        remote = self.git.remote_head(repository)
        outgoing = self.git.outgoing(root, remote, expected_head)
        if recorded:
            require(remote in (recorded["remoteBefore"], expected_head), "Original remote branch drifted")
            expected_outgoing = (
                []
                if remote == expected_head
                else repository.outgoing + ([expected_head] if expected_head != repository.head else [])
            )
        else:
            expected_outgoing = repository.outgoing
        require(outgoing == expected_outgoing, "Outgoing commits differ from the approved range")
        changes = self.status(repository)
        self.validate_paths(repository, changes)
        for arguments in (
            ("diff", "--no-ext-diff", "--no-textconv", "--check"),
            ("diff", "--cached", "--no-ext-diff", "--no-textconv", "--check"),
        ):
            self.git.call(root, *arguments)
        if repository.gitlinks:
            self.require_registration(repository)
        if repository.pin_manifest:
            self.verify_manifest(repository, expected_head, clean=not recorded or recorded["phase"] == "selected")
        return {
            "label": repository.label,
            "branch": repository.branch,
            "head": expected_head,
            "remoteHead": remote,
            "outgoing": outgoing,
            "message": repository.message,
            "paths": [{"path": path, "stage": mode} for path, mode in repository.paths.items()],
            "gitlinks": repository.gitlinks,
            "unselected": sorted(change.path for change in changes if change.path not in repository.paths),
        }

    def review(self, recorded=None):
        indexes = []
        for repository in self.repositories:
            path = Path(
                self.git.text(repository.root, "rev-parse", "--path-format=absolute", "--git-path", "index")
            )
            require(path.is_absolute(), "Index path is not absolute")
            if path.exists():
                canonical(path, exclusive=True)
            indexes.append(path.resolve(strict=False))
        require(len(set(indexes)) == len(indexes), "Selected worktrees share an index")
        return {
            "status": "reviewed",
            "repositories": [
                self.preflight(repository, recorded[repository.label] if recorded else None)
                for repository in self.repositories
            ],
        }

    def control_path(self):
        require(
            Path(self.git.text(self.owner, "rev-parse", "--show-toplevel")) == self.owner,
            "Workspace control requires its explicit Git root",
        )
        path = Path(
            self.git.text(self.owner, "rev-parse", "--path-format=absolute", "--git-path", DELIVERY_CONTROL)
        )
        require(path.is_absolute(), "Operation control path must be absolute")
        canonical(path.parent, directory=True)
        if os.path.lexists(path):
            canonical(path, exclusive=True)
        return path

    def read_control(self):
        path = self.control_path()
        if not path.exists():
            return None
        control = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        require(
            type(control) is dict
            and {"selection", "repositories"}
            <= set(control)
            <= {"selection", "repositories", "baselines", "policy"}
            and control["selection"] == self.selection,
            "Original operation selection differs; never reconstruct it",
        )
        require(
            type(control["repositories"]) is dict and set(control["repositories"]) == set(self.by_label),
            "Operation control lacks its selected repositories",
        )
        for value in control["repositories"].values():
            require(
                type(value) is dict and set(value) == {"phase", "remoteBefore", "commit"},
                "Malformed repository operation control",
            )
            require(
                value["phase"]
                in ("selected", "commit-attempted", "committed", "push-attempted", "pushed", "skipped"),
                "Unknown repository operation phase",
            )
            require(
                isinstance(value["remoteBefore"], str) and REVISION.fullmatch(value["remoteBefore"]),
                "Original remote target is invalid",
            )
            require(
                value["commit"] is None
                or isinstance(value["commit"], str)
                and REVISION.fullmatch(value["commit"]),
                "Original intended commit is invalid",
            )
        if "baselines" in control:
            require(
                type(control["baselines"]) is dict and set(control["baselines"]) == set(self.by_label),
                "Original captured state lacks selected repositories",
            )
            for baseline in control["baselines"].values():
                decode_baseline(baseline)
        if "policy" in control:
            policy = control["policy"]
            require(
                type(policy) is dict and set(policy) == {"path", "document"},
                "Original policy control is malformed",
            )
            require(
                isinstance(policy["path"], str) and Path(policy["path"]).is_absolute(),
                "Original policy path is invalid",
            )
            require_policy(policy["document"])
            if self.policy is not None:
                require(
                    policy["document"] == self.policy and policy["path"] == str(self.policy_path),
                    "Policy differs from the original captured operation",
                )
            else:
                self.policy = policy["document"]
                self.policy_path = Path(policy["path"])
        return control

    def save_control(self, control, *, create=False):
        write_control(self.control_path(), control, create=create)

    def sources(self, repository):
        result = {}
        for path, mode in repository.paths.items():
            if mode == "index" or path in repository.gitlinks:
                continue
            candidate = repository.root / path
            result[path] = (
                canonical(candidate, exclusive=True).read_bytes() if os.path.lexists(candidate) else None
            )
        return result

    def snapshot(self, repository):
        return {
            "head": self.git.text(repository.root, "rev-parse", "HEAD"),
            "index": self.git.call(repository.root, "ls-files", "--stage", "-z").stdout,
            "sources": self.sources(repository),
        }

    def verify_commit(self, repository, commit):
        observed = self.git.text(repository.root, "show", "-s", "--format=%P%x00%B", commit)
        require("\0" in observed, "Committed source metadata is ambiguous")
        parent, message = observed.split("\0", 1)
        require(
            parent == repository.head,
            "New commit does not have its original selected parent",
        )
        require(
            message == repository.message.rstrip("\n"),
            "Commit message differs from the approved message",
        )
        changed = (
            self.git.call(
                repository.root,
                "diff-tree",
                "--no-commit-id",
                "--no-renames",
                "--name-only",
                "-r",
                "-z",
                repository.head,
                commit,
            )
            .stdout.decode("utf-8")
            .split("\0")
        )
        require(
            set(changed) - {""} <= set(repository.paths),
            "Commit contains unapproved source changes; do not push",
        )

    def observed_commit(self, repository, recorded):
        head = self.git.text(repository.root, "rev-parse", "HEAD")
        if recorded["commit"]:
            require(head == recorded["commit"], "Original intended commit drifted")
            return head
        if recorded["phase"] == "commit-attempted" and head != repository.head:
            self.verify_commit(repository, head)
            return head
        require(head == repository.head, "Selected HEAD drifted outside the recorded operation")
        return None

    def captured_state(self, repository, control):
        require("baselines" in control, "Original captured source/index is missing; inspect only")
        return decode_baseline(control["baselines"][repository.label])

    def require_commit_state(self, repository, commit, control):
        if "baselines" not in control:
            return
        expected = self.captured_state(repository, control)
        expected["head"] = commit
        require(
            self.snapshot(repository) == expected, "Source/index changed after the captured commit intent"
        )

    def inspect(self):
        control = self.read_control()
        if control is None:
            return {"status": "no-recorded-operation", "repositories": self.review()["repositories"]}
        results = []
        for repository in self.repositories:
            recorded = control["repositories"][repository.label]
            commit = self.observed_commit(repository, recorded)
            if commit is not None:
                self.require_commit_state(repository, commit, control)
            remote = self.git.remote_head(repository)
            status = (
                "delivered"
                if commit and remote == commit
                else "not-pushed"
                if commit and remote == recorded["remoteBefore"]
                else "commit-not-observed"
                if commit is None and remote == recorded["remoteBefore"]
                else "remote-drifted-inspect-only"
            )
            results.append(
                {
                    "label": repository.label,
                    "phase": recorded["phase"],
                    "commit": commit,
                    "remoteHead": remote,
                    "status": status,
                }
            )
        return {"status": "inspected", "repositories": results}

    def require_children(self, repository, control):
        if not (repository.gitlinks or repository.pin_manifest):
            return
        for selected in self.repositories[:-1]:
            recorded = control["repositories"][selected.label]
            require(
                recorded["phase"] in ("pushed", "skipped") and recorded["commit"],
                "Parent waits for every selected child/extra target",
            )
            require(
                self.git.remote_head(selected) == recorded["commit"]
                and self.git.text(selected.root, "rev-parse", "HEAD") == recorded["commit"],
                "A delivered child branch drifted before the parent",
            )

    def stage(self, repository):
        changes = self.status(repository)
        self.validate_paths(repository, changes)
        changed = {change.path for change in changes} | {
            change.original for change in changes if change.original
        }
        paths = [
            path
            for path, mode in repository.paths.items()
            if mode != "index" and (path in changed or path in repository.gitlinks)
        ]
        if paths:
            self.git.call(
                repository.root,
                "add",
                "--all",
                "--pathspec-from-file=-",
                "--pathspec-file-nul",
                stdin="".join(path + "\0" for path in paths).encode("utf-8"),
            )
        staged = (
            self.git.call(
                repository.root,
                "diff",
                "--cached",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--name-only",
                "-z",
            )
            .stdout.decode("utf-8")
            .split("\0")
        )
        require(
            set(staged) - {""} <= set(repository.paths),
            "Index changed outside the approved staging selection",
        )
        self.git.call(repository.root, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--check")
        return bool(set(staged) - {""})

    def deliver(self, repository, control, baseline):
        recorded = control["repositories"][repository.label]
        if self.policy is not None:
            self.require_policy_inputs()
        self.require_children(repository, control)
        self.preflight(repository, recorded)
        require(self.snapshot(repository) == baseline, "Source/index changed concurrently before staging")
        if recorded["phase"] in ("pushed", "skipped"):
            require(
                not any(change.path in repository.paths for change in self.status(repository)),
                "Delivered source changed; inspect rather than recommit",
            )
            return
        if recorded["commit"] is None:
            sources = baseline["sources"]
            if repository.pin_manifest:
                sources = self.stage_manifest(repository, self.expected_pins(repository, control), sources)
            changed = self.stage(repository)
            require(
                self.sources(repository) == sources, "Source changed concurrently during staging"
            )
            if changed:
                staged_state = self.snapshot(repository)
                control["baselines"][repository.label] = encode_baseline(staged_state)
                recorded["phase"] = "commit-attempted"
                self.save_control(control)
                self.git.call(repository.root, "commit", "-m", repository.message)
                commit = self.git.text(repository.root, "rev-parse", "HEAD")
                self.verify_commit(repository, commit)
                require(
                    self.sources(repository) == sources
                    and self.snapshot(repository)["index"] == staged_state["index"],
                    "Source/hook changed during commit; inspect before push",
                )
            else:
                commit = repository.head
            recorded.update({"phase": "committed", "commit": commit})
            control["baselines"][repository.label] = encode_baseline(self.snapshot(repository))
            self.save_control(control)
        require(
            self.git.text(repository.root, "rev-parse", "HEAD") == recorded["commit"],
            "Intended commit drifted before push",
        )
        if repository.pin_manifest:
            require(
                self.verify_manifest(repository, recorded["commit"]) == self.expected_pins(repository, control),
                "Parent pins differ from the observed child commits; do not push",
            )
        self.require_destination(repository)
        remote = self.git.remote_head(repository)
        if remote == recorded["commit"]:
            recorded["phase"] = (
                "pushed" if recorded["commit"] != repository.head or repository.outgoing else "skipped"
            )
            self.save_control(control)
            return
        require(remote == recorded["remoteBefore"], "Remote drifted before push; inspect without replay")
        recorded["phase"] = "push-attempted"
        self.save_control(control)
        self.git.call(
            repository.root,
            "push",
            "--no-follow-tags",
            "origin",
            f"{recorded['commit']}:refs/heads/{repository.branch}",
        )
        require(
            self.git.remote_head(repository) == recorded["commit"],
            "Push is unconfirmed or remote drifted; inspect",
        )
        recorded["phase"] = "pushed"
        self.save_control(control)

    def apply(self, *, dry_run=False, continue_operation=False):
        if dry_run:
            require(not continue_operation, "Dry-run must review a fresh selection")
            require(self.read_control() is None, "Original operation exists; inspect before continuation")
            result = self.review()
            result["status"] = "dry-run"
            return result
        control_file = self.control_path()
        for root in {self.owner, *(repository.root for repository in self.repositories)}:
            git_identity(self.git, root)
        require(
            not os.path.lexists(control_file.with_name(INTEGRATION_CONTROL)),
            "Reconcile the unfinished integration in this checkout before delivery",
        )
        control = self.read_control()
        require(
            (control is not None) == continue_operation,
            "Use inspect and explicit continuation for an existing operation",
        )
        if self.policy is not None:
            self.require_policy_inputs()
        if control:
            for repository in self.repositories:
                recorded = control["repositories"][repository.label]
                if recorded["phase"] == "commit-attempted":
                    commit = self.observed_commit(repository, recorded)
                    if commit:
                        self.require_commit_state(repository, commit, control)
                        recorded.update({"phase": "committed", "commit": commit})
        reviewed = self.review(control["repositories"] if control else None)
        baselines = (
            {repository.label: self.captured_state(repository, control) for repository in self.repositories}
            if control
            else self.captured_baselines
            or {repository.label: self.snapshot(repository) for repository in self.repositories}
        )
        if control:
            for repository in self.repositories:
                commit = control["repositories"][repository.label]["commit"]
                if commit is not None:
                    baselines[repository.label]["head"] = commit
        for repository in self.repositories:
            require(
                self.snapshot(repository) == baselines[repository.label],
                "Captured source/index changed before delivery",
            )
        if (
            control is None
            and self.policy is not None
            and all(
                not self.status(repository) and not repository.outgoing for repository in self.repositories
            )
            and all(
                not repository.pin_manifest
                or self.verify_manifest(repository, repository.head) == {
                    label: self.by_label[label].head for label in repository.pin_manifest.children
                }
                for repository in self.repositories
            )
        ):
            return {
                "status": "nothing-to-do",
                "repositories": [
                    {
                        "label": repository.label,
                        "status": "skipped",
                        "commit": repository.head,
                        "remaining": [],
                    }
                    for repository in self.repositories
                ],
            }
        if control is None:
            control = {
                "selection": self.selection,
                "baselines": {label: encode_baseline(baseline) for label, baseline in baselines.items()},
                "repositories": {
                    value["label"]: {
                        "phase": "selected",
                        "remoteBefore": value["remoteHead"],
                        "commit": None,
                    }
                    for value in reviewed["repositories"]
                },
            }
            if self.policy is not None and self.policy_path is not None:
                control["policy"] = {"path": str(self.policy_path), "document": self.policy}
            self.save_control(control, create=True)
        else:
            self.save_control(control)
        for repository in self.repositories:
            if repository.gitlinks or repository.pin_manifest:
                baseline = baselines[repository.label]
                require(
                    self.snapshot(repository) == baseline,
                    "Parent source/index changed while children were delivered",
                )
            self.deliver(repository, control, baselines[repository.label])
        for repository in self.repositories:
            recorded = control["repositories"][repository.label]
            require(
                self.git.remote_head(repository) == recorded["commit"]
                and self.git.text(repository.root, "rev-parse", "HEAD") == recorded["commit"],
                "Delivered ref drifted before completion",
            )
            if repository.pin_manifest:
                require(
                    self.verify_manifest(repository, recorded["commit"]) == self.expected_pins(repository, control),
                    "Committed parent manifest does not select the delivered child commits",
                )
            if repository.gitlinks:
                entries = self.git.call(
                    repository.root, "ls-tree", "-rz", "--full-tree", "HEAD", "--", *repository.gitlinks
                ).stdout.decode("utf-8")
                observed = {}
                for entry in entries.split("\0"):
                    if entry:
                        metadata, path = entry.split("\t", 1)
                        mode, kind, target = metadata.split(" ")
                        require(mode == "160000" and kind == "commit", "Parent selection is not a gitlink")
                        observed[path] = target
                expected = {
                    path: control["repositories"][label]["commit"]
                    for path, label in repository.gitlinks.items()
                }
                require(observed == expected, "Parent gitlink does not select the delivered child commit")
        result = {
            "status": "delivered",
            "repositories": [
                {
                    "label": repository.label,
                    "status": control["repositories"][repository.label]["phase"],
                    "commit": control["repositories"][repository.label]["commit"],
                    "remaining": sorted(change.path for change in self.status(repository)),
                }
                for repository in self.repositories
            ],
        }
        control_file.unlink()
        return result


def policy_command(arguments, git):
    root = canonical(arguments.workspace, directory=True)
    policy_path = canonical(arguments.policy, exclusive=True)
    document = json.loads(policy_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    require_policy(document)
    owner = operation_root(root, document["repositories"])
    require(Path(git.text(owner, "rev-parse", "--show-toplevel")) == owner, "Policy Git root is not its owner")
    if owner != root:
        require(policy_path.is_relative_to(owner), "Manifest policy must be inside its parent checkout")
    control_file = Path(git.text(owner, "rev-parse", "--path-format=absolute", "--git-path", DELIVERY_CONTROL))
    canonical(control_file.parent, directory=True)

    def selected_route():
        if os.path.lexists(control_file):
            canonical(control_file, exclusive=True)
            original = json.loads(control_file.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
            require(
                type(original) is dict and "selection" in original, "Original delivery control is malformed"
            )
            route = Workspace(root, original["selection"], git)
            require(route.owner == owner, "Original delivery control belongs to another layout")
            route.policy = document
            route.policy_path = policy_path
            return route
        require(not arguments.continue_operation, "No original operation exists for continuation")
        return Workspace.from_policy(
            root, document, git, arguments.message or "Inspect current source", policy_path
        )

    if arguments.operation == "inspect":
        return selected_route().inspect()
    if arguments.operation == "review" or arguments.dry_run:
        require(not arguments.continue_operation, "Preview never continues a mutation")
        route = selected_route()
        return route.review() if arguments.operation == "review" else route.apply(dry_run=True)
    require_policy_roots(root, document)
    return selected_route().apply(continue_operation=arguments.continue_operation)


class SessionPublish:
    endpoint = "rgm-session-publish"

    def __init__(self, workspace, source, label, selection, git, policy_path):
        self.root = canonical(workspace, directory=True)
        self.git = git
        self.selection = selection
        self.policy_path = policy_path
        self.policy = read_document(policy_path)
        require_policy(self.policy)
        self.specifications = {}
        for entry in self.policy["repositories"]:
            required = {"label", "root", "remote", "branch"}
            require(
                type(entry) is dict
                and required <= set(entry) <= required | {"gitlinks", "allowedPaths", "pinManifest"}
                and isinstance(entry["label"], str)
                and LABEL.fullmatch(entry["label"])
                and entry["label"] not in self.specifications,
                "Malformed registered publish destination",
            )
            portable(entry["root"], root=True)
            self.specifications[entry["label"]] = entry
        require(
            set(self.policy.get("sessionPublish", [])) <= self.specifications.keys()
            and label in self.policy.get("sessionPublish", []),
            "Repository is not enabled for session publish",
        )
        specification = self.specifications[label]
        require(
            type(selection) is dict
            and set(selection)
            == {
                "label",
                "source",
                "branch",
                "head",
                "remote",
                "destination",
                "remoteBefore",
                "outgoing",
                "pins",
            }
            and selection["label"] == label
            and isinstance(selection["source"], str)
            and Path(selection["source"]) == source
            and selection["remote"] == specification["remote"]
            and selection["destination"] == specification["branch"],
            "Reviewed source or destination differs from the selected repository",
        )
        require(
            isinstance(selection["branch"], str)
            and selection["branch"]
            and selection["branch"] != specification["branch"]
            and all(
                isinstance(selection[key], str) and REVISION.fullmatch(selection[key])
                for key in ("head", "remoteBefore")
            )
            and type(selection["outgoing"]) is list
            and selection["outgoing"]
            and all(
                isinstance(commit, str) and REVISION.fullmatch(commit) for commit in selection["outgoing"]
            )
            and selection["outgoing"][-1] == selection["head"],
            "Publish needs a feature branch, exact baseline and reviewed outgoing commits",
        )
        self.branch = selection["branch"]
        self.before = selection["remoteBefore"]
        self.target = self.policy_root(specification)
        self.repository = self.destination(
            specification, canonical(source, directory=True), selection["head"]
        )
        self.common = git_identity(git, self.target)
        self.administration = self.source_identity()
        self.control = self.administration / SESSION_CONTROL
        self.intent = {
            "selection": selection,
            "policy": {"path": policy_path.as_posix(), "document": self.policy},
            "common": self.common.as_posix(),
            "administration": self.administration.as_posix(),
        }
        self.gitlinks = specification.get("gitlinks", {})
        self.manifest = pin_manifest(specification)
        self.pins = selection["pins"]
        require(type(self.gitlinks) is dict and type(self.pins) is dict, "Malformed parent pin selection")
        for path, child_label in self.gitlinks.items():
            require(
                isinstance(child_label, str)
                and child_label in self.specifications
                and child_label != label
                and self.specifications[child_label]["root"] == portable(path),
                "Parent gitlink differs from the registered child",
            )
        if self.manifest:
            require(
                self.target == operation_root(self.root, self.policy["repositories"])
                and policy_path.is_relative_to(self.target)
                and all(
                    child in self.specifications and "/" not in self.specifications[child]["root"]
                    and self.specifications[child]["root"] != "."
                    for child in self.manifest.children
                ),
                "Manifest targets must be registered sibling checkouts",
            )
        require(
            self.pins.keys() <= (set(self.manifest.children) if self.manifest else self.gitlinks.keys())
            and all(isinstance(commit, str) and REVISION.fullmatch(commit) for commit in self.pins.values()),
            "Every approved pin must name a registered child and full commit",
        )
        self.allowed = specification.get("allowedPaths")
        if self.allowed is not None:
            require(type(self.allowed) is list, "Malformed source eligibility")
            self.allowed = {portable(path) for path in self.allowed} | self.gitlinks.keys()
        require(
            not (self.gitlinks or self.manifest) or self.allowed is not None,
            "Parent source eligibility must be explicit",
        )
        if self.manifest:
            require(self.manifest.path not in self.allowed, "The manifest is not an ordinary eligible path")
            self.allowed.add(self.manifest.path)
        self.protected = self.protected_paths(specification["root"])

    def policy_root(self, specification):
        path = canonical(self.root / specification["root"], directory=True)
        require(path.is_relative_to(self.root), "Registered repository escapes the policy workspace")
        return path

    def destination(self, specification, root, head=""):
        branch = specification["branch"]
        require(isinstance(branch, str) and branch, "Registered destination branch is invalid")
        self.git.call(root, "check-ref-format", f"refs/heads/{branch}")
        return Repository(
            specification["label"], root, safe_remote(specification["remote"]), branch, head, [], {}, ""
        )

    def source_identity(self):
        root = self.repository.root
        require(
            root != self.target and git_identity(self.git, root) == self.common,
            "Source is not a linked worktree of the registered repository",
        )
        administration = canonical(
            Path(self.git.text(root, "rev-parse", "--absolute-git-dir")), directory=True
        )
        require(administration.parent == self.common / "worktrees", "Source needs its own Git administration")
        return administration

    def protected_paths(self, relative):
        paths = {".gitmodules"} if self.gitlinks else set()
        require(type(self.policy["protected"]) is list, "Malformed protected source inputs")
        for entry in self.policy["protected"]:
            require(type(entry) is dict and set(entry) == {"root", "paths"}, "Malformed protected source")
            if portable(entry["root"], root=True) == relative:
                require(type(entry["paths"]) is list, "Malformed protected paths")
                paths.update(portable(path) for path in entry["paths"])
        if self.policy_path.is_relative_to(self.target):
            paths.add(self.policy_path.relative_to(self.target).as_posix())
        return {path.casefold() for path in paths}

    def require_source(self):
        root = self.repository.root
        require(
            self.source_identity() == self.administration and read_document(self.policy_path) == self.policy,
            "Source registration or caller policy changed",
        )
        require(
            self.git.text(root, "symbolic-ref", "--quiet", "HEAD") == f"refs/heads/{self.branch}"
            and self.git.text(root, "rev-parse", "--verify", "HEAD") == self.repository.head,
            "Reviewed source branch or HEAD changed",
        )

    def endpoint_config(self, repository):
        self.git.require_origin(repository)
        existing = self.git.call(
            repository.root, "config", "--get-regexp", rf"^remote\.{self.endpoint}\.", allowed=(0, 1)
        )
        require(existing.returncode == 1, "Session publish endpoint must not exist in Git configuration")
        config = (
            f"remote.{self.endpoint}.url={repository.remote}",
            f"remote.{self.endpoint}.pushurl={repository.remote}",
        )
        require(
            self.git.text(repository.root, "ls-remote", "--get-url", self.endpoint, config=config)
            == repository.remote,
            "Session publish endpoint was redirected",
        )
        return config

    def remote_head(self, repository):
        return self.git.remote_head(
            repository, endpoint=self.endpoint, config=self.endpoint_config(repository)
        )

    def paths(self, command, *arguments):
        result = self.git.call(
            self.repository.root,
            command,
            "--no-ext-diff",
            "--no-textconv",
            "--no-renames",
            "--ignore-submodules=none",
            "--name-only",
            "-z",
            *arguments,
        ).stdout.decode("utf-8")
        require(not result or result.endswith("\0"), "Committed path selection is ambiguous")
        return {portable(path) for path in result.split("\0")[:-1]}

    def verify_parent_paths(self, commit, paths):
        if not (self.gitlinks or self.manifest):
            return
        for path in paths:
            observed = self.git.text(self.repository.root, "ls-tree", "-z", commit, "--", path)
            if path in self.gitlinks:
                require(path in self.pins, "An unapproved registered pin changed")
                require(
                    observed == f"160000 commit {self.pins[path]}\t{path}\0",
                    "Committed pin differs from approval",
                )
            else:
                require(
                    not observed or observed.startswith(("100644 blob ", "100755 blob ")),
                    "Parent source paths cannot introduce unregistered gitlinks or links",
                )

    def review(self, *, pins_only=False):
        root = self.repository.root
        head = self.repository.head
        if self.manifest:
            before = self.manifest.committed(self.git, root, self.before)
            require(
                self.manifest.committed(self.git, root, head) == before | self.pins
                and all(before[label] != value for label, value in self.pins.items()),
                "Approved pins must match exactly the changed manifest entries",
            )
        if not pins_only:
            if self.git.outgoing(root, self.before, head) != self.selection["outgoing"]:
                raise DeliveryError("Outgoing commits differ from the approved range")
            for commit in self.selection["outgoing"]:
                paths = self.paths("diff-tree", "--root", "-r", "-m", "--no-commit-id", commit)
                require(
                    not {path.casefold() for path in paths} & self.protected,
                    "Outgoing commits change protected source authority",
                )
                require(
                    self.allowed is None or paths <= self.allowed,
                    "Outgoing parent/source path is not eligible",
                )
                self.verify_parent_paths(commit, paths)
                if self.manifest:
                    intermediate = self.manifest.committed(self.git, root, commit)
                    require(
                        all(value in {before[label], self.pins.get(label)} for label, value in intermediate.items()),
                        "An outgoing commit contains an unapproved pin",
                    )
            if not self.manifest:
                changed = self.paths("diff", self.before, head, "--") & self.gitlinks.keys()
                require(changed == self.pins.keys(), "Approved pins must match exactly the changed gitlinks")
                self.verify_parent_paths(head, changed)
        for path, pin in self.pins.items():
            child = self.specifications[path if self.manifest else self.gitlinks[path]]
            repository = self.destination(child, self.policy_root(child))
            git_identity(self.git, repository.root)
            tip = self.remote_head(repository)
            if tip != pin:
                self.git.call(repository.root, "merge-base", "--is-ancestor", pin, tip)

    def original(self):
        if not os.path.lexists(self.control):
            return False
        require(read_document(self.control) == self.intent, "Original session publish intent differs")
        return True

    def result(self, status, tip):
        return {
            "status": status,
            "label": self.repository.label,
            "commit": self.repository.head,
            "remoteBefore": self.before,
            "remoteHead": tip,
        }

    def inspect(self):
        require(self.original(), "No original session publish exists")
        remote = self.remote_head(self.repository)
        state = (
            "observed"
            if remote == self.repository.head
            else "unchanged"
            if remote == self.before
            else "drifted"
        )
        return self.result(state, remote)

    def preview(self):
        require(not self.original(), "Inspect the original session publish before continuing")
        self.require_source()
        require(self.remote_head(self.repository) == self.before, "Reviewed remote baseline changed")
        self.review()
        return self.result("publish-reviewed", self.before)

    def publish(self, *, continuing=False, close_drift=None):
        original = self.original()
        require(
            original == (continuing or close_drift is not None),
            "Inspect the original intent or start a new publish",
        )
        if close_drift is not None:
            require(self.source_identity() == self.administration, "Original source worktree changed")
            remote = self.remote_head(self.repository)
            require(
                remote == close_drift and remote not in (self.before, self.repository.head),
                "Only the exact observed drift can close this intent",
            )
            self.control.unlink()
            return self.result("closed-as-drift", remote)
        self.require_source()
        remote = self.remote_head(self.repository)
        if continuing and remote == self.repository.head:
            self.review(pins_only=True)
            self.control.unlink()
            return self.result("session-published", remote)
        require(remote == self.before, "Reviewed remote baseline changed; inspect without replay")
        self.review()
        if not original:
            write_control(self.control, self.intent, create=True)
        self.require_source()
        require(
            self.remote_head(self.repository) == self.before,
            "Remote drifted before push; inspect without replay",
        )
        self.git.call(
            self.repository.root,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            self.endpoint,
            f"{self.repository.head}:refs/heads/{self.repository.branch}",
            config=self.endpoint_config(self.repository),
        )
        observed = self.remote_head(self.repository)
        require(
            observed == self.repository.head,
            "Remote did not confirm the intended commit; inspect without replay",
        )
        self.control.unlink()
        return self.result("session-published", observed)


def session_publish_command(arguments, git):
    require(
        arguments.policy is not None
        and arguments.selection is not None
        and arguments.source_worktree is not None
        and arguments.repository is not None,
        "Session publish requires a trusted policy, registered source and exact selection",
    )
    require(
        not arguments.confirm_all_current and arguments.message is None,
        "Session publish never stages or commits",
    )
    require(
        sum((arguments.confirm, arguments.dry_run, arguments.inspect_session)) == 1
        and (not (arguments.continue_operation or arguments.close_drift) or arguments.confirm)
        and not (arguments.continue_operation and arguments.close_drift),
        "Choose read-only review/inspection or explicitly confirm the original publish action",
    )
    root = canonical(arguments.workspace, directory=True)
    require(not arguments.selection.is_relative_to(root), "Selection must remain outside the workspace")
    require(
        arguments.close_drift is None or REVISION.fullmatch(arguments.close_drift),
        "Observed drift is invalid",
    )
    route = SessionPublish(
        root,
        arguments.source_worktree,
        arguments.repository,
        read_document(arguments.selection),
        git,
        arguments.policy,
    )
    if arguments.inspect_session:
        return route.inspect()
    if arguments.dry_run:
        return route.preview()
    return route.publish(continuing=arguments.continue_operation, close_drift=arguments.close_drift)


class Integration(Workspace):
    def __init__(self, workspace, selection, git, policy, policy_path):
        require(
            type(selection) is dict and set(selection) == {"repositories"}, "Malformed integration selection"
        )
        require(
            type(selection["repositories"]) is list and selection["repositories"],
            "No integration repositories",
        )
        stripped = {"repositories": []}
        sources = {}
        for entry in selection["repositories"]:
            require(
                type(entry) is dict
                and "source" in entry
                and isinstance(entry.get("label"), str)
                and LABEL.fullmatch(entry["label"]),
                "Integration requires an explicit source selection and valid repository label",
            )
            sources[entry["label"]] = entry["source"]
            stripped["repositories"].append({key: value for key, value in entry.items() if key != "source"})
        super().__init__(workspace, stripped, git)
        self.selection = selection
        self.policy = policy
        self.policy_path = policy_path
        require_policy_roots(self.root, policy)
        if self.owner != self.root:
            require(policy_path.is_relative_to(self.owner), "Manifest policy must be inside its parent checkout")
        require(type(policy["protected"]) is list, "Malformed protected source inputs")
        for guarded in policy["protected"]:
            require(type(guarded) is dict and set(guarded) == {"root", "paths"}, "Malformed protected source")
            portable(guarded["root"], root=True)
            require(type(guarded["paths"]) is list, "Malformed protected paths")
            for path in guarded["paths"]:
                portable(path)
        require(
            len(policy["repositories"]) == len(self.repositories),
            "Integration must select the complete registered topology",
        )
        self.source_repositories = {}
        for repository, specification in zip(self.repositories, policy["repositories"]):
            require(repository.outgoing == [], "Local integration does not approve outgoing pushes")
            require(
                set(specification) <= {"label", "root", "remote", "branch", "gitlinks", "pinManifest", "allowedPaths"},
                "Malformed policy repository",
            )
            require(
                specification.get("label") == repository.label
                and (self.root if specification.get("root") == "." else self.root / specification["root"])
                == repository.root
                and specification.get("remote") == repository.remote
                and specification.get("branch") == repository.branch
                and specification.get("gitlinks", {}) == repository.gitlinks
                and pin_manifest(specification) == repository.pin_manifest,
                "Integration target differs from registered policy",
            )
            allowed = specification.get("allowedPaths")
            require(allowed is None or type(allowed) is list, "Malformed source eligibility")
            if allowed is not None:
                require(
                    set(repository.paths) <= {portable(path) for path in allowed} | set(repository.gitlinks)
                    | ({repository.pin_manifest.path} if repository.pin_manifest else set()),
                    "Parent/source integration path is not eligible",
                )
            source = sources[repository.label]
            if source is None:
                require(not repository.paths, "Unchanged dependencies cannot stage source")
                self.source_repositories[repository.label] = repository
                continue
            require(
                type(source) is dict and set(source) == {"path", "branch", "head"},
                "Malformed source worktree selection",
            )
            require(isinstance(source["path"], str), "Source path is invalid")
            selected = canonical(Path(source["path"]), directory=True)
            require(
                selected != repository.root
                and isinstance(source["branch"], str)
                and source["branch"] != repository.branch
                and not source["branch"].startswith("-"),
                "Source must be a separate feature worktree",
            )
            require(
                isinstance(source["head"], str) and REVISION.fullmatch(source["head"]),
                "Source HEAD must be explicit",
            )
            self.source_repositories[repository.label] = Repository(
                repository.label,
                selected,
                repository.remote,
                source["branch"],
                source["head"],
                [],
                repository.paths,
                repository.message,
                repository.gitlinks,
                repository.pin_manifest,
            )

    def control_path(self):
        return super().control_path().with_name(INTEGRATION_CONTROL)

    def local_control(self):
        path = self.control_path()
        if not path.exists():
            return None
        canonical(path, exclusive=True)
        control = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        require(
            type(control) is dict
            and set(control) == {"kind", "selection", "policy", "repositories", "baselines"},
            "Malformed original integration control",
        )
        require(
            control["kind"] == "local-integration"
            and control["selection"] == self.selection
            and control["policy"] == self.policy,
            "Original integration selection/policy differs; inspect without reconstructing it",
        )
        require(
            set(control["repositories"]) == set(self.by_label)
            and set(control["baselines"]) == set(self.by_label),
            "Original integration targets are incomplete",
        )
        for label, recorded in control["repositories"].items():
            require(
                type(recorded) is dict and set(recorded) == {"phase", "commit"},
                "Malformed original integration phase",
            )
            require(
                recorded["phase"]
                in {"selected", "commit-attempted", "source-ready", "merge-attempted", "integrated"},
                "Unknown integration phase",
            )
            require(
                recorded["commit"] is None
                or isinstance(recorded["commit"], str)
                and REVISION.fullmatch(recorded["commit"]),
                "Malformed original integration commit",
            )
            decode_baseline(control["baselines"][label])
        return control

    def local_state(self, repository, expected_head, *, target=False):
        require(
            Path(self.git.text(repository.root, "rev-parse", "--show-toplevel")) == repository.root,
            "Selected worktree identity changed",
        )
        self.git.call(repository.root, "check-ref-format", "--branch", repository.branch)
        self.require_destination(repository)
        require(
            self.git.text(repository.root, "rev-parse", "HEAD") == expected_head,
            "Selected integration HEAD drifted",
        )
        require(
            not self.git.call(repository.root, "ls-files", "--unmerged", "-z").stdout,
            "Index conflicts remain",
        )
        for name in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
            "sequencer",
        ):
            path = Path(
                self.git.text(repository.root, "rev-parse", "--path-format=absolute", "--git-path", name)
            )
            require(not os.path.lexists(path), "Another Git operation is in progress")
        changes = self.status(repository)
        self.validate_paths(repository, changes)
        if target:
            require(
                all(
                    change.path in repository.gitlinks and change.index == " " and change.worktree == "M"
                    for change in changes
                ),
                "Canonical target has unrelated source/index changes",
            )
        self.git.call(repository.root, "diff", "--check")
        self.git.call(repository.root, "diff", "--cached", "--check")

    def review_local(self, control=None):
        indexes = []
        for repository in self.repositories:
            source = self.source_repositories[repository.label]
            require(
                git_identity(self.git, source.root) == git_identity(self.git, repository.root),
                "Source worktree belongs to another repository",
            )
            recorded = (
                control["repositories"][repository.label]
                if control
                else {"phase": "selected", "commit": None}
            )
            target_head = recorded["commit"] if recorded["phase"] == "integrated" else repository.head
            if recorded["phase"] == "merge-attempted":
                observed = self.git.text(repository.root, "rev-parse", "HEAD")
                require(observed in {repository.head, recorded["commit"]}, "Original merge target drifted")
                target_head = observed
            source_head = recorded["commit"] or source.head
            if recorded["phase"] == "commit-attempted":
                source_head = self.git.text(source.root, "rev-parse", "HEAD")
                if source_head != source.head:
                    self.verify_commit(source, source_head)
            self.local_state(repository, target_head, target=True)
            self.local_state(source, source_head)
            if repository.gitlinks:
                self.require_registration(repository)
            if repository.pin_manifest:
                target_pins = self.verify_manifest(repository, target_head, clean=True)
                source_pins = self.verify_manifest(
                    source, source_head, clean=not control or recorded["phase"] == "selected"
                )
                if not control:
                    require(source_pins == target_pins, "Only integration may update the pin manifest")
            self.git.call(source.root, "merge-base", "--is-ancestor", repository.head, source_head)
            changed = set(
                self.git.call(
                    source.root, "diff", "--name-only", "--no-renames", "-z", repository.head, source_head
                )
                .stdout.decode("utf-8")
                .split("\0")
            ) - {""}
            require(changed <= set(repository.paths), "Incoming feature commits contain unapproved paths")
            if source.root != repository.root:
                registration = (
                    self.git.call(source.root, "worktree", "list", "--porcelain", "-z")
                    .stdout.decode("utf-8")
                    .split("\0")
                )
                require(
                    sum(field == "branch refs/heads/" + source.branch for field in registration) == 1,
                    "Source feature branch has no unique owner",
                )
            index = Path(
                self.git.text(source.root, "rev-parse", "--path-format=absolute", "--git-path", "index")
            )
            canonical(index, exclusive=True)
            indexes.append(index)
            if control and recorded["phase"] != "integrated":
                expected = decode_baseline(control["baselines"][repository.label])
                expected["head"] = source_head
                require(self.snapshot(source) == expected, "Captured integration source/index changed")
        require(len(indexes) == len(set(indexes)), "Selected source worktrees share an index")
        return {
            "status": "integration-reviewed",
            "repositories": [repository.label for repository in self.repositories],
        }

    def verify_local(self, control):
        self.review_local(control)
        for repository in self.repositories:
            require(
                control["repositories"][repository.label]["phase"] == "integrated",
                "Local integration is incomplete",
            )
            for path, label in repository.gitlinks.items():
                require(
                    self.git.text(repository.root, "rev-parse", "HEAD:" + path)
                    == control["repositories"][label]["commit"],
                    "Parent pin differs from the observed canonical child",
                )
            if repository.pin_manifest:
                require(
                    self.verify_manifest(repository, control["repositories"][repository.label]["commit"])
                    == self.expected_pins(repository, control),
                    "Parent manifest differs from the observed canonical children",
                )

    def integrate(self, *, dry_run=False, continue_operation=False):
        if dry_run:
            require(
                not continue_operation and self.local_control() is None,
                "Preview cannot continue an original integration",
            )
            return self.review_local()
        git_identity(self.git, self.owner)
        control_file = self.control_path()
        require(
            not os.path.lexists(control_file.with_name(DELIVERY_CONTROL)),
            "Reconcile the unfinished delivery in this checkout before integration",
        )
        require(
            read_document(self.policy_path) == self.policy, "Integration policy changed before state capture"
        )
        control = self.local_control()
        require(
            (control is not None) == continue_operation,
            "Inspect and explicitly continue the original integration",
        )
        self.review_local(control)
        if control is None:
            control = {
                "kind": "local-integration",
                "selection": self.selection,
                "policy": self.policy,
                "repositories": {
                    repository.label: {"phase": "selected", "commit": None}
                    for repository in self.repositories
                },
                "baselines": {
                    label: encode_baseline(self.snapshot(source))
                    for label, source in self.source_repositories.items()
                },
            }
            self.save_control(control, create=True)
        for repository in self.repositories:
            recorded = control["repositories"][repository.label]
            source = self.source_repositories[repository.label]
            if recorded["phase"] == "integrated":
                continue
            if recorded["phase"] in {"selected", "commit-attempted"}:
                expected = decode_baseline(control["baselines"][repository.label])
                sources = expected["sources"]
                observed = self.git.text(source.root, "rev-parse", "HEAD")
                if recorded["phase"] == "commit-attempted" and observed != source.head:
                    self.verify_commit(source, observed)
                    require(
                        self.sources(source) == expected["sources"]
                        and self.snapshot(source)["index"] == expected["index"],
                        "Source/hook changed after original integration commit intent",
                    )
                else:
                    require(
                        self.snapshot(source) == expected,
                        "Source/index changed before integration staging",
                    )
                    if repository.gitlinks:
                        for path, label in repository.gitlinks.items():
                            child = control["repositories"][label]
                            require(
                                child["phase"] == "integrated"
                                and self.git.text(self.by_label[label].root, "rev-parse", "HEAD")
                                == child["commit"],
                                "Parent waits for verified canonical children",
                            )
                            self.git.call(
                                source.root,
                                "update-index",
                                "--add",
                                "--cacheinfo",
                                "160000," + child["commit"] + "," + path,
                            )
                    if repository.pin_manifest:
                        for label in repository.pin_manifest.children:
                            child = control["repositories"][label]
                            require(
                                child["phase"] == "integrated"
                                and self.git.text(self.by_label[label].root, "rev-parse", "HEAD") == child["commit"],
                                "Parent waits for verified canonical children",
                            )
                        sources = self.stage_manifest(source, self.expected_pins(repository, control), sources)
                    staged_source = Repository(
                        source.label,
                        source.root,
                        source.remote,
                        source.branch,
                        source.head,
                        [],
                        {path: mode for path, mode in source.paths.items() if path not in source.gitlinks},
                        source.message,
                    )
                    if repository.gitlinks:
                        changes = self.status(source)
                        self.validate_paths(source, changes)
                        for path, mode in staged_source.paths.items():
                            if mode != "index" and any(
                                change.path == path or change.original == path for change in changes
                            ):
                                self.git.call(source.root, "add", "--all", "--", path)
                        staged = set(
                            self.git.call(source.root, "diff", "--cached", "--name-only", "-z")
                            .stdout.decode("utf-8")
                            .split("\0")
                        ) - {""}
                        require(staged <= set(source.paths), "Parent index changed outside approved scope")
                        changed = bool(staged)
                    else:
                        changed = self.stage(source)
                    require(
                        self.sources(source) == sources,
                        "Source changed during integration staging",
                    )
                    if changed:
                        recorded["phase"] = "commit-attempted"
                        staged_state = self.snapshot(source)
                        control["baselines"][repository.label] = encode_baseline(staged_state)
                        self.save_control(control)
                        self.git.call(source.root, "commit", "-m", source.message)
                        observed = self.git.text(source.root, "rev-parse", "HEAD")
                        self.verify_commit(source, observed)
                        require(
                            self.sources(source) == sources
                            and self.snapshot(source)["index"] == staged_state["index"],
                            "Source/hook changed during integration commit; inspect original intent",
                        )
                if repository.pin_manifest:
                    require(
                        self.verify_manifest(source, observed) == self.expected_pins(repository, control),
                        "Intended parent pins differ from the observed canonical children",
                    )
                recorded.update(phase="source-ready", commit=observed)
                control["baselines"][repository.label] = encode_baseline(self.snapshot(source))
                self.save_control(control)
            require(
                self.snapshot(source) == decode_baseline(control["baselines"][repository.label]),
                "Source changed before canonical integration",
            )
            actual = self.git.text(repository.root, "rev-parse", "HEAD")
            require(
                actual in {repository.head, recorded["commit"]},
                "Canonical target advanced outside the original intent",
            )
            if actual != recorded["commit"]:
                self.local_state(repository, repository.head, target=True)
                recorded["phase"] = "merge-attempted"
                self.save_control(control)
                self.git.call(repository.root, "merge", "--ff-only", "--no-autostash", recorded["commit"])
            self.local_state(repository, recorded["commit"], target=True)
            recorded["phase"] = "integrated"
            self.save_control(control)
        self.verify_local(control)
        result = {
            "status": "locally-integrated",
            "pushed": False,
            "repositories": [
                {"label": repository.label, "commit": control["repositories"][repository.label]["commit"]}
                for repository in self.repositories
            ],
        }
        control_file.unlink()
        return result


def integration_command(arguments, git):
    require(
        arguments.policy is not None and arguments.selection is not None,
        "Local integration requires policy and exact selection",
    )
    require(
        not arguments.confirm_all_current and arguments.message is None,
        "Local integration never implies all-current delivery or push",
    )
    require(
        arguments.operation == "integrate"
        or not (arguments.confirm or arguments.continue_operation or arguments.dry_run),
        "Integration inspection rejects mutation options",
    )
    require(
        arguments.operation != "integrate" or arguments.dry_run or arguments.confirm,
        "Explicit local commit/merge confirmation is required",
    )
    selected = canonical(arguments.selection, exclusive=True)
    root = canonical(arguments.workspace, directory=True)
    require(not selected.is_relative_to(root), "Selection must remain outside the workspace")
    policy_path = canonical(arguments.policy, exclusive=True)
    policy = json.loads(policy_path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    selection = json.loads(selected.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    route = Integration(root, selection, git, policy, policy_path)
    if arguments.operation == "inspect-integration":
        control = route.local_control()
        route.review_local(control)
        return {
            "status": "integration-inspected",
            "original": control is not None,
            "repositories": control["repositories"] if control else {},
        }
    return route.integrate(dry_run=arguments.dry_run, continue_operation=arguments.continue_operation)


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation",
        choices=("review", "apply", "inspect", "integrate", "inspect-integration", "publish-session"),
    )
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--selection", type=Path)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--git", type=Path, required=True)
    parser.add_argument("--message")
    parser.add_argument("--confirm-all-current", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--continue", dest="continue_operation", action="store_true")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--source-worktree", type=Path)
    parser.add_argument("--repository")
    parser.add_argument("--inspect-session", action="store_true")
    parser.add_argument("--close-drift")
    arguments = parser.parse_args(arguments)
    try:
        if arguments.operation == "publish-session":
            result = session_publish_command(arguments, Git(arguments.git))
            print(json.dumps(result, sort_keys=True))
            return 0
        require(
            not (
                arguments.source_worktree
                or arguments.repository
                or arguments.inspect_session
                or arguments.close_drift
            ),
            "Session publish options require publish-session",
        )
        if arguments.operation in {"integrate", "inspect-integration"}:
            result = integration_command(arguments, Git(arguments.git))
            print(json.dumps(result, sort_keys=True))
            return 0
        require(
            (arguments.policy is None) != (arguments.selection is None),
            "Select exactly one delivery policy or reviewed selection",
        )
        if arguments.policy is not None:
            require(not arguments.confirm, "Policy delivery uses explicit all-current approval")
            if arguments.operation != "apply":
                require(
                    not (arguments.dry_run or arguments.continue_operation or arguments.confirm_all_current),
                    "Read-only operations reject mutation options",
                )
            else:
                require(
                    arguments.dry_run or arguments.confirm_all_current,
                    "Explicit --confirm-all-current is required",
                )
                require(
                    arguments.continue_operation
                    or isinstance(arguments.message, str)
                    and arguments.message.strip(),
                    "All-current delivery requires a commit message",
                )
            require(
                not arguments.continue_operation or arguments.message is None,
                "Continuation uses its original message",
            )
            result = policy_command(arguments, Git(arguments.git))
            print(json.dumps(result, sort_keys=True))
            return 0
        require(
            not arguments.confirm_all_current and arguments.message is None,
            "Reviewed selection already supplies exact paths and messages",
        )
        selected = canonical(arguments.selection, exclusive=True)
        require(
            not selected.is_relative_to(arguments.workspace.resolve()),
            "Selection must remain outside the workspace",
        )
        document = json.loads(selected.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
        route = Workspace(arguments.workspace, document, Git(arguments.git))
        if arguments.operation != "apply":
            require(
                not (arguments.dry_run or arguments.continue_operation or arguments.confirm),
                "Read-only operations reject mutation options",
            )
            result = route.review() if arguments.operation == "review" else route.inspect()
        else:
            require(arguments.dry_run or arguments.confirm, "Explicit commit/push confirmation is required")
            result = route.apply(dry_run=arguments.dry_run, continue_operation=arguments.continue_operation)
        print(json.dumps(result, sort_keys=True))
        return 0
    except (DeliveryError, OSError, ValueError) as error:
        detail = (
            str(error)
            if isinstance(error, DeliveryError)
            else "Selected inputs/control could not be inspected safely"
        )
        print(f"Git delivery stopped: {detail}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
