"""M1 - configuration loader. Stdlib only."""
from __future__ import annotations

import pathlib
import tomllib
from dataclasses import dataclass, field, fields
from typing import Any

ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_PATH: pathlib.Path = ROOT / "config" / "tracker.toml"


@dataclass(frozen=True)
class ServerCfg:
    host: str = "127.0.0.1"
    port: int = 47821


@dataclass(frozen=True)
class PathsCfg:
    claude_home: str = "~/.claude"
    db: str = "data/tracker.db"
    log: str = "data/tracker.log"
    theme: str = "../seasonal-theme"  # shared colour theme; optional


@dataclass(frozen=True)
class ScanCfg:
    registry_interval_s: float = 1.5
    transcript_interval_s: float = 2.0


@dataclass(frozen=True)
class StatusCfg:
    recent_minutes: float = 10
    stall_minutes: float = 6
    tool_stall_minutes: float = 30


@dataclass(frozen=True)
class ContextCfg:
    default_window: int = 200000
    compact_advise_pct: float = 70
    critical_pct: float = 85
    notice_pct: float = 50
    snapshot_prompt_pcts: tuple = (30, 60, 90)
    windows: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RetentionCfg:
    history_days: int = 60
    status_history_days: int = 14
    snapshot_days: int = 0
    backups_keep: int = 7


@dataclass(frozen=True)
class LaunchCfg:
    terminal: str = "ptyxis"
    new_window_args: tuple = ("--new-window", "-d", "{cwd}", "--")
    claude_cmd: str = "claude"


@dataclass(frozen=True)
class FocusCfg:
    dbus_dest: str = "org.gnome.Shell"
    dbus_path: str = "/org/gnome/Shell/Extensions/SessionTrackerFocus"
    title_match: tuple = ("user_name", "custom_title", "ai_title", "registry_name")


@dataclass(frozen=True)
class SnapshotsCfg:
    prompt_flag_file: str = "config/snapshot-prompts.enabled"
    auto_away_summary: bool = True


@dataclass(frozen=True)
class Config:
    server: ServerCfg = field(default_factory=ServerCfg)
    paths: PathsCfg = field(default_factory=PathsCfg)
    scan: ScanCfg = field(default_factory=ScanCfg)
    status: StatusCfg = field(default_factory=StatusCfg)
    context: ContextCfg = field(default_factory=ContextCfg)
    retention: RetentionCfg = field(default_factory=RetentionCfg)
    launch: LaunchCfg = field(default_factory=LaunchCfg)
    focus: FocusCfg = field(default_factory=FocusCfg)
    snapshots: SnapshotsCfg = field(default_factory=SnapshotsCfg)

    # Resolved absolute paths
    @property
    def claude_home_path(self) -> pathlib.Path:
        return _resolve(self.paths.claude_home)

    @property
    def db_path(self) -> pathlib.Path:
        return _resolve(self.paths.db)

    @property
    def log_path(self) -> pathlib.Path:
        return _resolve(self.paths.log)

    @property
    def theme_path(self) -> pathlib.Path:
        p = _resolve(self.paths.theme)
        if (p / "palette.json").is_file():
            return p
        return _resolve("vendor/seasonal-theme")  # bundled submodule

    @property
    def prompt_flag_path(self) -> pathlib.Path:
        return _resolve(self.snapshots.prompt_flag_file)

    def window_for(self, model: str | None) -> int:
        """Context window for a model id (config table, [1m] suffix, default)."""
        if model:
            if model in self.context.windows:
                return int(self.context.windows[model])
            if "[1m]" in model:
                return 1000000
        return self.context.default_window


def _resolve(p: str) -> pathlib.Path:
    path = pathlib.Path(p).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    return path


def _check(section: str, key: str, default: Any, value: Any) -> Any:
    where = f"{section}.{key}"
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, (int, float)):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        if ok and isinstance(default, int) and not isinstance(default, bool) \
                and isinstance(value, float) and not value.is_integer():
            ok = False
        if ok and isinstance(default, int):
            value = int(value)
    elif isinstance(default, str):
        ok = isinstance(value, str)
    elif isinstance(default, tuple):
        ok = isinstance(value, list) and all(
            isinstance(v, type(default[0])) or
            (isinstance(default[0], (int, float)) and isinstance(v, (int, float))
             and not isinstance(v, bool)) for v in value)
        if ok:
            value = tuple(value)
    else:
        ok = True
    if not ok:
        raise ValueError(
            f"config: invalid value for {where}: {value!r} "
            f"(expected {type(default).__name__})")
    return value


def _build(cls, section: str, data: Any):
    if not isinstance(data, dict):
        raise ValueError(f"config: [{section}] must be a table")
    known = {f.name: f for f in fields(cls)}
    kwargs = {}
    defaults = cls()
    for key, value in data.items():
        if key not in known:
            if key == "windows" and cls is ContextCfg:
                pass
            else:
                raise ValueError(f"config: unknown key {section}.{key}")
        if key == "windows" and cls is ContextCfg:
            if not isinstance(value, dict):
                raise ValueError("config: context.windows must be a table")
            for mk, mv in value.items():
                if isinstance(mv, bool) or not isinstance(mv, int) or mv <= 0:
                    raise ValueError(
                        f"config: invalid value for context.windows.{mk}: {mv!r}")
            kwargs[key] = dict(value)
            continue
        kwargs[key] = _check(section, key, getattr(defaults, key), value)
    return cls(**kwargs)


def load_config(path: str | None = None) -> Config:
    """Load config TOML; missing file or keys fall back to defaults."""
    p = pathlib.Path(path).expanduser() if path else DEFAULT_PATH
    if not p.is_absolute():
        p = pathlib.Path.cwd() / p
    if not p.exists():
        return Config()
    try:
        with open(p, "rb") as fh:
            raw = tomllib.load(fh)
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"config: cannot parse {p}: {e}") from e
    sections = {f.name: f for f in fields(Config)}
    kwargs = {}
    for name, value in raw.items():
        if name not in sections:
            raise ValueError(f"config: unknown section [{name}]")
        cls = type(getattr(Config(), name))
        kwargs[name] = _build(cls, name, value)
    return Config(**kwargs)
