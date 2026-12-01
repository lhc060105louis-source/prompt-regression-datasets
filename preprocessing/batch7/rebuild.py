"""Rebuild v2.6.0 datasets in a scratch directory and compare released records and splits."""
import argparse
import gzip
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from preprocessing.batch4.package import package
from preprocessing.batch5.rebuild import fetch, sha256
from preprocessing.batch7.splits import export


def prepare_source(work, item):
    relative = Path(item["relativepath"])
    target = work / relative
    snapshot = ROOT / item["snapshot_gzip"] if "snapshot_gzip" in item else None
    if not target.exists() and snapshot is not None and snapshot.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        pending = target.with_suffix(target.suffix + ".partial")
        with gzip.open(snapshot, "rb") as source, pending.open("wb") as out:
            shutil.copyfileobj(source, out)
        if sha256(pending) != item["sha256"]:
            raise ValueError(f"Bundled snapshot digest mismatch: {snapshot}")
        pending.replace(target)
    fetch(work, item)


def rebuild(work):
    from preprocessing.batch7 import astronomy, economy, engineering

    entries = [entry for entry in json.loads((ROOT / "manifest.json").read_text())["datasets"]
               if entry.get("batch") == 7]
    if not entries:
        raise ValueError("No batch 7 entries in release manifest")
    candidates = work / "candidates"
    candidates.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        inventory = ROOT / "sources" / entry["dataset_id"] / "source_manifest.json"
        for item in json.loads(inventory.read_text())["files"]:
            prepare_source(work, item)
    for builder in (engineering, astronomy, economy):
        builder.build(work, candidates)
    for entry in entries:
        folder = Path(entry["files"][0]["path"]).parent.name
        slug = folder[len(entry["dataset_id"]) + 1:]
        package(work, slug, batch=7, version="2.6.0")
        stats = json.loads((work / "stats" / f"{slug}.json").read_text())
        if stats["uncompressed_sha256"] != entry["uncompressed_sha256"]:
            raise ValueError(f"Rebuilt records differ from release: {slug}")

    economy.archive_wdi(work)
    output = work / "splits" / "batch7"
    summary = export(work / "publish", entries, output)
    released = ROOT / "splits" / "batch7"
    if summary != json.loads((released / "summary.json").read_text()):
        raise ValueError("Partition totals differ from the release")
    with gzip.open(output / "assignments.csv.gz", "rb") as rebuilt, \
            gzip.open(released / "assignments.csv.gz", "rb") as reference:
        while True:
            chunk = rebuilt.read(1 << 20)
            if chunk != reference.read(1 << 20):
                raise ValueError("Split assignments differ from the release")
            if not chunk:
                break
    print(f"Verified {len(entries)} datasets and their assignments.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path, help="Scratch directory for pinned inputs and reconstructed records")
    rebuild(parser.parse_args().work.resolve())
