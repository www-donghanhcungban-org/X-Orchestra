"""Isolated Git workspaces and explicit, dependency-aware patch integration.

A worktree separates working files. It is not a process, credential, or OS
security sandbox. The caller must run only trusted repository code and commands.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from dataclasses import dataclass
from typing import Sequence


class WorkspaceError(RuntimeError):
    """A repository could not be inspected, captured, or integrated safely."""


@dataclass(frozen=True)
class Workspace:
    path: Path
    baseline: str


@dataclass(frozen=True)
class Snapshot:
    patch: Path | None
    commit: str
    changed_files: list[str]


_IDENTITY = (
    "-c", "core.hooksPath=" + os.devnull,
    "-c", "core.fsmonitor=false",
    "-c", "submodule.recurse=false",
    "-c", "commit.gpgsign=false",
    "-c", "user.name=X-Orchestra",
    "-c", "user.email=x-orchestra@localhost",
)
_TASK_ID = re.compile(r"[a-z][a-z0-9_-]{0,95}\Z")
_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")


def _git(
    cwd: Path,
    *args: str,
    check: bool = True,
    timeout: float = 120,
) -> subprocess.CompletedProcess[bytes]:
    """Every Git call disables hooks, signing, fsmonitor, and recursive work."""
    env = os.environ.copy()
    # An inherited caller index/worktree would direct Git at the wrong checkout.
    for key in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        env.pop(key, None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        result = subprocess.run(
            ["git", *_IDENTITY, "-C", str(cwd), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            env=env,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise WorkspaceError("Git is not installed or cannot be found on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorkspaceError(f"Git operation timed out in {cwd}.") from exc
    if check and result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise WorkspaceError(f"Git {args[0]} failed in {cwd}: {message[:3000]}")
    return result


def _text(cwd: Path, *args: str) -> str:
    return _git(cwd, *args).stdout.decode("utf-8", "replace").strip()


def _nul_names(data: bytes) -> list[str]:
    return [os.fsdecode(part) for part in data.split(b"\0") if part]


def _root(repo: Path) -> Path:
    repo = Path(repo).expanduser().resolve()
    if not repo.is_dir():
        raise WorkspaceError(f"Repository directory does not exist: {repo}")
    result = _git(repo, "rev-parse", "--show-toplevel", check=False)
    if result.returncode:
        raise WorkspaceError(f"Not a Git working-tree repository: {repo}")
    root = Path(os.fsdecode(result.stdout.rstrip(b"\n"))).resolve()
    if root != repo:
        raise WorkspaceError(f"Pass the repository root, {root}, instead of {repo}.")
    return root


def _clean(repo: Path) -> bool:
    return not _git(
        repo, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none"
    ).stdout


def inspect_repo(repo: Path) -> str:
    """Return the initial commit, refusing dirty or unborn repositories."""
    repo = _root(repo)
    head = _git(repo, "rev-parse", "--verify", "HEAD^{commit}", check=False)
    if head.returncode:
        raise WorkspaceError("The repository has no initial commit. Commit the project first.")
    if not _clean(repo):
        raise WorkspaceError(
            "The repository has tracked or untracked changes. Commit or stash them "
            "before starting a run; X-Orchestra will not reset your working tree."
        )
    return head.stdout.decode("ascii").strip()


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _common_directory(repo: Path) -> Path:
    common = Path(_text(repo, "rev-parse", "--git-common-dir"))
    return (repo / common).resolve() if not common.is_absolute() else common.resolve()


def _safe_scope(scope: str) -> None:
    if scope == ".":
        return
    if not isinstance(scope, str) or not scope or "\\" in scope or "\0" in scope:
        raise WorkspaceError(f"Invalid path scope: {scope!r}")
    body = scope[:-1] if scope.endswith("/") else scope
    if not body or body.startswith("/") or any(c in body for c in "*?[]:"):
        raise WorkspaceError(f"Scopes are literal relative paths, not globs: {scope!r}")
    if any(part in ("", ".", "..", ".git") for part in body.split("/")):
        raise WorkspaceError(f"Invalid path scope: {scope!r}")


def _credential_path(name: str) -> bool:
    """Conservative filename policy; this is not a general secret scanner."""
    basename = PurePosixPath(name).name.casefold()
    if basename in (".env.example", ".env.sample", ".env.template"):
        return False
    if basename == ".env" or basename.startswith(".env."):
        return True
    if basename in {
        "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials",
        "credentials.json", "service-account.json", "service_account.json",
        "secrets.json", "secrets.yaml", "secrets.yml", "kubeconfig",
        ".netrc", ".npmrc", ".pypirc", "auth.json",
    }:
        return True
    return basename.endswith((".pem", ".key", ".p12", ".pfx"))


def _validate_names(
    workspace: Path, names: Sequence[str], scopes: tuple[str, ...], allow_writes: bool
) -> None:
    for scope in scopes:
        _safe_scope(scope)
    if names and not allow_writes:
        raise WorkspaceError("Read-only task changed repository files: " + ", ".join(names[:12]))
    for name in names:
        parts = PurePosixPath(name).parts
        if name.startswith("/") or any(p in ("..", ".git", ".xorchestra", ".x-orchestra") for p in parts):
            raise WorkspaceError(f"Refusing reserved or escaping path: {name!r}")
        if _credential_path(name):
            raise WorkspaceError(f"Refusing a credential-sensitive path in the patch: {name}")
        permitted = any(
            scope == "." or name == scope or (scope.endswith("/") and name.startswith(scope))
            for scope in scopes
        )
        if not permitted:
            raise WorkspaceError(f"Task modified a file outside its declared paths: {name}")
        path = workspace / name
        try:
            resolved = path.resolve()
        except (RuntimeError, OSError) as exc:
            raise WorkspaceError(f"Unable to validate symlink path: {name}") from exc
        if not _inside(resolved, workspace):
            raise WorkspaceError(f"Path or symlink escapes the task worktree: {name}")
        if path.is_symlink() and os.path.isabs(os.readlink(path)):
            raise WorkspaceError(f"Absolute symlinks cannot be exported portably: {name}")


def _validate_index(workspace: Path, names: list[str]) -> None:
    wanted = set(names)
    for entry in _git(workspace, "ls-files", "--stage", "-z").stdout.split(b"\0"):
        if not entry:
            continue
        metadata, path_raw = entry.split(b"\t", 1)
        name = os.fsdecode(path_raw)
        if name not in wanted:
            continue
        mode, object_id, stage = metadata.split(b" ")
        if stage != b"0":
            raise WorkspaceError(f"Unresolved merge conflict in {name}.")
        if mode == b"160000":
            raise WorkspaceError(f"Submodule or nested-repository changes are not supported: {name}")
        if mode == b"120000":
            target = os.fsdecode(_git(workspace, "cat-file", "blob", object_id.decode("ascii")).stdout)
            if os.path.isabs(target):
                raise WorkspaceError(f"Absolute symlinks cannot be exported portably: {name}")
            try:
                destination = ((workspace / name).parent / target).resolve()
            except (RuntimeError, OSError) as exc:
                raise WorkspaceError(f"Unable to validate staged symlink: {name}") from exc
            if not _inside(destination, workspace):
                raise WorkspaceError(f"Staged symlink escapes the task worktree: {name}")


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    if temporary.is_symlink() or path.is_symlink():
        raise WorkspaceError(f"Refusing symlink artifact destination: {path}")
    with temporary.open("wb") as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


class WorkspaceManager:
    """Build task snapshots without modifying the caller's current checkout."""

    def __init__(self, repo: Path, run_dir: Path, base_commit: str):
        self.repo = _root(repo)
        self.run_dir = Path(run_dir).expanduser().resolve()
        if _inside(self.run_dir, self.repo):
            raise WorkspaceError("Run state/worktrees must be outside the source repository.")
        if not _COMMIT.fullmatch(base_commit):
            raise WorkspaceError("A full recorded base commit ID is required.")
        self.base_commit = _text(self.repo, "rev-parse", "--verify", base_commit + "^{commit}")
        self.common_dir = _common_directory(self.repo)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.worktrees = self.run_dir / "worktrees"
        self.worktrees.mkdir(exist_ok=True)

    def _assert_workspace(self, workspace: Workspace) -> Path:
        path = Path(workspace.path).resolve()
        if Path(workspace.path).absolute() != path:
            raise WorkspaceError("Task worktree path was replaced by a symlink.")
        if not _inside(path, self.worktrees) or path == self.worktrees:
            raise WorkspaceError(f"Task workspace is outside this run: {path}")
        if not (path / ".git").is_file() or (path / ".git").is_symlink():
            raise WorkspaceError(f"Task worktree metadata is missing or was replaced: {path}")
        if _common_directory(path) != self.common_dir:
            raise WorkspaceError("Task worktree now points at a different repository.")
        if _git(path, "symbolic-ref", "-q", "HEAD", check=False).returncode == 0:
            raise WorkspaceError("Task changed its detached worktree to a named branch.")
        if not _COMMIT.fullmatch(workspace.baseline):
            raise WorkspaceError("Invalid task baseline commit.")
        if _git(path, "merge-base", "--is-ancestor", workspace.baseline, "HEAD", check=False).returncode:
            raise WorkspaceError("Task rewrote history outside its dependency baseline.")
        return path

    def _apply(self, path: Path, patches: Sequence[Path]) -> None:
        seen: set[Path] = set()
        for given in patches:
            patch = Path(given).resolve()
            if patch in seen:
                continue
            seen.add(patch)
            if not patch.is_file():
                raise WorkspaceError(f"Dependency patch is missing: {patch}")
            if not patch.stat().st_size:
                continue
            result = _git(
                path, "apply", "--index", "--3way", "--whitespace=nowarn", "--", str(patch),
                check=False,
            )
            if result.returncode:
                detail = result.stderr.decode("utf-8", "replace").strip()
                raise WorkspaceError(
                    f"Patch conflict while applying {patch.name}; worktree preserved at {path}. "
                    + detail[:2500]
                )

    def _commit_index(self, path: Path, message: str) -> str:
        diff = _git(path, "diff", "--cached", "--quiet", "HEAD", "--", check=False)
        if diff.returncode not in (0, 1):
            raise WorkspaceError(f"Cannot inspect staged changes in {path}.")
        if diff.returncode == 1:
            _git(path, "commit", "--no-verify", "--no-gpg-sign", "-m", message)
        return _text(path, "rev-parse", "HEAD")

    def create_task(self, task_id: str, dependency_patches: list[Path]) -> Workspace:
        if not _TASK_ID.fullmatch(task_id):
            raise WorkspaceError(f"Invalid task workspace ID: {task_id!r}")
        path = self.worktrees / task_id
        if path.exists() or path.is_symlink():
            raise WorkspaceError(f"Worktree already exists; use a new attempt ID: {path}")
        _git(self.repo, "worktree", "add", "--detach", "--", str(path), self.base_commit)
        self._apply(path, dependency_patches)
        baseline = self._commit_index(path, f"X-Orchestra: materialize dependencies for {task_id}")
        return Workspace(path, baseline)

    def capture(
        self,
        workspace: Workspace,
        allowed_paths: tuple[str, ...],
        allow_writes: bool,
        artifact_dir: Path,
    ) -> Snapshot:
        path = self._assert_workspace(workspace)
        artifact_dir = Path(artifact_dir).resolve()
        if _inside(artifact_dir, path):
            raise WorkspaceError("Patch artifacts must be stored outside the task worktree.")
        tracked = _nul_names(_git(
            path, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
            workspace.baseline, "--",
        ).stdout)
        # The worktree can hide changes already committed or staged by restoring
        # their files without staging the restoration. Validate every Git view
        # before deciding there is nothing to capture.
        committed = _nul_names(_git(
            path, "diff", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
            workspace.baseline, "HEAD", "--",
        ).stdout)
        staged_names = _nul_names(_git(
            path, "diff", "--cached", "--no-ext-diff", "--no-textconv", "--no-renames", "--name-only", "-z",
            workspace.baseline, "--",
        ).stdout)
        untracked = _nul_names(_git(path, "ls-files", "--others", "--exclude-standard", "-z").stdout)
        names = sorted(set(tracked + committed + staged_names + untracked))
        _validate_names(path, names, allowed_paths, allow_writes)
        if names:
            _git(path, "add", "--all", "--", ".")
            staged = sorted(_nul_names(_git(
                path, "diff", "--cached", "--no-renames", "--name-only", "-z", workspace.baseline, "--"
            ).stdout))
            # Validate the actual immutable staged tree too, after any Git filters.
            _validate_names(path, staged, allowed_paths, allow_writes)
            _validate_index(path, staged)
            commit = self._commit_index(path, "X-Orchestra: capture worker result")
            if not _clean(path):
                raise WorkspaceError("Task worktree changed during capture; preserved for inspection.")
            names = staged
        else:
            commit = _text(path, "rev-parse", "HEAD")
        patch = _git(
            path, "diff", "--binary", "--full-index", "--no-ext-diff", "--no-textconv",
            "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", workspace.baseline, commit, "--",
        ).stdout
        if not patch:
            return Snapshot(None, commit, [])
        patch_path = artifact_dir / "change.patch"
        _atomic_write(patch_path, patch)
        return Snapshot(patch_path, commit, names)

    def integrate(self, patches: list[Path], branch: str) -> Workspace:
        if _git(self.repo, "check-ref-format", "--branch", branch, check=False).returncode:
            raise WorkspaceError(f"Invalid integration branch name: {branch!r}")
        path = self.run_dir / "integration"
        manifest_path = self.run_dir / "integration.json"
        inputs = []
        seen: set[Path] = set()
        for given in patches:
            patch = Path(given).resolve()
            if patch in seen:
                continue
            seen.add(patch)
            if not patch.is_file():
                raise WorkspaceError(f"Integration patch is missing: {patch}")
            inputs.append({"path": str(patch), "sha256": hashlib.sha256(patch.read_bytes()).hexdigest()})
        expected = {"version": 1, "base_commit": self.base_commit, "branch": branch, "patches": inputs}
        if path.exists() or path.is_symlink() or manifest_path.exists():
            if path.is_symlink() or not path.is_dir():
                raise WorkspaceError("Existing integration worktree is missing or was replaced.")
            try:
                existing = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise WorkspaceError(f"Existing integration is incomplete; inspect {path}.") from exc
            if any(existing.get(key) != value for key, value in expected.items()):
                raise WorkspaceError("Existing integration has different inputs; refusing to overwrite it.")
            if _common_directory(path) != self.common_dir:
                raise WorkspaceError("Existing integration points at a different repository.")
            head = _text(path, "rev-parse", "HEAD")
            current_branch = _text(path, "symbolic-ref", "--short", "HEAD")
            if head != existing.get("commit") or current_branch != branch or not _clean(path):
                raise WorkspaceError("Existing integration was changed; refusing to reset it.")
            return Workspace(path, head)
        _git(self.repo, "worktree", "add", "-b", branch, "--", str(path), self.base_commit)
        self._apply(path, [Path(item["path"]) for item in inputs])
        commit = self._commit_index(path, "X-Orchestra: integrate completed tasks")
        _atomic_write(
            manifest_path,
            (json.dumps({**expected, "commit": commit}, indent=2) + "\n").encode("utf-8"),
        )
        return Workspace(path, commit)
