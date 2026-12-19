"""Parser for Unity's Force Text serialization (.prefab, .unity, .asset, .mat, ...).

Unity writes a multi-document YAML file where every document starts with a
header like ``--- !u!114 &11400000`` (class id, file id) and optionally a
trailing ``stripped`` marker. Standard YAML loaders choke on the custom tag
handle, so we split on headers ourselves and load each body separately.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    _Loader = yaml.CSafeLoader  # type: ignore[attr-defined]
except AttributeError:  # pragma: no cover - libyaml not available
    _Loader = yaml.SafeLoader

_HEADER = re.compile(r"^--- !u!(\d+) &(-?\d+)( stripped)?\s*$", re.MULTILINE)

# The most common class ids. Full list:
# https://docs.unity3d.com/Manual/ClassIDReference.html
CLASS_NAMES = {
    1: "GameObject",
    4: "Transform",
    20: "Camera",
    21: "Material",
    23: "MeshRenderer",
    33: "MeshFilter",
    54: "Rigidbody",
    64: "MeshCollider",
    65: "BoxCollider",
    82: "AudioSource",
    95: "Animator",
    108: "Light",
    114: "MonoBehaviour",
    135: "SphereCollider",
    136: "CapsuleCollider",
    137: "SkinnedMeshRenderer",
    198: "ParticleSystem",
    199: "ParticleSystemRenderer",
    222: "CanvasRenderer",
    223: "Canvas",
    224: "RectTransform",
    225: "CanvasGroup",
    1001: "PrefabInstance",
    1660057539: "SceneRoots",
}


@dataclass
class UnityObject:
    class_id: int
    file_id: int
    stripped: bool
    type_name: str
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def class_name(self) -> str:
        return CLASS_NAMES.get(self.class_id, self.type_name)


@dataclass
class UnityDocument:
    path: Path
    objects: dict[int, UnityObject]
    errors: list[str] = field(default_factory=list)

    def by_type(self, type_name: str) -> list[UnityObject]:
        return [o for o in self.objects.values() if o.type_name == type_name]


def parse_text(text: str, path: Path | None = None) -> UnityDocument:
    objects: dict[int, UnityObject] = {}
    errors: list[str] = []
    headers = list(_HEADER.finditer(text))
    for i, m in enumerate(headers):
        start = m.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        body = text[start:end]
        class_id, file_id, stripped = int(m.group(1)), int(m.group(2)), bool(m.group(3))
        try:
            loaded = yaml.load(body, Loader=_Loader) or {}
        except yaml.YAMLError as exc:
            errors.append(f"fileID {file_id}: {exc.__class__.__name__}")
            loaded = {}
        if isinstance(loaded, dict) and len(loaded) == 1:
            type_name, data = next(iter(loaded.items()))
        else:
            type_name, data = CLASS_NAMES.get(class_id, f"Class{class_id}"), {}
        objects[file_id] = UnityObject(class_id, file_id, stripped, type_name, data or {})
    return UnityDocument(path or Path("<memory>"), objects, errors)


def parse_file(path: Path) -> UnityDocument:
    text = path.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("%YAML"):
        raise ValueError(f"{path} is not a text-serialized Unity file (binary or not YAML)")
    return parse_text(text, path)


def is_ref(value: Any) -> bool:
    """True for a Unity object reference: {fileID: ..., guid: ..., type: ...}."""
    return isinstance(value, dict) and "fileID" in value and set(value) <= {"fileID", "guid", "type"}


def is_null_ref(value: Any) -> bool:
    return is_ref(value) and value.get("fileID") in (0, "0") and not value.get("guid")
