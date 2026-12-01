"""Reproduce the batch 7 county corn, mango spectroscopy, and GDP tasks."""
import csv
from collections import Counter
import gzip
import json
import math
from pathlib import Path
import shutil
import sys
from zipfile import ZipFile

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from preprocessing.batch4.package import package

CORN_URL = "https://ecommons.cornell.edu/entities/publication/867a510e-9a59-4466-9f56-1a3a432b200e"
CORN_FILES = "https://ecommons.cornell.edu/server/api/core/bitstreams/"
MANGO_URL = "https://data.mendeley.com/datasets/46htwnp833/2"
WDI_URL = "https://data.worldbank.org/indicator/NY.GDP.MKTP.KD.ZG"
WDI_API = "https://api.worldbank.org/v2/"
CORN = "raw/cornell_uscrop/combined_dataset_weekly.npz"
COLUMNS = "raw/cornell_uscrop/column_names.csv"
CORN_README = "raw/cornell_uscrop/README_USCrop.md"
MANGO = "raw/mango_nir/NAnderson2020MendeleyMangoNIRData.csv"
GROWTH = "raw/worldbank_wdi/growth_1960_2024.json"
COUNTRIES = "raw/worldbank_wdi/countries.json"
SOURCES = {
    CORN: (CORN_FILES + "8ada318e-3356-40d5-be29-2f02f7c8eb52/content",
           "f2d38c635ea88dcc972ac2cb857dcbdc81f488611be25b951d34f9c940a12882"),
    COLUMNS: (CORN_FILES + "48ea206d-0f39-4eba-918a-dd25da5a17b5/content",
              "7ba01c1b50d44325f1510584d8205d683c7161e782cc743db93bcc3249b83feb"),
    CORN_README: (CORN_FILES + "fc3f219b-6f91-4e89-80e6-2b2819ad7115/content",
                  "ff5ce731f783bf036e0d97d7b9683c6c0134e3cf738294030a34654276ec2c4e"),
    MANGO: ("https://data.mendeley.com/public-files/datasets/46htwnp833/files/"
            "62760987-c0a4-48c7-86cd-eb9d60f77e48/file_downloaded",
            "86159e2df9244fa52f821856ea003f562ef7f6a031dd08794e3cd4458f0f153f"),
    GROWTH: (WDI_API + "country/all/indicator/NY.GDP.MKTP.KD.ZG?source=2&date=1960:2024&format=json&per_page=20000",
             "5b0f273fe38911276f1f8a48a46bf25840478290c0c2b4a2911b3434adbb74df"),
    COUNTRIES: (WDI_API + "country?format=json&per_page=400",
                "c9acf3932785191a649cbc04c3056af4cf64a236e5c3b49d49be25ddb0440bce"),
}


def inventory(work, paths):
    return [{"relativepath": path, "url": SOURCES[path][0], "sha256": SOURCES[path][1],
             "bytes": (work / path).stat().st_size} for path in paths]


def save_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def emit(dest, task, prompt_input, label, group, refs, split="unassigned", **extra):
    record = {"task_key": task, "input": prompt_input, "label": label, "group_key": group,
              "source_refs": refs, "split": split, **extra}
    dest.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")


def license_info(url):
    return {"name": "CC BY 4.0", "url": "https://creativecommons.org/licenses/by/4.0/",
            "data_license_evidence": url}


def crop_columns(path):
    # The NPZ holds a 6 GB column-major matrix. Only retain columns used in this task.
    with ZipFile(path) as archive, archive.open("data.npy") as stream:
        if np.lib.format.read_magic(stream) != (1, 0):
            raise ValueError("Unexpected NPY version")
        shape, fortran_order, dtype = np.lib.format.read_array_header_1_0(stream)
        if shape != (124320, 6322) or not fortran_order or dtype != np.dtype("<f8"):
            raise ValueError(f"Unexpected Cornell matrix: {shape}, {fortran_order}, {dtype}")
        soil_start, air_start = 632 + 20, 892 + 20
        select = {0, 1, 2, *range(soil_start, soil_start + 10), *range(air_start, air_start + 10)}
        arrays = {}
        for index in range(max(select) + 1):
            values = stream.read(shape[0] * dtype.itemsize)
            if index in select:
                arrays[index] = np.frombuffer(values, dtype=dtype, count=shape[0])
        soil = np.column_stack([arrays[soil_start + week] for week in range(10)])
        air = np.column_stack([arrays[air_start + week] for week in range(10)])
        return arrays[0], arrays[1], arrays[2], soil, air


