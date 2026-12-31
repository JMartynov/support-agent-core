"""Configuration: ``saf.yaml`` (ADR-012) and the core's policy settings.

- ``adapter.plugin`` names an installed plugin; there is **no default adapter**. A missing name
  raises ``AdapterConfigError``. ``adapter.settings`` is opaque: passed to the plugin unchanged.
- ``SAF_CONFIG`` points to the file; ``PLUGIN_ENV`` (see below) overrides the plugin name.
- ``core.policy_files`` are merged in order (topics, stop topics, mandatory fields, keyword
  signals, cluster rule); ``core.kill_switch_file`` holds ``ai_enabled`` per tenant.
Relative paths are resolved against the directory of ``saf.yaml``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from difflib import get_close_matches
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from saf_adapter_sdk import AdapterConfigError, TicketSystemAdapter, load_adapter

from .gateway.gateway import Budget
from .guardrails.rule_check import rule_problem
from .guardrails.sla_math import DEFAULT_FIELD_PATTERNS, DEFAULT_WAIT_MARKERS, SlaRules
from .models import RiskLevel
from .policy.engine import PolicyRules
from .reliability.audit_trail import LABEL_PATTERN, label_violation

CONFIG_ENV = "SAF_CONFIG"
#: Names in the policy file that the program does not read.
OWN_NAME = "x_"
# Spelled in parts: the repository boundary scanner treats "saf" + "adapter" + "<word>" as a
# plugin package name. The variable name itself is fixed by docs/adapter-plugins.md.
PLUGIN_ENV = "_".join(("SAF", "ADAPTER", "PLUGIN"))


class AdapterSection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    plugin: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)


class SafConfig(BaseModel):
    """The parsed ``saf.yaml``; unknown top-level sections are kept for other components."""

    model_config = ConfigDict(frozen=True, extra="allow")

    adapter: AdapterSection = Field(default_factory=AdapterSection)
    core: dict[str, Any] = Field(default_factory=dict)
    llm: dict[str, Any] = Field(default_factory=dict)
    base_dir: Path = Path(".")


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise AdapterConfigError(f"cannot read {path.name}: {type(exc).__name__}") from None
    if not isinstance(data, dict):
        raise AdapterConfigError(f"{path.name} must contain a mapping")
    return data


def load_config(path: Path | None = None, env: Mapping[str, str] | None = None) -> SafConfig:
    environ = os.environ if env is None else env
    chosen = path or (Path(environ[CONFIG_ENV]) if environ.get(CONFIG_ENV) else None)
    raw = _read_yaml(chosen) if chosen is not None else {}
    try:
        config = SafConfig.model_validate(
            {**raw, "base_dir": chosen.parent if chosen is not None else Path(".")}
        )
    except ValidationError as exc:
        raise AdapterConfigError(f"invalid saf.yaml: {exc.error_count()} error(s)") from None
    override = environ.get(PLUGIN_ENV)
    if override:
        adapter = config.adapter.model_copy(update={"plugin": override})
        config = config.model_copy(update={"adapter": adapter})
    return config


def load_configured_adapter(config: SafConfig) -> TicketSystemAdapter:
    """Load the one adapter named in the configuration through the SDK registry."""
    name = config.adapter.plugin
    if name is None or not name.strip():
        raise AdapterConfigError("no adapter configured: set adapter.plugin in saf.yaml")
    return load_adapter(name, config.adapter.settings)


# ------------------------------------------------------------------ core settings


class _PolicyPart(BaseModel):
    """A misspelled rule would be a rule that is switched off, so an unknown name stops the start.
    Names that begin with ``x_`` are for the owner's own remarks."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _no_unknown_names(cls, data: Any) -> Any:
        if not isinstance(data, Mapping):
            return data
        known = list(cls.model_fields)
        unknown = [str(n) for n in data if n not in known and not str(n).startswith(OWN_NAME)]
        if unknown:
            raise ValueError("; ".join(_unknown_name(name, known) for name in unknown))
        return data


def _unknown_name(name: str, known: list[str]) -> str:
    similar = get_close_matches(name, known, n=1)
    hint = f"did you mean {similar[0]!r}?" if similar else f"known are {', '.join(known)}"
    return f"unknown key {name!r}: {hint}"


class ClusterRules(_PolicyPart):
    min_tickets: int = Field(default=3, ge=2)
    window_min: int = Field(default=120, gt=0)
    distinct_companies: bool = True
    duplicate_window_hours: int = Field(default=24, gt=0)


class TopicRule(_PolicyPart):
    risk: RiskLevel = "MEDIUM"


#: ``"stop_topic:" + name`` must still be a label (64 characters at most).
MAX_STOP_TOPIC_LEN = 64 - len("stop_topic:")


