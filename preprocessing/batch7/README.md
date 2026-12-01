# Three-domain regression extension

The release contains scalar predictions from molecular geometries, device designs, motor measurements, solar wind histories, calorimeter events, exoplanet observations, county weather, fruit spectra and national accounts. The per-source metadata describes the cohort, target, units, original files, grouping and known limitations. The [release catalogue](../../docs/catalogue.md#release-260-additions) links to the sources and prepared examples.

## Load and split

Use `scripts.read_dataset.iter_records` to stream the distributed shards. For the suggested within-task experiments, join [assignments.csv.gz](../../splits/batch7/assignments.csv.gz) on `sample_id` and use its `split` column. Each new record has one assignment. [Summary counts](../../splits/batch7/summary.json) include training, validation and test. Give the model the English `prompt`; keep outcome, provenance, group and partition fields outside the input.

| Dataset | Evaluation population and partitions |
|---|---|
| QM9 | Hold out entire molecular formula groups. Groups containing a molecule matched to the existing FreeSolv release are assigned to training. FreeSolv sample IDs are provenance for checking the reverse direction if FreeSolv is the evaluation target. |
| Perovskite Database | Group papers connected by identical device descriptions. A large connected group belongs to training. Report coverage of the remaining designs when interpreting validation and test scores. |
| Paderborn motor | Hold out whole measurement sessions. Each input summarizes one non-overlapping minute. All sessions use the same prototype. |
| OMNI 2 | Six hours of observations predict the speed six hours after the final input. Non-overlapping windows stay within calendar years. Train through 2020, validate in 2021–2022, and test in 2023–2024. The science archive has retrospective time alignment. |
| CaloChallenge Dataset 2 | The first file keeps 90,025 training and 9,975 validation showers (group hash modulo ten). In the reference file, sort by incident energy and then group ID, divide into ten equal bins, and reserve the 1,000 lowest group hashes in each bin for test. Its remaining 90,000 showers enter Jev training. Use the assignment CSV for this protocol. The record-level split identifies the original file. Models trained on these 90,000 events cannot use the entire reference file as an independent test. |
| TESS–Keck radial velocities | Hold out host stars. The cohort contains 54 planets around 49 hosts. Transit and host measurements come from MacDougall et al. (2023); labels and errors come from Polanski et al. (2024). The NASA Planetary Systems table cross-checks the identity and reported mass. |
| USCrop | Hold out target years across counties. Train through 2010, validate in 2011–2015, and test in 2016–2020. A county may occur in multiple periods. |
| Mango spectra | Preserve the supplied calibration, tuning and external-validation cohorts as train, validation and test. Multiple scans may come from one fruit. |
| WDI | Hold out target years across economies. Train through 2014, validate in 2015–2019, and test in 2020–2024. Historical growth rates come from the same frozen revision vintage. |

For automatically allocated groups, the exporter targets 70/15/15 by record count. It reserves any mandatory training groups first, then visits the remaining groups in decreasing size, breaks ties by released group ID, and places each in the partition with the largest outstanding target. Whole-group and source-defined splits can differ from these percentages. The exporter checks both group and visible-input disjointness in every new source. To evaluate transfer to new tasks, reserve the entire task or related source family before fitting.

## Rebuild

Reading the published data requires only Python's standard library. Rebuilding the new sources also requires NumPy, h5py and RDKit (for the match to the published FreeSolv structures), plus curl and a scratch directory with room for multi-gigabyte source files and SQLite intermediates. For a Python 3.13 environment, install the [rebuild dependencies](requirements.txt). From the repository root, run

```sh
python3 preprocessing/batch7/rebuild.py /tmp/jev-v260-rebuild
python3 scripts/verify_release.py
```

The rebuild reads the source inventories, restores any bundled snapshots, downloads missing inputs and checks their SHA-256 digests. It reconstructs the inputs, labels, prompts and provenance, packages the data in a scratch directory, and compares record digests and split assignments with this release. If a mutable upstream archive changes, supply the matching recorded version in the scratch directory. The WDI source folder includes the two original compressed API responses. The TESS–Keck snapshot preserves the catalogue cross-check, and the original research papers supply the model inputs and labels. Source-specific attribution and terms appear in the [license inventory](../../DATA_LICENSES.md#release-260-attribution).
