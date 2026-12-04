import json
import zipfile
from pathlib import Path

from gtn.content.card_record_ids import card_record_id
from mod_loader import OFFICIAL_MOD_DISPLAY_ORDER, load_mod, mod_category
from mod_loadout_v2 import build_v2_loadout
from gtn.content.mod_validation import validate_mod_v2


ROOT = Path(__file__).resolve().parents[1]
MODS = ROOT / "mods"
GAME_JS = (ROOT / "static" / "js" / "game.js").read_text(encoding="utf-8")
APP_PY = (ROOT / "app.py").read_text(encoding="utf-8")


def test_installed_packages_require_the_declared_manifest(tmp_path):
    path = tmp_path / 'test.gtnmod'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('gtnmod.json', '{}')
    assert any('mod.json' in error for error in load_mod(str(path)).errors)

    raw = tmp_path / 'mod.json'
    raw.write_text('{"format_version":2}', encoding='utf-8')
    assert any('.gtnmod' in error for error in load_mod(str(raw)).errors)


def test_packaged_art_reports_missing_declared_file(tmp_path):
    path = tmp_path / 'test.gtnmod'
    rules = {
        'format_version': 2,
        'manifest': {'id': 'test', 'version': '1.0.0', 'api_version': '2.0'},
        'registries': {'cards': [{
            'id': 'test:maker', 'name_en': 'Maker',
            'assets': {'image': 'card-art/missing.svg'},
        }]},
    }
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('mod.json', json.dumps(rules))
        archive.writestr('card-art/Maker.svg', '<svg/>')
    assert any('test:maker.assets.image' in error and 'missing.svg' in error
               for error in load_mod(str(path)).errors)

MERGED_DLC = {
    "Arctic": (
        {"Pinecone", "Ruby"},
        "arctic",
        "huanxiang0273, Eric, XinYu",
        {"card-art/pinecone.svg", "card-art/ruby.svg"},
    ),
    "Hel": (
        {"Deliverance"},
        "hel",
        "Eric, AArcC",
        {"card-art/deliverance.svg"},
    ),
    "Ocean": (
        {"BubbleBomb", "Shell"},
        "ocean",
        "huanxiang0273, XinYu",
        {"card-art/bubble bomb.svg", "card-art/shell.svg"},
    ),
}

DLC_SPLITS = {
    "Bio": (
        {
            "CyanidePill", "StemCell", "Mitochondria", "Mask", "MagicMask",
            # Workbook 14 moved these three from the Bio addition pack into the DLC.
            "BloodSugar", "RNA", "MagicRNA",
        },
        "bio",
        "bio_dlc",
    ),
    "Factory": ({"Lithium", "Bomb", "FireBomb", "MagicBomb", "MagicFireBomb", "PipeBomb"}, "factory", "factory_dlc"),
    "Desert": ({"MagicCompass", "Marble", "Emerald", "Topaz", "Citron", "MagicYggdrasil"}, "desert_cards_addition", "desert_dlc"),
    "Garden": ({"MoonRock", "Avocado", "MagicPollen", "MagicAntennae", "CatEars", "Sunflower", "Beeswax", "MagicAvocado", "MagicRice", "MagicDisc", "MagicCutter", "Kale", "Daisy", "Coal", "Grass", "Candle"}, "garden", "garden_dlc"),
    "Jungle": ({"Monstera", "Dianthus", "Maple"}, "jungle", "jungle_dlc"),
    "Sewers": ({"Iodine", "Cheese", "Perfume", "AcidBomb", "Dung", "Chitin", "Whiskers", "Neem", "Basil", "Neurotoxin", "ToiletPaper", "Quartz"}, "sewers", "sewers_dlc"),
    "Void": ({"DVD", "Fan", "Capacitor", "CopperRod", "Plasma", "Attractor", "MagicSlimeBall", "MysteriousOrb", "Schizo", "IlluminatiTriangle", "VoidMark", "Cicada3301", "HeatedThorn", "MagicCopperRod", "Nut", "Comb", "Stardust", "MagicNut", "OneRing", "Eyeball", "MagicStardust", "Horn", "BloodScythe", "MagicBloodScythe", "Hexagram"}, "void", "void_dlc"),
}

