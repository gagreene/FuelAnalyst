"""
Value and byte parity of the stand-mean weighting change against the integration base.

This is a one-off release verification of the stand-mean weighting change, not a regression
test: it compares the current code with commit 3ec90d7 (BASE_SHA, the commit immediately
preceding the first weighting change) and expects every output other than the stand means to
be byte-identical. Any later unrelated change to the outputs or to the vendored ConPyro
revision (for example a re-vendor that rewrites UPSTREAM.md) makes it fail by design, so it is
skipped unless the environment variable FUEL_ANALYST_RUN_PARITY is set to 1. Run it from the
repository root with:

    FUEL_ANALYST_RUN_PARITY=1 pytest tests/integration/test_stand_mean_value_parity.py

Both revisions run in separate interpreters on identical example inputs (same dependencies, same
vendored ConPyro revision, default dictionaries, every optional writer enabled). The 110
previous BA-weighted series must reappear unchanged under their ``_mean_bawtd`` names, the 72
reused ``cbh``/``dcbh``/``fsg`` ``*_mean`` names become per-stem means, and every other output
must be unchanged. Also skipped when the base commit is unavailable (for example a shallow
clone).
"""
from collections import Counter
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile

import pandas as pd
import pytest

# Full SHA of the revision preceding the first weighting change (release notes record it).
BASE_SHA = '3ec90d7dcba7c74fa9d82850c7b3ec747462b482'

