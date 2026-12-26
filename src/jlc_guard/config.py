"""Project-local process profiles and audit policies."""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

from .models import DesignRules
from .parser import project_directory
from .rule_catalog import RULE_CATALOG


class ConfigError(ValueError):
    """Invalid or unreadable audit configuration."""


@dataclass(frozen=True)
class NetClass:
    patterns: tuple[str, ...]
    min_width_mil: float | None = None
    current_a: float | None = None
    temp_rise_c: float | None = None
    copper_oz: float | None = None

    def matches(self, net: str) -> bool:
        return any(fnmatchcase(net.casefold(), pattern.casefold()) for pattern in self.patterns)


@dataclass(frozen=True)
class DiffPair:
    positive: str
    negative: str
    max_skew_mil: float | None = None


@dataclass(frozen=True)
class Waiver:
    rule_id: str
    target: str = "*"
    reason: str = ""

    def matches(self, rule_id: str, target: str) -> bool:
        if self.rule_id not in (rule_id, "*"):
            return False
        pattern = self.target.casefold()
        target = target.casefold()
        return target == pattern or fnmatchcase(target, pattern)


@dataclass
class GuardConfig:
    profile: str = "standard"
    config_path: str | None = None
    design_rules: DesignRules = field(default_factory=DesignRules)
    copper_oz: float = 1.0
    temp_rise_c: float = 10.0
    max_diff_pair_skew_mil: float = 50.0
    max_crystal_cap_distance_mm: float = 8.0
    max_crystal_ic_distance_mm: float = 15.0
    net_classes: dict[str, NetClass] = field(default_factory=dict)
    net_currents: dict[str, float] = field(default_factory=dict)
    diff_pairs: list[DiffPair] = field(default_factory=list)
    waivers: list[Waiver] = field(default_factory=list)


PROFILES = {
    "standard": DesignRules(),
    "high_precision": DesignRules(
        min_track_width_mil=3.5, min_power_track_width_mil=10.0, min_clearance_mil=3.5,
        min_via_drill_mil=7.87, min_via_diameter_mil=15.75, min_annular_ring_mil=3.94,
    ),
}
_DESIGN_KEYS = {key for key in DesignRules().to_dict() if key.startswith("min_")}
_SIGNAL_KEYS = {"copper_oz", "temp_rise_c", "max_diff_pair_skew_mil",
                "max_crystal_cap_distance_mm", "max_crystal_ic_distance_mm"}
_SECTIONS = ("design_rules", "rules", "ipc2221", "sipi")


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError as exc:
            raise ConfigError("Python 3.10 读取 TOML 配置需要安装 tomli，或使用 Python 3.11+。") from exc
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"无法读取配置 {path}: {exc}") from exc


def _number(key: str, value: Any) -> float:
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        raise ConfigError(f"{key} 必须是有限的非负数。")
    if key in {"copper_oz", "temp_rise_c"} and not value:
        raise ConfigError(f"{key} 必须大于 0。")
    return float(value)


def _text(row: dict[str, Any], key: str, default: str | None = None) -> str:
    value = row.get(key, default)
    if not isinstance(value, str) or (not value.strip() and key != "reason"):
        raise ConfigError(f"{key} 必须是非空字符串。")
    return value.strip()


def _table(value: Any, name: str, keys: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} 必须是 TOML 表。")
    if keys is not None and (unknown := value.keys() - keys):
        raise ConfigError(f"{name} 未知配置项: {', '.join(sorted(unknown))}")
    return value


def _rows(data: dict[str, Any], name: str, keys: set[str]) -> list[dict[str, Any]]:
    rows = data.get(name, [])
    if not isinstance(rows, list):
        raise ConfigError(f"请使用 [[{name}]] 定义表数组。")
    return [_table(row, name, keys) for row in rows]


def load_config(
    project_path: str | Path = ".",
    config_path: str | Path | None = None,
    profile: str | None = None,
    design_rules: DesignRules | None = None,
) -> GuardConfig:
    """Resolve project defaults, selected profile, then individual TOML overrides."""
    project = Path(project_path)
    directory = project_directory(project) if project.is_file() else project
    path = Path(config_path) if config_path is not None else directory / "jlc-guard.toml"
    configured = config_path is not None or path.is_file()
    data = _read_toml(path) if configured else {}
    selected = profile if profile is not None else data.get("profile", "standard")
    if not isinstance(selected, str) or selected not in PROFILES:
        raise ConfigError(f"未知工艺档位 {selected}，可选：{', '.join(PROFILES)}。")

    rules = replace(design_rules or DesignRules())
    if profile is not None or "profile" in data:
        rules = replace(rules, **{key: getattr(PROFILES[selected], key) for key in _DESIGN_KEYS})
    config = GuardConfig(selected, str(path.resolve()) if configured else None, rules)
    numeric = _DESIGN_KEYS | _SIGNAL_KEYS
    _table(data, path.name, numeric | set(_SECTIONS) | {"profile", "net_classes", "net_currents", "diff_pairs", "waivers"})
    options = {key: data[key] for key in data.keys() & numeric}
    for section in _SECTIONS:
        options.update(_table(data.get(section, {}), section, numeric))
    for key, value in options.items():
        setattr(rules if key in _DESIGN_KEYS else config, key, _number(key, value))

    for name, entry in _table(data.get("net_classes", {}), "net_classes").items():
        row = _table(entry, name, {"patterns", "min_width_mil", "current_a", "temp_rise_c", "copper_oz"})
        patterns = row.get("patterns")
        if not isinstance(patterns, list) or not patterns or not all(isinstance(item, str) and item for item in patterns):
            raise ConfigError(f"net_classes.{name}.patterns 必须是非空字符串数组。")
        values = {key: _number(key, value) for key, value in row.items() if key != "patterns"}
        config.net_classes[name] = NetClass(tuple(patterns), **values)
    for net, current in _table(data.get("net_currents", {}), "net_currents").items():
        config.net_currents[net.casefold()] = _number("current_a", current)
    for row in _rows(data, "diff_pairs", {"positive", "negative", "max_skew_mil"}):
        skew = _number("max_skew_mil", row["max_skew_mil"]) if "max_skew_mil" in row else None
        config.diff_pairs.append(DiffPair(_text(row, "positive"), _text(row, "negative"), skew))
    for row in _rows(data, "waivers", {"rule_id", "target", "reason"}):
        rule_id = _text(row, "rule_id").upper()
        if rule_id != "*" and rule_id not in RULE_CATALOG:
            raise ConfigError(f"waivers.rule_id 未知规则编号: {rule_id}")
        config.waivers.append(Waiver(rule_id, _text(row, "target", "*"), _text(row, "reason", "")))
    return config