def build_uscrop(work, output):
    task = "county_corn_yield"
    with (work / COLUMNS).open(encoding="utf-8-sig", newline="") as stream:
        columns = {r["var_name"]: r["range"] for r in csv.DictReader(stream)}
    if (columns["corn_yield"], columns["SOILM_layer3_week"], columns["TMP_layer1_week"]) != (
            "(2, 2)", "(632, 683)", "(892, 943)"):
        raise ValueError("Unexpected crop fields")
    counties, years, yields, soil, air = crop_columns(work / CORN)
    good = np.isfinite(yields) & (yields > 0) & np.isfinite(soil).all(1) & np.isfinite(air).all(1)
    if (np.isfinite(yields).sum(), np.sum(yields == 0), good.sum()) != (77978, 501, 77477):
        raise ValueError("Unexpected corn source yield or input coverage")
    keys = set()
    with (output / "uscrop.jsonl").open("w", encoding="utf-8") as dest:
        for i in np.flatnonzero(good):
            fips = f"{int(counties[i]):05d}"
            year = int(years[i])
            if (fips, year) in keys:
                raise ValueError(f"Repeated county-year: {fips}, {year}")
            keys.add((fips, year))
            x = {"county_fips": fips, "harvest_year": year, "air_temperature_k": air[i].tolist(),
                 "surface_soil_water_kg_m2": soil[i].tolist()}
            emit(dest, task, x, float(yields[i]), str(year),
                 [{"file": Path(CORN).name, "member": "data.npy", "row": int(i) + 1,
                   "column": "corn_yield"}], entity_id=fips, time_key=year)
    save_json(output / "uscrop.meta.json", {
        "dataset_id": "cornell_uscrop", "dataset_family": "cornell_uscrop_usda_county",
        "name": "USCrop county corn yields", "candidate_id": "B7-USCROP", "source_url": CORN_URL,
        "version": "Cornell eCommons 2025-07-07",
        "source_citation": "Joshua Fan, Junwen Bai, Zhiyun Li, Ariel Ortiz-Bobea and Carla Gomes. "
                           "USCrop: County-level crop yield, weather, and soil data for the United States (1981–2020). "
                           "Cornell eCommons, 2025. https://hdl.handle.net/1813/117262",
        "license": license_info(CORN_URL), "source_files": inventory(work, [CORN, COLUMNS, CORN_README]),
        "raw_rows_selected": len(yields), "excluded_source_rows": len(yields) - len(keys),
        "preparation": "Select unique county-years with a positive finite USDA corn yield and complete "
                       "NLDAS observations at source weeks 21 to 30. Source_refs use 1-based data.npy rows.",
        "target_transform": "Published county corn yield on its source scale.",
        "quality_findings": ["The 124320 county-year rows contain 46342 missing and 501 zero corn targets. "
                             "Zeros were excluded pending clarification; the cohort covers positive yields.",
                             "County summaries use fixed land-cover weighting and retrospective features. "
                             "Source documentation and the USDA county table support the reported units; "
                             "Story County, Iowa, has 192.3 in 2018 and 189.3 in 2019."],
        "target_unit_evidence": "https://www.nass.usda.gov/Statistics_by_State/Iowa/Publications/"
                                "Annual_Statistical_Bulletin/2020-Iowa-Annual-Bulletin.pdf",
        "split_guidance": "Hold out complete target years. Suggested periods are 1981–2010, 2011–2015, "
                          "and 2016–2020. Counties recur across periods. entity_id contains the county FIPS.",
        "excluded_input_columns": ["corn_yield", "soybeans_yield"],
        "tasks": {task: {"target_name": "county corn grain yield", "unit": "bushels per harvested acre",
                         "type": "continuous",
                         "instruction": "Estimate the annual corn grain yield for this U.S. county using the "
                                        "supplied growing-season observations through week 30.",
                         "field_description": "county_fips is the five-digit U.S. county code. harvest_year is "
                                              "the target year. Each array lists ten county-level weekly values "
                                              "from source week 21 through 30 in chronological order. "
                                              "air_temperature_k is air temperature two meters above ground in "
                                              "kelvin. surface_soil_water_kg_m2 is soil water content in the "
                                              "top 0–10 cm, in kilograms per square meter."}},
    })