pytestmark = pytest.mark.skipif(
    os.environ.get('FUEL_ANALYST_RUN_PARITY') != '1',
    reason='one-off release verification against ' + BASE_SHA[:7] + ' that breaks on any later '
           'unrelated output change; set FUEL_ANALYST_RUN_PARITY=1 to run it',
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_INPUT_DIR = _REPO_ROOT / 'examples' / 'data' / 'Survey123_Data'

_RUNNER = '''
import sys

if __name__ == '__main__':
    src, in_dir, out_dir, where = sys.argv[1:5]
    sys.path.insert(0, src)
    from fuel_analyst import pipeline
    with open(where, 'w', encoding='utf-8') as handle:
        handle.write(pipeline.__file__)
    pipeline.fuel_analyst(
        in_dir=in_dir,
        out_dir=out_dir,
        gen_conpyro_df=True,
        gen_fofem_consume_df=True,
        gen_fofem_gui_app_tree_df=True,
    )
'''

_FRAME_FILES = ('master_fuel_df.csv', str(Path('3_Trees') / 'survey_0.csv'))
_BYTE_FILES = (
    'conpyro_df.csv',
    'fofem_consume_si_df.csv',
    'fofem_gui_app_tree_mortality_df.csv',
    'fbp_prep_df.csv',
    str(Path('3_Trees') / 'tree_plot_2.csv'),
    'master_tree_df.csv',
    'fuelanalyst_errors.csv',
)
_EXPECTED_COLUMNS = {
    'master_fuel_df.csv': (652, 733),
    str(Path('3_Trees') / 'survey_0.csv'): (504, 585),
}
_MEAN_ATTS = ('ht', 'cbh', 'dcbh', 'fsg', 'flame_length', 'fire_intensity')
_REUSED_ATTS = ('cbh', 'dcbh', 'fsg')
_ATT_PATTERN = re.compile(r'^stand_(' + '|'.join(_MEAN_ATTS) + r')_')


def _run(src_root, out_dir, where, runner):
    """
    Run fuel_analyst() from one source tree in a separate interpreter.

    :param src_root: Directory placed first on sys.path (contains the fuel_analyst package).
    :param out_dir: Output directory for every result file.
    :param where: File that receives the imported pipeline module path.
    :param runner: Path of the runner script.
    :return: Path of the pipeline module that was imported; writes all results to out_dir.
    """
    subprocess.run(
        [sys.executable, str(runner), str(src_root), str(_INPUT_DIR), str(out_dir), str(where)],
        check=True, capture_output=True, text=True, cwd=str(out_dir.parent), timeout=900,
    )
    return Path(where.read_text(encoding='utf-8'))


def _read_text(path):
    """
    Read a result CSV as raw text indexed by unique_id (missing values stay empty strings).

    :param path: CSV path.
    :return: DataFrame of strings indexed by unique_id.
    """
    return pd.read_csv(path, dtype=str, keep_default_na=False).set_index('unique_id')


def _read_numeric(path):
    """
    Read a result CSV with numeric parsing indexed by unique_id.

    :param path: CSV path.
    :return: DataFrame indexed by unique_id.
    """
    return pd.read_csv(path, low_memory=False).set_index('unique_id')


def _classify(old_columns, new_columns):
    """
    Classify the header change between the base and the current revision.

    :param old_columns: Base header (without unique_id).
    :param new_columns: Current header (without unique_id).
    :return: Dict with the rename mapping, reused, removed, new, and unaffected names.
    """
    old_mean = [c for c in old_columns if c.startswith('stand_') and c.endswith('_mean')]
    old_cbd = [c for c in old_columns if c.startswith('stand_cbd_kgpm3_')]
    mapping = {c: c + '_bawtd' for c in old_mean}
    mapping.update({c: c + '_mean_bawtd' for c in old_cbd})
    reused = [c for c in old_mean if _ATT_PATTERN.match(c).group(1) in _REUSED_ATTS]
    return {
        'old_mean': old_mean,
        'old_cbd': old_cbd,
        'mapping': mapping,
        'reused': reused,
        'removed': [c for c in old_columns if c not in new_columns],
        'new': [c for c in new_columns if c not in old_columns],
        'unaffected': [c for c in old_columns if c not in mapping],
    }


@pytest.fixture(scope='module')
def parity_dirs(tmp_path_factory):
    """
    Run the base revision (git archive) and the current code on identical inputs.

    :param tmp_path_factory: Pytest factory for module-scoped temporary directories.
    :return: Tuple (base output dir, current output dir, base source root, current source root).
    """
    check = subprocess.run(
        ['git', 'cat-file', '-e', BASE_SHA + '^{commit}'], cwd=str(_REPO_ROOT), capture_output=True,
    )
    if check.returncode != 0:
        pytest.skip('base commit ' + BASE_SHA + ' is not available in this clone')
    work = tmp_path_factory.mktemp('stand_mean_parity')
    archive = work / 'base.tar'
    subprocess.run(
        ['git', 'archive', '--format=tar', '-o', str(archive), BASE_SHA],
        cwd=str(_REPO_ROOT), check=True,
    )
    base_tree = work / 'base_tree'
    base_tree.mkdir()
    with tarfile.open(archive) as handle:
        handle.extractall(base_tree, filter='data')
    runner = work / 'run_fuel_analyst.py'
    runner.write_text(_RUNNER, encoding='utf-8')

    base_src = base_tree / 'src'
    current_src = _REPO_ROOT / 'src'
    out_base, out_new = work / 'out_base', work / 'out_new'
    base_module = _run(base_src, out_base, work / 'where_base.txt', runner)
    new_module = _run(current_src, out_new, work / 'where_new.txt', runner)
    # Each run must import the intended source tree, not an installed copy of the other.
    assert Path(base_module).resolve().is_relative_to(base_src.resolve())
    assert Path(new_module).resolve().is_relative_to(current_src.resolve())
    return out_base, out_new, base_src, current_src


@pytest.mark.integration
@pytest.mark.slow
def test_runs_share_the_vendored_conpyro_revision(parity_dirs):
    """The only variable between the runs is the weighting change, not ConPyro."""
    _, _, base_src, current_src = parity_dirs
    base_note = (base_src / 'fuel_analyst' / '_vendor' / 'conpyro' / 'UPSTREAM.md').read_bytes()
    new_note = (current_src / 'fuel_analyst' / '_vendor' / 'conpyro' / 'UPSTREAM.md').read_bytes()
    assert base_note.replace(b'\r\n', b'\n') == new_note.replace(b'\r\n', b'\n')


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize('rel', _BYTE_FILES)
def test_unaffected_output_files_are_byte_identical(parity_dirs, rel):
    out_base, out_new, _, _ = parity_dirs
    assert (out_base / rel).read_bytes() == (out_new / rel).read_bytes()


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize('rel', _FRAME_FILES)
def test_header_inventory_and_counts(parity_dirs, rel):
    out_base, out_new, _, _ = parity_dirs
    old = list(pd.read_csv(out_base / rel, nrows=0).columns)
    new = list(pd.read_csv(out_new / rel, nrows=0).columns)
    expected_old, expected_new = _EXPECTED_COLUMNS[rel]
    assert (len(old), len(new)) == (expected_old, expected_new)

    parts = _classify([c for c in old if c != 'unique_id'], [c for c in new if c != 'unique_id'])
    counts = Counter(_ATT_PATTERN.match(c).group(1) for c in parts['old_mean'])
    assert counts == {'ht': 27, 'cbh': 18, 'dcbh': 27, 'fsg': 27, 'flame_length': 1, 'fire_intensity': 1}
    assert len(parts['old_mean']) == 101 and len(parts['old_cbd']) == 9
    assert len(parts['mapping']) == 110
    assert len(parts['reused']) == 72
    assert Counter(_ATT_PATTERN.match(c).group(1) for c in parts['reused']) == {'cbh': 18, 'dcbh': 27, 'fsg': 27}

    # 110 successors, all new; 72 old names are reused; 29 + 9 old names are gone.
    successors = set(parts['mapping'].values())
    assert len(successors) == 110 and successors <= set(new) and not successors & set(old)
    assert set(parts['reused']) <= set(new)
    removed_mean = [c for c in parts['removed'] if c in parts['old_mean']]
    removed_cbd = [c for c in parts['removed'] if c in parts['old_cbd']]
    assert len(removed_mean) == 29 and len(removed_cbd) == 9
    assert len(parts['removed']) == 38 and len(parts['new']) == 119
    assert {_ATT_PATTERN.match(c).group(1) for c in removed_mean} == {'ht', 'flame_length', 'fire_intensity'}
    new_standard_cbd = [c for c in parts['new'] if c not in successors]
    assert len(new_standard_cbd) == 9
    assert all(c.startswith('stand_cbd_kgpm3_') and c.endswith('_mean') for c in new_standard_cbd)
    assert len(new) - len(old) == 81
    assert len(set(new)) == len(new)

    # Surviving columns keep their relative order.
    kept = [c for c in old if c in set(new)]
    assert [c for c in new if c in set(old)] == kept


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize('rel', _FRAME_FILES)
def test_previous_ba_series_reappear_unchanged_under_bawtd_names(parity_dirs, rel):
    out_base, out_new, _, _ = parity_dirs
    base = _read_text(out_base / rel)
    new = _read_text(out_new / rel)
    assert base.index.is_unique and new.index.is_unique
    assert set(base.index) == set(new.index)
    new = new.loc[base.index]
    mapping = _classify(list(base.columns), list(new.columns))['mapping']
    assert len(mapping) == 110

    # Raw text equality covers values and missing values (empty strings) together.
    mismatched = [old for old, succ in mapping.items() if not base[old].equals(new[succ])]
    assert mismatched == []
    # Missing values really are part of the comparison.
    assert sum((base[c] == '').sum() for c in mapping) > 0
    # Numeric view agrees too (same NaN mask, equal values).
    base_num = _read_numeric(out_base / rel).loc[base.index]
    new_num = _read_numeric(out_new / rel).loc[base.index]
    for old, succ in mapping.items():
        pd.testing.assert_series_equal(base_num[old], new_num[succ], check_names=False, check_exact=True)


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize('rel', _FRAME_FILES)
def test_unaffected_columns_are_unchanged(parity_dirs, rel):
    out_base, out_new, _, _ = parity_dirs
    base = _read_text(out_base / rel)
    new = _read_text(out_new / rel).loc[base.index]
    parts = _classify(list(base.columns), list(new.columns))
    # Everything except the 110 renamed series (the 72 reused names are tested separately).
    unaffected = parts['unaffected']
    assert len(unaffected) == len(base.columns) - 110
    assert not set(unaffected) & set(parts['mapping'])
    assert [c for c in unaffected if not base[c].equals(new[c])] == []


@pytest.mark.integration
@pytest.mark.slow
@pytest.mark.parametrize('rel', _FRAME_FILES)
def test_reused_names_now_hold_per_stem_means(parity_dirs, rel):
    out_base, out_new, _, _ = parity_dirs
    base = _read_numeric(out_base / rel)
    new = _read_numeric(out_new / rel).loc[base.index]
    reused = _classify(list(base.columns), list(new.columns))['reused']
    assert len(reused) == 72

    changed = 0
    for name in reused:
        standard, bawtd = new[name], new[name + '_bawtd']
        # The standard mean exists exactly where the BA-weighted mean does.
        assert (standard.isna() == bawtd.isna()).all(), name
        # A per-stem mean stays within the group's raw extremes (min and max cover every stem of
        # the group, so this holds for any correct weighting, but a denominator that counts stems
        # without a value, as before 0.1.1, can pull the mean below the minimum).
        low, high = new[name[:-len('_mean')] + '_min'], new[name[:-len('_mean')] + '_max']
        inside = ((standard >= low - 1e-9) & (standard <= high + 1e-9)) | standard.isna()
        assert inside.all(), name
        if not standard.fillna(-1).equals(base[name].fillna(-1)):
            changed += 1
    assert changed > 0

    # New standard CBD ratios exist wherever the BA-weighted ratio does.
    for name in [c for c in new.columns if c.startswith('stand_cbd_kgpm3_') and c.endswith('_mean')]:
        assert (new[name].isna() == new[name + '_bawtd'].isna()).all(), name
