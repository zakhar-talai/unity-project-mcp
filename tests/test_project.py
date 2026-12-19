from pathlib import Path

import pytest

from unity_project_mcp.project import UnityProject
from unity_project_mcp.unityyaml import parse_text

ROOT = Path(__file__).parent / "fixtures" / "SampleProject"


@pytest.fixture(scope="module")
def project():
    return UnityProject(ROOT)


def test_rejects_non_unity_folder(tmp_path):
    with pytest.raises(ValueError):
        UnityProject(tmp_path)


def test_parse_stripped_and_tags():
    doc = parse_text("%YAML 1.1\n--- !u!4 &5 stripped\nTransform:\n  m_PrefabInstance: {fileID: 9}\n")
    obj = doc.objects[5]
    assert obj.stripped and obj.type_name == "Transform"


def test_info(project):
    info = project.info()
    assert info["unity_version"] == "2022.3.62f3"
    assert info["build_scenes"] == ["Assets/Scenes/Main.unity"]
    assert "com.unity.modules.audio" not in info["packages"]


def test_resolve_by_class_name_and_usages(project):
    guid, path = project.resolve_target("InstallerHost")
    assert path == "Assets/Scripts/InstallerHost.cs"
    assert [u["path"] for u in project.find_usages(guid)] == ["Assets/Prefabs/Installers.prefab"]
    guid, _ = project.resolve_target("Assets/Configs/ShopConfig.asset")
    assert [u["path"] for u in project.find_usages(guid)] == ["Assets/Scenes/Main.unity"]


def test_hierarchy_nests_prefab_instance(project):
    tree = project.hierarchy("Assets/Scenes/Main.unity")["roots"]
    assert tree[0]["name"] == "World"
    child = tree[0]["children"][0]
    assert child["name"] == "Installer.Game"
    assert child["prefab"] == "Assets/Prefabs/Installers.prefab"


def test_hierarchy_components_and_inactive(project):
    root = project.hierarchy("Assets/Prefabs/Installers.prefab")["roots"][0]
    assert root["components"] == ["InstallerHost"]
    assert root["children"][0] == {"name": "Child", "inactive": True, "components": []}


def test_read_asset_resolves_script(project):
    obj = project.read_asset("Assets/Configs/ShopConfig.asset")["objects"][0]
    assert obj["type"] == "ShopConfig 'ShopConfig'"
    assert obj["fields"]["price"] == 42


def test_serialize_references_prefab_flags_null(project):
    comp = project.managed_references("Assets/Prefabs/Installers.prefab")["components"][0]
    shop = comp["lists"]["_installers"][1]
    assert shop["class"] == "Sample.Installers.ShopInstaller"
    assert shop["null_references"] == ["_config"]


def test_serialize_references_scene_applies_overrides(project):
    comp = project.managed_references("Assets/Scenes/Main.unity")["components"][0]
    shop = comp["lists"]["_installers"][1]
    assert shop["fields"]["_config"] == "Assets/Configs/ShopConfig.asset"
    assert "null_references" not in shop


def test_check_registrations(project):
    res = project.check_registrations("IInstaller", ["Assets/Scenes/Main.unity"])
    assert [c["class"] for c in res["not_registered"]] == ["Sample.Installers.OrphanInstaller"]
    assert res["registered"] == 2 and res["entry_problems"] == []
    res = project.check_registrations("IInstaller", ["Assets/Prefabs/Installers.prefab"])
    assert res["entry_problems"][0]["class"] == "Sample.Installers.ShopInstaller"


def test_localization(project):
    res = project.localization("игр")
    assert res["results"][0]["key"] == "play"
    gaps = project.localization("shop")["results"][0]
    assert gaps["missing"] == ["ru"]
