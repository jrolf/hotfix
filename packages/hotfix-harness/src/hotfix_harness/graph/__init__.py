"""Durable Plane B artifact store, work graph, git undo, and Mode C worktree helpers."""

from hotfix_harness.graph.artifacts import ArtifactStore
from hotfix_harness.graph.undo import (
    diff_unified_since_tree,
    git_root,
    remember_file,
    restore_files,
    restore_tree,
    snapshot_tree,
    tree_changes,
)
from hotfix_harness.graph.work_graph import WorkGraph
from hotfix_harness.graph.worktree import WorktreeManager, paths_are_strictly_disjoint

__all__ = [
    "ArtifactStore",
    "WorkGraph",
    "WorktreeManager",
    "diff_unified_since_tree",
    "git_root",
    "paths_are_strictly_disjoint",
    "remember_file",
    "restore_files",
    "restore_tree",
    "snapshot_tree",
    "tree_changes",
]
