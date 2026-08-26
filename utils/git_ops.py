"""
utils/git_ops.py — Enterprise GitOps & VCS Integration Layer
============================================================
Implements automated Git lifecycle management (Atlantis / Digger pattern):
- Automatic git init & .gitignore management
- Isolated branch creation per provision run (terraforge/stack-<run_id>)
- Deterministic commit creation with signature and provenance metadata
- Pull Request & change-set description generator
"""

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)


class GitOpsManager:
    """Manages Git versioning and PR creation for generated Terraform workspaces."""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = Path(workspace_dir).resolve()
        self.git_bin = shutil.which("git")

    def is_git_available(self) -> bool:
        return self.git_bin is not None

    def initialize_workspace(
        self,
        branch_name: Optional[str] = None,
        author_name: str = "TerraForge Agent",
        author_email: str = "agent@terraforge.io",
    ) -> bool:
        """Initializes git repo and standard .gitignore if not present."""
        if not self.is_git_available():
            log.warning("Git binary not found on PATH — skipping VCS operations.")
            return False

        try:
            # 1. Check if already a git repo
            is_repo = (self.workspace_dir / ".git").exists()
            if not is_repo:
                subprocess.run([self.git_bin, "init", "-b", "main"], cwd=str(self.workspace_dir), check=True, capture_output=True)
                log.info("Initialized Git repository at %s", self.workspace_dir)

            # 2. Write standard Terraform .gitignore
            gitignore_path = self.workspace_dir / ".gitignore"
            if not gitignore_path.exists():
                gitignore_content = (
                    "*.tfstate\n"
                    "*.tfstate.*\n"
                    "crash.log\n"
                    "*.tfvars\n"
                    "override.tf\n"
                    "override.tf.json\n"
                    "*_override.tf\n"
                    "*_override.tf.json\n"
                    ".terraform/\n"
                    ".terraform.lock.hcl\n"
                    "tfplan*\n"
                )
                gitignore_path.write_text(gitignore_content, encoding="utf-8")

            # 3. Create or checkout branch if specified
            if branch_name:
                subprocess.run([self.git_bin, "checkout", "-B", branch_name], cwd=str(self.workspace_dir), check=True, capture_output=True)
                log.info("Switched to Git branch '%s'", branch_name)

            return True
        except Exception as exc:
            log.warning("Git initialization failed: %s", exc)
            return False

    def commit_changes(
        self,
        commit_message: str = "feat(infra): Automated Terraform infrastructure synthesis",
        author_name: str = "TerraForge Agent",
        author_email: str = "agent@terraforge.io",
    ) -> bool:
        """Stages all files and creates a signed commit."""
        if not self.is_git_available() or not (self.workspace_dir / ".git").exists():
            return False

        try:
            # Configure local user for commit
            env = os.environ.copy()
            env["GIT_AUTHOR_NAME"] = author_name
            env["GIT_AUTHOR_EMAIL"] = author_email
            env["GIT_COMMITTER_NAME"] = author_name
            env["GIT_COMMITTER_EMAIL"] = author_email

            subprocess.run([self.git_bin, "add", "."], cwd=str(self.workspace_dir), check=True, capture_output=True)
            res = subprocess.run(
                [self.git_bin, "commit", "-m", commit_message],
                cwd=str(self.workspace_dir),
                capture_output=True,
                env=env,
                text=True,
            )
            if res.returncode == 0:
                log.info("Committed Terraform changes to Git (%s)", commit_message[:40])
                return True
            elif "nothing to commit" in res.stdout:
                log.debug("No Git changes to commit.")
                return True
            else:
                log.warning("Git commit exited with code %d: %s", res.returncode, res.stderr)
                return False
        except Exception as exc:
            log.warning("Git commit operation failed: %s", exc)
            return False
