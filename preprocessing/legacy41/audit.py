"""Read the exported CSVs and published shards independently of the allocation."""
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from itertools import groupby

from preprocessing.legacy41.splits import (
    ROOT, DEST, GROUP, TIME, PARTITIONS, dataset_id, entries, identity, records, save_json, time_block,
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def table(path):
    with gzip.open(path, "rt", encoding="utf8", newline="") as stream:
        for source, lines in groupby(csv.DictReader(stream), key=lambda r: r["dataset_id"]):
            mapping = {}
            for line in lines:
                sample, split = line["sample_id"], line["split"]
                require(sample not in mapping and split in PARTITIONS, f"Invalid CSV entry {sample}")
                mapping[sample] = split
            yield source, mapping


def interval(ranges, key, value):
    lo, hi = ranges.get(key, (value, value))
    ranges[key] = min(lo, value), max(hi, value)


def unique(index, key, split, sample):
    require(index.setdefault(key, split) == split, f"Cross-partition key at {sample}: {key}")


def fingerprint(data):
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(canonical.encode()).digest()


def audit():
    manifest, selected = entries()
    legacy = {dataset_id(e) for e in selected}
    all_entries = {dataset_id(e): e for e in manifest["datasets"]}
    source_numbers = {source: i for i, source in enumerate(all_entries)}
    summary = json.loads((DEST / "summary.json").read_bytes())
    # One positive integer per distinct input records its first source and split mask.
    owners, shared_inputs = {}, {}
    covered, cross_links, free_splits = set(), {}, {}
    details, embargo = {}, []
    paths = [DEST / "assignments.csv.gz", *(ROOT / f"splits/batch{i}/assignments.csv.gz" for i in (5, 6, 7))]

    def inspect(source, mapping):
        require(source not in covered, f"Repeated source in assignment files: {source}")
        covered.add(source)
        old = source in legacy
        number = source_numbers[source]
        counts, tasks = Counter(), defaultdict(Counter)
        groups, identities, hashes, source_rows = {}, {}, {}, {}
        ranges, articles, dates = {}, defaultdict(set), defaultdict(set)
        entry = all_entries[source]
        meta_path = (ROOT / entry["files"][0]["path"]).with_name("metadata.json")
        excluded = set(json.loads(meta_path.read_bytes()).get("excluded_input_columns", []))
        visible_excluded = set()
        fred = []
        windows = 0
        for row in records(ROOT, entry):
            sample = row["sample_id"]
            split = mapping.pop(sample) if mapping is not None else row["split"]
            require(row["dataset_id"] == source and split in PARTITIONS, f"Missing split: {sample}")
            counts[split] += 1
            digest = fingerprint(row["input"])
            mask = 1 << PARTITIONS.index(split)
            owner = owners.setdefault(digest, (number << 3) | mask)
            if owner >> 3 != number:
                sharing = shared_inputs.setdefault(digest, {owner >> 3: owner & 7})
                sharing[number] = sharing.get(number, 0) | mask
            elif (owner & mask) == 0:
                owners[digest] |= mask
            if source == "qm9":
                for linked in row.get("freesolv_related_sample_ids", []):
                    unique(cross_links, linked, split, sample)
            if not old:
                continue
            require(row["split"] == "unassigned", f"Official partition overwritten: {sample}")
            tasks[row["task_id"]][split] += 1
            unique(groups, row["group_id"], split, sample)
            unique(hashes, digest, split, sample)
            key = identity(row)
            if key is not None:
                unique(identities, key, split, sample)
            refs = row["source_refs"]
            # Primary observation(s), including collapsed duplicates. Later batches
            # can cite ancillary reference tables as well as the observation itself.
            for ref in refs:
                if ref["file"] == refs[0]["file"] and "row" in ref:
                    unique(source_rows, (ref["file"], ref["row"]), split, sample)
            data = row["input"]
            visible_excluded.update(excluded.intersection(data))
            if source in TIME:
                interval(ranges, split, time_block(row))
            if source == "empathy":
                articles[refs[0]["article_id"]].add(split)
            if source == "uci_501":
                dates[row["entity_id"]].add(split)
            if source == "freesolv":
                free_splits[sample] = split
            if source == "fred_md":
                year, month = map(int, row["time_key"].split("-"))
                require(data["first_month"] == f"{year-2:04d}-{month:02d}"
                        and len(data["CPIAUCSL"]) == len(data["UNRATE"]) == 24
                        and refs[0]["history_end_row"] == refs[0]["row"]-1
                        and refs[0]["history_start_row"] == refs[0]["row"]-24
                        and row["history_end"] < row["time_key"], f"Invalid FRED history: {sample}")
                fred.append((sample, split, data["first_month"]))
                windows += 1
            if source == "faostat_qcl":
                require([h["year"] for h in data["prior_annual_yields_kg_per_ha"]]
                        == list(range(data["target_year"]-3, data["target_year"])), sample)
                windows += 1
            if source == "camels_gb":
                history = [h[0] for h in data["history"]]
                require(len(history) == len(set(history)) == 7 and history == sorted(history)
                        and history[-1] < data["forecast_origin_date"] < data["target_date"], sample)
                windows += 1
        require(not mapping and sum(counts.values()) == entry["output_examples"], f"Coverage mismatch: {source}")
        if old:
            require(dict(counts) == summary[source] and len(tasks) == entry["task_count"]
                    and all(set(c) == set(PARTITIONS) for c in tasks.values()), f"Incomplete tasks in {source}")
            if ranges:
                require(ranges["train"][1] < ranges["validation"][0]
                        and ranges["validation"][1] < ranges["test"][0], f"Time inversion in {source}")
            for sample, split, first_month in fred:
                prior = {"validation": "train", "test": "validation"}.get(split)
                if prior and first_month <= ranges[prior][1]:
                    embargo.append((sample, split))
            details[source] = dict(policy=(TIME | GROUP)[source], counts=dict(counts), tasks=dict(tasks),
                                   published_groups=len(groups), distinct_visible_inputs=len(hashes),
                                   primary_observation_keys=len(source_rows), time_ranges=ranges,
                                   windows_checked=windows, excluded_column_names_in_input=sorted(visible_excluded))
            if articles:
                details[source]["article_ids_shared_across_splits"] = sum(len(s) > 1 for s in articles.values())
            if dates:
                details[source]["station_ids_shared_across_splits"] = sum(len(s) > 1 for s in dates.values())
        print(f"Audited {len(covered)}/{len(all_entries)} {source}", flush=True)

    for path in paths:
        for source, mapping in table(path):
            inspect(source, mapping)
    for source in all_entries.keys() - covered:
        require(source not in legacy and "unassigned" not in all_entries[source]["split_counts"], source)
        inspect(source, None)
    require(set(details) == legacy == set(summary), "Missing legacy sources")
    require(cross_links and all(free_splits[k] == split == "train" for k, split in cross_links.items()),
            "FreeSolv/QM9 partition conflict")
    names = list(all_entries)
    pairs = Counter()
    for sharing in shared_inputs.values():
        for i in sharing:
            for j in sharing:
                if j > i and (sharing[i] | sharing[j]).bit_count() > 1:
                    pairs[" / ".join(sorted((names[i], names[j])))] += 1
    require(not any(set(k.split(" / ")) & legacy for k in pairs), f"Legacy cross-source input overlap: {pairs}")
    with (DEST / "fred_strict_exclusions.csv").open("w", encoding="utf8", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(("sample_id", "split"))
        writer.writerows(sorted(embargo))
    save_json(DEST / "audit.json", dict(
        sources_scanned=len(covered), records_scanned=manifest["total_examples"],
        cross_source_identical_inputs=len(shared_inputs), cross_partition_input_pairs=dict(pairs),
        linked_freesolv_ids_in_train=len(cross_links), fred_strict_exclusions=dict(Counter(s for _, s in embargo)),
        sources=details))


if __name__ == "__main__":
    audit()
