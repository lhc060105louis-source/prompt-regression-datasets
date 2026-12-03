"""Build suggestions from released v2.6 shards. Run as a module from the repo root."""
import csv
import gzip
import io
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from preprocessing.batch5.suggest_splits import PARTITIONS, records
from preprocessing.batch7.splits import balanced_groups

ROOT = Path(__file__).resolve().parents[2]
DEST = ROOT / "splits/legacy41"
TIME = {
    "uci_597": "production date", "uci_275": "rental day",
    "uci_492": "traffic date", "uci_560": "rental day",
    "uci_374": "measurement day", "uci_501": "common date across stations",
    "uci_551": "source year across both emissions targets",
    "uci_332": "publication date", "fred_md": "target month across both series",
    "uci_487": "experiment file in measurement-time order",
}
GROUP = {
    "uci_165": "concrete recipe across ages", "uci_242": "building geometry across both targets",
    "uci_294": "recorded operating inputs (no timestamp)", "uci_291": "airfoil and flow condition",
    "uci_243": "hull geometry", "uci_1": "recorded physical inputs (no animal ID)",
    "uci_9": "recorded car name", "uci_477": "recorded property descriptors across transactions",
    "uci_29": "core hardware configuration", "uci_87": "motor and screw combination",
    "uci_464": "normalized composition", "uci_504": "molecular descriptors (no molecule ID)",
    "uci_186": "physicochemical inputs and wine type (no bottle ID)",
    "uci_320": "published student matching proxy across courses", "uci_189": "participant across both outcomes",
    "uci_10": "vehicle configuration", "uci_265": "recorded descriptors (no protein ID)",
    "uci_440": "kernel tile family (MWG, NWG, KWG)", "uci_555": "linked listings, property proxies and text",
    "uci_162": "spatial grid cell", "uci_925": "subject across devices",
    "empathy": "response session and normalized essay across outcomes", "freesolv": "scaffold with QM9 train constraints",
    "gb1": "observed variant identity within one assay", "jdft2d": "reduced composition",
    "camels_gb": "entire catchment across all observation windows", "uci_713": "bidder capacity configuration",
    "uci_335": "source video", "uci_1186": "Agriblock", "sdss_dr17": "sky cell and object",
    "faostat_qcl": "reporting area across crops and years",
}


def dataset_id(entry):
    return entry.get("dataset_id", f"uci_{entry.get('uci_id')}")


def entries():
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    selected = [e for e in manifest["datasets"] if int(e["batch"]) <= 4
                and set(e.get("split_counts", {"unassigned": 0})) == {"unassigned"}]
    if {dataset_id(e) for e in selected} != TIME.keys() | GROUP.keys() or len(selected) != 41:
        raise ValueError("The unassigned legacy source list changed")
    return manifest, selected


def qm9_links(manifest):
    entry = next(e for e in manifest["datasets"] if dataset_id(e) == "qm9")
    with gzip.open(ROOT / "splits/batch7/assignments.csv.gz", "rt", encoding="utf8") as stream:
        assigned = {r["sample_id"]: r["split"] for r in csv.DictReader(stream) if r["dataset_id"] == "qm9"}
    links = set()
    for row in records(ROOT, entry):
        related = row.get("freesolv_related_sample_ids", [])
        if related and assigned[row["sample_id"]] != "train":
            raise ValueError("An existing QM9 relative is outside train")
        links.update(related)
    if not links:
        raise ValueError("Missing expected FreeSolv links")
    return links


def identity(row):
    source = row["dataset_id"]
    data = row["input"]
    if source == "uci_87":
        return data["motor"], data["screw"]
    if source == "uci_440":
        return data["MWG"], data["NWG"], data["KWG"]
    if source == "faostat_qcl":
        return row["entity_id"].split("/")[0]
    # Future observations at known stations are part of Beijing's time-holdout design.
    if source != "uci_501":
        return row.get("entity_id")


