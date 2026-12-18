"""Prompt assembly, frontmatter parsing, two-trigger rules, and unified skills for TFC V3."""

from tfc.prompt.assemble import (
    load_project_instructions,
    load_project_role_addendum,
    load_role_disposition,
)
from tfc.prompt.frontmatter import dump_frontmatter, first_summary_line, parse_frontmatter
from tfc.prompt.rules import load_always_rules, load_workspace_rules, make_rule_injector
from tfc.prompt.skills import (
    discover_extra_skills,
    format_progressive_skill_catalog,
    load_seed_skill,
    resolve_slash_invocation,
)

__all__ = [
    "discover_extra_skills",
    "dump_frontmatter",
    "first_summary_line",
    "format_progressive_skill_catalog",
    "load_always_rules",
    "load_project_instructions",
    "load_project_role_addendum",
    "load_role_disposition",
    "load_seed_skill",
    "load_workspace_rules",
    "make_rule_injector",
    "parse_frontmatter",
    "resolve_slash_invocation",
]