def build_mango(work, output):
    task = "fruit_dry_matter"
    sets = {"Cal": "train", "Tuning": "validation", "Val Ext": "test"}
    counts = Counter()
    groups = {}
    waves = [str(n) for n in range(684, 991, 3)]
    with (work / MANGO).open(encoding="utf-8-sig", newline="") as stream, \
            (output / "mango.jsonl").open("w", encoding="utf-8") as dest:
        for row_number, r in enumerate(csv.DictReader(stream), 1):
            spectrum = [float(r[w]) for w in waves]
            dm = float(r["DM"])
            if not (all(map(math.isfinite, spectrum)) and 0 < dm <= 100):
                raise ValueError(f"Unexpected mango spectrum or dry-matter value at row {row_number}")
            group = f"season-{r['Season']}/population-{r['Pop']}"
            split = sets[r["Set"]]
            if groups.setdefault(group, split) != split:
                raise ValueError(f"Harvest population spans source splits: {group}")
            counts[split] += 1
            emit(dest, task, {"absorbance": spectrum}, dm, group,
                 [{"file": Path(MANGO).name, "row": row_number, "column": "DM"}], split)
    if counts != {"train": 7413, "validation": 2830, "test": 1448} or len(groups) != 112:
        raise ValueError(f"Unexpected mango source partitions: {counts}")
    save_json(output / "mango.meta.json", {
        "dataset_id": "mango_nir", "dataset_family": "anderson_mango_spectroscopy",
        "name": "Intact mango near-infrared spectra and dry matter", "candidate_id": "B7-MANGO",
        "source_url": MANGO_URL, "version": "Mendeley Data v2 (2020-08-27)",
        "source_citation": "Anderson et al. Dataset of NIR spectrum for intact mango fruits, Mendeley Data, "
                           "v2. https://doi.org/10.17632/46htwnp833.2. Associated study: "
                           "Anderson, Walsh, Subedi and Hayes (2020), https://doi.org/10.1016/j.postharvbio.2020.111202",
        "license": license_info(MANGO_URL), "source_files": inventory(work, [MANGO]),
        "raw_rows_selected": sum(counts.values()), "excluded_source_rows": 0,
        "target_transform": "Published dry matter as percent of fresh weight.",
        "preparation": "Select the 103 original absorbance columns at 3 nm increments from 684 to 990 nm "
                       "inclusive. Source_refs use 1-based CSV data row numbers.",
        "split_guidance": "Preserve the author's Cal/Tuning/Val Ext assignment as train/validation/test. "
                          "The fourth season supplies the external test set. Group by season and harvest population.",
        "quality_findings": ["There are repeated scans per fruit; the 11691 spectra are drawn from approximately "
                             "4675 fruit. All 112 season/population pairs are disjoint across the supplied sets."],
        "excluded_input_columns": ["DM", "Set"],
        "tasks": {task: {"target_name": "mango flesh dry matter", "unit": "percent of fresh weight",
                         "type": "continuous", "instruction": "Estimate the dry matter content of this mango's "
                                                             "flesh from an intact-fruit near-infrared spectrum.",
                         "field_description": "absorbance contains 103 spectral absorbance measurements, ordered "
                                              "from 684 nm through 990 nm inclusive at 3 nm intervals."}},
    })


