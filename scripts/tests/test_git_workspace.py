"""Synthetic independent repositories and source-only Git delivery contracts."""

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import git_workspace as delivery


class GitWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir()
        self.executable = Path(shutil.which("git")).resolve()
        self.git = delivery.Git(self.executable)
        self.selection = {"repositories": []}
        self.command(self.workspace, "init", "--quiet", "--initial-branch=main")

    def command(self, root, *arguments):
        return self.git.text(root, *arguments)

    def repository(self, label):
        root = self.workspace / label
        root.mkdir()
        remote = self.base / f"{label}.git"
        self.command(self.base, "init", "--quiet", "--bare", str(remote))
        self.command(root, "init", "--quiet", "--initial-branch=main")
        self.command(root, "config", "user.name", "Synthetic Git Operator")
        self.command(root, "config", "user.email", "operator@example.invalid")
        self.command(root, "config", "core.autocrlf", "false")
        self.command(root, "config", "maintenance.auto", "false")
        self.command(root, "config", "gc.auto", "0")
        (root / "source.txt").write_text("original\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        self.command(root, "commit", "--quiet", "-m", "synthetic initial source")
        self.command(root, "remote", "add", "origin", remote.as_posix())
        self.command(root, "push", "--quiet", "--no-follow-tags", "origin", "HEAD:refs/heads/main")
        entry = {
            "label": label,
            "root": label,
            "remote": remote.as_posix(),
            "branch": "main",
            "head": self.command(root, "rev-parse", "HEAD"),
            "outgoing": [],
            "paths": [],
            "message": "Update synthetic source",
        }
        self.selection["repositories"].append(entry)
        return root, entry

    def route(self, selection=None, git=None):
        return delivery.Workspace(self.workspace, selection or self.selection, git or self.git)

    def parent(self, leaves):
        root = self.workspace
        self.command(root, "config", "user.name", "Synthetic Git Operator")
        self.command(root, "config", "user.email", "operator@example.invalid")
        self.command(root, "config", "core.autocrlf", "false")
        self.command(root, "config", "maintenance.auto", "false")
        self.command(root, "config", "gc.auto", "0")
        remote = self.base / "parent.git"
        self.command(self.base, "init", "--quiet", "--bare", str(remote))
        modules = "".join(
            f'[submodule "{leaf}"]\n\tpath = {leaf}\n\turl = {(self.base / (leaf + ".git")).as_posix()}\n'
            for leaf in leaves
        )
        (root / ".gitmodules").write_text(modules, encoding="utf-8", newline="\n")
        (root / "parent.txt").write_text("original parent\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", ".gitmodules", "parent.txt")
        for leaf in leaves:
            self.command(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{self.command(root / leaf, 'rev-parse', 'HEAD')},{leaf}",
            )
        self.command(root, "commit", "--quiet", "-m", "Synthetic parent selection")
        self.command(root, "remote", "add", "origin", remote.as_posix())
        self.command(root, "push", "--quiet", "--no-follow-tags", "origin", "HEAD:refs/heads/main")
        entry = {
            "label": "parent",
            "root": ".",
            "remote": remote.as_posix(),
            "branch": "main",
            "head": self.command(root, "rev-parse", "HEAD"),
            "outgoing": [],
            "paths": [{"path": "parent.txt", "stage": "worktree"}]
            + [{"path": leaf, "stage": "worktree"} for leaf in leaves],
            "message": "Update synthetic parent pins",
            "gitlinks": {leaf: leaf for leaf in leaves},
        }
        self.selection["repositories"].append(entry)
        return entry

    def policy(self):
        repositories = []
        for entry in self.selection["repositories"]:
            specification = {name: entry[name] for name in ("label", "root", "remote", "branch")}
            if entry.get("gitlinks"):
                specification["gitlinks"] = entry["gitlinks"]
                specification["allowedPaths"] = ["parent.txt"]
            if entry.get("pinManifest"):
                specification["pinManifest"] = entry["pinManifest"]
                specification["allowedPaths"] = ["source.txt"]
            repositories.append(specification)
        return {"repositories": repositories, "protected": []}

    def publish_policy(self, *, protected=()):
        document = self.policy()
        document["sessionPublish"] = [entry["label"] for entry in self.selection["repositories"]]
        document["protected"] = list(protected)
        path = self.base / "publish-policy.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def publish_source(self, entry, name, *, baseline=None):
        root = self.workspace / entry["root"]
        branch = "session/" + name
        source = self.base / name
        baseline = baseline or entry["head"]
        self.command(root, "worktree", "add", "--quiet", "-b", branch, str(source), baseline)
        return source, branch, baseline

    def publish_commit(self, source, value, path="source.txt"):
        (source / path).write_text(value + "\n", encoding="utf-8", newline="\n")
        self.command(source, "add", "--", path)
        self.command(source, "commit", "--quiet", "-m", value)
        return self.command(source, "rev-parse", "HEAD")

    def publish_selection(self, entry, source, branch, baseline, *, pins=None):
        head = self.command(source, "rev-parse", "HEAD")
        return {
            "label": entry["label"],
            "source": source.as_posix(),
            "branch": branch,
            "head": head,
            "remote": entry["remote"],
            "destination": entry["branch"],
            "remoteBefore": baseline,
            "outgoing": self.command(source, "rev-list", "--reverse", f"{baseline}..{head}").splitlines(),
            "pins": pins or {},
        }

    def publisher(self, selection, policy, git=None):
        return delivery.SessionPublish(
            self.workspace, Path(selection["source"]), selection["label"], selection, git or self.git, policy
        )

    def manifest_workspace(self):
        self.workspace = self.base / "flat"
        self.workspace.mkdir()
        child, child_entry = self.repository("child")
        parent, parent_entry = self.repository("parent")
        registration = {"path": "pins.json", "children": ["child"]}
        value = {"version": 1, "pins": {"child": child_entry["head"]}}
        parent_entry["head"] = self.publish_commit(parent, json.dumps(value), path="pins.json")
        self.command(parent, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        parent_entry["pinManifest"] = registration
        parent_entry["paths"] = [{"path": "pins.json", "stage": "worktree"}]
        policy_path = parent / ".git" / "fixture-policy.json"
        document = self.policy() | {"sessionPublish": ["child", "parent"]}
        policy_path.write_text(json.dumps(document), encoding="utf-8")
        return child, child_entry, parent, parent_entry, policy_path, document

    def test_manifest_delivery_captures_clean_pins_and_writes_only_observed_child(self):
        child, child_entry, parent, parent_entry, path, policy = self.manifest_workspace()
        (child / "source.txt").write_text("new child\n", encoding="utf-8", newline="\n")
        pin_path = parent / "pins.json"
        original = pin_path.read_bytes()
        unrelated = {"version": 1, "pins": {"child": "a" * 40}}
        pin_path.write_text(json.dumps(unrelated), encoding="utf-8")
        with self.assertRaisesRegex(delivery.DeliveryError, "engine-managed pin manifest was edited"):
            delivery.Workspace.from_policy(self.workspace, policy, self.git, "Update", path)
        self.assertEqual(self.command(child, "rev-parse", "HEAD"), child_entry["head"])
        pin_path.write_bytes(original)
        route = delivery.Workspace.from_policy(self.workspace, policy, self.git, "Update", path)
        self.assertEqual(route.apply(dry_run=True)["status"], "dry-run")
        self.assertEqual(pin_path.read_bytes(), original)
        self.assertFalse(route.control_path().exists())
        self.assertEqual(route.apply()["status"], "delivered")
        pin = self.command(child, "rev-parse", "HEAD")
        self.assertEqual(self.command(child, "ls-remote", "--refs", "origin"), f"{pin}\trefs/heads/main")
        self.assertEqual(json.loads(self.command(parent, "show", "HEAD:pins.json"))["pins"], {"child": pin})
        self.assertEqual(self.command(parent, "status", "--porcelain"), "")
        self.assertEqual(route.control_path().parent, parent / ".git")

    def test_manifest_local_integration_stages_from_committed_local_child_without_push(self):
        child, child_entry, parent, parent_entry, path, policy = self.manifest_workspace()
        selection = copy.deepcopy(self.selection)
        for entry in selection["repositories"]:
            feature, branch, head = self.publish_source(entry, "feature-" + entry["label"])
            entry["source"] = {"path": feature.as_posix(), "branch": branch, "head": head}
            if entry["label"] == "child":
                entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
                (feature / "source.txt").write_text("local child\n", encoding="utf-8", newline="\n")
        route = delivery.Integration(self.workspace, selection, self.git, policy, path)
        self.assertEqual(route.integrate(dry_run=True)["status"], "integration-reviewed")
        result = route.integrate()
        self.assertFalse(result["pushed"])
        after = self.command(child, "rev-parse", "HEAD")
        self.assertNotEqual(after, child_entry["head"])
        self.assertEqual(self.command(child, "ls-remote", "--refs", "origin"), f"{child_entry['head']}\trefs/heads/main")
        self.assertEqual(json.loads(self.command(parent, "show", "HEAD:pins.json"))["pins"], {"child": after})
        self.assertEqual(self.command(parent, "ls-remote", "--refs", "origin"), f"{parent_entry['head']}\trefs/heads/main")

    def test_session_publish_checks_exact_manifest_delta_and_remote_reachability(self):
        child, child_entry, parent, parent_entry, path, _ = self.manifest_workspace()
        pin = self.publish_commit(child, "New reviewed child")
        feature, branch, baseline = self.publish_source(parent_entry, "parent-feature")
        self.publish_commit(feature, json.dumps({"version": 1, "pins": {"child": pin}}), "pins.json")
        with self.assertRaisesRegex(delivery.DeliveryError, "exactly the changed manifest entries"):
            self.publisher(self.publish_selection(parent_entry, feature, branch, baseline), path).preview()
        selected = self.publish_selection(parent_entry, feature, branch, baseline, pins={"child": pin})
        with self.assertRaisesRegex(delivery.DeliveryError, "merge-base failed"):
            self.publisher(selected, path).preview()
        self.command(child, "push", "--quiet", "origin", "HEAD:refs/heads/main")
        self.assertEqual(self.publisher(selected, path).publish()["status"], "session-published")
        self.assertEqual(self.command(parent, "rev-parse", "HEAD"), baseline)

    def test_publishes_exact_session_commit_without_touching_canonical_or_session_source(self):
        root, entry = self.repository("child")
        other, _ = self.repository("other")
        source, branch, baseline = self.publish_source(entry, "independent")
        intended = self.publish_commit(source, "Session only")
        self.command(source, "tag", "-a", "private-tag", "-m", "do not push")
        self.command(source, "config", "push.followTags", "true")
        (root / "source.txt").write_text("Canonical dirty\n", encoding="utf-8")
        (source / "source.txt").write_text("Unapproved session change\n", encoding="utf-8")
        self.command(source, "add", "--", "source.txt")
        index = Path(self.command(root, "rev-parse", "--path-format=absolute", "--git-path", "index"))
        canonical_index = index.read_bytes()
        refs = {path: self.command(path, "show-ref") for path in (root, other)}
        session_status = self.command(source, "status", "--porcelain=v1")
        route = self.publisher(self.publish_selection(entry, source, branch, baseline), self.publish_policy())
        self.assertEqual(route.preview()["status"], "publish-reviewed")
        self.assertFalse(route.control.exists())
        self.assertEqual(route.publish()["commit"], intended)
        self.assertEqual(self.command(root, "ls-remote", "--refs", "origin"), f"{intended}\trefs/heads/main")
        self.assertEqual(index.read_bytes(), canonical_index)
        self.assertEqual((root / "source.txt").read_text(encoding="utf-8"), "Canonical dirty\n")
        self.assertEqual(self.command(source, "status", "--porcelain=v1"), session_status)
        self.assertEqual({path: self.command(path, "show-ref") for path in refs}, refs)
        self.assertFalse(route.control.exists())

    def test_session_publish_checks_eligibility_identity_scope_and_reviewed_baseline(self):
        root, entry = self.repository("child")
        other, _ = self.repository("other")
        source, branch, baseline = self.publish_source(entry, "reviewed")
        self.publish_commit(source, "Protected authority", path="guarded.txt")
        self.command(source, "revert", "--no-edit", "HEAD")
        selection = self.publish_selection(entry, source, branch, baseline)
        policy = self.publish_policy(protected=[{"root": "child", "paths": ["guarded.txt"]}])
        with self.assertRaisesRegex(delivery.DeliveryError, "protected source authority"):
            self.publisher(selection, policy).publish()
        with self.assertRaisesRegex(delivery.DeliveryError, "not a linked worktree"):
            self.publisher({**selection, "source": other.as_posix()}, policy)
        with self.assertRaisesRegex(delivery.DeliveryError, "destination differs"):
            self.publisher({**selection, "remote": str(self.base / "other.git")}, policy)
        with self.assertRaisesRegex(delivery.DeliveryError, "branch or HEAD changed"):
            self.publisher({**selection, "branch": "session/replacement"}, policy).publish()
        with self.assertRaisesRegex(delivery.DeliveryError, "approved range"):
            self.publisher({**selection, "outgoing": [selection["head"]]}, policy).publish()
        with self.assertRaisesRegex(delivery.DeliveryError, "baseline changed"):
            self.publisher({**selection, "remoteBefore": selection["head"]}, policy).publish()
        document = json.loads(policy.read_text(encoding="utf-8"))
        document["sessionPublish"] = ["other"]
        policy.write_text(json.dumps(document), encoding="utf-8")
        with self.assertRaisesRegex(delivery.DeliveryError, "not enabled"):
            self.publisher(selection, policy)
        self.assertEqual(self.command(root, "ls-remote", "--refs", "origin"), f"{baseline}\trefs/heads/main")

    def test_same_store_and_disjoint_sessions_do_not_wait_for_paused_remote_push(self):
        _root, entry = self.repository("child")
        _other, other_entry = self.repository("other")
        policy = self.publish_policy()
        reached_push = threading.Event()
        release_push = threading.Event()

        def pause(command, **options):
            if "push" in command:
                self.assertFalse(reached_push.is_set())
                reached_push.set()
                self.assertTrue(release_push.wait(45), "Competing sessions did not finish")
            return subprocess.run(command, **options)

        routes = []
        for selected, name in ((entry, "paused"), (entry, "winner"), (other_entry, "disjoint")):
            source, branch, baseline = self.publish_source(selected, name)
            self.publish_commit(source, name)
            selection = self.publish_selection(selected, source, branch, baseline)
            routes.append(
                self.publisher(
                    selection, policy, delivery.Git(self.executable, runner=pause) if not routes else None
                )
            )
        paused, winner, disjoint = routes
        with ThreadPoolExecutor(max_workers=1) as executor:
            original = executor.submit(paused.publish)
            try:
                self.assertTrue(reached_push.wait(30), "First session never reached the remote phase")
                self.assertEqual(paused.common, winner.common)
                self.assertNotEqual(paused.administration, winner.administration)
                original_intent = paused.control.read_bytes()
                self.assertEqual(disjoint.publish()["status"], "session-published")
                self.assertEqual(winner.publish()["status"], "session-published")
                self.assertEqual(original_intent, paused.control.read_bytes())
                for route in routes:
                    self.assertFalse(route.control.with_suffix(".lock").exists())
                    self.assertFalse((route.common / "git-workspace-delivery.lock").exists())
            finally:
                release_push.set()
            with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
                original.result()
        observed = paused.inspect()
        self.assertEqual(observed["status"], "drifted")
        self.assertEqual(observed["remoteHead"], winner.repository.head)
        with self.assertRaisesRegex(delivery.DeliveryError, "exact observed drift"):
            paused.publish(close_drift=paused.repository.head)
        self.assertEqual(paused.publish(close_drift=winner.repository.head)["status"], "closed-as-drift")
        self.assertFalse(paused.control.exists())

    def test_interrupted_delivery_and_old_sidecars_do_not_block_session_publish(self):
        root, entry = self.repository("child")
        policy = self.publish_policy()
        source, branch, baseline = self.publish_source(entry, "legacy-overlap")
        self.publish_commit(source, "Session source")
        selected = self.publisher(self.publish_selection(entry, source, branch, baseline), policy)
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        (root / "source.txt").write_text("Interrupted legacy source\n", encoding="utf-8", newline="\n")
        legacy = self.route()
        with patch.object(legacy, "deliver", side_effect=delivery.DeliveryError("Interrupted")):
            with self.assertRaisesRegex(delivery.DeliveryError, "Interrupted"):
                legacy.apply()
        self.assertTrue(legacy.control_path().is_file())
        self.assertNotEqual(legacy.control_path().parent, selected.common)
        pointer = selected.common / "git-workspace-legacy-owner.json"
        scope = legacy.control_path().with_suffix(".owners.json")
        pointer.write_text(json.dumps(legacy.control_path().as_posix()), encoding="utf-8")
        scope.write_text(json.dumps([selected.common.as_posix()]), encoding="utf-8")
        untouched = {path: path.read_bytes() for path in (legacy.control_path(), pointer, scope)}
        self.assertEqual(selected.repository.head, selected.publish()["remoteHead"])
        self.assertEqual(untouched, {path: path.read_bytes() for path in untouched})
        self.assertEqual(self.command(root, "rev-parse", "HEAD"), baseline)
        self.assertFalse(selected.control.exists())

    def test_session_publish_does_not_overwrite_an_intent_that_appears_before_capture(self):
        root, entry = self.repository("child")
        source, branch, baseline = self.publish_source(entry, "intent-collision")
        self.publish_commit(source, "Reviewed publish")
        route = self.publisher(self.publish_selection(entry, source, branch, baseline), self.publish_policy())
        original_review = route.review

        def capture_earlier_intent():
            original_review()
            route.control.write_text('{"earlier":"intent"}\n', encoding="utf-8", newline="\n")

        with (
            patch.object(route, "review", side_effect=capture_earlier_intent),
            self.assertRaisesRegex(delivery.DeliveryError, "original Git operation exists"),
        ):
            route.publish()
        self.assertEqual({"earlier": "intent"}, delivery.read_document(route.control))
        self.assertEqual(self.command(root, "ls-remote", "--refs", "origin"), f"{baseline}\trefs/heads/main")

    def test_lost_session_push_acknowledgement_is_inspected_and_not_replayed(self):
        root, entry = self.repository("child")
        source, branch, baseline = self.publish_source(entry, "lost-ack")
        self.publish_commit(source, "Reviewed exact intent")
        pushes = []

        def lose_acknowledgement(command, **options):
            result = subprocess.run(command, **options)
            if "push" in command:
                self.assertEqual(result.returncode, 0)
                pushes.append(command)
                return subprocess.CompletedProcess(command, 1, result.stdout, result.stderr)
            return result

        selection = self.publish_selection(entry, source, branch, baseline)
        policy = self.publish_policy()
        git = delivery.Git(self.executable, runner=lose_acknowledgement)
        with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
            self.publisher(selection, policy, git).publish()
        reopened = self.publisher(selection, policy, git)
        with self.assertRaisesRegex(delivery.DeliveryError, "original intent"):
            reopened.publish()
        changed_approval = self.publisher({**selection, "remoteBefore": selection["head"]}, policy)
        with self.assertRaisesRegex(delivery.DeliveryError, "Original session publish intent differs"):
            changed_approval.inspect()
        self.assertEqual(reopened.inspect()["status"], "observed")
        self.assertEqual(reopened.publish(continuing=True)["status"], "session-published")
        self.assertEqual(len(pushes), 1)
        self.assertEqual(self.command(root, "rev-parse", "HEAD"), baseline)
        self.assertFalse(reopened.control.exists())

    def test_parent_publish_requires_reviewed_reachable_pins_without_moving_other_pins(self):
        child, child_entry = self.repository("child")
        _other, other_entry = self.repository("other")
        parent = self.parent(["child", "other"])
        policy = self.publish_policy()
        unregistered, branch, baseline = self.publish_source(parent, "parent-unregistered")
        self.command(unregistered, "update-index", "--cacheinfo", f"160000,{child_entry['head']},parent.txt")
        self.command(unregistered, "commit", "--quiet", "-m", "Unregistered gitlink")
        unexpected = self.publish_selection(parent, unregistered, branch, baseline)
        with self.assertRaisesRegex(delivery.DeliveryError, "unregistered gitlinks"):
            self.publisher(unexpected, policy).publish()
        parent_source, parent_branch, parent_base = self.publish_source(parent, "parent-pins")
        child_source, child_branch, child_base = self.publish_source(child_entry, "pin-child")
        pin = self.publish_commit(child_source, "Reviewed pin")
        advanced = self.publish_commit(child_source, "Later child revision")
        self.command(parent_source, "update-index", "--cacheinfo", f"160000,{pin},child")
        self.command(parent_source, "commit", "--quiet", "-m", "Advance only child pin")
        selection = self.publish_selection(
            parent, parent_source, parent_branch, parent_base, pins={"child": pin}
        )
        with self.assertRaisesRegex(delivery.DeliveryError, "unapproved registered pin"):
            self.publisher({**selection, "pins": {}}, policy).publish()
        route = self.publisher(selection, policy)
        with self.assertRaisesRegex(delivery.DeliveryError, "Git merge-base failed"):
            route.publish()
        self.assertFalse(route.control.exists())
        self.assertEqual(route.remote_head(route.repository), parent_base)
        child_selection = self.publish_selection(child_entry, child_source, child_branch, child_base)
        self.assertEqual(self.publisher(child_selection, policy).publish()["commit"], advanced)
        self.assertEqual(route.publish()["commit"], selection["head"])
        self.assertEqual(self.command(self.workspace, "rev-parse", "HEAD"), parent_base)
        self.assertEqual(self.command(child, "rev-parse", "HEAD"), child_base)
        other = self.command(parent_source, "ls-tree", selection["head"], "--", "other")
        self.assertEqual(other, f"160000 commit {other_entry['head']}\tother")

    def integration_fixture(self):
        _root, entry = self.repository("child")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        self.parent(["child"])
        selection = copy.deepcopy(self.selection)
        for selected in selection["repositories"]:
            target = self.workspace if selected["root"] == "." else self.workspace / selected["root"]
            feature = self.base / ("feature-" + selected["label"])
            branch = "feature/" + selected["label"]
            self.command(target, "worktree", "add", "--quiet", "-b", branch, str(feature))
            selected["source"] = {
                "path": str(feature),
                "branch": branch,
                "head": self.command(feature, "rev-parse", "HEAD"),
            }
        feature = Path(selection["repositories"][0]["source"]["path"])
        (feature / "source.txt").write_text("integrated source\n", encoding="utf-8", newline="\n")
        self.command(feature, "add", "--", "source.txt")
        self.command(feature, "commit", "--quiet", "-m", "Reviewed feature")
        selection["repositories"][0]["source"]["head"] = self.command(feature, "rev-parse", "HEAD")
        policy_path = self.base / "integration-policy.json"
        policy_path.write_text(json.dumps(self.policy()), encoding="utf-8")
        return delivery.Integration(self.workspace, selection, self.git, self.policy(), policy_path)

    def test_integration_advances_canonical_child_and_parent_without_pushing_or_locking(self):
        integration = self.integration_fixture()
        original_call = self.git.call
        observed = []
        remote_heads = {
            repository.label: self.git.remote_head(repository) for repository in integration.repositories
        }

        def local_call(root, *arguments, **keywords):
            if arguments[0] in {"commit", "merge", "update-index"}:
                self.assertTrue(integration.control_path().is_file())
                observed.append(arguments[0])
            self.assertNotEqual("push", arguments[0])
            return original_call(root, *arguments, **keywords)

        with patch.object(self.git, "call", side_effect=local_call):
            result = integration.integrate()
        self.assertEqual("locally-integrated", result["status"])
        self.assertFalse(result["pushed"])
        self.assertIn("update-index", observed)
        self.assertIn("commit", observed)
        self.assertEqual(
            "integrated source", self.command(self.workspace / "child", "show", "HEAD:source.txt")
        )
        self.assertEqual(
            self.command(self.workspace / "child", "rev-parse", "HEAD"),
            self.command(self.workspace, "rev-parse", "HEAD:child"),
        )
        self.assertEqual(
            remote_heads,
            {repository.label: self.git.remote_head(repository) for repository in integration.repositories},
        )
        self.assertFalse(integration.control_path().exists())
        self.assertFalse(integration.control_path().with_suffix(".owners.json").exists())
        for repository in integration.repositories:
            common = delivery.git_identity(self.git, repository.root)
            self.assertFalse((common / "git-workspace-delivery.lock").exists())
            self.assertFalse((common / "git-workspace-legacy-owner.json").exists())

    def test_integration_refuses_stale_or_unapproved_feature_before_any_canonical_mutation(self):
        integration = self.integration_fixture()
        malformed = copy.deepcopy(integration.selection)
        del malformed["repositories"][0]["label"]
        with self.assertRaisesRegex(delivery.DeliveryError, "valid repository label"):
            delivery.Integration(
                self.workspace, malformed, self.git, integration.policy, integration.policy_path
            )
        child = integration.repositories[0]
        original = self.command(child.root, "rev-parse", "HEAD")
        unselected = child.root / "unselected.txt"
        unselected.write_text("canonical edit\n", encoding="utf-8")
        with self.assertRaisesRegex(delivery.DeliveryError, "Canonical target has unrelated"):
            integration.integrate()
        self.assertEqual("canonical edit\n", unselected.read_text(encoding="utf-8"))
        self.assertEqual(original, self.command(child.root, "rev-parse", "HEAD"))
        self.assertFalse(integration.control_path().exists())
        unselected.unlink()
        source = integration.source_repositories[child.label]
        (source.root / "extra.txt").write_text("unapproved\n", encoding="utf-8")
        self.command(source.root, "add", "--", "extra.txt")
        self.command(source.root, "commit", "--quiet", "-m", "Unexpected advancement")
        with self.assertRaisesRegex(delivery.DeliveryError, "HEAD drifted"):
            integration.integrate()
        self.assertEqual(original, self.command(child.root, "rev-parse", "HEAD"))
        self.assertFalse(integration.control_path().exists())

    def test_session_publish_overlaps_integration_without_writing_canonical_checkouts(self):
        integration = self.integration_fixture()
        entry = self.selection["repositories"][0]
        source, branch, baseline = self.publish_source(entry, "publish-during-integration")
        intended = self.publish_commit(source, "Independent publication")
        publisher = self.publisher(
            self.publish_selection(entry, source, branch, baseline), self.publish_policy()
        )
        selected = self.base / "process-integration.json"
        selected.write_text(json.dumps(integration.selection), encoding="utf-8")
        code = "import json,sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);import git_workspace as owner\nselected=Path(sys.argv[4]);policy=Path(sys.argv[5]);route=owner.Integration(Path(sys.argv[3]),json.loads(selected.read_text()),owner.Git(Path(sys.argv[2])),json.loads(policy.read_text()),policy)\noriginal=route.verify_local\ndef held(control):\n print('verification-held',flush=True)\n sys.stdin.readline()\n original(control)\nroute.verify_local=held\nprint(json.dumps(route.integrate()),flush=True)\n"
        process = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(Path(delivery.__file__).parent),
                str(self.executable),
                str(self.workspace),
                str(selected),
                str(integration.policy_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
        )
        try:
            self.assertEqual("verification-held\n", process.stdout.readline())
            self.assertEqual(
                self.command(self.workspace / "child", "rev-parse", "HEAD"),
                self.command(self.workspace, "rev-parse", "HEAD:child"),
            )
            before = integration.control_path().read_bytes()
            heads = {
                repository.label: self.command(repository.root, "rev-parse", "HEAD")
                for repository in integration.repositories
            }
            with self.assertRaisesRegex(delivery.DeliveryError, "unfinished integration in this checkout"):
                self.route().apply()
            self.assertEqual("session-published", publisher.publish()["status"])
            self.assertEqual(intended, publisher.remote_head(publisher.repository))
            self.assertEqual(before, integration.control_path().read_bytes())
            self.assertEqual(
                heads,
                {
                    repository.label: self.command(repository.root, "rev-parse", "HEAD")
                    for repository in integration.repositories
                },
            )
        finally:
            output, errors = process.communicate(input="release\n", timeout=30)
        self.assertEqual(0, process.returncode, errors)
        self.assertEqual("locally-integrated", json.loads(output)["status"])

    def test_integration_commit_hook_source_change_stops_before_canonical_parent_update(self):
        integration = self.integration_fixture()
        original_call = self.git.call
        parent_before = self.command(self.workspace, "rev-parse", "HEAD")
        parent_source = integration.source_repositories["parent"]

        def hook_changes(root, *arguments, **keywords):
            result = original_call(root, *arguments, **keywords)
            if arguments[0] == "commit" and root == parent_source.root:
                (root / "parent.txt").write_text("hook changed source\n", encoding="utf-8")
            return result

        with (
            patch.object(self.git, "call", side_effect=hook_changes),
            self.assertRaisesRegex(delivery.DeliveryError, "Source/hook changed"),
        ):
            integration.integrate()
        self.assertEqual(parent_before, self.command(self.workspace, "rev-parse", "HEAD"))
        self.assertEqual("commit-attempted", integration.local_control()["repositories"]["parent"]["phase"])
        self.assertEqual(
            "hook changed source\n", (parent_source.root / "parent.txt").read_text(encoding="utf-8")
        )

    def test_integration_preserves_original_intent_after_lost_merge_ack(self):
        integration = self.integration_fixture()
        original_call = self.git.call
        interrupted = False

        def lose_ack(root, *arguments, **keywords):
            nonlocal interrupted
            result = original_call(root, *arguments, **keywords)
            if arguments[0] == "merge" and not interrupted:
                interrupted = True
                raise delivery.DeliveryError("lost local merge acknowledgement")
            return result

        with (
            patch.object(self.git, "call", side_effect=lose_ack),
            self.assertRaisesRegex(delivery.DeliveryError, "lost local merge"),
        ):
            integration.integrate()
        self.assertTrue(integration.control_path().exists())
        with self.assertRaisesRegex(delivery.DeliveryError, "explicitly continue"):
            integration.integrate()
        self.assertEqual("locally-integrated", integration.integrate(continue_operation=True)["status"])

    def test_delivery_does_not_claim_a_pending_linked_worktree_operation(self):
        root, entry = self.repository("child")
        feature = self.base / "pending-feature"
        self.command(root, "worktree", "add", "--quiet", "-b", "feature/pending", str(feature))
        control = Path(
            self.command(
                feature, "rev-parse", "--path-format=absolute", "--git-path", "git-workspace-integration.json"
            )
        )
        control.write_text('{"original":true}\n', encoding="utf-8")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        (root / "source.txt").write_text("canonical change\n", encoding="utf-8", newline="\n")
        self.assertEqual("delivered", self.route().apply()["status"])
        self.assertEqual({"original": True}, delivery.read_document(control))
        self.assertEqual(entry["head"], self.command(feature, "rev-parse", "HEAD"))
        common = delivery.git_identity(self.git, root)
        self.assertFalse((common / "git-workspace-delivery.lock").exists())
        self.assertFalse((common / "git-workspace-legacy-owner.json").exists())

    def test_policy_captures_current_paths_and_explicit_whole_staging_without_a_selection_file(self):
        root, entry = self.repository("child")
        (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8", newline="\n")
        (root / "ignored.txt").write_text("private ignored input\n", encoding="utf-8", newline="\n")
        (root / "source.txt").write_text("staged\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        (root / "source.txt").write_text("whole current\n", encoding="utf-8", newline="\n")
        (root / "new source.txt").write_text("new\n", encoding="utf-8", newline="\n")

        route = delivery.Workspace.from_policy(
            self.workspace, self.policy(), self.git, "Capture current source"
        )

        self.assertEqual(route.repositories[0].head, entry["head"])
        self.assertEqual(route.repositories[0].paths["source.txt"], "whole")
        self.assertEqual(route.repositories[0].paths["new source.txt"], "worktree")
        self.assertNotIn("ignored.txt", route.repositories[0].paths)
        self.assertEqual(route.repositories[0].outgoing, [])
        self.assertEqual(route.repositories[0].message, "Capture current source")

    def test_policy_refuses_unknown_parent_source_and_modified_registration(self):
        root, _ = self.repository("child")
        self.parent(["child"])
        (self.workspace / "unknown.txt").write_text("not eligible\n", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(delivery.DeliveryError, "not eligible"):
            delivery.Workspace.from_policy(self.workspace, self.policy(), self.git, "Capture source")
        (self.workspace / "unknown.txt").unlink()
        modules = self.workspace / ".gitmodules"
        modules.write_text(modules.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(delivery.DeliveryError, "authority changed"):
            delivery.Workspace.from_policy(self.workspace, self.policy(), self.git, "Capture source")

    def test_one_policy_cli_call_captures_and_delivers_without_preparatory_commands(self):
        root, _ = self.repository("child")
        (root / "source.txt").write_text("one call\n", encoding="utf-8", newline="\n")
        policy = self.base / "caller-policy.json"
        policy.write_text(json.dumps(self.policy()), encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                delivery.__file__,
                "apply",
                "--workspace",
                str(self.workspace),
                "--policy",
                str(policy),
                "--git",
                str(self.executable),
                "--message",
                "One-call source",
                "--confirm-all-current",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            shell=False,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8"))
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], "delivered")
        self.assertEqual(report["repositories"][0]["commit"], self.command(root, "rev-parse", "HEAD"))
        self.assertEqual(self.command(root, "show", "HEAD:source.txt"), "one call")
        self.assertFalse(self.route().control_path().exists())

    def test_policy_capture_rejects_source_drift_during_initial_preflight(self):
        root, _ = self.repository("child")
        (root / "source.txt").write_text("captured\n", encoding="utf-8", newline="\n")
        invoked = []

        def concurrent(arguments, **kwargs):
            if "ls-remote" in arguments and not invoked:
                invoked.append(True)
                (root / "source.txt").write_text("changed after capture\n", encoding="utf-8", newline="\n")
            return subprocess.run(arguments, **kwargs)

        git = delivery.Git(self.executable, runner=concurrent)
        route = delivery.Workspace.from_policy(self.workspace, self.policy(), git, "Frozen source")
        with self.assertRaisesRegex(delivery.DeliveryError, "Captured source/index changed"):
            route.apply()
        self.assertFalse(route.control_path().exists())

    def test_policy_parent_delivery_checks_registration_urls_modes_and_parent_order(self):
        root, _ = self.repository("child")
        self.parent(["child"])
        (root / "source.txt").write_text("child change\n", encoding="utf-8", newline="\n")
        (self.workspace / "parent.txt").write_text("parent change\n", encoding="utf-8", newline="\n")
        route = delivery.Workspace.from_policy(self.workspace, self.policy(), self.git, "One-call parent")

        result = route.apply()

        child_commit = result["repositories"][0]["commit"]
        self.assertEqual(self.command(self.workspace, "rev-parse", "HEAD:child"), child_commit)
        self.assertEqual(result["repositories"][-1]["status"], "pushed")

    def test_policy_noop_avoids_transaction_control_commits_and_pushes(self):
        self.repository("child")
        calls = []

        def observe(arguments, **kwargs):
            calls.append(arguments)
            return subprocess.run(arguments, **kwargs)

        route = delivery.Workspace.from_policy(
            self.workspace, self.policy(), delivery.Git(self.executable, runner=observe), "No changes"
        )
        self.assertEqual(route.apply()["status"], "nothing-to-do")
        self.assertFalse(route.control_path().exists())
        self.assertFalse(any("commit" in arguments or "push" in arguments for arguments in calls))

    def test_policy_rejects_outgoing_commits_and_commit_hook_destination_drift(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("unapproved outgoing\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        self.command(root, "commit", "--quiet", "-m", "Existing unapproved commit")
        route = delivery.Workspace.from_policy(self.workspace, self.policy(), self.git, "Current source")
        with self.assertRaisesRegex(delivery.DeliveryError, "Outgoing commits"):
            route.apply()
        self.command(root, "push", "--quiet", "--no-follow-tags", "origin", "HEAD:refs/heads/main")
        (root / "source.txt").write_text("new current change\n", encoding="utf-8", newline="\n")
        pushes = []

        def hook(arguments, **kwargs):
            result = subprocess.run(arguments, **kwargs)
            if "commit" in arguments:
                self.command(
                    root, "remote", "set-url", "--push", "origin", "https://example.invalid/wrong.git"
                )
            if "push" in arguments:
                pushes.append(arguments)
            return result

        route = delivery.Workspace.from_policy(
            self.workspace, self.policy(), delivery.Git(self.executable, runner=hook), "Guard destinations"
        )
        with self.assertRaisesRegex(delivery.DeliveryError, "destination differs"):
            route.apply()
        self.assertEqual(pushes, [])

    def test_policy_continuation_uses_original_scope_and_refuses_later_source_edits(self):
        root, _ = self.repository("first")
        other, _ = self.repository("second")
        (root / "source.txt").write_text("first captured\n", encoding="utf-8", newline="\n")
        (other / "source.txt").write_text("second captured\n", encoding="utf-8", newline="\n")
        policy = self.base / "recovery-policy.json"
        policy.write_text(json.dumps(self.policy()), encoding="utf-8")
        failed = []

        def interrupt(arguments, **kwargs):
            if "push" in arguments and not failed:
                failed.append(True)
                return subprocess.CompletedProcess(arguments, 1, b"", b"synthetic interruption")
            return subprocess.run(arguments, **kwargs)

        route = delivery.Workspace.from_policy(
            self.workspace,
            self.policy(),
            delivery.Git(self.executable, runner=interrupt),
            "Original scope",
            policy,
        )
        with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
            route.apply()
        original = json.loads(route.control_path().read_text(encoding="utf-8"))
        (other / "source.txt").write_text("later unapproved\n", encoding="utf-8", newline="\n")
        recovery = delivery.Workspace(self.workspace, original["selection"], self.git)
        with self.assertRaisesRegex(delivery.DeliveryError, "Captured source/index changed"):
            recovery.apply(continue_operation=True)
        self.assertEqual(
            self.command(other, "rev-parse", "HEAD"), original["selection"]["repositories"][1]["head"]
        )
        self.assertTrue(route.control_path().exists())

    def test_index_only_hook_content_change_stops_before_push(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("captured index\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        entry["paths"] = [{"path": "source.txt", "stage": "index"}]
        injected = root / "injected.txt"
        injected.write_text("unapproved hook index\n", encoding="utf-8", newline="\n")
        blob = self.command(root, "hash-object", "-w", "--", "injected.txt")
        injected.unlink()
        pushes = []

        def hook(arguments, **kwargs):
            if "commit" in arguments:
                self.command(root, "update-index", "--cacheinfo", f"100644,{blob},source.txt")
            if "push" in arguments:
                pushes.append(arguments)
            return subprocess.run(arguments, **kwargs)

        route = self.route(git=delivery.Git(self.executable, runner=hook))
        with self.assertRaisesRegex(delivery.DeliveryError, "Source/hook changed"):
            route.apply()
        self.assertEqual(pushes, [])
        with self.assertRaisesRegex(delivery.DeliveryError, "captured commit intent"):
            route.inspect()

    def test_policy_batches_local_checks_without_removing_remote_mutation_boundaries(self):
        root, _ = self.repository("child")
        self.parent(["child"])
        for name in ("source.txt", "other.txt", "literal [path].txt"):
            (root / name).write_text("captured current source\n", encoding="utf-8", newline="\n")
        calls = []

        def observe(arguments, **kwargs):
            calls.append(arguments)
            return subprocess.run(arguments, **kwargs)

        route = delivery.Workspace.from_policy(
            self.workspace,
            self.policy(),
            delivery.Git(self.executable, runner=observe),
            "Subject\n\nMultiline body",
        )
        result = route.apply()

        self.assertEqual(result["status"], "delivered")
        ignores = [arguments for arguments in calls if "check-ignore" in arguments]
        self.assertEqual(len(ignores), 4)
        self.assertTrue(all("--stdin" in arguments and "-z" in arguments for arguments in ignores))
        markers = [arguments for arguments in calls if "MERGE_HEAD" in arguments]
        self.assertEqual(len(markers), 4)
        self.assertTrue(all("sequencer" in arguments and "REVERT_HEAD" in arguments for arguments in markers))
        metadata = [arguments for arguments in calls if "show" in arguments]
        self.assertEqual(len(metadata), 2)
        self.assertTrue(all("--format=%P%x00%B" in arguments for arguments in metadata))
        remote_checks = [arguments for arguments in calls if "ls-remote" in arguments]
        self.assertEqual(len(remote_checks), 11)
        self.assertEqual(sum("ls-tree" in arguments for arguments in calls), 1)
        self.assertEqual(self.command(root, "show", "-s", "--format=%B"), "Subject\n\nMultiline body")

    def test_policy_captures_renames_and_deletions_without_absorbing_later_new_paths(self):
        root, _ = self.repository("child")
        self.command(root, "mv", "--", "source.txt", "renamed source.txt")
        (root / "deleted.txt").write_text("delete this\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "deleted.txt")
        self.command(root, "commit", "--quiet", "-m", "Prepared synthetic rename and deletion")
        self.command(root, "push", "--quiet", "--no-follow-tags", "origin", "HEAD:refs/heads/main")
        self.command(root, "mv", "--", "renamed source.txt", "caf\u00e9 [literal].txt")
        (root / "deleted.txt").unlink()
        route = delivery.Workspace.from_policy(
            self.workspace, self.policy(), self.git, "Captured file operations"
        )
        self.assertEqual(route.repositories[0].paths["caf\u00e9 [literal].txt"], "index")
        self.assertIn("renamed source.txt", route.repositories[0].paths)
        self.assertIn("deleted.txt", route.repositories[0].paths)
        (root / "later.txt").write_text("not part of original capture\n", encoding="utf-8", newline="\n")

        result = route.apply()

        self.assertEqual(result["repositories"][0]["remaining"], ["later.txt"])
        self.assertEqual(
            self.command(root, "ls-tree", "--name-only", "-z", "HEAD"), "caf\u00e9 [literal].txt\0"
        )

    def test_legacy_selection_control_is_inspectable_but_cannot_reconstruct_uncaptured_commits(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("pending source\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        route = self.route()
        control = {
            "selection": self.selection,
            "repositories": {"child": {"phase": "selected", "remoteBefore": entry["head"], "commit": None}},
        }
        route.control_path().write_text(json.dumps(control), encoding="utf-8")
        self.assertEqual(route.inspect()["repositories"][0]["status"], "commit-not-observed")
        with self.assertRaisesRegex(delivery.DeliveryError, "captured source/index is missing"):
            route.apply(continue_operation=True)
        self.assertEqual(self.command(root, "rev-parse", "HEAD"), entry["head"])

    def test_policy_recovery_keeps_original_intent_after_lost_ack_and_rejects_replacement_policy(self):
        root, _ = self.repository("child")
        (root / "source.txt").write_text("original delivered scope\n", encoding="utf-8", newline="\n")
        policy = self.base / "original-policy.json"
        policy.write_text(json.dumps(self.policy()), encoding="utf-8")
        pushes = []

        def lose_ack(arguments, **kwargs):
            result = subprocess.run(arguments, **kwargs)
            if "push" in arguments:
                pushes.append(arguments)
                return subprocess.CompletedProcess(arguments, 1, b"", b"lost acknowledgement")
            return result

        route = delivery.Workspace.from_policy(
            self.workspace,
            self.policy(),
            delivery.Git(self.executable, runner=lose_ack),
            "Original approval",
            policy,
        )
        with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
            route.apply()
        original = json.loads(route.control_path().read_text(encoding="utf-8"))
        replacement = delivery.Workspace(self.workspace, original["selection"], self.git)
        replacement.policy = {**self.policy(), "protected": [{"root": "child", "paths": ["source.txt"]}]}
        replacement.policy_path = policy
        with self.assertRaisesRegex(delivery.DeliveryError, "Policy differs"):
            replacement.inspect()
        recovered = delivery.Workspace(self.workspace, original["selection"], self.git)
        self.assertEqual(recovered.inspect()["repositories"][0]["status"], "delivered")
        self.assertEqual(recovered.apply(continue_operation=True)["status"], "delivered")
        self.assertEqual(len(pushes), 1)

    def test_policy_and_registration_drift_are_refused_before_mutation(self):
        root, _ = self.repository("child")
        self.parent(["child"])
        (root / "source.txt").write_text("selected\n", encoding="utf-8", newline="\n")
        policy = self.base / "policy.json"
        policy.write_text(json.dumps(self.policy()), encoding="utf-8")
        route = delivery.Workspace.from_policy(
            self.workspace, self.policy(), self.git, "Approved scope", policy
        )
        policy.write_text(
            json.dumps({**self.policy(), "protected": [{"root": ".", "paths": ["parent.txt"]}]}),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(delivery.DeliveryError, "policy changed"):
            route.apply()
        self.assertFalse(route.control_path().exists())
        policy.write_text(json.dumps(self.policy()), encoding="utf-8")
        wrong = copy.deepcopy(self.policy())
        wrong["repositories"][0]["remote"] = "https://example.invalid/wrong.git"
        wrong_route = delivery.Workspace.from_policy(self.workspace, wrong, self.git, "Wrong registration")
        with self.assertRaises(delivery.DeliveryError):
            wrong_route.apply()
        malformed = copy.deepcopy(self.policy())
        malformed["repositories"][-1]["allowedPaths"] = [{}]
        with self.assertRaises(delivery.DeliveryError):
            delivery.Workspace.from_policy(self.workspace, malformed, self.git, "Malformed eligibility")

    def test_status_preserves_spaces_unicode_and_both_rename_endpoints(self):
        changes = delivery.parse_status("R  new name.txt\0old name.txt\0?? caf\u00e9.py\0".encode("utf-8"))
        self.assertEqual(changes[0], delivery.Change("new name.txt", "R", " ", "old name.txt"))
        self.assertEqual(changes[1].path, "caf\u00e9.py")
        for invalid in (b"UU source.txt\0", b"R  renamed\0", b"?? ../outside\0", b"?? source.txt"):
            with self.subTest(status=invalid):
                with self.assertRaises(delivery.DeliveryError):
                    delivery.parse_status(invalid)

    def test_read_only_review_checks_actual_bare_remote_and_preserves_the_index(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("reviewed\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        before = (root / ".git/index").read_bytes()

        result = self.route().review()

        self.assertEqual(result["status"], "reviewed")
        self.assertEqual(result["repositories"][0]["remoteHead"], entry["head"])
        self.assertEqual((root / ".git/index").read_bytes(), before)
        self.assertEqual(self.command(root, "diff", "--cached", "--name-only"), "")

    def test_unapproved_index_partial_staging_and_remote_mismatch_are_refused(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("first\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        with self.assertRaisesRegex(delivery.DeliveryError, "Unapproved staged"):
            self.route().review()
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        (root / "source.txt").write_text("second\n", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(delivery.DeliveryError, "Partially staged"):
            self.route().review()
        entry["paths"][0]["stage"] = "index"
        self.assertEqual(self.route().review()["status"], "reviewed")
        changed = copy.deepcopy(self.selection)
        changed["repositories"][0]["remote"] = "https://example.invalid/source.git"
        with self.assertRaisesRegex(delivery.DeliveryError, "destination differs"):
            self.route(changed).review()

    def test_process_arguments_have_no_shell_and_disable_interactive_credentials(self):
        root, _ = self.repository("child")
        with patch.object(
            delivery.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, b"", b"")
        ) as invoked:
            git = delivery.Git(self.executable, runner=delivery.subprocess.run)
            git.call(root, "status", "--porcelain=v1", "-z")
        arguments = invoked.call_args.args[0]
        self.assertEqual(arguments[-3:], ["status", "--porcelain=v1", "-z"])
        self.assertFalse(invoked.call_args.kwargs["shell"])
        self.assertEqual(invoked.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(invoked.call_args.kwargs["env"]["GCM_INTERACTIVE"], "never")

    def test_dry_run_is_read_only_then_source_addition_deletion_and_unicode_paths_are_delivered(self):
        root, entry = self.repository("child")
        (root / "source.txt").unlink()
        name = "caf\u00e9 [literal].txt"
        (root / name).write_text("new source\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}, {"path": name, "stage": "worktree"}]
        route = self.route()
        index = (root / ".git/index").read_bytes()

        self.assertEqual(route.apply(dry_run=True)["status"], "dry-run")
        self.assertEqual((root / ".git/index").read_bytes(), index)
        self.assertFalse(route.control_path().exists())
        result = route.apply()

        self.assertEqual(result["status"], "delivered")
        self.assertEqual(
            self.command(root, "ls-remote", "--refs", "origin", "refs/heads/main").split("\t")[0],
            result["repositories"][0]["commit"],
        )
        self.assertEqual(self.command(root, "status", "--porcelain=v1"), "")
        self.assertFalse(route.control_path().exists())

    def test_all_target_preflight_failure_prevents_any_commit_or_index_change(self):
        root, entry = self.repository("first")
        other, second = self.repository("second")
        (root / "source.txt").write_text("selected\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        (other / "source.txt").write_text("unapproved\n", encoding="utf-8", newline="\n")
        self.command(other, "add", "--", "source.txt")
        index = (root / ".git/index").read_bytes()

        with self.assertRaisesRegex(delivery.DeliveryError, "Unapproved staged"):
            self.route().apply()

        self.assertEqual(self.command(root, "rev-parse", "HEAD"), entry["head"])
        self.assertEqual((root / ".git/index").read_bytes(), index)
        self.assertFalse(self.route().control_path().exists())

    def test_clean_skip_and_approved_ahead_only_push_do_not_create_extra_commits(self):
        root, entry = self.repository("child")
        result = self.route().apply()
        self.assertEqual(result["repositories"][0]["status"], "skipped")
        (root / "source.txt").write_text("already committed\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        self.command(root, "commit", "--quiet", "-m", "Reviewed existing commit")
        ahead = self.command(root, "rev-parse", "HEAD")
        entry["head"] = ahead
        entry["outgoing"] = [ahead]

        self.assertEqual(self.route().apply()["repositories"][0]["commit"], ahead)
        self.assertEqual(self.command(root, "rev-parse", "HEAD"), ahead)

    def test_index_only_delivery_preserves_unstaged_work(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("approved index\n", encoding="utf-8", newline="\n")
        self.command(root, "add", "--", "source.txt")
        (root / "source.txt").write_text("keep unstaged\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "index"}]

        result = self.route().apply()

        self.assertEqual(self.command(root, "show", "HEAD:source.txt"), "approved index")
        self.assertEqual((root / "source.txt").read_text(encoding="utf-8"), "keep unstaged\n")
        self.assertEqual(result["repositories"][0]["remaining"], ["source.txt"])

    def test_lost_push_ack_is_inspected_and_continued_without_replaying_the_push(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("delivered\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        runner = subprocess.run
        pushes = []

        def lose_ack(arguments, **kwargs):
            result = runner(arguments, **kwargs)
            if "push" in arguments:
                pushes.append(arguments)
                return subprocess.CompletedProcess(arguments, 1, b"", b"synthetic lost acknowledgement")
            return result

        route = self.route(git=delivery.Git(self.executable, runner=lose_ack))
        with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
            route.apply()
        self.assertEqual(route.inspect()["repositories"][0]["status"], "delivered")
        with self.assertRaisesRegex(delivery.DeliveryError, "explicit continuation"):
            route.apply()
        result = route.apply(continue_operation=True)

        self.assertEqual(result["status"], "delivered")
        self.assertEqual(len(pushes), 1)
        self.assertFalse(route.control_path().exists())

    def test_hook_scope_expansion_stops_before_push_and_retains_the_commit_intent(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("selected\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        runner = subprocess.run
        pushed = []

        def injected_hook(arguments, **kwargs):
            if "commit" in arguments:
                (root / "hook.txt").write_text("not approved\n", encoding="utf-8", newline="\n")
                self.command(root, "add", "--", "hook.txt")
            if "push" in arguments:
                pushed.append(arguments)
            return runner(arguments, **kwargs)

        route = self.route(git=delivery.Git(self.executable, runner=injected_hook))
        with self.assertRaisesRegex(delivery.DeliveryError, "unapproved source changes"):
            route.apply()
        self.assertEqual(pushed, [])
        self.assertTrue(route.control_path().exists())
        self.assertEqual(self.git.remote_head(route.repositories[0]), entry["head"])

    def test_parent_pins_only_delivered_child_commits_and_waits_after_a_failed_child_push(self):
        for label in ("first", "second"):
            root, entry = self.repository(label)
            (root / "source.txt").write_text(label + " change\n", encoding="utf-8", newline="\n")
            entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        parent = self.parent(["first", "second"])
        (self.workspace / "parent.txt").write_text("reviewed parent\n", encoding="utf-8", newline="\n")
        parent_index = (self.workspace / ".git/index").read_bytes()
        runner = subprocess.run
        calls = []
        reject = [True]

        def transport(arguments, **kwargs):
            action = arguments[arguments.index("-C") + 2]
            if action in ("commit", "push"):
                calls.append((Path(kwargs["cwd"]).name, action))
            if action == "push" and Path(kwargs["cwd"]).name == "first" and reject[0]:
                return subprocess.CompletedProcess(arguments, 1, b"", b"synthetic rejected push")
            return runner(arguments, **kwargs)

        route = self.route(git=delivery.Git(self.executable, runner=transport))
        with self.assertRaisesRegex(delivery.DeliveryError, "Git push failed"):
            route.apply()
        self.assertEqual(self.command(self.workspace, "rev-parse", "HEAD"), parent["head"])
        self.assertEqual((self.workspace / ".git/index").read_bytes(), parent_index)
        self.assertNotIn(("workspace", "commit"), calls)
        self.assertEqual(route.inspect()["repositories"][0]["status"], "not-pushed")
        reject[0] = False
        result = route.apply(continue_operation=True)

        self.assertEqual(result["status"], "delivered")
        self.assertEqual(calls[-2:], [("workspace", "commit"), ("workspace", "push")])
        for label in ("first", "second"):
            self.assertEqual(
                self.command(self.workspace, "rev-parse", f"HEAD:{label}"),
                self.command(self.workspace / label, "rev-parse", "HEAD"),
            )

    def test_ignored_retired_gitlink_deletion_is_delivered_without_tracking_the_retained_directory(self):
        for label in ("child", "extra"):
            self.repository(label)
        parent = self.parent(["child", "extra"])
        self.command(self.workspace, "update-index", "--force-remove", "extra")
        modules = f'[submodule "child"]\n\tpath = child\n\turl = {(self.base / "child.git").as_posix()}\n'
        (self.workspace / ".gitmodules").write_text(modules, encoding="utf-8", newline="\n")
        (self.workspace / ".gitignore").write_text("extra/\n", encoding="utf-8", newline="\n")
        parent["gitlinks"] = {"child": "child"}
        parent["paths"] = [
            {"path": "child", "stage": "worktree"},
            {"path": "extra", "stage": "index"},
            {"path": ".gitmodules", "stage": "worktree"},
            {"path": ".gitignore", "stage": "worktree"},
        ]

        result = self.route().apply()

        self.assertEqual(result["status"], "delivered")
        self.assertEqual(self.command(self.workspace, "ls-tree", "HEAD", "extra"), "")
        self.assertTrue((self.workspace / "extra/.git").is_dir())
        self.assertEqual(
            self.command(self.workspace / "extra", "rev-parse", "HEAD"),
            self.selection["repositories"][1]["head"],
        )

    def test_remote_drift_after_preflight_stops_before_commit(self):
        root, entry = self.repository("child")
        (root / "source.txt").write_text("selected\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        runner = subprocess.run
        observations = [0]

        def drift(arguments, **kwargs):
            result = runner(arguments, **kwargs)
            if "ls-remote" in arguments:
                observations[0] += 1
                if observations[0] > 1:
                    return subprocess.CompletedProcess(arguments, 0, b"f" * 40 + b"\trefs/heads/main\n", b"")
            return result

        with self.assertRaises(delivery.DeliveryError):
            self.route(git=delivery.Git(self.executable, runner=drift)).apply()
        self.assertEqual(self.command(root, "rev-parse", "HEAD"), entry["head"])
        self.assertEqual(self.command(root, "diff", "--cached", "--name-only"), "")

    def test_ignored_inputs_and_shared_source_hard_links_are_refused(self):
        root, entry = self.repository("child")
        (root / ".gitignore").write_text("private.txt\n", encoding="utf-8", newline="\n")
        (root / "private.txt").write_text("synthetic ignored input\n", encoding="utf-8", newline="\n")
        entry["paths"] = [{"path": "private.txt", "stage": "worktree"}]
        with self.assertRaisesRegex(delivery.DeliveryError, "Ignored source"):
            self.route().review()
        entry["paths"] = [{"path": "source.txt", "stage": "worktree"}]
        import os

        os.link(root / "source.txt", root / "shared.txt")
        with self.assertRaisesRegex(delivery.DeliveryError, "shared hard links"):
            self.route().review()


if __name__ == "__main__":
    unittest.main()
