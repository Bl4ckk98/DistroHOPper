"""Steam: the account, the Proton prefixes, the added Proton versions and the program are separate choices."""

from __future__ import annotations

from pathlib import Path

from conftest import needs
from distrohopper.core.model import Plan
from distrohopper.engine import runs
from distrohopper.modules.homedata import GamesModule
from distrohopper.storage import scan_folder
from distrohopper.storage.target import Target

STEAM = ".local/share/Steam"
PREFIXES = f"steam-prefixes:{STEAM}"
PROTON = f"steam-proton:{STEAM}"
PROGRAM = f"steam-program:{STEAM}"


def _home(root: Path) -> Path:
    for rel, size in {
        f"{STEAM}/config/loginusers.vdf": 10,
        f"{STEAM}/config/htmlcache/Cookies": 4000,
        f"{STEAM}/userdata/1/config/localconfig.vdf": 20,
        f"{STEAM}/userdata/1/760/remote/620/screenshots/a.jpg": 70,
        f"{STEAM}/local.vdf": 30,
        f"{STEAM}/logs/content_log.txt": 5000,
        f"{STEAM}/core.4430": 9000,
        f"{STEAM}/steamapps/libraryfolders.vdf": 40,
        f"{STEAM}/steamapps/common/Game/game.bin": 7000,
        f"{STEAM}/steamapps/compatdata/620/pfx/user.reg": 300,
        f"{STEAM}/compatibilitytools.d/GE-Proton10/proton": 600,
        f"{STEAM}/steamrt64/pv-runtime/files.tar": 8000,
        f"{STEAM}/package/steam_client_ubuntu12.zip": 6000,
        f"{STEAM}/steamclient64.dll": 3000,
        f"{STEAM}/appcache/librarycache/620/header.jpg": 2000,
        ".steam/registry.vdf": 50,
    }.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
    return root


def test_steam_is_offered_in_four_parts(tmp_path, make_context):
    ctx = make_context(_home(tmp_path / "home"))
    items = {i.id: i for i in GamesModule().export_inventory(ctx, True).items}
    assert set(items) == {STEAM, PREFIXES, PROTON, PROGRAM}
    # The account and the settings: no games, prefixes, Proton versions, program, logs, caches, core dumps.
    assert 0 < items[STEAM].size < 1000
    assert items[PREFIXES].size >= 300
    assert items[PROTON].size >= 600
    assert items[PROGRAM].size >= 8000 + 6000 + 3000 + 2000


def test_roots_and_excludes_of_the_chosen_parts(tmp_path, make_context):
    ctx = make_context(_home(tmp_path / "home"))
    games = GamesModule()
    roots, extra = games.roots_for(ctx, [STEAM, PREFIXES, PROTON, PROGRAM])
    assert roots == [STEAM, ".steam/registry.vdf"] and extra == []
    roots, extra = games.roots_for(ctx, [STEAM])
    assert roots == [STEAM, ".steam/registry.vdf"]
    assert extra[:2] == [f"/{STEAM}/steamapps/compatdata/", f"/{STEAM}/compatibilitytools.d/"]
    assert f"/{STEAM}/steamrt64/" in extra and f"/{STEAM}/*.dll" in extra
    assert games.roots_for(ctx, [PREFIXES]) == ([f"{STEAM}/steamapps/compatdata"], [])
    roots, _extra = games.roots_for(ctx, [PROGRAM])
    assert set(roots) == {
        f"{STEAM}/{p}" for p in ("steamrt64", "package", "steamclient64.dll", "appcache/librarycache")
    }


class _Copy:
    def __init__(self, items: list[str], roots: list[str], parts: dict | None = None):
        self.saved = {"games": {"items": [{"id": i} for i in items], "roots": roots, "steam_parts": parts or {}}}

    def categories(self):
        return self.saved

    def roots(self, category):
        return self.saved[category]["roots"]


def test_older_copies_restore_the_whole_steam_folder(tmp_path, make_context):
    ctx = make_context(tmp_path / "home")
    games = GamesModule()
    old = _Copy([STEAM], [STEAM])
    assert games.restore_roots(ctx, [STEAM], old) == [STEAM]
    assert games.restore_item_excludes(ctx, [STEAM], old) == []
    new = _Copy([STEAM, PREFIXES, PROTON], [STEAM, ".steam/registry.vdf"])
    assert games.restore_roots(ctx, [STEAM, PROTON], new) == [STEAM, ".steam/registry.vdf"]
    assert games.restore_item_excludes(ctx, [STEAM, PROTON], new) == [f"/{STEAM}/steamapps/compatdata/"]


@needs("rsync")
def test_copy_steam_and_restore_only_some_parts(tmp_path, make_context):
    home = _home(tmp_path / "old" / "ada")
    disk = tmp_path / "disk"
    disk.mkdir()
    ctx = make_context(home, host="vecchio")
    inv = runs.export_inventory(ctx)
    plan = Plan("export")
    for item in (STEAM, PREFIXES, PROTON, PROGRAM):
        plan.select("games", item)
    out = runs.run_export(
        ctx, runs.ExportRequest(target=Target(str(disk)), plan=plan, backend="mirror", secrets="plain", inventory=inv)
    )
    assert out.status in ("ok", "warning"), [n.text for n in out.report.errors]
    data = disk / "distrohopper-vecchio/data/games"
    assert (data / STEAM / "config/loginusers.vdf").is_file() and (data / ".steam/registry.vdf").is_file()
    assert (data / STEAM / "userdata/1/760/remote/620/screenshots/a.jpg").is_file()
    assert (data / STEAM / "steamapps/compatdata/620/pfx/user.reg").is_file()
    assert (data / STEAM / "steamrt64/pv-runtime/files.tar").is_file()  # the program is kept, as its own item
    for junk in ("logs", "config/htmlcache", "core.4430", "steamapps/common"):
        assert not (data / STEAM / junk).exists(), junk

    new = tmp_path / "new" / "ada"
    new.mkdir(parents=True)
    rctx = make_context(new, host="nuovo")
    reader = runs.open_copy(rctx, scan_folder(disk)[0])
    rinv = runs.restore_inventory(rctx, reader)
    assert {i.id for i in rinv.section("games").items} == {STEAM, PREFIXES, PROTON, PROGRAM}
    rplan = Plan("restore")
    for item, on in ((STEAM, True), (PREFIXES, False), (PROTON, True), (PROGRAM, False)):
        rplan.select("games", item, on)
    rout = runs.run_restore(rctx, reader, rplan)
    assert rout.status in ("ok", "warning"), [n.text for n in rout.report.errors]
    assert (new / STEAM / "config/loginusers.vdf").is_file() and (new / ".steam/registry.vdf").is_file()
    assert (new / STEAM / "compatibilitytools.d/GE-Proton10/proton").is_file()
    assert not (new / STEAM / "steamapps/compatdata").exists()
    assert not (new / STEAM / "steamrt64").exists() and not (new / STEAM / "steamclient64.dll").exists()

    # Only the program, from the same copy, on a third computer.
    third = tmp_path / "third" / "ada"
    third.mkdir(parents=True)
    tctx = make_context(third, host="terzo")
    reader = runs.open_copy(tctx, scan_folder(disk)[0])
    runs.restore_inventory(tctx, reader)
    tplan = Plan("restore")
    tplan.select("games", PROGRAM)
    tout = runs.run_restore(tctx, reader, tplan)
    assert tout.status in ("ok", "warning"), [n.text for n in tout.report.errors]
    assert (third / STEAM / "steamrt64/pv-runtime/files.tar").is_file()
    assert not (third / STEAM / "config").exists()
