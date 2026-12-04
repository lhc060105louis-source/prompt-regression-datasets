"""Derive validation from official training groups and audit the serialized assignments."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.read_dataset import ROOT, iter_records

SOURCES = ("asap2", "cmapss", "uci_310")
SPLITS = ("train", "validation", "test")
OUT = ROOT / "splits/official_validation"
SEED = "official-validation-v1"


def stratum(row):
    if row["dataset_id"] == "asap2":
        return row["input"]["prompt_name"]
    if row["dataset_id"] == "cmapss":
        return row["input"]["subset"]
    return "all"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def validation_groups(source):
    sizes = defaultdict(Counter)
    strata = {}
    for row in iter_records(source):
        if row["split"] == "train":
            group, bucket = row["group_id"], stratum(row)
            check(strata.setdefault(group, bucket) == bucket, "Group crosses strata")
            sizes[bucket][group] += 1
    selected = set()
    for counts in sizes.values():
        # The digest randomizes group order reproducibly, independent of row order and label.
        order = sorted(counts, key=lambda g: hashlib.sha256(f"{SEED}/{source}/{g}".encode()).digest())
        check(len(order) >= 2, "Stratum cannot support two grouped partitions")
        target = sum(counts.values()) * 0.15
        total = 0
        distances = []
        for group in order[:-1]:
            total += counts[group]
            distances.append(abs(total-target))
        n = min(range(len(distances)), key=distances.__getitem__) + 1
        selected.update(order[:n])
    return selected


def export(folder):
    with (folder / "assignments.csv.gz").open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz:
            with io.TextIOWrapper(gz, encoding="utf8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(("sample_id", "dataset_id", "split"))
                for source in SOURCES:
                    val = validation_groups(source)
                    for row in iter_records(source):
                        split = row["split"]
                        if split == "train" and row["group_id"] in val:
                            split = "validation"
                        writer.writerow((row["sample_id"], source, split))


def semantic_keys(row):
    source = row["dataset_id"]
    if source == "asap2":
        essay = unicodedata.normalize("NFKC", row["input"]["essay"]).casefold()
        yield "essay", hashlib.sha256(" ".join(essay.split()).encode()).digest()
    if source == "cmapss":
        yield "engine", row["entity_id"]
        check("history_start_row" in row["source_refs"][0], "Missing sensor interval")
    for ref in row["source_refs"]:
        key = ref["file"], ref["row"]
        yield "source_row", key
        if source == "uci_310":
            yield "session", (ref["user_id"], ref["phone_id"], int(ref["unix_time"]) // 86400)
        if source == "cmapss" and "history_start_row" in ref:
            for line in range(ref["history_start_row"], ref["history_end_row"]+1):
                yield "sensor_row", (ref["file"], line)


def audit(folder):
    mapping = {s: {} for s in SOURCES}
    with gzip.open(folder / "assignments.csv.gz", "rt", encoding="utf8", newline="") as stream:
        for item in csv.DictReader(stream):
            sample, source, split = (item[k] for k in ("sample_id", "dataset_id", "split"))
            check(split in SPLITS and sample not in mapping[source] and sample.startswith(source + "/"), sample)
            mapping[source][sample] = split
    manifest = json.loads((ROOT / "manifest.json").read_bytes())
    entries = {e.get("dataset_id"): e for e in manifest["datasets"]}
    summary, report = {}, {}
    for source in SOURCES:
        indexes = defaultdict(dict)
        counts, official = Counter(), Counter()
        tasks, strata = defaultdict(Counter), defaultdict(Counter)
        for row in iter_records(source):
            sample = row["sample_id"]
            split = mapping[source].pop(sample)
            original = row["split"]
            check(original in ("train", "test") and (original == "test") == (split == "test"), sample)
            counts[split] += 1
            official[original] += 1
            tasks[row["task_id"]][split] += 1
            strata[stratum(row)][split] += 1
            visible = json.dumps(row["input"], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            keys = [("visible_input", hashlib.sha256(visible.encode()).digest()), ("published_group", row["group_id"])]
            for kind, key in (*keys, *semantic_keys(row)):
                check(indexes[kind].setdefault(key, split) == split, f"Cross-split {kind}: {sample}")
        check(not mapping[source] and dict(official) == entries[source]["split_counts"], f"Coverage: {source}")
        check(len(tasks) == entries[source]["task_count"] and all(set(c) == set(SPLITS) for c in tasks.values()),
              f"Missing task partition: {source}")
        summary[source] = {s: counts[s] for s in SPLITS}
        report[source] = dict(official_counts=dict(official), test_membership_changes=0, tasks=dict(tasks),
                              strata=dict(strata), distinct_keys_checked={k: len(v) for k, v in indexes.items()},
                              cross_partition_keys={k: 0 for k in indexes})
    return {"summary.json": summary, "audit.json": report}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        for name, result in audit(OUT).items():
            check(result == json.loads((OUT / name).read_bytes()), f"Saved report mismatch: {name}")
    else:
        OUT.mkdir(exist_ok=True, parents=True)
        with TemporaryDirectory(dir=OUT) as tmp:
            folder = Path(tmp)
            export(folder)
            for name, result in audit(folder).items():
                (folder / name).write_bytes((json.dumps(result, indent=2, ensure_ascii=False)+"\n").encode())
            for path in folder.iterdir():
                path.replace(OUT / path.name)
    print((OUT / "summary.json").read_text(encoding="utf8"))
