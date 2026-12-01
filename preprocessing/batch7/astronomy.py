"""Prepare the OMNI solar-wind, CaloChallenge and TESS-Keck regression tasks."""
import argparse
import calendar
import csv
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

CC_BY = "https://creativecommons.org/licenses/by/4.0/"
OMNI_URL = "https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/"
CALO_URL = "https://zenodo.org/records/6366271"
CALO_MD5 = ("e590333e9a2da51b258288d74bd8357a", "7a56fd68aa53ded37c2ac445694d9736")
PLANETS = "tks_planet_properties-final.csv"
STARS = "tks_stellar_properties-final.csv"
MASSES = "tks_table4.txt"
ARCHIVE = "tks_ps_crosscheck.csv"
STUDY_URL = "https://doi.org/10.3847/1538-4365/ad4484"
PROPERTIES_URL = "https://doi.org/10.3847/1538-3881/acd557"
PROPERTIES_FILES = ("https://raw.githubusercontent.com/mason-macdougall/tks_system_properties/"
                    "438f14460ca2f58a82989362352f819ce5b9345e/")
TABLE_URL = ("https://iopscience.iop.org/0067-0049/272/2/32/suppdata/"
             "apjsad4484t4_ascii.txt?doi=10.3847/1538-4365/ad4484")
ARCHIVE_QUERY = ("select pl_name,tic_id,tran_flag,rv_flag,pl_orbper,pl_bmasse,pl_bmassprov,pl_bmasselim "
                 "from ps where pl_refname like '%2024ApJS..272...32P%' order by pl_name")
ARCHIVE_URL = "https://exoplanetarchive.ipac.caltech.edu/TAP/sync?" + urlencode(
    {"query": ARCHIVE_QUERY, "format": "csv"}
)


def inventory(raw, name, url, expected_md5=None):
    path = raw / name
    sha = hashlib.sha256()
    md5 = hashlib.md5() if expected_md5 else None
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
            if md5 is not None:
                md5.update(chunk)
    if md5 is not None and md5.hexdigest() != expected_md5:
        raise ValueError(f"{name} differs from the original Zenodo checksum")
    return {"relativepath": f"raw/{name}", "url": url, "bytes": path.stat().st_size,
            "sha256": sha.hexdigest()}