def build_wdi(work, output):
    task = "next_year_real_gdp_growth"
    country_meta, countries = json.loads((work / COUNTRIES).read_text(encoding="utf-8"))
    indicator_meta, observations = json.loads((work / GROWTH).read_text(encoding="utf-8"))
    if (country_meta["pages"], indicator_meta["pages"], indicator_meta["lastupdated"]) != (1, 1, "2026-11-11"):
        raise ValueError("Expected complete WDI responses from the audited snapshot")
    eligible = {r["id"]: (r["name"], n) for n, r in enumerate(countries, 1)
                if r["region"]["value"].strip() not in ("", "Aggregates")}
    values = {}
    for n, r in enumerate(observations, 1):
        key = (r["countryiso3code"], int(r["date"]))
        if r["indicator"]["id"] != "NY.GDP.MKTP.KD.ZG" or not 1960 <= key[1] <= 2024:
            raise ValueError(f"Unexpected indicator observation at row {n}")
        if key[0] in eligible and r["value"] is not None:
            if key in values or not math.isfinite(r["value"]):
                raise ValueError(f"Repeated or invalid WDI observation: {key}")
            values[key] = (r["value"], n)
    counts = Counter()
    with (output / "wdi.jsonl").open("w", encoding="utf-8") as dest:
        for (code, year), (label, row) in sorted(values.items()):
            history = [values.get((code, y)) for y in range(year - 3, year)]
            if None in history:
                continue
            name, country_row = eligible[code]
            refs = [{"file": Path(GROWTH).name, "row": row, "economy": code, "target_year": year,
                     "input_rows": [n for _, n in history]},
                    {"file": Path(COUNTRIES).name, "row": country_row, "economy": code}]
            emit(dest, task, {"economy": name, "target_year": year,
                              "previous_three_annual_growth_pct": [v for v, _ in history]},
                 label, str(year), refs, entity_id=code, time_key=year)
            counts[code] += 1
    n = sum(counts.values())
    if (len(countries), len(observations), n, len(counts)) != (296, 17290, 10577, 214):
        raise ValueError(f"Unexpected WDI observations or windows: {len(observations)}, {n}")
    files = inventory(work, [GROWTH, COUNTRIES])
    for item in files:
        item["snapshot_gzip"] = f"sources/worldbank_wdi/snapshot/{Path(item['relativepath']).name}.gz"
    save_json(output / "wdi.meta.json", {
        "dataset_id": "worldbank_wdi", "dataset_family": "world_bank_world_development_indicators",
        "name": "World Development Indicators real GDP growth", "candidate_id": "B7-WDI",
        "source_url": WDI_URL, "version": "WDI 2026-11-11, target years through 2024",
        "source_citation": "World Bank, World Development Indicators, GDP growth (annual %), "
                           "NY.GDP.MKTP.KD.ZG. Sources: official national accounts, OECD, and World Bank estimates.",
        "license": license_info(WDI_URL), "source_files": files, "raw_rows_selected": len(observations),
        "excluded_source_rows": len(observations) - n,
        "target_transform": "Published annual percentage growth in real GDP at market prices.",
        "preparation": "For each non-aggregate economy require three consecutive previous yearly growth rates "
                       "and a finite target-year rate in the same fixed snapshot. Source row numbers refer to "
                       "1-based positions within the data array (second outer JSON element).",
        "split_guidance": "Hold out complete target years across economies. Suggested ranges are 1964–2014, "
                          "2015–2019 and 2020–2024. The same economies appear across periods.",
        "quality_findings": ["Historical values may be revised; the dataset is suitable for retrospective "
                             "forecast comparisons using this frozen vintage. Overlapping annual histories "
                             "are expected. The 214 qualifying economies exclude aggregate regions and income groups."],
        "tasks": {task: {"target_name": "annual real GDP growth", "unit": "percent", "type": "continuous",
                         "instruction": "Estimate this economy's real GDP growth rate for the target year from "
                                        "its three previous annual growth rates in this World Bank data vintage.",
                         "field_description": "economy is the reporting economy. target_year is the calendar year "
                                              "to estimate. previous_three_annual_growth_pct lists annual real GDP "
                                              "growth in percent, from target_year minus three to target_year minus one."}},
    })


BUILDERS = {"uscrop": build_uscrop, "mango": build_mango, "wdi": build_wdi}


def archive_wdi(work):
    folder = work / "publish/sources/worldbank_wdi"
    inventory_path = folder / "source_manifest.json"
    manifest = json.loads(inventory_path.read_text(encoding="utf-8"))
    for item in manifest["files"]:
        target = work / "publish" / item["snapshot_gzip"]
        target.parent.mkdir(parents=True, exist_ok=True)
        with (work / item["relativepath"]).open("rb") as source, target.open("wb") as raw, \
                gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as compressed:
            shutil.copyfileobj(source, compressed)
    manifest["raw_archives_included"] = True
    save_json(inventory_path, manifest)


def build(work, output):
    output.mkdir(parents=True, exist_ok=True)
    for builder in BUILDERS.values():
        builder(work, output)


if __name__ == "__main__":
    work = Path(sys.argv[1])
    build(work, Path(sys.argv[2]))
    for slug in BUILDERS:
        package(work, slug, batch=7, version="2.6.0")
    archive_wdi(work)
