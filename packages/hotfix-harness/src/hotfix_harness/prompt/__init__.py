"""Prompt assembly, frontmatter parsing, two-trigger rules, and unified skills for TFC V3."""

from hotfix_harness.prompt.assemble import (
    load_identity_doc,
    load_interactive_strategist_disposition,
    load_project_instructions,
    load_project_role_addendum,
    load_role_disposition,
)
from hotfix_harness.prompt.frontmatter import dump_frontmatter, first_summary_line, parse_frontmatter
from hotfix_harness.prompt.rules import load_always_rules, load_workspace_rules, make_rule_injector
from hotfix_harness.prompt.skills import (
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
    "load_identity_doc",
    "load_interactive_strategist_disposition",
    "load_project_instructions",
    "load_project_role_addendum",
    "load_role_disposition",
    "load_seed_skill",
    "load_workspace_rules",
    "make_rule_injector",
    "parse_frontmatter",
    "resolve_slash_invocation",
]
