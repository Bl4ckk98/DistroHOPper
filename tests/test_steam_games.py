"""Installed Steam games, chosen one by one."""

from __future__ import annotations

from pathlib import Path

from conftest import needs
from distrohopper.core.model import Plan
from distrohopper.engine import runs
from distrohopper.modules.homedata import SteamGamesModule, steam_games
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target

LIB = ".local/share/Steam/steamapps"


def _game(home: Path, appid: str, name: str, folder: str, size: int) -> None:
    lib = home / LIB
    (lib / "common" / folder).mkdir(parents=True, exist_ok=True)
    (lib / "common" / folder / "game.bin").write_bytes(b"x" * size)
    (lib / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"installdir"\t\t"{folder}"\n'
        f'\t"SizeOnDisk"\t\t"{size}"\n\t"InstalledDepots"\n\t{{\n\t\t"name"\t\t"not this one"\n\t}}\n}}\n'
    )


def _home(root: Path) -> Path:
    _game(root, "620", "Portal 2", "Portal 2", 300)
    _game(root, "620980", "Beat Saber", "Beat Saber", 500)
    (root / LIB / "workshop/content/620/1").mkdir(parents=True)
    (root / LIB / "workshop/content/620/1/map.bsp").write_text("map")
    (root / LIB / "shadercache/620").mkdir(parents=True)
    return root


def test_a_library_opens_into_its_games(tmp_path, make_context):
    home = _home(tmp_path / "home")
    section = SteamGamesModule().export_inventory(make_context(home), False)
    assert section.item(LIB).data["children"] is True
    games = steam_games(home, LIB)
    assert [(g.id, g.label, g.size) for g in games] == [
        (f"{LIB}/620980", "Beat Saber", 500),
        (f"{LIB}/620", "Portal 2", 300),
    ]


def test_roots_of_one_game(tmp_path, make_context):
    ctx = make_context(_home(tmp_path / "home"))
    roots, _extra = SteamGamesModule().roots_for(ctx, [f"{LIB}/620"])
    assert roots == [f"{LIB}/appmanifest_620.acf", f"{LIB}/common/Portal 2", f"{LIB}/workshop/content/620"]
    assert SteamGamesModule().roots_for(ctx, [LIB])[0] == [LIB]  # the whole library, as before


@needs("rsync")
def test_copy_and_restore_one_game(tmp_path, make_context):
    home = _home(tmp_path / "old" / "ada")
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(home, host="vecchio")
    inv = runs.export_inventory(ctx)
    plan = Plan("export")
    plan.select("steamgames", LIB, False)
    plan.select("steamgames", f"{LIB}/620", True)
    out = runs.run_export(
        ctx, runs.ExportRequest(target=Target(str(disk)), plan=plan, backend="mirror", secrets="plain", inventory=inv)
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    data = disk / "distrohopper-vecchio/data/steamgames" / LIB
    assert (data / "common/Portal 2/game.bin").is_file() and (data / "appmanifest_620.acf").is_file()
    assert not (data / "common/Beat Saber").exists() and not (data / "shadercache").exists()

    new = tmp_path / "new" / "ada"
    new.mkdir(parents=True)
    rctx = make_context(new, host="nuovo")
    reader = runs.open_copy(rctx, scan_folder(disk)[0])
    rinv = runs.restore_inventory(rctx, reader)
    assert [(i.id, i.label) for i in rinv.section("steamgames").items] == [(f"{LIB}/620", "Portal 2")]
    rplan = Plan("restore")
    rplan.select("steamgames", f"{LIB}/620")  # the section is off by default
    rout = runs.run_restore(rctx, reader, rplan)
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]
    assert (new / LIB / "common/Portal 2/game.bin").is_file()
    assert (new / LIB / "workshop/content/620/1/map.bsp").is_file()
    assert not (new / LIB / "common/Beat Saber").exists()