PARENT_AUTHORS = {
    "Bio": "huanxiang0273, Eric",
    "Factory": "Eric",
    "Desert": "NetherDog",
    "Garden": "NetherDog",
    "Jungle": "Eric",
    "Sewers": "NetherDog",
    "Void": "Eric",
}

PARENT_PATCH_RELEASES = {
    "Ocean": "1.1.2",
    "Jungle": "1.0.2",
    "Sewers": "1.0.2",
}


def read_spec(path):
    with zipfile.ZipFile(path) as archive:
        return json.loads(archive.read("mod.json")), set(archive.namelist())


def parent_filename(family):
    return "Void Card Addition.gtnmod" if family == "Void" else f"{family} Cards Addition.gtnmod"


def test_selected_dlc_cards_are_merged_into_parent_packages():
    for family, (expected_cards, namespace, author, expected_assets) in MERGED_DLC.items():
        parent_path = MODS / parent_filename(family)
        retired_dlc_path = MODS / f"{family} Cards DLC.gtnmod"
        parent = load_mod(str(parent_path))
        assert not parent.errors, (parent_path.name, parent.errors)
        assert not retired_dlc_path.exists()
        assert expected_cards <= {card.id for card in parent.cards}
        assert parent.info.version == PARENT_PATCH_RELEASES.get(family, "1.1.0"), parent_path.name
        assert parent.info.author == author
        assert build_v2_loadout([parent]).ok

        spec, members = read_spec(parent_path)
        cards = spec["registries"]["cards"]
        merged_cards = [card for card in cards if card_record_id(card["id"]) in expected_cards]
        assert {card_record_id(card["id"]) for card in merged_cards} == expected_cards
        assert all(card["id"].startswith(f"{namespace}:") for card in merged_cards)
        assert expected_assets <= members
        with zipfile.ZipFile(parent_path) as archive:
            resource_ids = {card["id"] for card in merged_cards}
            for language in ("zh", "en", "fr", "ja"):
                locale = json.loads(archive.read(f"locales/{language}.json"))
                assert resource_ids <= set(locale.get("cards") or {})


def test_unmerged_dlc_cards_remain_in_independent_packages():
    for family, (expected_cards, namespace, mod_id) in DLC_SPLITS.items():
        parent_path = MODS / parent_filename(family)
        dlc_path = MODS / f"{family} Cards DLC.gtnmod"
        parent = load_mod(str(parent_path))
        dlc = load_mod(str(dlc_path))
        assert not parent.errors, (parent_path.name, parent.errors)
        assert not dlc.errors, (dlc_path.name, dlc.errors)

        parent_ids = {card.id for card in parent.cards}
        dlc_ids = {card.id for card in dlc.cards}
        assert dlc_ids == expected_cards
        assert parent_ids.isdisjoint(expected_cards)
        assert parent.info.version == PARENT_PATCH_RELEASES.get(family, "1.0.0"), parent_path.name
        assert parent.info.author == PARENT_AUTHORS[family]

        manifest = dlc.manifest.to_dict()
        assert manifest["id"] == mod_id
        assert manifest["resource_namespace"] == namespace
        assert manifest["dependencies"] == []
        assert manifest["optional_dependencies"] == []
        assert manifest["load_after"] == []
        assert manifest["load_before"] == []
        assert manifest["category"] == "entertainment"
        assert mod_category(dlc) == "entertainment"
        assert dlc.info.version == "1.0.0"
        assert build_v2_loadout([dlc]).ok
        assert build_v2_loadout([parent, dlc]).ok


