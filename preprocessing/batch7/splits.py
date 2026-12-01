"""Export and check the research partitions for the v2.6.0 extension."""
import csv
import gzip
import io
import json
from collections import Counter
from pathlib import Path

from preprocessing.batch5.suggest_splits import PARTITIONS, records


YEAR_LIMITS = {
    "cornell_uscrop": (2010, 2015),
    "worldbank_wdi": (2014, 2019),
    "omni2": (2020, 2022),
}
CALO = "calochallenge2"


def calo_test_groups(root, entry):
    """Reserve 1,000 reference-file showers per incident-energy decile."""
    events = sorted((row["label"], row["group_id"]) for row in records(root, entry)
                    if row["split"] == "test")
    if len(events) != 100_000 or len({group for _, group in events}) != len(events):
        raise ValueError("Expected 100,000 distinct reference-file shower groups")
    selected = set()
    for start in range(0, len(events), 10_000):
        # Released group IDs hash the source file and event row independently of energy.
        groups = sorted(group for _, group in events[start:start + 10_000])
        selected.update(groups[:1_000])
    return selected


def balanced_groups(sizes, train_groups):
    """Keep connected groups together, assigning the largest groups first."""
    fractions = (0.70, 0.15, 0.15)
    total = sum(sizes.values())
    remaining = {split: total * fraction for split, fraction in zip(PARTITIONS, fractions)}
    assignments = dict.fromkeys(train_groups, "train")
    remaining["train"] -= sum(sizes[g] for g in train_groups)
    for group in sorted(sizes.keys() - train_groups, key=lambda group: (-sizes[group], group)):
        split = max(PARTITIONS, key=remaining.get)
        assignments[group] = split
        remaining[split] -= sizes[group]
    return assignments


def export_dataset(root, entry, writer):
    dataset = entry["dataset_id"]
    groups = {}
    test_groups = calo_test_groups(root, entry) if dataset == CALO else set()
    if set(entry["split_counts"]) == {"unassigned"} and dataset not in YEAR_LIMITS:
        sizes = Counter()
        train_groups = set()
        for row in records(root, entry):
            group = row["group_id"]
            sizes[group] += 1
            if dataset == "qm9" and row.get("freesolv_related_sample_ids"):
                train_groups.add(group)
        groups = balanced_groups(sizes, train_groups)

    counts = Counter()
    seen = set()
    group_splits = {}
    input_splits = {}
    for row in records(root, entry):
        sample = row["sample_id"]
        group = row["group_id"]
        split = row["split"]
        if dataset == CALO and split == "train":
            # Use only the publisher's training file for the validation holdout.
            split = "validation" if int(group.rsplit("/g", 1)[1], 16) % 10 == 0 else "train"
        elif dataset == CALO and split == "test":
            split = "test" if group in test_groups else "train"
        elif dataset in YEAR_LIMITS:
            year = int(str(row["time_key"])[:4])
            train_end, validation_end = YEAR_LIMITS[dataset]
            split = "train" if year <= train_end else "validation" if year <= validation_end else "test"
        elif split == "unassigned":
            split = groups[group]
        if split not in PARTITIONS or sample in seen or row["dataset_id"] != dataset:
            raise ValueError(f"Invalid record or assignment for {sample}")
        if group_splits.setdefault(group, split) != split or input_splits.setdefault(row["input_hash"], split) != split:
            raise ValueError(f"Group or visible input crosses partitions in {sample}")
        seen.add(sample)
        writer.writerow((sample, dataset, split))
        counts[split] += 1
    if sum(counts.values()) != entry["output_examples"] or set(counts) != set(PARTITIONS):
        raise ValueError(f"Incomplete partition coverage for {dataset}: {counts}")
    return {split: counts[split] for split in PARTITIONS}


def export(root, entries, output):
    output.mkdir(parents=True, exist_ok=True)
    summary = {}
    with (output / "assignments.csv.gz").open("wb") as raw:
        with gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as zipped:
            with io.TextIOWrapper(zipped, encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream, lineterminator="\n")
                writer.writerow(("sample_id", "dataset_id", "split"))
                for entry in entries:
                    summary[entry["dataset_id"]] = export_dataset(root, entry, writer)
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary
