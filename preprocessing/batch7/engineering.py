"""Build the pinned QM9, perovskite solar cell and Paderborn motor regression tasks."""
import csv
import gzip
import hashlib
import io
import json
import math
import re
import sys
import tarfile
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from zipfile import ZipFile

RELEASE = Path(__file__).resolve().parents[2]
QM_ARCHIVE = 'raw/qm9/dsgdb9nsd.xyz.tar.bz2'
QM_EXCLUSIONS = 'raw/qm9/uncharacterized.txt'
QM_README = 'raw/qm9/readme.txt'
PV_ARCHIVE = 'raw/perovskite/perovskitedatabase_data-v1.0.1.zip'
PV_CSV = 'Jesperkemist-perovskitedatabase_data-9b6ed4c/data/Perovskite_database_content_all_data.csv'
MOTOR_ARCHIVE = 'raw/pmsm/electric-motor-temperature-v3.zip'
MOTOR_FILE = 'measures_v2.csv'
PINNED = {
    QM_ARCHIVE: ('https://ndownloader.figshare.com/files/3195389', '3a63848ac80691bdb8d41834b575afad345b9300d7a2db0c38adb7f6eaa8360c'),
    QM_EXCLUSIONS: ('https://ndownloader.figshare.com/files/3195404', '3aa5115d540b356de94791d4a74c3bf1ed91c469ecf52a4f5d7cc0506fe02e24'),
    QM_README: ('https://ndownloader.figshare.com/files/3195392', '0ee83fc21faa9527ebe89fad0ce8f2bd2da1cbd35a3c7edc199f4ad21d31d97a'),
    PV_ARCHIVE: ('https://zenodo.org/api/records/5837035/files/Jesperkemist%2Fperovskitedatabase_data-v1.0.1.zip/content', '4de4e9756bad9c9ba7407fe621345666fad79b3bb6bbe24396495f7f490ceae4'),
    MOTOR_ARCHIVE: ('https://www.kaggle.com/api/v1/datasets/download/wkirgsn/electric-motor-temperature?datasetVersionNumber=3', '10e49e6220fa3c8a9d22c8bab8280ffe2d5e1e3380a6a18bcfc64ea2e8b56b92'),
}


def inventory(work, paths):
    files = []
    for name in paths:
        url, expected = PINNED[name]
        path = work / name
        sha = hashlib.sha256()
        with path.open('rb') as raw:
            for block in iter(lambda: raw.read(1024 * 1024), b''):
                sha.update(block)
        if sha.hexdigest() != expected:
            raise ValueError(f'Source version mismatch for {name}')
        files.append({'relativepath': name, 'url': url, 'sha256': expected, 'bytes': path.stat().st_size})
    return files


def write_row(dest, task, inputs, label, group, refs, **extra):
    record = dict(task_key=task, input=inputs, label=label, group_key=group, split='unassigned', source_refs=refs, **extra)
    dest.write(json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(',', ':')) + '\n')


def save_meta(output, slug, metadata):
    (output / f'{slug}.meta.json').write_text(json.dumps(metadata, ensure_ascii=False, allow_nan=False, indent=2) + '\n', encoding='utf8')


def definition(name, unit, instruction, fields):
    return dict(target_name=name, unit=unit, type='continuous', instruction=instruction, field_description=fields)


def without_stereo(inchi):
    return '/'.join(part for part in inchi.split('/') if not part.startswith(('t', 'm', 's', 'b')))


def freesolv_index():
    from rdkit import Chem, rdBase

    index = defaultdict(list)
    manifest = json.loads((RELEASE / 'manifest.json').read_text(encoding='utf8'))
    entry = next(item for item in manifest['datasets'] if item.get('dataset_id') == 'freesolv')
    for shard in entry['files']:
        with gzip.open(RELEASE / shard['path'], 'rt', encoding='utf8') as raw:
            for line in raw:
                r = json.loads(line)
                compound = Chem.MolFromSmiles(r['input']['smiles'])
                inchi = Chem.MolToInchi(compound) if compound is not None else ''
                if not inchi.startswith('InChI=1S/'):
                    raise ValueError(f'FreeSolv structure failed standard InChI conversion: {r["sample_id"]}')
                index[without_stereo(inchi)].append((inchi, r['sample_id']))
    if sum(map(len, index.values())) != 642:
        raise ValueError('The reference FreeSolv cohort changed.')
    return index, rdBase.rdkitVersion, entry['uncompressed_sha256']