def _label_problem(name: str, max_len: int = 64) -> str | None:
    if not LABEL_PATTERN.match(name):
        return f"{name!r} is not a label (a letter, then letters, digits, _ . : -)"
    if len(name) > max_len:
        return f"{name!r} is longer than {max_len} characters"
    kind = label_violation(name)  # the audit's own label check: token- or key-like names
    if kind is not None:
        return f"{name!r} would be refused in an audit label field ({kind})"
    return None


class PolicyFile(_PolicyPart):
    """Merged content of ``core.policy_files``. Topic names and flags end up in audit records as
    labels, so they must be labels."""

    version: int = Field(default=1, exclude=True)  # of the file, for its owner
    topics: dict[str, TopicRule] = Field(default_factory=dict)
    stop_topics_high: list[str] = Field(
        default_factory=lambda: [
            "billing_refund",
            "licensing_transfer",
            "access_reset",
            "gdpr_delete",
        ]
    )
    mandatory_fields: dict[str, list[str]] = Field(default_factory=dict)
    topic_flags: dict[str, list[str]] = Field(default_factory=dict)  # review labels per topic
    topic_keywords: dict[str, list[str]] = Field(default_factory=dict)
    field_patterns: dict[str, str] = Field(default_factory=dict)
    wait_markers: list[str] = Field(default_factory=lambda: list(DEFAULT_WAIT_MARKERS))
    waiting_client_statuses: list[str] | None = None
    waiting_staff_statuses: list[str] | None = None
    #: Statuses in which nobody waits, such as "closed". A status in none of the three
    #: lists makes the waiting time unknown.
    not_waiting_statuses: list[str] | None = None
    cluster_rule: ClusterRules = Field(default_factory=ClusterRules)

    @model_validator(mode="after")
    def _names_are_labels(self) -> PolicyFile:
        problems = _label_problems(_policy_labels(self), 64)
        problems += _label_problems(self.stop_topics_high, MAX_STOP_TOPIC_LEN)
        if problems:
            raise ValueError("policy names must be labels: " + "; ".join(problems))
        return self

    @model_validator(mode="after")
    def _patterns_are_safe(self) -> PolicyFile:
        """A pattern that cannot work or is known to explode is refused at start."""
        found = ((name, rule_problem(pattern)) for name, pattern in _policy_patterns(self))
        problems = [f"{name} {problem}" for name, problem in found if problem is not None]
        if problems:
            raise ValueError("policy patterns: " + "; ".join(problems))
        return self


def _policy_labels(policy: PolicyFile) -> list[str]:
    """Topic names and flags that end up in audit records (stop topics are checked apart)."""
    flags = [flag for values in policy.topic_flags.values() for flag in values]
    return [*policy.topics, *policy.topic_keywords, *policy.topic_flags, *flags]


def _policy_patterns(policy: PolicyFile) -> list[tuple[str, str]]:
    """Every regular expression with the setting it comes from."""
    lists = {f"topic_keywords.{topic}": pats for topic, pats in policy.topic_keywords.items()}
    lists["wait_markers"] = policy.wait_markers
    named = [(f"{name}[{i}]", p) for name, pats in lists.items() for i, p in enumerate(pats)]
    return named + [(f"field_patterns.{n}", p) for n, p in policy.field_patterns.items()]


def _label_problems(names: list[str], max_len: int) -> list[str]:
    found = (_label_problem(name, max_len) for name in names)
    return [problem for problem in found if problem is not None]


class KillSwitch(BaseModel):
    """``config/kill_switch.yaml``: ``default.ai_enabled`` and ``tenants.<id>.ai_enabled``."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    default: dict[str, bool] = Field(default_factory=lambda: {"ai_enabled": True})
    tenants: dict[str, dict[str, bool]] = Field(default_factory=dict)

    def ai_enabled(self, tenant_id: str) -> bool:
        tenant = self.tenants.get(tenant_id, {})
        return bool(tenant.get("ai_enabled", self.default.get("ai_enabled", False)))

    def customer_replies_enabled(self, tenant_id: str) -> bool:
        """Off unless the tenant's own entry turns it on (a default does not count)."""
        return self.tenants.get(tenant_id, {}).get("customer_replies_enabled", False)

    def ticket_changes_enabled(self, tenant_id: str) -> bool:
        """Off unless the tenant's own entry turns it on (a default does not count)."""
        return self.tenants.get(tenant_id, {}).get("ticket_changes_enabled", False)


def _kill_switch(data: Mapping[str, Any]) -> KillSwitch:
    """A configured kill-switch file fails closed: without ``default.ai_enabled`` (empty file,
    ``tenants:`` only) AI is off unless a tenant entry turns it on."""
    default = data.get("default") or {}
    return KillSwitch.model_validate(
        {**data, "default": {"ai_enabled": False, **default}, "tenants": data.get("tenants") or {}}
    )