def test_unmerged_dlc_packages_keep_card_ids_locales_and_assets_intact():
    for family, (expected_cards, namespace, _) in DLC_SPLITS.items():
        path = MODS / f"{family} Cards DLC.gtnmod"
        spec, members = read_spec(path)
        cards = spec["registries"]["cards"]
        assert {card_record_id(card["id"]) for card in cards} == expected_cards
        assert all(card["id"].startswith(f"{namespace}:") for card in cards)
        for card in cards:
            image = (card.get("assets") or {}).get("image")
            if image:
                assert image in members
        with zipfile.ZipFile(path) as archive:
            resource_ids = {card["id"] for card in cards}
            for language in ("zh", "en", "fr", "ja"):
                locale = json.loads(archive.read(f"locales/{language}.json"))
                assert resource_ids <= set(locale.get("cards") or {})


def test_each_remaining_dlc_is_adjacent_to_its_parent_and_default_disabled():
    for family in DLC_SPLITS:
        parent = parent_filename(family)
        dlc = f"{family} Cards DLC.gtnmod"
        parent_index = OFFICIAL_MOD_DISPLAY_ORDER.index(parent)
        assert OFFICIAL_MOD_DISPLAY_ORDER[parent_index + 1] == dlc
        assert GAME_JS.index(f"'{parent}'") < GAME_JS.index(f"'{dlc}'")
        assert f"'{dlc}'" in GAME_JS[GAME_JS.index("const FALLBACK_DEFAULT_DISABLED_MODS"):]


def test_merged_dlc_filenames_are_retired_but_remain_display_aliases():
    order_section = GAME_JS.split("const OFFICIAL_MOD_DISPLAY_ORDER = [", 1)[1].split("];", 1)[0]
    client_retired = GAME_JS.split("const RETIRED_OFFICIAL_MOD_FILENAMES", 1)[1].split("]);", 1)[0]
    server_retired = APP_PY.split("RETIRED_OFFICIAL_MOD_FILENAMES = {", 1)[1].split("}", 1)[0]
    alias_section = GAME_JS.split("const OFFICIAL_MOD_DISPLAY_ALIASES = [", 1)[1].split("];", 1)[0]
    for family in MERGED_DLC:
        retired = f"{family} Cards DLC.gtnmod"
        assert retired not in order_section
        assert retired in client_retired
        assert retired in server_retired
        assert retired.casefold() in alias_section


def test_resource_namespace_alias_is_reserved_for_trusted_packages():
    payload = {
        "format_version": 2,
        "manifest": {
            "id": "example_dlc",
            "resource_namespace": "example_parent",
            "name": "Example DLC",
            "version": "1.0.0",
            "api_version": "2.0",
        },
        "registries": {
            "cards": [{"id": "example_parent:card"}],
        },
    }
    trusted = validate_mod_v2(payload, allow_reserved_namespaces=True)
    community = validate_mod_v2(payload, allow_reserved_namespaces=False)
    assert trusted.ok, trusted.errors
    assert any("resource_namespace" in error for error in community.errors)


def test_short_mod_names_stay_aligned_with_display_order():
    """短名表必须与 OFFICIAL_MOD_DISPLAY_ORDER 一一对应（反馈 #80）。

    旧表漏了“工厂DLC / 虚空DLC”两项，导致从工厂DLC起整体错位：工厂DLC
    显示成「沙漠」、沙漠DLC 显示成「丛林」等，玩家在禁用模组/模组不一致
    提示里分不清哪个模组是哪个。
    """
    order_section = GAME_JS.split("const OFFICIAL_MOD_DISPLAY_ORDER = [", 1)[1].split("];", 1)[0]
    order_entries = [line.strip().rstrip(",") for line in order_section.splitlines() if line.strip()]
    short_section = GAME_JS.split("const OFFICIAL_MOD_SHORT_NAMES = {", 1)[1].split("};", 1)[0]
    assert order_entries, "client display order must list the bundled mods"
    for language in ("zh", "en", "fr", "ja"):
        row = short_section.split(f"{language}: [", 1)[1].split("]", 1)[0]
        entries = [item.strip() for item in row.split(",") if item.strip()]
        assert len(entries) == len(order_entries), (
            f"{language} 短名 {len(entries)} 项与官方模组顺序 {len(order_entries)} 项不一致"
        )
        assert all(entries), f"{language} 短名不能为空"