def build_qm9(work, output):
    files = inventory(work, (QM_ARCHIVE, QM_EXCLUSIONS, QM_README))
    reference, rdkit_version, freesolv_sha = freesolv_index()
    exclusions = {int(m[1]) for m in re.finditer(r'^\s*(\d+)\s+', (work / QM_EXCLUSIONS).read_text(), re.M)}
    if len(exclusions) != 3054:
        raise ValueError('Unexpected QM9 geometry exclusion list.')
    task = 'dipole_moment'
    matched, exact, link_ids, seen = set(), set(), set(), set()
    formulas = Counter()
    with tarfile.open(work / QM_ARCHIVE, 'r|bz2') as archive, (output / 'qm9.jsonl').open('w', encoding='utf8') as dest:
        for member in archive:
            lines = archive.extractfile(member).read().decode('ascii').splitlines()
            props = lines[1].split()
            idx, count = int(props[1]), int(lines[0])
            if member.name != f'dsgdb9nsd_{idx:06d}.xyz' or len(props) != 17 or idx in seen:
                raise ValueError(f'Unexpected QM9 identifier or property vector: {member.name}')
            seen.add(idx)
            if idx in exclusions:
                continue
            atoms = []
            for line in lines[2:2 + count]:
                symbol, x, y, z, _ = line.split()
                if symbol not in ('C', 'H', 'N', 'O', 'F'):
                    raise ValueError(f'Unexpected element in {member.name}')
                xyz = [float(text.replace('*^', 'e')) for text in (x, y, z)]
                atoms.append([symbol, *xyz])
            inchi_original, inchi_relaxed = lines[count + 4].split()
            if not all(s.startswith('InChI=1S/') for s in (inchi_original, inchi_relaxed)):
                raise ValueError(f'QM9 standard InChI missing: {member.name}')
            group = inchi_relaxed.split('/')[1]
            formulas[group] += 1
            dipole = float(props[5])
            if dipole < 0 or len(atoms) != count or len(lines) != count + 5:
                raise ValueError(f'Invalid QM9 geometry or label: {member.name}')
            extra = {}
            matches = sorted(set(reference.get(without_stereo(inchi_relaxed), []) + reference.get(without_stereo(inchi_original), [])))
            if matches:
                matched.add(idx)
                ids = sorted({sample for _, sample in matches})
                exact_ids = sorted({sample for key, sample in matches if key in (inchi_original, inchi_relaxed)})
                if exact_ids:
                    exact.add(idx)
                link_ids.update(ids)
                extra = dict(quality_flags=['freesolv_constitution_overlap'], freesolv_related_sample_ids=ids,
                             freesolv_exact_inchi_sample_ids=exact_ids)
            refs = [{'archive': Path(QM_ARCHIVE).name, 'file': member.name, 'row': 2,
                     'property': 'mu', 'coordinate_lines_inclusive': [3, 2 + count]}]
            write_row(dest, task, {'atoms': atoms}, dipole, group, refs, **extra)
    if len(seen) != 133885 or not exclusions.issubset(seen) or sum(formulas.values()) != 130831:
        raise ValueError('QM9 released population changed.')
    save_meta(output, 'qm9', dict(name='QM9 equilibrium molecular dipole moments', dataset_id='qm9',
        dataset_family='gdb9_qm9', candidate_id='B7-QM9', version='QM9 Figshare collection v5, geometry file v2',
        source_url='https://doi.org/10.6084/m9.figshare.c.978904.v5',
        source_citation='Ramakrishnan R, Dral PO, Rupp M and von Lilienfeld OA. Quantum chemistry structures and properties of 134 kilo molecules. Scientific Data 1, 140022 (2014). doi:10.1038/sdata.2014.22.',
        license={'name': 'CC0 1.0', 'url': 'https://creativecommons.org/publicdomain/zero/1.0/', 'evidence': 'https://figshare.com/articles/dataset/1057646'},
        source_files=files, raw_rows_selected=len(seen), excluded_source_rows=len(exclusions),
        preparation='One row per original XYZ geometry retained after the authors’ geometry-consistency exclusions. Atom sequence and Cartesian coordinates are preserved. The scalar is the calculated dipole magnitude from the second XYZ line, in the original Debye unit.',
        excluded_input_columns=['Mulliken partial charges', 'mu', 'other calculated properties', 'frequencies', 'SMILES', 'InChI', 'source_id'],
        split_guidance='Group by molecular formula, keeping constitutional isomers together. For unseen-molecule evaluation jointly honor FreeSolv overlap metadata across sources when selecting splits.',
        cross_source_check={'reference_dataset': 'freesolv', 'reference_uncompressed_sha256': freesolv_sha,
          'reference_records': 642, 'method': 'Convert released FreeSolv SMILES to standard InChI with RDKit. Check both GDB9 and relaxed source InChIs exactly and without stereochemistry layers. Related sample IDs are provenance only.',
          'rdkit_version': rdkit_version, 'qm9_records_matching_without_stereo': len(matched), 'qm9_records_matching_exact_inchi': len(exact), 'distinct_related_freesolv_samples': len(link_ids)},
        quality_findings=[f'{len(formulas)} formula groups. Labels are electronic structure calculations for neutral small molecules.'],
        tasks={task: definition('magnitude of the molecular dipole moment', 'Debye',
          'Estimate the B3LYP/6-31G(2df,p) dipole-moment magnitude of this isolated neutral molecule from its optimized equilibrium geometry.',
          'atoms lists each atom as [element symbol, x, y, z]. Cartesian coordinates are in angstroms. Return a nonnegative magnitude in Debye.')}))


