"""Distrobox containers and podman volumes."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from distrohopper.core.i18n import _
from distrohopper.core.model import Default, Group, Item, Section
from distrohopper.engine.context import RunContext
from distrohopper.modules.base import Module, record
from distrohopper.storage.base import CopyReader, CopyWriter


def manager(ctx: RunContext) -> str:
    return "podman" if ctx.runner.which("podman") else "docker" if ctx.runner.which("docker") else ""


def list_containers(ctx: RunContext) -> list[dict[str, Any]]:
    """Distrobox containers of the user: name, image."""
    m = manager(ctx)
    if not m:
        return []
    res = ctx.runner.query([m, "ps", "-a", "--filter", "label=manager=distrobox", "--format", "{{.Names}}\t{{.Image}}"])
    out = []
    for line in res.lines():
        name, _sep, image = line.partition("\t")
        if name and image:
            out.append({"name": name, "image": image, "root": False})
    return out


def image_tag(name: str) -> str:
    safe = re.sub(r"[^a-z0-9._-]", "-", name.lower())
    return f"localhost/distrohopper-{safe}:latest"


class ContainersModule(Module):
    id = "containers"
    group = Group.APPS
    export_order = 80
    restore_order = 120

    def title(self) -> str:
        return _("Containers and volumes")

    def description(self) -> str:
        return _(
            "Distrobox containers, complete with the programs installed inside, and podman volumes with their data."
        )

    def export_inventory(self, ctx: RunContext, sizes_wanted: bool) -> Section | None:
        m = manager(ctx)
        if not m:
            return None
        section = self.section()
        for c in list_containers(ctx):
            section.add(
                Item(
                    f"dbx:{c['name']}",
                    _("Container {name}: create it again ({image})").format(name=c["name"], image=c["image"]),
                    None,
                    Default.ON,
                    _(
                        "Only its name and image: it comes back empty. Choose the next item to keep the programs "
                        "installed in it too. Without both, it is not created again."
                    ),
                )
            )
            section.add(
                Item(
                    f"img:{c['name']}",
                    _("Container {name}: also the programs installed in it").format(name=c["name"]),
                    None,
                    Default.OFF,
                    _("The whole container is saved: it takes more space, but nothing has to be installed again."),
                )
            )
        if m == "podman":
            for v in ctx.runner.query(["podman", "volume", "ls", "--format", "{{.Name}}"]).lines():
                anonymous = bool(re.fullmatch(r"[0-9a-f]{64}", v))
                label = _("Anonymous volume {id}").format(id=v[:12]) if anonymous else _("Volume {name}").format(name=v)
                note = (
                    _("A volume created automatically by a container.")
                    if anonymous
                    else _("Data of a container (for example a database).")
                )
                section.add(Item(f"vol:{v}", label, None, Default.OFF if anonymous else Default.ON, note))
        return section if section.items else None

    def export_estimate(self, ctx: RunContext, items: list[str], writer: CopyWriter) -> int | None:
        return None  # images are only measured while they are written

    def export_run(self, ctx: RunContext, items: list[str], writer: CopyWriter, manifest: dict[str, Any]) -> None:
        m = manager(ctx)
        if not m:
            return
        streams = manifest.setdefault("streams", {})
        saved = []
        for item in items:
            ctx.events.check_cancel()
            kind, _sep, name = item.partition(":")
            if kind == "img":
                tag = image_tag(name)
                if not ctx.runner.run([m, "container", "commit", name, tag]).ok:
                    ctx.events.warning(_("Container {name} not saved").format(name=name))
                    continue
                rel = f"containers/{name}.tar"
                ok = writer.put_stream(rel, [m, "save", tag], ctx.runner)
                ctx.runner.run([m, "rmi", tag])
            elif kind == "vol" and m == "podman":
                rel = f"containers/volumes/{name}.tar"
                ok = writer.put_stream(rel, ["podman", "volume", "export", name], ctx.runner)
            else:
                continue
            if ok:
                streams[rel] = {"saved": time.time()}
                saved.append({"id": item, "label": name})
                ctx.events.ok(
                    _("Container {name}").format(name=name) if kind == "img" else _("Volume {name}").format(name=name)
                )
            else:
                ctx.events.warning(_("{name}: not saved").format(name=name))
        record(manifest, self.id, [], saved)

    # ------------------------------------------------------------ restore

    def restore_inventory(self, ctx: RunContext, copy: CopyReader) -> Section | None:
        try:
            boxes = json.loads((ctx.lists / "distrobox.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            boxes = []
        saved = copy.categories().get(self.id, {}).get("items") or []
        volumes = [s["id"][4:] for s in saved if s.get("id", "").startswith("vol:")]
        if not boxes and not volumes:
            return None
        section = self.section()
        streams = copy.manifest.get("streams") or {}
        for b in boxes:
            has_image = f"containers/{b['name']}.tar" in streams
            label = _("{name} ({image}), with the programs installed") if has_image else _("{name} ({image})")
            section.add(
                Item(
                    f"dbx:{b['name']}",
                    label.format(name=b["name"], image=b["image"]),
                    None,
                    note=""
                    if has_image
                    else _("It is created again from the original image: reinstall the programs inside."),
                )
            )
        for v in volumes:
            section.add(Item(f"vol:{v}", _("Volume {name}").format(name=v), None))
        return section

    def restore_run(self, ctx: RunContext, items: list[str], copy: CopyReader) -> None:
        m = manager(ctx)
        if not m:
            if ctx.dry_run:
                ctx.events.ok(
                    _("Containers would be created again: {list}").format(
                        list=", ".join(i.split(":", 1)[1] for i in items)
                    )
                )
            else:
                ctx.events.warning(_("podman is not installed: containers were not created again"))
            return
        try:
            boxes = {b["name"]: b for b in json.loads((ctx.lists / "distrobox.json").read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            boxes = {}
        clean = False
        for item in items:
            ctx.events.check_cancel()
            kind, _sep, name = item.partition(":")
            if kind == "dbx":
                box = boxes.get(name)
                if not box:
                    continue
                if not ctx.runner.which("distrobox"):
                    ctx.events.warning(
                        _("distrobox is not installed: container {name} was not created").format(name=name)
                    )
                    continue
                if ctx.runner.query([m, "container", "inspect", name]).ok:
                    ctx.events.info(_("Container {name} already exists").format(name=name))
                    continue
                image = box["image"]
                rel = f"containers/{name}.tar"
                if copy.has_stream(rel) and (ctx.dry_run or copy.get_stream(rel, [m, "load"], ctx.runner)):
                    image = image_tag(name)
                else:
                    clean = True
                if ctx.runner.run(["distrobox", "create", "--yes", "--name", name, "--image", image]).ok:
                    ctx.events.ok(_("Container {name}").format(name=name))
                else:
                    ctx.events.warning(_("Container {name} was not created").format(name=name))
            elif kind == "vol":
                if m != "podman":
                    continue
                if ctx.dry_run:
                    ctx.events.ok(_("Volume {name}").format(name=name))
                    continue
                if not ctx.runner.query(["podman", "volume", "exists", name]).ok:
                    ctx.runner.run(["podman", "volume", "create", name])
                if copy.get_stream(
                    f"containers/volumes/{name}.tar", ["podman", "volume", "import", name, "-"], ctx.runner
                ):
                    ctx.events.ok(_("Volume {name}").format(name=name))
                else:
                    ctx.events.warning(_("Volume {name} was not imported").format(name=name))
        if clean:
            ctx.events.manual(
                _("Containers created from their original image are empty: reinstall the programs you used inside.")
            )


MODULES = [ContainersModule()]
