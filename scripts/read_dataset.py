"""Stream the distributed release with Python's standard library only."""
import gzip,json,pathlib
import csv
ROOT=pathlib.Path(__file__).resolve().parents[1]
def iter_records(dataset_id=None,root=ROOT):
    root=pathlib.Path(root)
    manifest=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    selected=[d for d in manifest['datasets'] if dataset_id is None or dataset_id==d.get("dataset_id", "uci_"+str(d.get("uci_id")))]
    if not selected:raise ValueError(f'Unknown dataset_id: {dataset_id}')
    for dataset in selected:
        for shard in dataset['files']:
            with gzip.open(root/shard['path'],'rt',encoding='utf-8') as f:
                for line in f:yield json.loads(line)


def iter_legacy_split(dataset_id, split, *, strict_windows=True, root=ROOT):
    """Read one of the 41 legacy sources with its suggested split applied.

    Strict mode also omits FRED validation/test windows that touch the previous
    partition. Set strict_windows=False for rolling one-step evaluation.
    """
    return _iter_assigned_split(dataset_id, split, pathlib.Path(root), "legacy41", strict_windows)


def iter_official_holdout(dataset_id, split, *, root=ROOT):
    """Read ASAP2, C-MAPSS or UJI with validation held out from official training."""
    return _iter_assigned_split(dataset_id, split, pathlib.Path(root), "official_validation", False)


def _iter_assigned_split(dataset_id, split, root, collection, strict_windows):
    folder = root / "splits" / collection
    counts = json.loads((folder / "summary.json").read_bytes())
    if dataset_id not in counts or split not in counts[dataset_id]:
        raise ValueError(f"Unknown {collection} source or split: {dataset_id}, {split}")
    selected = set()
    with gzip.open(folder / "assignments.csv.gz", "rt", encoding="utf8", newline="") as stream:
        for item in csv.DictReader(stream):
            if item["dataset_id"] == dataset_id:
                if item["split"] == split:
                    selected.add(item["sample_id"])
            elif selected:
                break
    if len(selected) != counts[dataset_id][split]:
        raise ValueError(f"Assignment count mismatch for {dataset_id}/{split}")
    if dataset_id == "fred_md" and strict_windows:
        with (folder / "fred_strict_exclusions.csv").open(encoding="utf8", newline="") as stream:
            selected.difference_update(r["sample_id"] for r in csv.DictReader(stream) if r["split"] == split)
    for row in iter_records(dataset_id, root):
        if row["sample_id"] in selected:
            selected.remove(row["sample_id"])
            row["split"] = split
            yield row
    if selected:
        raise ValueError(f"Missing records for {dataset_id}/{split}")