PV_FIELDS = {'layer_stack': 'Cell_stack_sequence', 'architecture': 'Cell_architecture',
             'perovskite_composition': 'Perovskite_composition_long_form', 'deposition_procedure': 'Perovskite_deposition_procedure'}


def build_perovskite(work, output):
    files = inventory(work, (PV_ARCHIVE,))
    task = 'reverse_scan_efficiency'
    papers, filtered, configs, pairs = set(), Counter(), set(), set()
    with ZipFile(work / PV_ARCHIVE) as archive, archive.open(PV_CSV) as raw, \
            io.TextIOWrapper(raw, encoding='utf-8-sig', newline='') as csvfile, (output / 'perovskite.jsonl').open('w', encoding='utf8') as dest:
        for rownum, row in enumerate(csv.DictReader(csvfile), 1):
            doi = row['Ref_DOI_number'].strip().lower()
            inputs = {key: row[column].strip() for key, column in PV_FIELDS.items()}
            try:
                y = float(row['JV_reverse_scan_PCE'])
                intensity = float(row['JV_light_intensity'])
            except ValueError:
                filtered['missing_or_unparseable_intensity_or_efficiency'] += 1
                continue
            if row['JV_light_spectra'].strip().lower() != 'am 1.5' or intensity != 100:
                filtered['different_or_missing_illumination'] += 1
            elif not 0 < y <= 100:
                filtered['outside_positive_efficiency_cohort'] += 1
            elif not doi.startswith('10.') or any(x.lower() in ('','unknown','nan','na','unspecified') for x in inputs.values()):
                filtered['missing_doi_or_design_specification'] += 1
            else:
                papers.add(doi)
                config = tuple(inputs.values())
                configs.add(config)
                pairs.add((config, y))
                refs = [{'archive': Path(PV_ARCHIVE).name, 'file': PV_CSV, 'row': rownum, 'paper_doi': doi, 'column': 'JV_reverse_scan_PCE'}]
                write_row(dest, task, inputs, y, doi, refs)
    if (rownum, rownum-sum(filtered.values()), len(papers), len(configs), len(pairs)) != (42443, 37910, 6731, 9281, 33800):
        raise ValueError('Perovskite paper/design cohort changed.')
    save_meta(output, 'perovskite', dict(name='Perovskite Database reverse-scan device efficiency', dataset_id='perovskite_db',
        dataset_family='perovskite_database_project', candidate_id='B7-PEROVSKITE', version='Archive v1.0.1, January 2022',
        source_url='https://zenodo.org/records/5837035', source_citation='Jacobsson TJ et al. The Perovskite Database (Archive), v1.0.1, doi:10.5281/zenodo.5837035. An open-access database and analysis tool for perovskite solar cells based on the FAIR data principles, Nature Energy 7, 107–115 (2022), doi:10.1038/s41560-021-00941-3.',
        license={'name':'CC BY 4.0','url':'https://creativecommons.org/licenses/by/4.0/'}, source_files=files,
        raw_rows_selected=rownum, excluded_source_rows=sum(filtered.values()), exclusion_counts=dict(filtered),
        preparation='Selected positive reverse-scan reported efficiency at 100 mW/cm² with case-insensitive AM 1.5. Required a paper DOI and four visible device design specifications with recorded non-placeholder values. Preserved original text case and omitted all device performance measurements from the prompt.',
        split_guidance='Keep each paper and each identical visible input in one connected group. Put the largest connected component into train when evaluating unseen papers and designs; smaller evaluation groups represent the less-connected remainder.',
        excluded_input_columns=['paper_doi','Ref_ID','JV_reverse_scan_PCE','JV_default_PCE','JV_reverse_scan_Jsc','JV_reverse_scan_Voc','JV_reverse_scan_FF'],
        quality_findings=[f'{len(papers)} distinct normalized paper DOIs and {len(configs)} design descriptions. Repeated descriptions can represent different devices from different papers. Source reports positive efficiencies for this selected cohort.'],
        tasks={task:definition('reported reverse-scan power conversion efficiency', 'percent',
          'Estimate the reported reverse current-voltage scan power conversion efficiency of this perovskite solar cell under AM 1.5 illumination at 100 mW/cm². The selected cohort has positive reported efficiencies.',
          'layer_stack gives the ordered device layers. architecture is the device architecture code (nip or pin where supplied); perovskite_composition and deposition_procedure preserve the reported absorber composition and fabrication description.')}))


