"""Git Worktree physical isolation sandbox and automated verification gate."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from token_juicer.rpc_utils import run_subprocess


@dataclass
class WorktreeContext:
    repo_path: Path
    worktree_path: Path
    branch_name: str


@dataclass
class GateResult:
    passed: bool
    exit_code: int
    output: str


@dataclass
class HarvestResult:
    merged: bool
    message: str
    manual_command: Optional[str] = None


def _run_git(cwd: Path, args: list[str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    return run_subprocess(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


class WorktreeSandbox:
    """Manages isolated Git worktrees under `<repo>/.juicer/worktrees/`."""

    @staticmethod
    def ensure_exclude(repo_path: Path) -> None:
        proc = _run_git(repo_path, ["rev-parse", "--git-common-dir"])
        if proc.returncode != 0:
            return
        git_dir = Path(proc.stdout.strip())
        if not git_dir.is_absolute():
            git_dir = (repo_path / git_dir).resolve()
        exclude_file = git_dir / "info" / "exclude"
        exclude_file.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_file.read_text(encoding="utf-8") if exclude_file.exists() else ""
        if ".juicer/" not in existing.splitlines():
            sep = "" if (not existing or existing.endswith("\n")) else "\n"
            exclude_file.write_text(f"{existing}{sep}.juicer/\n", encoding="utf-8")

    @classmethod
    def create(cls, repo_path: Path, task_id: str) -> WorktreeContext:
        repo = repo_path.expanduser().resolve()
        check = _run_git(repo, ["rev-parse", "--is-inside-work-tree"])
        if check.returncode != 0:
            raise ValueError(f"Not a valid git repository: {repo}")

        cls.ensure_exclude(repo)
        wt_root = repo / ".juicer" / "worktrees"
        wt_root.mkdir(parents=True, exist_ok=True)
        branch = f"juice/{task_id}"
        wt_path = wt_root / f"juice-{task_id}"

        if wt_path.exists():
            _run_git(repo, ["worktree", "remove", "--force", str(wt_path)])

        proc = _run_git(repo, ["worktree", "add", "-b", branch, str(wt_path), "HEAD"])
        if proc.returncode != 0:
            raise RuntimeError(f"Failed to create git worktree: {proc.stderr.strip()}")

        return WorktreeContext(repo_path=repo, worktree_path=wt_path, branch_name=branch)

    @staticmethod
    def run_verification_gate(
        worktree_path: Path, test_cmd: str, timeout: int = 300
    ) -> GateResult:
        try:
            proc = run_subprocess(
                test_cmd,
                shell=True,
                cwd=str(worktree_path),
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            combined = (proc.stdout + "\n" + proc.stderr).strip()
            return GateResult(
                passed=(proc.returncode == 0),
                exit_code=proc.returncode,
                output=combined[-4000:],
            )
        except subprocess.TimeoutExpired:
            return GateResult(
                passed=False,
                exit_code=124,
                output=f"Verification gate timed out after {timeout}s",
            )

    @staticmethod
    def extract_diff(worktree_path: Path) -> tuple[str, str]:
        """Return (short_status_summary, full_diff_preview) including untracked files."""
        status = _run_git(worktree_path, ["status", "--short"])
        # Stage all changes inside the isolated worktree so `git diff --cached` shows new files too
        _run_git(worktree_path, ["add", "-A"])
        stat = _run_git(worktree_path, ["diff", "--cached", "--stat"])
        diff = _run_git(worktree_path, ["diff", "--cached"])
        summary = (stat.stdout.strip() or status.stdout.strip() or "No file changes").strip()
        return summary[:2000], diff.stdout[:12000]

    @classmethod
    def commit_worktree(cls, worktree_path: Path, message: str) -> bool:
        _run_git(worktree_path, ["add", "-A"])
        st = _run_git(worktree_path, ["status", "--porcelain"])
        if not st.stdout.strip():
            return False
        proc = _run_git(
            worktree_path,
            [
                "-c",
                "user.name=TokenJuicer",
                "-c",
                "user.email=juicer@localhost",
                "commit",
                "-m",
                message,
            ],
        )
        return proc.returncode == 0

    @classmethod
    def harvest(
        cls, repo_path: Path, branch_name: str, worktree_path: Path, title: str = ""
    ) -> HarvestResult:
        repo = repo_path.expanduser().resolve()
        wt = worktree_path.expanduser().resolve()

        if wt.exists():
            cls.commit_worktree(wt, f"juice: {title or branch_name}")

        # Safety check: never merge into a dirty main working tree!
        main_status = _run_git(repo, ["status", "--porcelain"])
        if main_status.stdout.strip():
            cmd = f"git -C {repo} merge --no-ff {branch_name}"
            return HarvestResult(
                merged=False,
                message=(
                    f"主工作区存在未提交改动，为保护你的现场已拒绝自动合并。"
                    f"产物已安全保存在分支 `{branch_name}`，可手动执行合并。"
                ),
                manual_command=cmd,
            )

        merge = _run_git(repo, ["merge", "--no-ff", branch_name, "-m", f"Harvest {branch_name}"])
        if merge.returncode != 0:
            _run_git(repo, ["merge", "--abort"])
            cmd = f"git -C {repo} cherry-pick {branch_name}"
            return HarvestResult(
                merged=False,
                message=f"自动合并存在冲突，已回滚合并。分支 `{branch_name}` 已保留。",
                manual_command=cmd,
            )

        cls.discard(repo, branch_name, wt)
        return HarvestResult(
            merged=True,
            message=f"已安全合并分支 `{branch_name}` 并清理隔离工作树。",
        )

    @staticmethod
    def discard(repo_path: Path, branch_name: str, worktree_path: Path) -> None:
        repo = repo_path.expanduser().resolve()
        wt = worktree_path.expanduser().resolve()
        if wt.exists():
            _run_git(repo, ["worktree", "remove", "--force", str(wt)])
        _run_git(repo, ["worktree", "prune"])
        _run_git(repo, ["branch", "-D", branch_name])
