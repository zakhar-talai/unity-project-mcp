"""Read-only model of a Unity project on disk.

Everything here works on the files alone: no Unity Editor, no Library import.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator

from .unityyaml import UnityDocument, UnityObject, is_null_ref, is_ref, parse_file

# Text-serialized asset types worth scanning for references.
YAML_EXTENSIONS = {
    ".unity", ".prefab", ".asset", ".mat", ".controller", ".overrideController",
    ".anim", ".playable", ".mask", ".physicMaterial", ".physicsMaterial2D",
    ".lighting", ".spriteatlas", ".spriteatlasv2", ".guiskin", ".fontsettings",
    ".mixer", ".renderTexture", ".flare", ".brush", ".terrainlayer", ".signal",
}
SKIP_DIRS = {".git", "Temp", "Logs", "obj", "Build", "Builds", "UserSettings", "node_modules"}
_GUID_LINE = re.compile(rb"^guid: ([0-9a-f]{32})", re.MULTILINE)
_CLASS_DECL = re.compile(
    r"^[ \t]*(?:\[[^\]\n]*\]\s*)*(?:(?:public|internal|private|protected|sealed|static|partial|abstract)\s+)*"
    r"class\s+(\w+)(?:<[^>{]*>)?\s*:\s*([^{\n]+)",
    re.MULTILINE,
)
_NAMESPACE = re.compile(r"^\s*namespace\s+([\w.]+)", re.MULTILINE)


@dataclass
class AssetInfo:
    guid: str
    path: str  # relative to project root, forward slashes


class UnityProject:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        if not (self.root / "Assets").is_dir() or not (self.root / "ProjectSettings").is_dir():
            raise ValueError(f"{self.root} does not look like a Unity project (Assets/ and ProjectSettings/ expected)")
        self._guid_to_path: dict[str, str] | None = None
        self._path_to_guid: dict[str, str] = {}
        self._doc_cache: dict[str, tuple[float, UnityDocument]] = {}

    # ------------------------------------------------------------------ index
    def _search_roots(self) -> list[Path]:
        roots = [self.root / "Assets", self.root / "Packages"]
        cache = self.root / "Library" / "PackageCache"
        if cache.is_dir():
            roots.append(cache)
        return [r for r in roots if r.is_dir()]

    def _walk(self, roots: Iterable[Path], suffixes: set[str] | None = None) -> Iterator[Path]:
        for root in roots:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
                dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
                for name in filenames:
                    if suffixes is None or os.path.splitext(name)[1] in suffixes:
                        yield Path(dirpath) / name

    def refresh(self) -> int:
        """(Re)build the GUID index from .meta files. Returns the number of assets."""
        g2p: dict[str, str] = {}
        p2g: dict[str, str] = {}
        for meta in self._walk(self._search_roots(), {".meta"}):
            try:
                with open(meta, "rb") as fh:
                    head = fh.read(256)
            except OSError:
                continue
            m = _GUID_LINE.search(head)
            if not m:
                continue
            guid = m.group(1).decode()
            rel = self.rel(meta.with_suffix(""))
            g2p.setdefault(guid, rel)
            p2g[rel] = guid
        self._guid_to_path, self._path_to_guid = g2p, p2g
        self._doc_cache.clear()
        return len(g2p)

    @property
    def guids(self) -> dict[str, str]:
        if self._guid_to_path is None:
            self.refresh()
        assert self._guid_to_path is not None
        return self._guid_to_path

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()

    def abs(self, rel_path: str) -> Path:
        p = (self.root / rel_path).resolve()
        if self.root not in p.parents and p != self.root:
            raise ValueError(f"path escapes the project: {rel_path}")
        return p

    def guid_of(self, rel_path: str) -> str | None:
        self.guids  # ensure index
        return self._path_to_guid.get(rel_path.strip("/"))

    def path_of(self, guid: str) -> str | None:
        return self.guids.get(guid)

    def resolve_target(self, target: str) -> tuple[str, str | None]:
        """Accept a GUID, an asset path or a script class name. Returns (guid, path)."""
        target = target.strip()
        if re.fullmatch(r"[0-9a-f]{32}", target):
            return target, self.path_of(target)
        guid = self.guid_of(target)
        if guid:
            return guid, target
        # class name -> ClassName.cs
        matches = [p for p in self._path_to_guid if p.endswith(f"/{target}.cs")]
        if len(matches) == 1:
            return self._path_to_guid[matches[0]], matches[0]
        if len(matches) > 1:
            raise ValueError(f"'{target}' matches several scripts: {matches[:10]}")
        raise ValueError(f"cannot resolve '{target}' as a GUID, asset path or script class name")

    # -------------------------------------------------------------- documents
    def load(self, rel_path: str) -> UnityDocument:
        path = self.abs(rel_path)
        mtime = path.stat().st_mtime
        cached = self._doc_cache.get(rel_path)
        if cached and cached[0] == mtime:
            return cached[1]
        doc = parse_file(path)
        self._doc_cache[rel_path] = (mtime, doc)
        return doc

    def script_name(self, ref: Any) -> str:
        if not is_ref(ref):
            return "?"
        guid = ref.get("guid")
        if not guid:
            return "<missing script>"
        path = self.path_of(guid)
        if path is None:
            return f"<unknown script {guid}>"
        if path.endswith(".cs"):
            return Path(path).stem
        return f"{Path(path).name}:{ref.get('fileID')}"  # script compiled into a DLL

    def describe_ref(self, ref: Any, doc: UnityDocument | None = None) -> str:
        """Human-readable form of {fileID, guid, type}."""
        if not is_ref(ref):
            return str(ref)
        if is_null_ref(ref):
            return "None"
        guid, file_id = ref.get("guid"), ref.get("fileID")
        if guid:
            path = self.path_of(guid)
            if path is None:
                return f"<missing asset {guid}>"
            if guid == "0000000000000000e000000000000000" or guid == "0000000000000000f000000000000000":
                return f"<builtin {file_id}>"
            return path if file_id in (11400000, 2100000, 102900000, 4300000, 100100000) else f"{path}#{file_id}"
        if doc is not None:
            obj = doc.objects.get(int(file_id))
            if obj is not None:
                return f"{self.object_label(doc, obj)} (local {file_id})"
        return f"<local {file_id}>"

    def object_label(self, doc: UnityDocument, obj: UnityObject) -> str:
        if obj.type_name == "GameObject":
            return f"GameObject '{obj.data.get('m_Name', '')}'"
        label = self.script_name(obj.data.get("m_Script")) if obj.type_name == "MonoBehaviour" else obj.type_name
        go = doc.objects.get(int((obj.data.get("m_GameObject") or {}).get("fileID", 0) or 0))
        if go is not None:
            return f"{label} on '{go.data.get('m_Name', '')}'"
        if obj.data.get("m_Name"):
            return f"{label} '{obj.data['m_Name']}'"
        return label

    def render_value(self, value: Any, doc: UnityDocument | None, depth: int = 0, max_items: int = 40) -> Any:
        """Replace refs with readable strings and trim long lists, recursively."""
        if is_ref(value):
            return self.describe_ref(value, doc)
        if isinstance(value, dict):
            return {k: self.render_value(v, doc, depth + 1, max_items) for k, v in value.items()}
        if isinstance(value, list):
            out = [self.render_value(v, doc, depth + 1, max_items) for v in value[:max_items]]
            if len(value) > max_items:
                out.append(f"... {len(value) - max_items} more")
            return out
        return value

    # --------------------------------------------------------------- overview
    def info(self) -> dict[str, Any]:
        out: dict[str, Any] = {"root": str(self.root)}
        ver = self.root / "ProjectSettings" / "ProjectVersion.txt"
        if ver.exists():
            m = re.search(r"m_EditorVersion: (\S+)", ver.read_text())
            out["unity_version"] = m.group(1) if m else None
        manifest = self.root / "Packages" / "manifest.json"
        if manifest.exists():
            deps = json.loads(manifest.read_text()).get("dependencies", {})
            out["packages"] = {k: v for k, v in deps.items() if not k.startswith("com.unity.modules.")}
        build = self.root / "ProjectSettings" / "EditorBuildSettings.asset"
        if build.exists():
            scenes = re.findall(r"enabled: (\d)\s+path: (\S+)", build.read_text())
            out["build_scenes"] = [p for e, p in scenes if e == "1"]
        counts: dict[str, int] = {}
        for p in self.guids.values():
            if p.startswith("Assets/"):
                ext = os.path.splitext(p)[1] or "<folder>"
                counts[ext] = counts.get(ext, 0) + 1
        out["asset_counts"] = dict(sorted(counts.items(), key=lambda kv: -kv[1])[:20])
        return out

    # ----------------------------------------------------------------- usages
    def find_usages(self, guid: str, limit: int = 200) -> list[dict[str, Any]]:
        needle = f"guid: {guid}".encode()
        hits: list[dict[str, Any]] = []
        for path in self._walk([self.root / "Assets", self.root / "ProjectSettings"], YAML_EXTENSIONS):
            try:
                data = path.read_bytes()
            except OSError:
                continue
            n = data.count(needle)
            if n:
                hits.append({"path": self.rel(path), "references": n})
                if len(hits) >= limit:
                    break
        return sorted(hits, key=lambda h: h["path"])

    # -------------------------------------------------------------- hierarchy
    def hierarchy(self, rel_path: str, max_depth: int = 6, components: bool = True,
                  max_nodes: int = 400) -> dict[str, Any]:
        doc = self.load(rel_path)
        objs = doc.objects
        nodes: dict[int, dict[str, Any]] = {}
        parent_of: dict[int, int] = {}
        stripped_to_instance: dict[int, int] = {}

        for obj in objs.values():
            if obj.stripped and obj.type_name in ("Transform", "RectTransform"):
                inst = int((obj.data.get("m_PrefabInstance") or {}).get("fileID", 0) or 0)
                stripped_to_instance[obj.file_id] = inst

        for obj in objs.values():
            if obj.stripped:
                continue
            if obj.type_name in ("Transform", "RectTransform"):
                go = objs.get(int(obj.data.get("m_GameObject", {}).get("fileID", 0) or 0))
                if go is None:
                    continue
                node: dict[str, Any] = {"name": go.data.get("m_Name", "")}
                if go.data.get("m_IsActive") == 0:
                    node["inactive"] = True
                if components:
                    comps = []
                    for c in go.data.get("m_Component", []) or []:
                        cid = int((c.get("component") or {}).get("fileID", 0) or 0)
                        cobj = objs.get(cid)
                        if cobj is None or cobj.file_id == obj.file_id:
                            continue
                        comps.append(self.script_name(cobj.data.get("m_Script"))
                                     if cobj.type_name == "MonoBehaviour" else cobj.type_name)
                    node["components"] = comps
                node["_order"] = obj.data.get("m_RootOrder", 0)
                nodes[obj.file_id] = node
                parent_of[obj.file_id] = int((obj.data.get("m_Father") or {}).get("fileID", 0) or 0)
            elif obj.type_name == "PrefabInstance":
                mod = obj.data.get("m_Modification") or {}
                name = None
                for m in mod.get("m_Modifications", []) or []:
                    if m.get("propertyPath") == "m_Name":
                        name = m.get("value")
                        break
                source = self.describe_ref(obj.data.get("m_SourcePrefab"))
                nodes[obj.file_id] = {"name": name or Path(source).stem, "prefab": source,
                                      "overrides": len(mod.get("m_Modifications", []) or []), "_order": 0}
                parent_of[obj.file_id] = int((mod.get("m_TransformParent") or {}).get("fileID", 0) or 0)

        children: dict[int, list[int]] = {}
        roots: list[int] = []
        for nid, pid in parent_of.items():
            pid = stripped_to_instance.get(pid, pid)
            if pid and pid in nodes:
                children.setdefault(pid, []).append(nid)
            else:
                roots.append(nid)

        count = 0

        def build(nid: int, depth: int) -> dict[str, Any]:
            nonlocal count
            count += 1
            node = {k: v for k, v in nodes[nid].items() if not k.startswith("_")}
            kids = sorted(children.get(nid, []), key=lambda k: nodes[k].get("_order", 0))
            if kids:
                if depth >= max_depth or count >= max_nodes:
                    node["children_hidden"] = len(kids)
                else:
                    node["children"] = [build(k, depth + 1) for k in kids]
            return node

        roots.sort(key=lambda k: nodes[k].get("_order", 0))
        tree = [build(r, 0) for r in roots]
        result: dict[str, Any] = {"path": rel_path, "roots": tree}
        if count >= max_nodes:
            result["truncated"] = f"stopped at {max_nodes} nodes; narrow down with max_depth or inspect_object"
        if doc.errors:
            result["parse_errors"] = doc.errors[:10]
        return result

    # ---------------------------------------------------------------- inspect
    def find_objects(self, doc: UnityDocument, query: str) -> list[UnityObject]:
        if query.lstrip("-").isdigit():
            obj = doc.objects.get(int(query))
            return [obj] if obj else []
        q = query.lower()
        exact = [o for o in doc.objects.values()
                 if o.type_name == "GameObject" and str(o.data.get("m_Name", "")).lower() == q]
        if exact:
            return exact
        return [o for o in doc.objects.values()
                if o.type_name == "GameObject" and q in str(o.data.get("m_Name", "")).lower()]

    def inspect_object(self, rel_path: str, query: str, max_matches: int = 3) -> dict[str, Any]:
        doc = self.load(rel_path)
        matches = self.find_objects(doc, query)
        if not matches:
            return {"error": f"no GameObject named like '{query}' in {rel_path}"}
        out = []
        for obj in matches[:max_matches]:
            if obj.type_name != "GameObject":
                out.append({"object": self.object_label(doc, obj), "fields": self._fields(obj, doc)})
                continue
            comps = []
            for c in obj.data.get("m_Component", []) or []:
                cobj = doc.objects.get(int((c.get("component") or {}).get("fileID", 0) or 0))
                if cobj is None:
                    continue
                name = (self.script_name(cobj.data.get("m_Script"))
                        if cobj.type_name == "MonoBehaviour" else cobj.type_name)
                comps.append({"component": name, "fileID": cobj.file_id, "fields": self._fields(cobj, doc)})
            out.append({"gameObject": obj.data.get("m_Name"), "fileID": obj.file_id,
                        "active": obj.data.get("m_IsActive", 1) != 0, "components": comps})
        res: dict[str, Any] = {"path": rel_path, "matches": out}
        if len(matches) > max_matches:
            res["more_matches"] = len(matches) - max_matches
        return res

    _NOISE = {"m_ObjectHideFlags", "m_CorrespondingSourceObject", "m_PrefabInstance", "m_PrefabAsset",
              "m_GameObject", "m_EditorHideFlags", "m_EditorClassIdentifier", "m_Script", "serializedVersion"}

    def _fields(self, obj: UnityObject, doc: UnityDocument) -> dict[str, Any]:
        data = {k: v for k, v in obj.data.items() if k not in self._NOISE and k != "references"}
        if obj.type_name in ("Transform", "RectTransform"):
            data.pop("m_Children", None)
            data.pop("m_Father", None)
        return self.render_value(data, doc)

    def read_asset(self, rel_path: str) -> dict[str, Any]:
        doc = self.load(rel_path)
        objects = []
        for obj in doc.objects.values():
            entry: dict[str, Any] = {"type": self.object_label(doc, obj), "fileID": obj.file_id}
            entry["fields"] = self._fields(obj, doc)
            objects.append(entry)
        res: dict[str, Any] = {"path": rel_path, "objects": objects[:30]}
        if len(objects) > 30:
            res["more_objects"] = len(objects) - 30
        refs = self.managed_references(rel_path)
        if refs["components"]:
            res["serialize_reference"] = refs["components"]
        return res

    # ----------------------------------------------- [SerializeReference] data
    def _managed_from_component(self, data: dict[str, Any]) -> tuple[dict[str, list], dict[int, dict]]:
        """Fields that hold rid lists/singles, and the RefIds table."""
        table: dict[int, dict] = {}
        for entry in ((data.get("references") or {}).get("RefIds") or []):
            rid = int(entry.get("rid"))
            t = entry.get("type") or {}
            cls = ".".join(x for x in (t.get("ns"), t.get("class")) if x) if t.get("class") else None
            table[rid] = {"class": cls, "data": dict(entry.get("data") or {})}
        fields: dict[str, list] = {}
        for k, v in data.items():
            if k == "references":
                continue
            if isinstance(v, list) and v and all(isinstance(x, dict) and set(x) == {"rid"} for x in v):
                fields[k] = [int(x["rid"]) for x in v]
            elif isinstance(v, dict) and set(v) == {"rid"}:
                fields[k] = [int(v["rid"])]
        return fields, table

    def _apply_mods(self, fields: dict[str, list], table: dict[int, dict], mods: list[dict]) -> None:
        for m in mods:
            path = str(m.get("propertyPath", ""))
            value = m.get("value")
            oref = m.get("objectReference")
            # Array edits only matter for fields the source prefab already holds as rid lists;
            # other arrays (plain ints, object refs) are not [SerializeReference] data.
            if mm := re.fullmatch(r"(\w+)\.Array\.size", path):
                if mm.group(1) in fields and str(value).isdigit():
                    lst = fields[mm.group(1)]
                    size = int(value)
                    del lst[size:]
                    lst.extend([-2] * (size - len(lst)))
            elif mm := re.fullmatch(r"(\w+)\.Array\.data\[(\d+)\]", path):
                if mm.group(1) in fields and str(value).lstrip("-").isdigit():
                    lst = fields[mm.group(1)]
                    i = int(mm.group(2))
                    while len(lst) <= i:
                        lst.append(-2)
                    lst[i] = int(value)
            elif mm := re.fullmatch(r"managedReferences\[(-?\d+)\]", path):
                rid = int(mm.group(1))
                parts = str(value or "").split(" ", 1)
                cls = parts[1] if len(parts) == 2 else (parts[0] or None)
                table.setdefault(rid, {"class": cls, "data": {}})["class"] = cls
            elif mm := re.fullmatch(r"managedReferences\[(-?\d+)\]\.(.+)", path):
                rid = int(mm.group(1))
                entry = table.setdefault(rid, {"class": None, "data": {}})
                use_ref = is_ref(oref) and not is_null_ref(oref)
                entry["data"][mm.group(2)] = oref if use_ref or value in (None, "") else value

    def _render_managed(self, fields: dict[str, list], table: dict[int, dict],
                        doc: UnityDocument | None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for fname, rids in fields.items():
            items = []
            for rid in rids:
                if rid in (-2, -1):  # -2: null in Unity's encoding
                    items.append({"rid": rid, "class": None, "problem": "null entry"})
                    continue
                e = table.get(rid)
                if e is None:
                    items.append({"rid": rid, "class": None, "problem": "rid not in RefIds"})
                    continue
                item: dict[str, Any] = {"rid": rid, "class": e["class"]}
                if e["data"]:
                    item["fields"] = self.render_value(e["data"], doc)
                nulls = [k for k, v in e["data"].items() if is_null_ref(v)]
                if nulls:
                    item["null_references"] = nulls
                items.append(item)
            out[fname] = items
        return out

    def managed_references(self, rel_path: str) -> dict[str, Any]:
        """[SerializeReference] lists on every component, including prefab-instance overrides."""
        doc = self.load(rel_path)
        components = []
        for obj in doc.objects.values():
            if obj.type_name != "MonoBehaviour" or obj.stripped:
                continue
            fields, table = self._managed_from_component(obj.data)
            if not fields and not table:
                continue
            components.append({"component": self.object_label(doc, obj), "fileID": obj.file_id,
                               "lists": self._render_managed(fields, table, doc)})
        for inst in doc.by_type("PrefabInstance"):
            source = inst.data.get("m_SourcePrefab") or {}
            src_path = self.path_of(source.get("guid", ""))
            mods = (inst.data.get("m_Modification") or {}).get("m_Modifications") or []
            by_target: dict[int, list] = {}
            for m in mods:
                if "managedReferences" in str(m.get("propertyPath", "")) or ".Array." in str(m.get("propertyPath", "")):
                    by_target.setdefault(int((m.get("target") or {}).get("fileID", 0) or 0), []).append(m)
            if not src_path or not by_target:
                continue
            try:
                src_doc = self.load(src_path)
            except (OSError, ValueError):
                continue
            for target_id, tmods in by_target.items():
                src_obj = src_doc.objects.get(target_id)
                if src_obj is None or src_obj.type_name != "MonoBehaviour":
                    continue
                fields, table = self._managed_from_component(src_obj.data)
                if not fields and not table and not any("managedReferences" in str(m.get("propertyPath")) for m in tmods):
                    continue
                fields = {k: list(v) for k, v in fields.items()}
                table = {k: {"class": v["class"], "data": dict(v["data"])} for k, v in table.items()}
                self._apply_mods(fields, table, tmods)
                components.append({"component": f"{self.object_label(src_doc, src_obj)} "
                                                f"(prefab instance of {src_path}, with overrides)",
                                   "fileID": target_id,
                                   "lists": self._render_managed(fields, table, doc)})
        return {"path": rel_path, "components": components}

    # ------------------------------------------------------------ C# scanning
    def script_classes(self, base: str) -> list[dict[str, str]]:
        """Non-abstract classes under Assets/ that list `base` in their declaration."""
        found = []
        pat = re.compile(rf"\b{re.escape(base)}\b")
        for path in self._walk([self.root / "Assets"], {".cs"}):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if base not in text:
                continue
            ns_m = _NAMESPACE.search(text)
            ns = ns_m.group(1) if ns_m else ""
            for m in _CLASS_DECL.finditer(text):
                if pat.search(m.group(2)) and "abstract" not in text[m.start():m.start(1)]:
                    found.append({"class": f"{ns}.{m.group(1)}" if ns else m.group(1), "file": self.rel(path)})
        return sorted(found, key=lambda x: x["class"])

    def check_registrations(self, base: str, containers: list[str]) -> dict[str, Any]:
        classes = self.script_classes(base)
        registered: dict[str, list[str]] = {}
        problems = []
        for c in containers:
            refs = self.managed_references(c)
            for comp in refs["components"]:
                for fname, items in comp["lists"].items():
                    for it in items:
                        if it.get("class"):
                            registered.setdefault(it["class"], []).append(c)
                        if it.get("problem") or it.get("null_references"):
                            problems.append({"container": c, "list": fname, "class": it.get("class"),
                                             "problem": it.get("problem") or
                                             f"unassigned fields: {', '.join(it['null_references'])}"})
        missing = [c for c in classes if c["class"] not in registered]
        stale = sorted(set(registered) - {c["class"] for c in classes})
        return {
            "implementations_found": len(classes),
            "registered": len([c for c in classes if c["class"] in registered]),
            "not_registered": missing,
            "registered_but_no_source": stale,
            "entry_problems": problems,
            "note": "not_registered can be intentional (e.g. registered in another scope); "
                    "registered_but_no_source may be a renamed/deleted class or a type from a package.",
        }

    # ----------------------------------------------------------- localization
    def localization(self, query: str = "", collection: str | None = None, limit: int = 50) -> dict[str, Any]:
        shared: dict[str, dict] = {}  # guid -> {name, keys{id:key}}
        tables: list[tuple[str, str, dict[int, str]]] = []  # (shared guid, locale, id->text)
        for path in self._walk([self.root / "Assets"], {".asset"}):
            try:
                with open(path, "rb") as fh:
                    head = fh.read(2048)
            except OSError:
                continue
            if b"m_TableCollectionName:" not in head and b"m_SharedData:" not in head:
                continue
            rel = self.rel(path)
            try:
                doc = self.load(rel)
            except (OSError, ValueError):
                continue
            for obj in doc.objects.values():
                d = obj.data
                if "m_TableCollectionName" in d and "m_Entries" in d:
                    guid = self.guid_of(rel) or rel
                    shared[guid] = {"name": d["m_TableCollectionName"],
                                    "keys": {int(e["m_Id"]): str(e.get("m_Key")) for e in d.get("m_Entries") or []}}
                elif "m_SharedData" in d and "m_TableData" in d:
                    code = (d.get("m_LocaleId") or {}).get("m_Code", "?")
                    texts = {int(e["m_Id"]): e.get("m_Localized") for e in d.get("m_TableData") or []
                             if e.get("m_Localized") is not None}
                    tables.append(((d["m_SharedData"] or {}).get("guid", ""), code, texts))
        q = query.lower()
        rows = []
        missing: list[dict[str, Any]] = []
        for guid, sd in shared.items():
            if collection and sd["name"] != collection:
                continue
            locales = [(code, texts) for g, code, texts in tables if g == guid]
            for kid, key in sd["keys"].items():
                values = {code: texts.get(kid) for code, texts in locales}
                if q and q not in key.lower() and not any(q in str(v).lower() for v in values.values() if v):
                    continue
                gaps = [code for code, v in values.items() if not v]
                row = {"collection": sd["name"], "key": key, "values": values}
                if gaps:
                    row["missing"] = gaps
                    missing.append(row)
                rows.append(row)
        return {
            "collections": {sd["name"]: sorted({c for g, c, _ in tables if g == gid}) for gid, sd in shared.items()},
            "matches": len(rows),
            "results": rows[:limit],
            "entries_with_missing_translations": len(missing),
        }