def time_block(row):
    source = row["dataset_id"]
    key = str(row["time_key"])
    if source == "uci_551":
        return key[:4]
    if source in {"fred_md", "uci_487"}:
        return key
    return key[:10]


class Groups:
    """Join published groups when additional entity keys or visible inputs coincide."""
    def __init__(self):
        self.parent = {}

    def root(self, group):
        parent = self.parent
        while group in parent:
            if parent[group] in parent:
                parent[group] = parent[parent[group]]
            group = parent[group]
        return group

    def join(self, a, b):
        a, b = self.root(a), self.root(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)


def chronological(sizes, bounds):
    # A component spanning two timestamps forbids any cut inside its interval.
    blocks = []
    for group in sorted(bounds, key=bounds.get):
        start, end = bounds[group]
        if not blocks or start > blocks[-1][0]:
            blocks.append([end, [], 0])
        block = blocks[-1]
        block[0] = max(end, block[0])
        block[1].append(group)
        block[2] += sizes[group]
    if len(blocks) < 3:
        raise ValueError("Fewer than three disjoint chronological blocks")
    total = sum(sizes.values())
    cumulative = []
    count = 0
    for _, _, size in blocks:
        count += size
        cumulative.append(count)
    first = min(range(len(blocks)-2), key=lambda i: abs(cumulative[i] - .70*total))
    second = min(range(first+1, len(blocks)-1), key=lambda i: abs(cumulative[i] - .85*total))
    return {group: PARTITIONS[int(i > first) + int(i > second)]
            for i, (_, groups, _) in enumerate(blocks) for group in groups}


def build_source(entry, links, writer):
    source = dataset_id(entry)
    groups = Groups()
    by_input, by_identity, items = {}, {}, []
    matched = set()
    for row in records(ROOT, entry):
        group, sample = row["group_id"], row["sample_id"]
        if row["split"] != "unassigned" or row["dataset_id"] != source or not group:
            raise ValueError(f"Unexpected source record {sample}")
        key = identity(row)
        if key is not None:
            groups.join(group, by_identity.setdefault(key, group))
        groups.join(group, by_input.setdefault(row["input_hash"], group))
        if source == "freesolv" and sample in links:
            matched.add(sample)
        items.append((sample, group, time_block(row) if source in TIME else None))
    sizes, bounds, pinned = Counter(), {}, set()
    for sample, group, stamp in items:
        root = groups.root(group)
        sizes[root] += 1
        if stamp is not None:
            start, end = bounds.get(root, (stamp, stamp))
            bounds[root] = min(stamp, start), max(stamp, end)
        if sample in matched:
            pinned.add(root)
    if source == "freesolv" and matched != links:
        raise ValueError("FreeSolv and QM9 sample IDs differ")
    assignment = chronological(sizes, bounds) if bounds else balanced_groups(sizes, pinned)
    counts = Counter()
    for sample, group, _ in items:
        split = assignment[groups.root(group)]
        writer.writerow((sample, source, split))
        counts[split] += 1
    if set(counts) != set(PARTITIONS) or sum(counts.values()) != entry["output_examples"]:
        raise ValueError(f"Incomplete split for {source}: {counts}")
    return {split: counts[split] for split in PARTITIONS}


def save_json(path, value):
    path.write_bytes((json.dumps(value, indent=2, ensure_ascii=False)+"\n").encode())


def build():
    manifest, selected = entries()
    links = qm9_links(manifest)
    DEST.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=DEST) as tmp:
        path = Path(tmp) / "assignments.csv.gz"
        with path.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
            with io.TextIOWrapper(gz, encoding="utf8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(("sample_id", "dataset_id", "split"))
                summary = {}
                for entry in selected:
                    source = dataset_id(entry)
                    summary[source] = build_source(entry, links, writer)
                    print(source, summary[source], flush=True)
        save_json(Path(tmp) / "summary.json", summary)
        path.replace(DEST / path.name)
        (Path(tmp) / "summary.json").replace(DEST / "summary.json")


if __name__ == "__main__":
    build()