def emit(stream, record):
    stream.write(json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n")


def save_meta(output, slug, meta):
    meta.update(dataset_id=slug, candidate_id="B7-" + slug.upper(),
                target_transform="none_applied")
    (output / f"{slug}.meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


def build_omni(work, output):
    raw = work / "raw"
    files = []
    counts = Counter()
    hours = eligible = 0
    with (output / "omni2.jsonl").open("w", encoding="utf-8") as dest:
        for year in range(2010, 2025):
            name = f"omni2_{year}.dat"
            files.append(inventory(raw, name, OMNI_URL + name))
            rows = []
            for index, line in enumerate((raw / name).read_text(encoding="ascii").splitlines()):
                fields = line.split()
                y, day, hour = map(int, fields[:3])
                if y != year or day != index // 24 + 1 or hour != index % 24:
                    raise ValueError(f"Unexpected time in {name}, row {index+1}")
                rows.append([float(fields[i]) for i in (8, 23, 24)])
            if len(rows) != 24 * (365 + calendar.isleap(year)):
                raise ValueError(f"Incomplete calendar in {name}")
            hours += len(rows)
            epoch = datetime(year, 1, 1)
            for start in range(0, len(rows), 12):
                history = rows[start:start+6]
                speed = rows[start+11][2]
                if not all(0 <= field < 999.9 and 0 < density < 999.9 and 0 < v < 9999
                           for field, density, v in history) or not 0 < speed < 9999:
                    continue
                target_time = (epoch + timedelta(hours=start+11)).strftime("%Y-%m-%dT%H:00:00Z")
                emit(dest, {
                    "task_key": "solar_wind_speed_6h",
                    "input": {"hourly_history": history},
                    "label": speed, "split": "unassigned", "group_key": target_time,
                    "time_key": target_time,
                    "source_refs": [{"file": name, "row": start+1, "end_row": start+6,
                                     "columns": [9, 24, 25], "role": "history"},
                                    {"file": name, "row": start+12, "column": 25, "role": "target"}],
                })
                eligible += 1
                counts[str(year)] += 1
    if (hours, eligible) != (131496, 10748):
        raise ValueError(f"Unexpected OMNI inventory: {hours} hours, {eligible} windows")
    save_meta(output, "omni2", {
        "name": "OMNI 2 near-Earth solar-wind speed six hours ahead",
        "dataset_family": "nasa_omni_solar_wind",
        "source_url": "https://omniweb.gsfc.nasa.gov/html/ow_data.html",
        "source_citation": "Papitashvili, N. E. and King, J. H. (2020). OMNI Hourly Data Set. NASA SPDF. "
                           "https://doi.org/10.48322/1shr-ht18. Accessed 2026-11-27. We acknowledge "
                           "the contributing experiment teams and the creators of OMNI at NASA/GSFC.",
        "version": "OMNI 2 hourly ASCII, 2010 through 2024 inclusive; 2026-11-27 snapshot",
        "license": {"name": "CC0 1.0 Universal", "url": "https://creativecommons.org/publicdomain/zero/1.0/",
                    "evidence": "https://spase-metadata.org/NASA/NumericalData/OMNI/PT1H"},
        "source_files": files, "raw_rows_selected": hours,
        "source_blocks_considered": hours // 12, "blocks_excluded": hours // 12 - eligible,
        "windows_per_year": dict(counts),
        "preparation": "Partition each UTC year into fixed 12-hour blocks. Use the first six hourly "
                       "averages and the last hour's flow speed. Exclude an incomplete observation or "
                       "target. Validate every year/day/hour field before grouping. "
                       "Excluded counts refer to blocks; original rows represent hours.",
        "quality_findings": ["OMNI observations are definitive, retrospectively time-shifted and "
                             "combined across spacecraft. Validation measures archived-data forecasting."],
        "split_guidance": "Use 2010–2020 for training, 2021–2022 for validation and 2023–2024 for testing, "
                          "with no raw hours shared between examples.",
        "tasks": {"solar_wind_speed_6h": {
            "target_name": "near-Earth solar-wind bulk speed six hours ahead", "unit": "km/s",
            "type": "continuous",
            "instruction": "Predict the hourly mean near-Earth solar-wind bulk speed six hours after the last input hour.",
            "field_description": "hourly_history lists six consecutive hourly measurements, oldest first. "
                                 "Each row gives average magnetic-field magnitude in nT, proton density in "
                                 "particles/cm^3, and bulk speed in km/s, in that order."}},
    })


def build_calo(work, output):
    import h5py
    import numpy as np

    files = []
    with (output / "calochallenge2.jsonl").open("w", encoding="utf-8") as dest:
        for part, checksum in enumerate(CALO_MD5, 1):
            name = f"dataset_2_{part}.hdf5"
            files.append(inventory(work / "raw", name, f"{CALO_URL}/files/{name}?download=1", checksum))
            with h5py.File(work / "raw" / name) as source:
                deposits, labels = source["showers"], source["incident_energies"]
                if deposits.shape != (100000, 6480) or labels.shape != (100000, 1):
                    raise ValueError(f"Unexpected HDF5 layout for {name}")
                for start in range(0, len(labels), 256):
                    slab = deposits[start:start+256]
                    if not np.isfinite(slab).all() or np.any(slab < 0):
                        raise ValueError(f"Nonphysical deposits in {name} at offset {start}")
                    sums = slab.reshape(-1, 45, 16, 9).sum(axis=(2, 3), dtype=np.float64)
                    incident = labels[start:start+len(slab), 0]
                    if not np.all((incident >= 1000) & (incident <= 1e6)):
                        raise ValueError(f"Invalid incident energy in {name} at offset {start}")
                    for row, (layers, energy) in enumerate(zip(sums.tolist(), incident.tolist()), start+1):
                        emit(dest, {
                            "task_key": "incident_electron_energy",
                            "input": {"layer_deposits_mev": layers},
                            "label": energy, "split": "train" if part == 1 else "test",
                            "group_key": f"{part}/{row}",
                            "source_refs": [{"file": name, "row": row, "target_dataset": "incident_energies",
                                             "input_dataset": "showers"}],
                        })
    save_meta(output, "calochallenge2", {
        "name": "CaloChallenge Dataset 2 electron energy reconstruction",
        "dataset_family": "calochallenge_geant4",
        "source_url": CALO_URL,
        "source_citation": "Faucci Giannelli, M., Kasieczka, G., Krause, C., Nachman, B., Salamani, D., Shih, D., "
                           "and Zaborowska, A. (2022). Fast Calorimeter Simulation Challenge 2022 – "
                           "Dataset 2 (v1). https://doi.org/10.5281/zenodo.6366271",
        "version": "Zenodo 6366271 v1, 2022-03-17", "source_files": files,
        "license": {"name": "CC BY 4.0", "url": CC_BY, "evidence": CALO_URL},
        "raw_rows_selected": 200000,
        "preparation": "Read both official files and verify their published MD5 sums. Restore each "
                       "GEANT4 shower to (45,16,9) and sum 144 active sensor cells per layer in float64. "
                       "Keep absolute deposited energies and the original incident energy.",
        "split_guidance": "The source split records the publisher's training and reference files. For Jev, use the batch 7 "
                          "assignments: the first file supplies training and validation. From the reference file retain "
                          "1,000 showers in each of ten incident-energy deciles for testing and move 90,000 to training.",
        "quality_findings": ["This energy-reconstruction task reverses the original generative challenge. "
                             "Incident energies are sampled log-uniformly between 1 GeV and 1 TeV."],
        "excluded_input_columns": ["incident_energies"],
        "tasks": {"incident_electron_energy": {
            "target_name": "incident electron energy", "unit": "MeV", "type": "continuous",
            "instruction": "Estimate the incoming electron energy from a simulated shower in the CaloChallenge "
                           "Dataset 2 silicon–tungsten sampling calorimeter.",
            "field_description": "layer_deposits_mev lists 45 absolute energies deposited in the active "
                                 "silicon layers, in MeV, ordered from the front to the back of the detector."}},
    })


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(enumerate(csv.DictReader(stream), 1))


def build_planets(work, output):
    raw = work / "raw"
    planet_rows = csv_rows(raw / PLANETS)
    star_rows = csv_rows(raw / STARS)
    planets = {row["toi_full"]: (i, row) for i, row in planet_rows}
    stars = {row["tic_id"]: (i, row) for i, row in star_rows}
    catalog = defaultdict(list)
    for i, row in csv_rows(raw / ARCHIVE):
        if (row["tran_flag"], row["rv_flag"], row["pl_bmassprov"], row["pl_bmasselim"]) == ("1", "1", "Mass", "0"):
            catalog[row["tic_id"]].append((i, row))
    if len(planets) != 108 or len(stars) != 85:
        raise ValueError("Unexpected MacDougall survey catalogue")
    counts = Counter()
    seen = set()
    hosts = set()
    with (output / "tess_keck_rv.jsonl").open("w", encoding="utf-8") as dest:
        for line_num, line in enumerate((raw / MASSES).read_text(encoding="utf-8").splitlines(), 1):
            if not re.match(r"^\d+\.\d+\t", line):
                continue
            counts["published_signals"] += 1
            toi, host, fit, kind, *_ = line.split("\t")
            if kind != "Mass" or fit.startswith("<"):
                counts["limit_or_minimum_mass"] += 1
                continue
            match = re.fullmatch(r"\$\{([\d.]+)\}_\{-([\d.]+)\}\^\{\+([\d.]+)\}\$", fit)
            if not match:
                raise ValueError(f"Unrecognized published mass at line {line_num}: {fit}")
            mass, lower_error, upper_error = map(float, match.groups())
            if min(lower_error, upper_error) <= 0 or mass < 3 * max(lower_error, upper_error):
                counts["below_three_sigma_cut"] += 1
                continue
            if toi not in planets:
                counts["absent_from_transit_study"] += 1
                continue
            planet_row, planet = planets[toi]
            tic = planet["tic_id"]
            star_row, star = stars[tic]
            period, radius, stellar_mass = float(planet["pl_orbper"]), float(planet["pl_rade"]), float(star["st_mass"])
            if not all(math.isfinite(x) and x > 0 for x in (period, radius, stellar_mass)):
                raise ValueError(f"Invalid stellar or transit fit for TOI {toi}")
            # Labels and inputs are published measurements. The archive is only an independent
            # catalogue inclusion / identification check with an explicit same-host, period and mass match.
            matches = [(i, row) for i, row in catalog[f"TIC {tic}"]
                       if math.isclose(period, float(row["pl_orbper"]), rel_tol=0.005)
                       and float(row["pl_bmasse"]) == mass]
            if len(matches) != 1:
                counts["without_unique_archive_match"] += 1
                continue
            archive_row, entry = matches[0]
            if entry["pl_name"] in seen:
                raise ValueError(f"Planet matched twice: {entry['pl_name']}")
            seen.add(entry["pl_name"])
            hosts.add(tic)
            emit(dest, {
                "task_key": "planet_mass",
                "input": {"transit_period_days": period, "planet_radius_earth_radii": radius,
                          "host_mass_solar_masses": stellar_mass},
                "label": mass, "group_key": tic, "split": "unassigned",
                "measurement_uncertainty": {"unit": "Earth masses", "lower_error": lower_error,
                                            "upper_error": upper_error},
                "source_refs": [{"file": MASSES, "row": counts["published_signals"], "physical_line": line_num,
                                 "toi": toi, "host": host, "column": "Mass"},
                                {"file": PLANETS, "row": planet_row, "columns": ["pl_orbper", "pl_rade"]},
                                {"file": STARS, "row": star_row, "column": "st_mass"},
                                {"file": ARCHIVE, "row": archive_row, "role": "catalogue_crosscheck",
                                 "planet_name": entry["pl_name"], "tic_id": tic}],
            })
    if (counts["published_signals"], len(seen), len(hosts)) != (126, 54, 49):
        raise ValueError(f"Unexpected TESS-Keck counts: {counts}, {len(seen)} planets, {len(hosts)} hosts")
    files = [inventory(raw, name, PROPERTIES_FILES + name) for name in (PLANETS, STARS)]
    files.append(inventory(raw, MASSES, TABLE_URL))
    archive_file = inventory(raw, ARCHIVE, ARCHIVE_URL)
    archive_file["snapshot_gzip"] = "preprocessing/batch7/snapshots/tks_ps_crosscheck.csv.gz"
    files.append(archive_file)
    save_meta(output, "tess_keck_rv", {
        "name": "TESS-Keck Survey measured transiting planet masses",
        "dataset_family": "tess_keck_survey", "source_url": STUDY_URL,
        "source_citation": "Polanski, A. S. et al. (2024). The TESS-Keck Survey. XX. 15 New TESS Planets "
                           "and a Uniform RV Analysis of All Survey Targets. ApJS 272, 32. "
                           "https://doi.org/10.3847/1538-4365/ad4484. MacDougall, M. G. et al. (2023). "
                           "The TESS-Keck Survey. XV. Precise Properties of 108 TESS Planets and Their Host "
                           "Stars. AJ 166, 33. https://doi.org/10.3847/1538-3881/acd557. "
                           "Cross-check using the NASA Exoplanet Archive, operated by Caltech under contract "
                           "with NASA, 2026-12-01; Christiansen et al. (2025), https://doi.org/10.3847/PSJ/ade3c2.",
        "version": "MacDougall final repository 438f144; Polanski journal Table 4; 2026-12-01 archive cross-check",
        "license": {"name": "CC BY 4.0 for original data from the two journal articles", "url": CC_BY,
                    "evidence": ["https://authors.library.caltech.edu/records/6fqxj-b7437",
                                 "https://iopscience.iop.org/article/10.3847/1538-3881/acd557"],
                    "scope": "Inputs and targets from the two cited studies. The snapshot of catalogue "
                             "identifiers, flags and published measurements only documents the cross-check. "
                             "NASA Exoplanet Archive acknowledgement: https://exoplanetarchive.ipac.caltech.edu/docs/acknowledge.html"},
        "source_files": files, "raw_rows_selected": counts["published_signals"],
        "excluded_source_rows": counts["published_signals"] - len(seen),
        "selection_counts": dict(counts), "host_count": len(hosts),
        "preparation": "Join the published TOI to its photometric solution and the TIC to the host. Select "
                       "a positive RV true mass whose central estimate exceeds or equals three times "
                       "its larger one-sided quoted error. Exclude limits. Match the same paper in the "
                       "NASA PS table on TIC, transit/RV flags, a period within 0.5%, exact mass and a "
                       "non-limit true-mass flag. Keep the published uncertainties outside the prompt.",
        "quality_findings": ["The target is an RV-inferred mass and the three features alone cannot "
                             "recover it exactly. Stellar mass also informs the RV inference. "
                             "The signal cut and a requirement for RV follow-up select a restricted sample."],
        "split_guidance": "Keep all planets around the same TIC host in one group.",
        "tasks": {"planet_mass": {
            "target_name": "radial-velocity-inferred mass of a transiting planet", "unit": "Earth masses",
            "type": "continuous",
            "instruction": "Estimate the mass of this transiting exoplanet from its transit properties "
                           "and the mass of its host star.",
            "field_description": "transit_period_days is the measured orbital period in days. "
                                 "planet_radius_earth_radii is the transit-derived planet radius in units of "
                                 "Earth's radius. host_mass_solar_masses is the estimated stellar mass in "
                                 "units of the Sun's mass."}},
    })


BUILDERS = {"omni2": build_omni, "calochallenge2": build_calo, "tess_keck_rv": build_planets}


def build(work, output):
    output.mkdir(parents=True, exist_ok=True)
    for builder in BUILDERS.values():
        builder(work, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("slugs", nargs="*", default=list(BUILDERS))
    args = parser.parse_args()
    work = args.work.resolve()
    out = work / "candidates"
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from preprocessing.batch4.package import package

    for slug in args.slugs:
        BUILDERS[slug](work, out)
        package(work, slug, batch=7, version="2.6.0")
