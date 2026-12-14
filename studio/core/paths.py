"""Canonical repository, profile, and workspace paths for EDOPro Custom Studio."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
STUDIO_ROOT = Path(__file__).resolve().parent.parent
ROES_ROOT = REPO_ROOT / "roes"
DEFAULT_PROFILE = ROES_ROOT / "local" / "edopro-dev"

STUDIO_STATE_REL = Path("config") / "edopro_studio.json"
LEGACY_ROES_STATE_REL = Path("config") / "roes_packs.json"
USER_CONFIGS_REL = Path("config") / "user_configs.json"
USER_CONFIGS_BACKUP_REL = Path("config") / ".edopro_studio_user_configs.backup.json"

PACKS_DIR_REL = Path("repositories") / "packs"
MATCH_TEMP_REL = Path("cache") / "match_temp"
REPLAY_TEMP_REL = Path("cache") / "replay_temp"
LOCAL_WORKSPACE_REL = Path("studio_workspace")

_TCC_PROTECTED_FOLDERS = ("Desktop", "Documents", "Downloads")


def ensure_safe_profile(target: str | Path) -> Path:
    """Resolve a profile path and raise PermissionError if inside macOS TCC folders."""
    resolved = Path(target).expanduser().resolve()
    home = Path.home().resolve()
    for folder in _TCC_PROTECTED_FOLDERS:
        protected_dir = home / folder
        if resolved == protected_dir or protected_dir in resolved.parents:
            raise PermissionError(
                f"Refusing to access macOS TCC-protected directory: {resolved}"
            )
    return resolved