MOTOR_CHANNELS = ('ambient', 'coolant', 'motor_speed', 'i_d', 'i_q', 'u_d', 'u_q')


def build_pmsm(work, output):
    files = inventory(work, (MOTOR_ARCHIVE,))
    profiles, windows, tails, rownum = set(), 0, 0, 0
    task = 'magnet_temperature'
    with ZipFile(work / MOTOR_ARCHIVE) as archive, archive.open(MOTOR_FILE) as raw, \
            io.TextIOWrapper(raw, encoding='utf8', newline='') as csvfile, (output / 'pmsm.jsonl').open('w', encoding='utf8') as dest:
        reader = csv.reader(csvfile)
        header = next(reader)
        cols = [header.index(name) for name in MOTOR_CHANNELS]
        label_col, session_col = header.index('pm'), header.index('profile_id')
        for profile, rows in groupby(reader, key=lambda r: r[session_col]):
            if profile in profiles:
                raise ValueError(f'Profile {profile} spans multiple runs in the source.')
            profiles.add(profile)
            history, block = [], []
            for i, row in enumerate(rows, 1):
                rownum += 1
                values = [float(row[j]) for j in cols]
                if not all(math.isfinite(x) for x in values):
                    raise ValueError(f'Non-finite PMSM signal in row {rownum}')
                block.append(values)
                if len(block) == 10:
                    history.append([math.fsum(channel) / 10 for channel in zip(*block)])
                    block = []
                if len(history) == 12:
                    label = float(row[label_col])
                    refs = [{'archive': Path(MOTOR_ARCHIVE).name, 'file': MOTOR_FILE, 'row': rownum - 119, 'last_row': rownum,
                             'label_row': rownum, 'column': 'pm', 'profile_id': profile}]
                    write_row(dest, task, {'history_columns': list(MOTOR_CHANNELS), 'history': history}, label, profile, refs,
                              entity_id='profile-' + profile, time_key=f'session_sample_{i}')
                    windows += 1
                    history = []
            tails += i % 120
    if (rownum, len(profiles), windows, tails) != (1330816, 69, 11061, 3496):
        raise ValueError('Motor measurement window coverage changed.')
    save_meta(output, 'pmsm', dict(name='Paderborn PMSM rotor magnet temperature', dataset_id='paderborn_pmsm',
        dataset_family='paderborn_electric_motor_temperature', candidate_id='B7-PMSM', version='Electric Motor Temperature April 26, 2021 release (measures_v2.csv)',
        source_url='https://www.kaggle.com/datasets/wkirgsn/electric-motor-temperature',
        source_citation='Wilhelm Kirchgässner, Oliver Wallscheid and Joachim Böcker, Electric Motor Temperature, Paderborn University LEA. Kaggle, 2021. DOI: 10.34740/KAGGLE/DSV/2161054.',
        license={'name':'CC BY-SA 4.0','url':'https://creativecommons.org/licenses/by-sa/4.0/', 'scope':'Source measurements and this adapted dataset. Preserve attribution, adaptation notice and the applicable share-alike terms.'},
        source_files=files, raw_rows_selected=rownum, excluded_source_rows=tails,
        preparation='Split each contiguous measurement session into disjoint windows of 120 consecutive 2 Hz rows. Within each window, average each channel separately over twelve successive blocks of ten observations. Use the source permanent magnet temperature at the final row as the scalar target. Omit incomplete session tails.',
        split_guidance='Assign each entire measurement profile to one partition. Session-local indices do not establish chronological order across different profiles. All sessions concern one prototype.',
        excluded_input_columns=['pm','stator_winding','stator_tooth','stator_yoke','torque','profile_id'],
        quality_findings=[f'{len(profiles)} measurement profiles supply {windows} non-overlapping complete windows. The {tails} trailing measurements belong to incomplete final windows.'],
        tasks={task:definition('permanent magnet temperature at the end of the observation window', 'degrees Celsius',
          'Estimate the temperature of the rotor permanent magnets in this test-bench synchronous motor at the end of the observed minute.',
          'history contains twelve successive five-second mean vectors in chronological order. history_columns gives the vector order. ambient and coolant are temperatures in degrees Celsius, motor_speed is rotational speed in rpm, i_d/i_q are direct/quadrature stator currents in amperes and u_d/u_q are the corresponding voltages in volts.')}))


BUILDERS = {'qm9': build_qm9, 'perovskite': build_perovskite, 'pmsm': build_pmsm}


def build(work, output):
    output.mkdir(parents=True, exist_ok=True)
    for builder in BUILDERS.values():
        builder(work, output)


if __name__ == '__main__':
    build(Path(sys.argv[1]), Path(sys.argv[2]))
