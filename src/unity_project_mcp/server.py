"""MCP server exposing a read-only, editor-free view of a Unity project."""

from __future__ import annotations

import argparse
import json
import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from .project import UnityProject

mcp = MCPServer(
    "unity-project",
    instructions=(
        "Read-only access to a Unity project's files without a running Editor. "
        "Assets must use Force Text serialization. Paths are relative to the project root "
        "(e.g. 'Assets/Prefabs/Player.prefab'). Use find_usages before renaming or deleting "
        "anything, hierarchy/inspect_object to see how a prefab or scene is wired, and "
        "check_registrations after adding a service/installer to verify it is actually hooked up."
    ),
)

_projects: dict[str, UnityProject] = {}
_default_root: str | None = None


def _project(project: str | None) -> UnityProject:
    root = project or _default_root or os.environ.get("UNITY_PROJECT_PATH") or os.getcwd()
    root = os.path.abspath(os.path.expanduser(root))
    if root not in _projects:
        _projects[root] = UnityProject(root)
    return _projects[root]


def _out(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, default=str)


@mcp.tool()
def project_info(project: str | None = None) -> str:
    """Unity version, packages, build scenes and asset counts. Call first to orient."""
    return _out(_project(project).info())


@mcp.tool()
def refresh_index(project: str | None = None) -> str:
    """Rebuild the GUID index after assets were added, moved or deleted."""
    return _out({"assets_indexed": _project(project).refresh()})


@mcp.tool()
def resolve_guid(guid: str, project: str | None = None) -> str:
    """Asset path for a GUID (as seen in `{fileID: ..., guid: ..., type: ...}` references)."""
    path = _project(project).path_of(guid)
    return _out({"guid": guid, "path": path} if path else {"guid": guid, "error": "GUID not found in project"})


@mcp.tool()
def find_usages(target: str, limit: int = 200, project: str | None = None) -> str:
    """Prefabs, scenes and assets that reference `target`.

    `target` is an asset path, a GUID, or a script class name (e.g. `VacuumService`):
    for a MonoBehaviour/ScriptableObject this lists every prefab/scene/asset using it.
    C# code references are not included (use grep for those).
    """
    p = _project(project)
    guid, path = p.resolve_target(target)
    hits = p.find_usages(guid, limit)
    return _out({"target": path or guid, "guid": guid, "used_in": len(hits), "files": hits})


@mcp.tool()
def hierarchy(path: str, max_depth: int = 6, components: bool = True, max_nodes: int = 400,
              project: str | None = None) -> str:
    """GameObject tree of a prefab or scene, with component names and nested prefab instances."""
    return _out(_project(project).hierarchy(path, max_depth, components, max_nodes))


@mcp.tool()
def inspect_object(path: str, name: str, project: str | None = None) -> str:
    """Serialized fields of every component on a GameObject in a prefab/scene.

    `name` is a GameObject name (exact match first, then substring) or a fileID.
    Object references are resolved to asset paths or local object labels.
    """
    return _out(_project(project).inspect_object(path, name))


@mcp.tool()
def read_asset(path: str, project: str | None = None) -> str:
    """Fields of a ScriptableObject/.asset/.mat (any text-serialized file), references resolved."""
    return _out(_project(project).read_asset(path))


@mcp.tool()
def serialize_references(path: str, project: str | None = None) -> str:
    """[SerializeReference] lists in a prefab/scene/asset, with prefab-instance overrides applied.

    Shows each entry's concrete class and fields and flags unassigned object references.
    Typical use: lists of installers, conditions, rewards or strategies configured in the Inspector.
    """
    return _out(_project(project).managed_references(path))


@mcp.tool()
def check_registrations(base_type: str, containers: list[str], project: str | None = None) -> str:
    """Compare C# implementations of `base_type` with what is wired in `containers`.

    Finds every non-abstract class under Assets/ that derives from/implements `base_type`
    (e.g. `IUnityInstallerZenject`, `MonoInstaller`), then reads the [SerializeReference]
    lists in the given prefab/scene paths. Reports classes that exist in code but are not
    registered, registered entries whose class is gone, and entries with unassigned fields.
    """
    return _out(_project(project).check_registrations(base_type, containers))


@mcp.tool()
def localization(query: str = "", collection: str | None = None, limit: int = 50,
                 project: str | None = None) -> str:
    """Search Unity Localization string tables by key or text, in all locales.

    Empty query lists entries (up to `limit`). Results include per-locale values and which
    locales are missing a translation. Use before adding a key, to reuse an existing one.
    """
    return _out(_project(project).localization(query, collection, limit))


def main() -> None:
    global _default_root
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", help="Unity project root (default: $UNITY_PROJECT_PATH or cwd)")
    args = parser.parse_args()
    _default_root = args.project
    mcp.run()


if __name__ == "__main__":
    main()
