# unity-project-mcp

An MCP server that lets an AI coding agent **read a Unity project the way the Editor sees it — without the Editor running.**

Prefabs, scenes and ScriptableObjects are stored as YAML that points at other assets by GUID. To an agent working from the file system that is noise: `{fileID: 11400000, guid: fd63708…, type: 2}` says nothing, a scene is 10,000 lines, and "is my new service actually wired up?" can only be answered by opening Unity. Editor-bridge MCP servers solve this while Unity is open. This one works on the files alone, so it also covers headless sessions, CI, parallel agent worktrees, and the moments when Unity is closed, compiling or locked by a batch build.

## Why it exists

I build mobile games with an agent pipeline: a tracker ticket goes in, an agent finds the relevant code, implements the feature inside a fixed architecture, and the result is checked against written acceptance criteria before a human sees it.

The agents were good at C# and bad at everything that lives in the Inspector. The failures I kept seeing were all of one kind — **code correct, wiring wrong**:

- a new feature installer compiles but was never added to the scene's installer list, so the feature silently does nothing at runtime;
- a config slot on a `[SerializeReference]` entry left as `None`;
- a duplicate localization key, because the agent couldn't search the existing tables (Unity stores Cyrillic as `\uXXXX` escapes, so grep misses it);
- a script renamed or deleted while three prefabs still use it.

None of these are compile errors. This server turns each of them into a question the agent can ask and get a precise answer to.

## Tools

| Tool | Answers |
|---|---|
| `project_info` | Unity version, packages, build scenes, what kinds of assets exist |
| `resolve_guid` | Which asset is `fd637082efc040ccb235c7a3fc336046`? |
| `find_usages` | Which prefabs / scenes / assets use this script, config or prefab? Accepts a path, GUID or **class name** |
| `hierarchy` | GameObject tree of a prefab or scene, with components and nested prefab instances |
| `inspect_object` | Every serialized field on a GameObject's components, references resolved to asset paths |
| `read_asset` | Fields of a ScriptableObject / material / any text asset |
| `serialize_references` | `[SerializeReference]` lists (installers, conditions, rewards…): concrete class per entry, its fields, **prefab-instance overrides applied**, unassigned references flagged |
| `check_registrations` | Every class in code implementing `IFoo` vs. what is actually registered in the given prefabs/scenes: missing, stale, half-configured |
| `localization` | Search Unity Localization tables by key or text across all locales; shows missing translations |
| `refresh_index` | Rebuild the GUID index after assets move |

All tools are read-only. Writing scenes and prefabs stays with the Editor (or an Editor-bridge MCP), where Unity can validate it.

## Where it sits in the pipeline

```
ticket ──▶ agent: find code & context ──▶ implement (C#, configs)
                                               │
               ┌───────────────────────────────┘
               ▼
   acceptance check (automatic)
   ├─ compiles (Unity batchmode / Editor bridge)
   ├─ EditMode tests pass
   ├─ check_registrations: new installer registered, no empty config slots   ◀ this server
   ├─ find_usages: nothing still references removed scripts/assets           ◀ this server
   └─ localization: every new player-facing string exists in all locales     ◀ this server
               │
               ▼
   report to human: done / what must be done by hand in the Editor / open questions
```

The checks are cheap — a 20k-asset project indexes in about 3 seconds — so the agent runs them on every task, not only when something looks wrong.

From the first run on one of my production projects: `check_registrations` found that one of 53 installers existed in code but was registered in neither the game scene nor the project context. It compiled, the console was clean, and that service was simply never bound.

## Install

Requires Python 3.10+ and [uv](https://docs.astral.sh/uv/). Assets must use **Force Text** serialization (Project Settings → Editor → Asset Serialization), Unity's default.

```bash
git clone https://github.com/zakhar-talai/unity-project-mcp
```

**Claude Code**, from your Unity project folder:

```bash
claude mcp add unity-project -- uv run --directory /path/to/unity-project-mcp unity-project-mcp --project "$PWD"
```

**Any MCP client** (`.mcp.json`, Cursor, Claude Desktop…):

```json
{
  "mcpServers": {
    "unity-project": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/unity-project-mcp", "unity-project-mcp",
               "--project", "/path/to/YourUnityProject"]
    }
  }
}
```

Every tool also accepts an optional `project` argument, so one server can serve several projects.

Example prompts:

- *"I added `PetsInstaller`. Check that every `IUnityInstallerZenject` is registered in `Assets/Scenes/Main.unity` and has its config assigned."*
- *"What breaks if I delete `OldShopScreen.cs`?"*
- *"Is there already a localization key for 'Not enough coins'?"*

## Design notes

- **No Unity dependency.** Parses the YAML directly (`--- !u!<classId> &<fileId>` documents, libyaml when available). GUIDs come from `.meta` files in `Assets/`, `Packages/` and `Library/PackageCache`.
- **Prefab overrides are applied, not ignored.** A scene typically stores an installer list as a prefab instance plus hundreds of `m_Modifications`. Reading only the prefab gives the wrong answer; reading only the scene gives none. `serialize_references` merges them.
- **Output shaped for a context window.** References render as asset paths or `Component on 'GameObject'`, Unity bookkeeping fields are dropped, long lists and trees are truncated with a hint on how to narrow the query.
- **Known limits.** Nested prefab variants resolve one level deep. Binary-serialized assets are reported as unreadable, not guessed. `check_registrations` finds implementations with a declaration regex, not Roslyn: fast and right for "did I forget to register it", not a compiler.

## Development

```bash
uv sync
uv run pytest
```

Tests run against a small synthetic project in `tests/fixtures/SampleProject`.

## License

MIT