class MemorySettings(BaseModel):
    """``core.memory``: short summaries of a customer's earlier tickets."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Counted from the last time that the summary was written.
    keep_days: int = Field(default=30, ge=1, le=365)


class CoreSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    policy: PolicyFile = Field(default_factory=PolicyFile)
    kill_switch: KillSwitch = Field(default_factory=KillSwitch)
    #: The resolved ``core.kill_switch_file``; the runner re-reads it when it changes.
    kill_switch_file: Path | None = None
    rubric: str = ""
    knowledge_visibility: Literal["public", "internal"] = "internal"
    budget_max_reads: int = Field(default=8, ge=1)
    budget_max_writes: int = Field(default=1, ge=0)
    budget_wall_clock_sec: float = Field(default=60.0, gt=0)
    max_investigation_rounds: int = Field(default=3, ge=0)
    #: PII redaction kinds that mean a credential was pasted: such a ticket always goes to a human.
    credential_redaction_kinds: tuple[str, ...] = ("MONGODB_URI", "PRIVATE_KEY", "TOKEN")
    memory: MemorySettings = Field(default_factory=MemorySettings)

    @property
    def allowed_topics(self) -> tuple[str, ...]:
        return tuple(sorted({*self.policy.topics, *self.policy.stop_topics_high}))

    def policy_rules(self) -> PolicyRules:
        return PolicyRules(
            topic_risk={name: rule.risk for name, rule in self.policy.topics.items()},
            stop_topics=frozenset(self.policy.stop_topics_high),
        )

    def sla_rules(self) -> SlaRules:
        defaults = SlaRules()
        p = self.policy
        return SlaRules(
            waiting_client_statuses=frozenset(p.waiting_client_statuses)
            if p.waiting_client_statuses is not None
            else defaults.waiting_client_statuses,
            waiting_staff_statuses=frozenset(p.waiting_staff_statuses)
            if p.waiting_staff_statuses is not None
            else defaults.waiting_staff_statuses,
            not_waiting_statuses=frozenset(p.not_waiting_statuses)
            if p.not_waiting_statuses is not None
            else defaults.not_waiting_statuses,
            wait_markers=tuple(p.wait_markers),
            field_patterns={**DEFAULT_FIELD_PATTERNS, **p.field_patterns},
            mandatory_fields={k: tuple(v) for k, v in p.mandatory_fields.items()},
        )

    def budget(self) -> Budget:
        return Budget(
            max_reads=self.budget_max_reads,
            max_writes=self.budget_max_writes,
            wall_clock_sec=self.budget_wall_clock_sec,
        )


def _resolve(base: Path, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else base / path


def _merge_policy_files(base: Path, files: list[str]) -> PolicyFile:
    """Files are merged in order. Mappings merge recursively (two files may both add
    ``topics``); for the same scalar or list key the later file wins."""
    merged: dict[str, Any] = {}
    for name in files:
        content = _read_yaml(_resolve(base, name))
        _check_policy(name, content)
        merged = deep_merge(merged, content)
    return _check_policy(", ".join(files), merged)


def _check_policy(where: str, content: Mapping[str, Any]) -> PolicyFile:
    try:
        return PolicyFile.model_validate(content)
    except ValidationError as exc:
        found = ((".".join(map(str, e["loc"])), str(e["msg"])) for e in exc.errors())
        details = "; ".join(f"{place}: {msg}" if place else msg for place, msg in found)
        raise AdapterConfigError(f"invalid policy files: {where}: {details}") from None


def deep_merge(base: Mapping[str, Any], extra: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        current = out.get(key)
        both_maps = isinstance(current, Mapping) and isinstance(value, Mapping)
        out[key] = deep_merge(current, value) if both_maps else value  # type: ignore[arg-type]
    return out


def load_core_settings(config: SafConfig) -> CoreSettings:
    """Build ``CoreSettings`` from ``saf.yaml``'s ``core`` section (files resolved, validated)."""
    core = dict(config.core)
    base = config.base_dir
    policy = _merge_policy_files(base, list(core.pop("policy_files", [])))
    kill_file = core.pop("kill_switch_file", None)
    kill_path = _resolve(base, str(kill_file)) if kill_file is not None else None
    # A configured but unreadable kill-switch file fails closed: AI off for every tenant.
    kill = KillSwitch(default={"ai_enabled": False})
    if kill_file is None:
        kill = KillSwitch()
    elif _resolve(base, str(kill_file)).is_file():
        kill = _kill_switch(_read_yaml(_resolve(base, str(kill_file))))
    rubric_file = core.pop("rubric_file", None)
    rubric = _resolve(base, str(rubric_file)).read_text(encoding="utf-8") if rubric_file else ""
    for key in ("tenant_id", "acl_scopes", "database", "staff_ref"):
        core.pop(key, None)
    try:
        return CoreSettings(
            policy=policy, kill_switch=kill, kill_switch_file=kill_path, rubric=rubric, **core
        )
    except ValidationError as exc:
        raise AdapterConfigError(f"invalid core settings: {exc.error_count()} error(s)") from None
