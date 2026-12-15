# FuelAnalyst codebase reference

This document describes the current package architecture and its important runtime
contracts. For installation and user workflows, start with the
[main README](../README.md) or [quick start](../QUICK_START.md).

## Purpose

FuelAnalyst converts related ArcGIS Survey123 forest-fuel inventories into
analysis-ready plot, tree, fuel-load, and model-preparation tables. It also
provides workflows for BC FBP fuel typing, NRCAN weather extraction and merging,
and optional ConPyro and FOFEM execution.

The core pipeline calculates:

- stable plot identities and plot attributes;
- plant, regeneration, canopy-cover, tree, sapling, forest-floor, and woody-fuel
  attributes;
- tree density, basal area, biomass, crown fuels, fuel strata gap, and fire
  attributes;
- ConPyro, FBP, FOFEM mortality, and FOFEM consumption preparation tables; and
- one centralized data-quality report for each completed pipeline run.

## Package and repository layout

```text
FuelAnalyst/
|-- .github/workflows/            tests.yml (release-tag and manual tests) and no-ai-attribution.yml (PR check)
|-- pyproject.toml                 Package metadata, dependencies, and pytest config
|-- uv.lock                        Generated contributor lock file
|-- LICENSE.txt                    Apache License 2.0
|-- NOTICE.txt, licenses/          Third-party notices (ConPyro MIT, BCWFT2018)
|-- CITATION.cff                   Citation metadata
|-- scripts/                       Maintenance scripts (vendor refresh, FOFEM runtime refresh, wheel check, attribution hook)
|-- packages/fofem694-runtime/    Optional Windows FOFEM 6.9.4 runtime wheel
|-- src/fuel_analyst/
|   |-- __init__.py                Lazily loaded public API
|   |-- pipeline.py                Survey123 orchestrator (fuel_analyst()) and default re-exports
|   |-- fuel_analyst.py            Deprecated alias of pipeline.py (since 0.6.0)
|   |-- tools/                     Optional supporting scripts
|   |   |-- extract_nrcan_wx.py    NRCAN raster extraction
|   |   |-- fbp_fuel_type.py       BC FBP fuel typing
|   |   |-- merge_wx_data.py       Plot/weather merge
|   |-- fire_models.py             ConPyro and FOFEM orchestration (run_conpyro())
|   |-- run_conpyro.py             Deprecated alias of fire_models.py (since 0.6.0)
|   |-- _vendor/                   Vendored BCWFT2018 module and ConPyro package
|   |-- components/
|   |   |-- _default_configs.py    All default configuration dictionaries (stdlib only)
|   |   |-- error_handling.py      Run-scoped logging and CSV reports
|   |   |-- plot_attributes.py
|   |   |-- plants_regen.py
|   |   |-- stand_summary_metrics.py  Stand-summary metric rules (mean, mean_bawtd, mean_blend, CBD)
|   |   |-- trees.py
|   |   |-- canopy_cover.py
|   |   |-- woody_debris.py
|   |   |-- conpyro_attributes.py
|   |   |-- fofem_attributes.py
|   |   |-- fofem_emissions.py
|   |   |-- fofem_moisture.py      FOFEM fuel moisture derivation and validation
|   |   |-- fofem_mortality.py
|   |   |-- fofem_gui_emissions.py
|   |   |-- fofem_units.py
|   |   |-- fwis_moisture_content.py
|   |   |-- helper.py
|   |   |-- table_reader.py        Survey123 table reader (eight input formats)
|   |   `-- tree_sampling.py       Tree sampling protocols and DBH cutoffs
|   `-- supporting_data/           Packaged CSV and ecodivision data
|-- models/photoload/              Reproducible PhotoLoad model-development workflow
|-- examples/
|   |-- data/                     Checked-in example inputs
|   |-- run_fuel_analyst_conpyro_demo.py, run_fuel_analyst_cfis_demo.py   Standalone demos
|   |-- weather_pipeline/         Weather extraction and merge regeneration script
|   |-- generate_multiformat_example_datasets.py   Writes the example data in every input format
|   |-- tutorial/                 Notebook and editor setup guide
|   `-- results/                  Generated outputs (not tracked)
|-- tests/                         Unit, integration, regression, and test data
`-- docs/                          Technical reference, architecture, contribution procedures, release notes, and Survey123 forms
```

FuelAnalyst uses a standard `src` package layout and is installable with
`python -m pip install -e .`. Installable extras are declared in
`pyproject.toml`: `fofem`, `parquet`, `photoload`, `test`, and `all`; contributor-only PEP 735
dependency groups are `dev` and `notebook`. `pyproject.toml` plus the generated `uv.lock` are the
sources of truth for the development environment (uv is not a runtime dependency).
The package supports Python 3.11 through 3.14, tested on Windows, Linux, and
macOS. ConPyro (`src/fuel_analyst/_vendor/conpyro`) and BCWFT2018 (`_vendor/bcwft2018.py`) are
vendored: generated copies of their upstream repositories, refreshed with `scripts/update_vendors.sh`
(it shallow-clones each upstream default branch; `CONPYRO_SRC`/`BC_SRC` select a local clone instead), and the bounded
`flame-components>=0.1.1,<0.2` distribution from PyPI is a core dependency, as are `openpyxl` and `pyogrio`, which read Survey123
Excel, GeoPackage, and file geodatabase tables (`pyogrio` is called directly because geopandas before 1.0 defaults to fiona). The
`parquet` extra (`pyarrow>=16.0`) reads Parquet and Feather tables and is part of `all` and `test`. The `fofem` extra installs the pinned `pyfofem-fire-effects==0.1.2`
distribution from PyPI (imports as `pyfofem`, matching the prior GitHub checkout's
import name) and needs no Git checkout for the Python-backed `model_select='pyfofem'`
emissions path (mortality automation is pyfofem-only; the official FOFEM app is never
invoked for mortality - see below). The `model_select='fof_gui'` batch backend
(`fofem_gui_emissions.py`) invokes the official USFS FOFEM 6.9.4 `runfofem.exe` directly
on Windows x64 or explicitly through `wine` on Linux x64, and no longer depends
on the `pyfofem` package at all.

Linux execution requires Wine on PATH and an appropriate 64-bit Wine prefix,
normally provisioned with `winetricks -q vcrun2022` - prefer fetching the latest
`winetricks` script directly (see README.md) rather than a distro-packaged copy,
since Microsoft's Visual C++ Redistributable download is served from a stable URL
it updates in place, and `winetricks`' pinned hash for it (and distro packaging
even more so) lags behind: verified directly, both Ubuntu 24.04's and 26.04's
packaged `winetricks` reported a hash mismatch that current upstream master did
not. `_run_runfofem()` preserves `WINEPREFIX`, prepends `wine` to the command on
Linux, and sets Windows creation flags only on Windows. It requires neither
execute permission on the EXE nor a `binfmt_misc` handler. Consumption, soil, and
mortality hand-off integration tests passed on both Ubuntu 24.04.5 (Wine 9.0) and
Ubuntu 26.04.1 (Wine 10.0), the latter with an active `binfmt_misc` Wine handler
present but unused, confirming the explicit `wine` invocation is host-independent.
The optional runtime wheel remains Windows-only; Linux uses the source bundle or
an external bundle selected by `FUEL_ANALYST_FOFEM_DIR`.

`_get_fofem_dir()` resolves the runtime directory in this order, validating `runfofem.exe`
and both required CSVs at each tier (not just the directory's existence) and raising a clear,
immediate `FileNotFoundError` naming the gap before any row is processed if none resolve:
1. `FUEL_ANALYST_FOFEM_DIR` env var - an external FOFEM 6.9.4 installation, for any install
   type.
2. The installed `fuel-analyst-fofem694-runtime` package (`packages/fofem694-runtime/`) -
   `import fuel_analyst_fofem694_runtime; .get_runtime_dir()`, resolved via
   `importlib.resources.files()` so it works regardless of install location. This is a
   separate, optional, Windows-only wheel (`py3-none-win_amd64`, forced via that project's own
   `setup.cfg`'s `[bdist_wheel] plat_name`), distinct from the main `fuel-analyst` wheel
   (`py3-none-any`) and from the `fofem` extra above. Install it from a checkout with
   `pip install ./packages/fofem694-runtime`, or use
   `pip install fuel-analyst-fofem694-runtime` after its wheel is published. It bundles
   `runfofem.exe`, `Emission_Factors.csv`, `fof_spp.csv`, the upstream
   `README.txt` and `doc/` (`LICENSE`, `Runfofem_User_Guide.pdf`, preserved byte-for-byte at
   their original relative paths per upstream's own request), and a generated `PROVENANCE.md`
   - but no Microsoft Visual C++ runtime DLLs; those are a documented, separately-installed
   Windows prerequisite (see README > Optional fire-model dependencies), not bundled in either wheel.
3. The bundled `src/fuel_analyst/supporting_data/fofem_694` directory - a Git source checkout
   only; it carries the same 7 files, tracked in Git, and needs no override.

The tracked source bundle is updated from the pinned upstream release by
`scripts/update_fofem_694_runtime.sh`, which downloads the exact pinned ZIP URL, verifies
its SHA-256 before extracting anything, and fails loudly on upstream drift. The separate wheel
copies its seven assets from that bundle during the build, so a fresh checkout has one source
for both locations. `Emission_Factors.csv` is FuelAnalyst's own tested
copy - one trailing space removed relative to upstream's copy of this file (otherwise causes
a Python warning) - never overwritten by the update script; `fof_spp.csv` is byte-identical to
upstream's own copy. Bundling the official FOFEM binaries in a *published* PyPI wheel is a
redistribution/licensing decision that has not been made for either wheel; resolve it
explicitly before publishing to PyPI. `doc/LICENSE` states the software was developed by
federal employees as part of official duties and is public domain - a different license than
FuelAnalyst's Apache-licensed code (root `LICENSE.txt` file).

Tree mortality is never run through the official FOFEM application automatically:
`fofem_attributes.gen_fofem_gui_app_tree_df()` produces a `.tre`-format hand-off CSV
(`fofem_gui_app_tree_mortality_df.csv`) that the analyst submits to their own FOFEM 6.9.4
installation themselves (GUI or `runfofem.exe` run type 2); FuelAnalyst's own automated
mortality modelling (`run_conpyro()`'s `fofem_mortality` step) always uses the pyfofem CRNSCH
backend, which has no `model_select` option. The official batch mortality tool's own output
is also plot-level aggregated (Density/BA/CanopyCover Pre-Post-Killed, `MortAvg`), not the
per-tree probability pyfofem's backend produces - a different granularity, not a drop-in
alternative, which is why it isn't wired into `run_conpyro()` as a `model_select` choice.

## Public API

`fuel_analyst.__init__` lazily exposes five callables:

| Function | Responsibility |
| --- | --- |
| `fuel_analyst()` | Process Survey123 forms and write master/model-preparation tables |
| `process_fbp_fuel_type()` | Assign BCWFT2018 fuel types to a ConPyro table |
| `extract_weather_data()` | Extract NRCAN raster values for plot locations |
| `merge_weather_data()` | Join plot-specific weather or apply shared weather scenarios |
| `run_conpyro()` | Run configured ConPyro, FOFEM mortality, and emissions workflows |

The `if __name__ == '__main__'` blocks are repository examples, not installed
console-script entry points.

## Core modules

### `pipeline.py`

Named `fuel_analyst.py` before 0.6.0. A module named like the package and its function made `from fuel_analyst import fuel_analyst` return the module, so the code moved here. `fuel_analyst.py` and `run_conpyro.py` remain as deprecated aliases: importing one warns and replaces itself in `sys.modules` with `pipeline` or `fire_models`, so both paths give the same module object. The package `__init__.py` uses a module subclass whose `__setattr__` ignores the import system binding those submodules over the public names, so `fuel_analyst.fuel_analyst` and `fuel_analyst.run_conpyro` stay the functions whatever was imported first (`tests/unit/test_public_api_imports.py` checks this in fresh interpreters).

The main orchestrator re-exports the default stand-summary, woody-debris, ConPyro,
FOFEM-consumption and tree-sampling dictionaries from `components/_default_configs.py`. It processes Plot
Attributes first, processes the four selected component forms, checks form IDs
in both directions, left-merges component results, and writes the requested
tables. Stand-summary entries are merged on an internal top-level copy, and
the nested `woody_debris_classes` dictionary is copied before ConPyro and
FOFEM classes are added. Those merges leave caller-supplied
`stand_summary_params` and `woody_debris_params` unchanged across runs.

### `components/_default_configs.py`

Defines all seven default configuration dictionaries once, including shared season starts for both emission routes. It imports only standard-library `os`; importing it does not load pandas, NumPy, pyfofem or an orchestrator. The default worker count is `max(1, (os.cpu_count() or 2) - 1)`, which returns one worker when CPU count is unavailable.

Public imports remain unchanged: five dictionaries are re-exported from `pipeline.py`, fire-modelling defaults from `fire_models.py`, and season defaults from both emission modules. These names initially refer to the same objects as the private module. Entry points resolve `None` from their own public names and pass configuration down as arguments; components use shared defaults only for fallback/normalization.

In-place mutation of a shared dictionary is visible through all its aliases. Rebinding a public name is different: `fuel_analyst()` and `run_conpyro()` honor their own rebound names when resolving `None`, but a direct `tree_sampling.normalize_tree_sampling_params(None)` call retains the imported shared default. Prefer explicit arguments and deep copies for per-run changes. Rebinding the orchestrator's name does not update component aliases.

### `components/table_reader.py`

Reads the tables of one Survey123 form whatever file format holds them. `resolve_form_source(in_dir, form_dir_name)` (or
`ensure_form_source(path)`) inspects a form folder and returns a `FormSource` (`kind`, `path`, `tables`, `files`); `read_table(source, stem)`
returns a DataFrame and `has_table(source, stem)` and `form_exists(in_dir, form_dir_name)` replace the former `os.path.exists` checks.
The source kinds are registered in `_READERS` (a table-exists check and a reader each), so a new format is one entry. There are two
families, and the organization follows how ArcGIS downloads are laid out:

| Family | Kind | Folder content | Table names |
|--------|------|----------------|-------------|
| One file per table | `csv_folder` | `.csv` files | `survey_0.csv` |
| One file per table | `parquet_folder` | `.parquet` files (needs `pyarrow`) | `survey_0.parquet` |
| One file per table | `feather_folder` | `.feather` or `.arrow` files (needs `pyarrow`) | `survey_0.feather` |
| One file per table | `geojson_folder` | `.geojson` files: points for the parent table, no geometry for repeat tables | `survey_0.geojson` |
| One container per form | `workbook` | `.xlsx` or `.xlsm` workbooks (lock files `~$` ignored) | sheet `survey_0` |
| One container per form | `gpkg` | `.gpkg` files, or `.sqlite`/`.db` files that hold GeoPackage tables | layer `survey` or `survey_0` |
| One container per form | `sqlite` | plain `.sqlite`, `.sqlite3`, or `.db` files | table `survey_0` or `survey` |
| One container per form | `gdb` | `*.gdb` folders in the form folder or one level below | layer `survey` or `survey_0` |

A container matches a table by the full name first (`survey_0`), then by the name without its number (`survey`), ignoring case
(`_match_name`). Detection scans file names only and picks the first format found in this order: CSV, Parquet, Feather, GeoJSON,
Excel, GeoPackage, SQLite, geodatabase (only the chosen workbook or database is opened); when a folder holds several formats a note lists
them. A zip with no usable tables raises an error that says to unzip it; a table in two workbooks, GeoPackages, SQLite files, or
geodatabases raises an error naming both; an unreadable file raises a clear `ValueError`; Parquet or Feather without `pyarrow`
raises an `ImportError` that says how to install it.

Normalization makes every non-CSV table read like its CSV (`_as_csv_would`): the non-date columns are written to text and read back
with `pd.read_csv`, so dtypes and `NA` handling are the same (including 32-bit floats, which return as their short decimal form);
date columns stay datetimes (time zone dropped, UTC clock time kept) and `helper.get_unique_id()` accepts them. SQLite date text is
parsed into datetimes first (also for GeoJSON; as UTC, so timestamps with different offsets normalize to UTC clock time). A GeoPackage, GeoJSON, or
geodatabase table also gets `ObjectID` (an `ObjectID` field if the layer has one, otherwise the layer FID), cleaned `GlobalID` and
`ParentGlobalID`, and `x` and `y` from point geometry in WGS84 degrees (`_to_wgs84`: a layer in another coordinate system is
reprojected to EPSG:4326, and a layer with none is accepted only if its coordinates are valid longitudes and latitudes; coordinates
within 1e-9 of zero snap to 0.0) unless the layer already has those fields. One-file-per-table kinds find their files by exact table
name and case-insensitive extension (`_table_files`), and two files for one table (`survey_0.feather` and `survey_0.arrow`) raise an
error naming both. Only Survey123 form tables use this module; reference tables, weather
files, and FOFEM tables are still read with `helper.get_df()`. `fuel_analyst()` resolves each form once, lazily, and passes the
`FormSource` to the component processors, which still accept a plain folder path.

### `components/plants_regen.py`

Processes the `survey_0` and `regeneration_1` tables. It converts the cover and height of up to five surface
plant species per plot to biomass with the PhotoLoad equations, using `supporting_data/plant_photoload.csv` to
map each species code (matched case-sensitively on `name`) to a series (`pl_code`) and, through its `label`, to
a functional group. A species whose code is not in the table adds no biomass to any group; a table entry
whose series has no equation (anything outside `_PHOTOLOAD_CODES`) is also reported, and so is a species
recorded as `OTHER` with no alternate code in `pc_species_N_other` and no functional group, which cannot be
identified or estimated (checked before `OTHER` is replaced by the alternate code). These cases log a warning per plot (issue codes
`plant_species_not_in_table`, `plant_species_no_equation`, and `plant_species_other_no_name`), which prints on
the console and appears in the Plants and Regeneration column of `fuelanalyst_errors.csv`. `NO_SPP` (no further
species) and `OTHER` are rows of the table that are not species, with no series or group, because the Plants form
builds its species choices from the file. `NO_SPP` adds zero biomass, and any cover or height entered with it is
ignored; it is not warned about, and neither are empty entries. When a crew selects `OTHER`, the form also asks for
the species name (`pc_species_N_other`) and its functional group (`pc_species_N_other_group`, a choice from the
unique `func_group` values of the table except `Tree`, plus `Unknown`). An `OTHER` species whose name is not in the table (or has no
name) and that has a valid group is estimated: its biomass is the average, over all table species of that group, of
each species' own PhotoLoad series equation at the recorded cover and height, and it counts in that group's totals
(label `[Group] OTHER - name`). The group totals read only the bracketed group prefix of a label, never the name a crew
typed. With `Unknown`, the average is over every table species of every group (label `[Unknown] OTHER - name`). The species
value and the total surface plant biomass hold the whole average, and the grass, herb and forb, and shrub subtotals
each receive that group's contribution to it (the biomass sum of the group's species divided by the number of species
with a series), so the parts are proportional to what each group contributed. The cover and height of the species
count in no group. A table row with no `func_group` value (or a table without the column) takes its group from the bracketed
label prefix when the estimates are averaged and split, and an estimate with no species that has a series to average
adds no biomass and is reported with the `plant_species_not_in_table` warning. Each such plot logs a `plant_species_other_estimated` warning. A group of mosses and
lichens averages to zero. An `OTHER` name that is in the table uses the table row; a missing or unknown group keeps
zero biomass and the `plant_species_not_in_table` warning. See `docs/CONTRIBUTION_PROCEDURES.md` > Updating plant_photoload.csv and tree_parameters.csv.

### `components/trees.py`

Processes the `survey_0`, `sapling_1`, and `tree_plot_2` tables (read through `table_reader`). It calculates
density expansion factors, CNBE biomass, modeled heights, crown fuels, fuel
strata gap, tree fire attributes, weighted stand summaries (standard and
basal-area-weighted means), and species composition. It returns the processed plot table, its output-column
list, and `master_tree_df`. `master_tree_df` includes both live and dead
trees, distinguished by a `status` column; `dens_live_ha`/`ba_live_ha` are 0
for dead trees, while `dens_ha`/`ba_ha` hold real totals for every tree.

Before calculation, `_exclude_unlisted_species()` logs each plot that records a tree or sapling species missing
from `supporting_data/tree_parameters.csv` (ERROR `tree_species_not_in_table`, with a record count per table;
unresolved plot identities use the General Error row). It removes every tree and sapling record of a
species-excluded plot, so stand calculations never summarize only its listed species. `process_trees()` leaves
species/protocol-invalid stand calculations missing. Other model-eligibility failures preserve available master
stand summaries, including dead density, biomass, and snags, even when model exports are disabled.

`trees._attach_tree_observation_markers()` aligns internal evidence by `unique_id` after export-column cleanup:
`helper.TREES_EXCLUDED_COLUMN` (`_trees_excluded`) records species/protocol exclusions, `_trees_species_excluded`
distinguishes species failures, `_trees_confirmed_absent` records all-three-class absence, and `_tree_parent_present`
records a matching selected parent. Duplicate canonical parent IDs become unknown rather than borrowing another
row's evidence. `_tree_model_unknown_reason` carries class-specific missing/invalid observation details.
Private `_tree_live_trees_present` and `_tree_live_tree_density` evidence is calculated on every Trees run,
including consumption-only runs. Public `conpyro_live_trees_present` and `conpyro_live_tree_density` columns are
exported only with `gen_conpyro_df=True`; ordinary master-output schemas retain their existing columns.
Internal markers are never exported. Shared model eligibility uses this evidence; see the helper module and
[Technical Reference section 4.2](TECHNICAL_REFERENCE.md#surface-model-assignment-and-grass-inputs) for routing rules.

Species validation ignores empty entries, sapling rows without a live or dead count, and `NO_SAPLINGS`;
any other code, including `NO_REGEN`, is looked up like a species. In
`components/conpyro_attributes.py`, `_calc_stand_type()` likewise logs a plot whose `SPECIES_CD_1` to `SPECIES_CD_6`
holds a code that is not in the table (issue code `stand_type_species_not_in_table`, reported as ConPyro Attributes)
and leaves that plot's stand type empty. Conifer status comes from the
`TreeType` column of the same file. See `docs/CONTRIBUTION_PROCEDURES.md` > Updating plant_photoload.csv and
tree_parameters.csv.

### `components/woody_debris.py`

Processes the Survey123 woody transects with configurable Canadian, U.S.,
modified, ConPyro, and FOFEM diameter schemes. It also calculates forest-floor
duff/litter attributes and logs species-composition fallbacks through the
central error handler. Related transect, tally, QMD, volume, biomass, and final
output columns are calculated in dependency-ordered batches and concatenated at
logical boundaries so wide plot tables remain consolidated.

### `components/conpyro_attributes.py`

Builds `conpyro_df` and `fbp_prep_df` from the merged plot data. Source columns
may use `conpyro_` names internally, while the emitted ConPyro table uses the
schema expected by the downstream model, such as `stand_type`, `stand_density`,
and canopy/fuel attributes. Stand classifications and vegetation fuel-load
columns are attached in batches because the incoming merged plot table can
already be very wide.

### `components/fofem_attributes.py`

Builds the FOFEM GUI tree-mortality hand-off table
(`fofem_gui_app_tree_mortality_df.csv`) and the FOFEM consumption table.
The mortality hand-off uses FOFEM's required Imperial units unconditionally
(the FOFEM GUI's `.TRE` import format has no metric mode).
The consumption table's column names/order are fixed regardless of units, but its
values default to SI and can be configured to Imperial via
`fofem_consume_params['fofem_processing_units']`; see `fofem_units.py` and the
README's Units section.

### `components/error_handling.py`

Provides `get_logger()`, `start_run()`, `write_report()`, and the `run_guard`
decorator. The three pipeline entry points—`fuel_analyst()`,
`extract_weather_data()`, and `run_conpyro()`—start a run-scoped collector and
guarantee cleanup if execution raises. Completed runs write a wide CSV with one
row per affected plot, dynamic reporting-source columns, and a reserved
`General Error` row for records without a usable plot ID. Known sources use
stable display names such as `Trees`, `FOFEM Mortality`, and `NRCAN Weather`;
unknown sources use their full logger name so similarly named modules cannot
collide in one report column.

The collector respects logging already configured by an embedding application.
It installs a fallback console handler only when the package logger and its
propagation ancestors have no non-null output handler; a lone `NullHandler`
does not suppress fallback output.

### `tools/extract_nrcan_wx.py`

Loads CSV or spatial plot locations, samples locally available NRCAN raster
archives, optionally uses BC Wildfire Service ecodivision season dates, and can
calculate per-plot percentiles. It writes `<out_file_name>.csv`, shapefile
sidecars, and `<out_file_name>_errors.csv`.

### `fire_models.py`

Named `run_conpyro.py` before 0.6.0 (see `pipeline.py`).

Runs ConPyro per row with a configurable worker count, calculates flame
components, and optionally runs pyfofem tree mortality. Emissions use either
pyfofem or the official FOFEM 6.9.4 batch backend. A completed run writes
`run_conpyro_errors.csv` in addition to its selected model outputs.

### `components/fwis_moisture_content.py`

Contains stateless conversions from FWI-system codes to moisture-content
percentages using the documented Van Wagner equations.

### `components/helper.py`

Contains CSV utilities, missing-column checks, the overwrite-safe `attach_columns()`, alphanumeric sorting,
repository example lookup, and `unique_id` generation. `TREES_EXCLUDED_COLUMN` carries species/protocol exclusions;
`get_tree_excluded_plots()` allows confirmed absence to override protocol exclusions, while preserving species exclusions.
`helper.get_tree_model_eligibility()` resolves per-plot eligibility from form selection and tree evidence.
`helper.prepare_tree_model_inputs()` filters a model copy and clears ignored or inapplicable live-tree inputs;
both ConPyro and FOFEM consumption builders use it. The orchestrator's `fuel_analyst._prepare_tree_model_inputs()`
applies their shared filter and calls `helper.log_tree_model_issues()` for common diagnostics, preserving master
inventory values. Direct builders and private surface classification use the same logger; unresolved sampled
Trees produces `tree_model_inputs_unknown`, while unsupported known substrates retain their surface-model warning.
If a direct DataFrame lacks `form_select`, the builder preserves legacy tree inputs rather than treating Trees as
unticked, and warns with `tree_model_inputs_form_select_missing` in the Trees source, General Error row when collected.
Repository example lookup
supports the development `__main__` routines; installed API calls do not depend on the repository layout.

## Data flow and outputs

The pipeline is a set of separate calls linked by files. The first two diagrams show
what `fuel_analyst()` does internally, the third shows the optional fuel-typing and
weather steps, and the fourth shows what `run_conpyro()` reads and writes. Solid
arrows are data dependencies. Dotted arrows are optional or manual links.

### `fuel_analyst()`: forms to merged tables

```mermaid
flowchart TD
    subgraph FORMS["Survey123 forms (in_dir)"]
        P["Plot Attributes<br/>always run"]
        PR["Plants and<br/>Regeneration"]
        T["Trees and<br/>Saplings"]
        C["Canopy<br/>Cover"]
        W["Woody<br/>Debris"]
        HUB["Process each form<br/>and merge"]
        P --> HUB
        PR --> HUB
        T --> HUB
        C --> HUB
        W --> HUB
    end

    HUB --> PD["Merged<br/>plot table"]
    HUB --> FORMCSV["Per-form processed tables<br/>(survey_0.csv and repeat tables)"]
    HUB --> ER["fuelanalyst_errors.csv"]
    HUB --> MT["master_tree_df.csv<br/>(from Trees)"]
    PD --> MF["master_fuel_df.csv"]
```

### `fuel_analyst()`: optional model-preparation tables

```mermaid
flowchart TD
    mergedPlot["Merged<br/>plot table"]
    masterTree["master_tree_<br/>df.csv"]

    mergedPlot --> buildCp["Build ConPyro<br/>tables<br/>gen_conpyro_df<br/>needs Plants,<br/>Cover, Woody"]
    buildCp --> conpyroOut["conpyro_df.csv"]
    buildCp --> fbpOut["fbp_prep_df.csv"]

    mergedPlot --> buildFc["Build FOFEM<br/>consumption table<br/>gen_fofem_consume_df<br/>needs Plants,<br/>Woody"]
    buildFc --> consumeOut["fofem_consume_si_df.csv<br/>or fofem_consume_imperial_df.csv"]

    mergedPlot --> buildFt["Build FOFEM<br/>tree table<br/>gen_fofem_gui_app_tree_df<br/>needs Trees"]
    masterTree --> buildFt
    buildFt --> ftOut["fofem_gui_app_tree_mortality_df.csv"]
    ftOut -.-> guiApp["FOFEM GUI<br/>application<br/>(external)"]
```

`master_fuel_df.csv` and `fuelanalyst_errors.csv` are written by every completed
`fuel_analyst()` run. Other core outputs are conditional:

- `master_tree_df.csv` requires processed tree data;
- `conpyro_df.csv` and `fbp_prep_df.csv` require `gen_conpyro_df=True`;
- `fofem_gui_app_tree_mortality_df.csv` requires `gen_fofem_gui_app_tree_df=True` and a processed `master_tree_df`; and
- `fofem_consume_si_df.csv`/`fofem_consume_imperial_df.csv` requires `gen_fofem_consume_df=True`
  (filename set by `fofem_consume_params['fofem_processing_units']`, default SI).

The centralized report omits plots with no collected issues. Form columns and
identity columns are dynamic. Multiple messages in one cell are numbered and
include their logging severity.

### After `fuel_analyst()`: fuel typing and weather

```mermaid
flowchart TD
    fbpPrep["fbp_prep_df.csv<br/>fill BEC and VRI fields (manual)"]
    masterFuel["master_fuel_df.csv"]
    conpyroCsv["conpyro_df.csv"]

    subgraph cfis["CFIS modelling only (optional)"]
        fbpType["process_fbp_fuel_type()"]
        conpyroFbp["conpyro_df_fbp.csv"]
        fbpType --> conpyroFbp
    end
    fbpPrep --> fbpType
    masterFuel --> fbpType
    conpyroCsv --> fbpType

    locations["Plot locations<br/>ID, lat, long<br/>(e.g., conpyro_df.csv)"]
    rasters["Weather data<br/>(stations/rasters/etc)"]
    subgraph nrcan["NRCAN daily FWIS rasters (optional)"]
        extract["extract_weather_data()"]
        wxTable["Weather table,<br/>shapefile, and<br/>error file"]
        extract --> wxTable
    end
    userExtract["User supplied<br/>weather extraction<br/>process"]
    locations --> extract
    locations --> userExtract
    rasters -.-> extract
    rasters -.-> userExtract

    conpyroFbp --> mergeWx["merge_weather_data()"]
    conpyroCsv -.-> mergeWx
    wxTable --> mergeWx
    userExtract --> mergeWx
    mergeWx --> wxMerged["Weather-merged<br/>ConPyro table<br/>and missing_wx.csv"]
```

### `run_conpyro()`: fire behaviour, mortality, and emissions

```mermaid
flowchart TD
    wxMergedIn["Weather-merged<br/>ConPyro table"] --> runCp["run_conpyro()"]
    treeCsv["master_tree_df.csv<br/>for FOFEM mortality"] -.-> runCp
    consumeCsv["fofem_consume_*_df.csv<br/>for FOFEM emissions"] -.-> runCp
    runCp --> results["fire_behavior/conpyro_results.csv<br/>fofem_mortality/ and fofem_emissions/<br/>conpyro_*_results.csv"]
    runCp --> runErrors["run_conpyro_errors.csv"]
```

#### What the diagrams imply

- **Configuration and flags decide what is built.** The five configuration
  dictionaries (`stand_summary_params`, `tree_sampling_params`, `woody_debris_params`,
  `conpyro_params`, and `fofem_consume_params`) control the tree, tree-sampling,
  woody-debris, ConPyro, and FOFEM calculations, and the three `gen_*` flags decide which of the optional tables
  are written. `form_select` in Plot Attributes decides, plot by plot, which of
  the four optional forms are processed.
- **Stages communicate through files, not objects.** `process_fbp_fuel_type()`,
  `extract_weather_data()`, `merge_weather_data()`, and `run_conpyro()` each take
  file paths and write CSVs, so any stage can be rerun, replaced, or fed a table
  produced elsewhere.
- **Fuel typing is optional and needs manual input.** `process_fbp_fuel_type()`
  reads `master_fuel_df.csv`, the completed `fbp_prep_df.csv`, and `conpyro_df.csv`,
  then writes a copy of the ConPyro table with an `_fbp` suffix. The BEC and VRI
  fields in `fbp_prep_df.csv` come from external data and must be filled in
  first; missing or invalid values are reported before any plot is typed.
  `merge_weather_data()` accepts either ConPyro table.
- **The weather-extraction input is any plot-location table.** It can be any CSV
  or spatial file with a plot ID and latitude and longitude, named through the
  `plot_pts_path`, `plot_id_col_name`, `lat_col_name`, and `lon_col_name`
  arguments. `conpyro_df.csv` is a convenient choice because it already carries the
  same `unique_id` and coordinates as the table the weather is merged into. This
  has three consequences:
  - For a keyed merge, the IDs in the location file must match the merge key in
    the plot table, or those plots receive no weather.
  - A plot with no coordinates is skipped during extraction (a warning is
    logged) and later appears in `missing_wx.csv`, which the keyed merge writes
    for every plot without a weather match, even when the file is empty.
  - When weather is shared across plots (`wx_merge_col_name=None`), each weather
    row is paired with every plot and the IDs do not need to match, so the
    location file only affects what was extracted.
- **`extract_weather_data()` is one way to produce the weather table.** It reads
  NRCAN gridded rasters, so the diagram shows it as an optional example. Any
  process of your own that writes a CSV can replace it, because
  `merge_weather_data()` only reads the file, and the diagram shows it feeding the
  merge directly. Like the NRCAN route, it would normally start from the same
  plot-location table. The table needs the plot ID column
  (for a keyed merge), a `wx_date` column (used to assign seasons and to sort the
  final results), and the weather variables ConPyro needs (`ws`, `wd`, `ffmc`,
  `dmc`, `bui`, `temp`, and `rh`; FOFEM emissions also read `dc`).
- **`run_conpyro()` takes the weather-merged table plus optional side inputs.**
  FOFEM mortality reads `master_tree_df.csv` (`in_tree_csv_path`) and FOFEM
  emissions read the consumption table (`in_fofem_consume_csv_path`). Enabling a
  stage without its input raises an error, and the final
  `conpyro{_mortality}{_emissions}_results.csv` is written only when mortality or
  emissions ran. Rows with an empty `stand_density` or `stand_type` are dropped before ConPyro runs,
  except numeric stand zero, which permits missing SROS and fills missing density as `L`. Results can have
  fewer plots than the input. `_log_skipped_empty_stand_plots()` logs each dropped
  plot once (`conpyro_plot_skipped_empty_stand`, in the ConPyro Fire Behavior column
  of `run_conpyro_errors.csv`), and the run continues. Under `sros_model='use_csv'`,
  rows with no assigned surface model (other than stand type 0) are also skipped and
  logged as `conpyro_missing_surface_model`.
- **`fofem_gui_app_tree_mortality_df.csv` is a hand-off, not an input.** It is
  formatted for import into the external FOFEM GUI application and is not read by
  `run_conpyro()`.
- **Each entry point reports its own problems.** `fuelanalyst_errors.csv` collects
  log records from every component of one `fuel_analyst()` run, not only the merged
  table. `extract_weather_data()` writes `<out_file_name>_errors.csv`,
  `run_conpyro()` writes `run_conpyro_errors.csv`, and `missing_wx.csv` is a
  diagnostic list of unmatched plots rather than an error report.

## Runtime contracts and gotchas

### Input names and identities

- Parent/repeat folder and table names follow the exact Survey123 layout shown in
  the README and checked-in example data.
- The authoritative Survey123 form definitions live in
  `docs/survey123/survey123_forms/` (one folder per form); paper/manual-entry
  equivalents are in `docs/survey123/manual_entry_forms/`, and field sampling
  protocols are in `docs/survey123/sampling_protocols/`.
- `_date` accepts `MM/DD/YYYY HH:MM` or `MM/DD/YYYY HH:MM:SS AM/PM`.
  Unparseable dates raise `ValueError` with representative bad values.
- `unique_id` is
  `treatment_area_treatment_unit_treatment_type_plot_id_year`.
- Within each parent form, duplicate annual identities retain the record with
  the latest parsed timestamp. Parent forms are deduplicated independently.
- The orchestrator detects IDs missing from either side of a form merge. Its
  set-backed check is linear in the combined input size, preserves first-seen
  order, and logs each repeated ID once.

### Optional forms and model preparation

Missing component folders are skipped. If any plot selected the missing form,
FuelAnalyst logs a warning for each affected plot; a missing unselected form is
silent. Trees uses the model-specific reporting below when model inputs are requested.
Generation flags raise `FileNotFoundError` naming missing required forms before processing:
`gen_conpyro_df=True` requires Plants and Regeneration, Canopy Cover, and Woody Debris;
`gen_fofem_consume_df=True` requires Plants and Regeneration and Woody Debris, but not Canopy Cover.
A missing Trees folder alone does not abort ConPyro or FOFEM consumption preparation. Trees-unticked plots ignore
tree data and use substrate only; unresolved Trees-ticked plots are omitted. Both files can be empty with normal
headers. Missing parents use Trees ERROR `tree_model_inputs_unknown`; species/protocol exclusions retain their
existing `tree_species_not_in_table`/`tree_sampling_invalid_protocol` errors without a duplicate eligibility error.
If no plots remain eligible, input preparation in `fuel_analyst()` logs ERROR `tree_model_inputs_all_dropped`
in the General Error row of `fuelanalyst_errors.csv`. This happens when ConPyro or FOFEM consumption inputs
are requested, before `run_conpyro()`.

The GUI mortality hand-off is generated only when `gen_fofem_gui_app_tree_df=True` and a processed `master_tree_df`
exists. There is no global missing-Trees exception. Whenever GUI mortality is requested,
`fuel_analyst._log_missing_tree_parents()` warns per selected plot for missing, empty, or unmatched
Trees parents (`fofem_gui_missing_tree_parent` when GUI mortality is requested; `id_missing_from_form` for
inventory-only runs). Combined requests retain this GUI-specific warning alongside
the shared Trees eligibility error. Without a processed `master_tree_df`, they produce no GUI mortality file.

`keep_columns` remains additive: skipped or unselected components do not add
their result columns to `master_fuel_df.csv`.

### Column-attaching helpers and reprocessing safety

Any function that adds computed columns to a wide plot DataFrame must tolerate
being called on a DataFrame that already carries its own output columns (a
reprocessed or re-merged table), not only a fresh one. This class of bug is
easy to reintroduce because it only shows up when the input already contains
the function's own outputs, which fresh-input unit tests don't exercise by
default — when adding or reviewing a column-generating function, add a test
that feeds its own prior output back in.

Two distinct safe patterns exist, for two distinct operations. They are not
interchangeable:

- **Attaching newly computed columns** (`_calc_*` helpers building a dict of
  Series): use `helper.attach_columns()`. A plain `pd.concat` duplicates the
  column label instead of overwriting it, and can crash downstream code that
  selects that label expecting a single Series (`ValueError: cannot reindex
  on an axis with duplicate labels`). `attach_columns()` replaces a
  pre-existing same-named column in its original position.
- **Renaming an existing column to a new name** (e.g. prefixing
  `woody_count_x` to `compare_woody_count_x`): a plain `.rename()` over a
  substring match re-matches its own already-renamed output on a second pass
  (e.g. `compare_x` becoming `compare_compare_x`) — exclude the destination
  prefix from the source match. Do **not** implement this by routing through
  `attach_columns()`: dropping the source column first and reattaching under
  the new name moves it to the end of the DataFrame when no conflicting
  column already exists, which changes column order for the real, single-pass
  pipeline (the common case) purely to preserve position in a reprocessing
  scenario production doesn't produce. Instead, drop only a conflicting
  pre-existing destination column, then `.rename()` in place — see
  `_prefix_compare_columns()` in `woody_debris.py`. This preserves real-run
  column order exactly while still preventing duplicates if reprocessing ever
  does leave a stale destination behind. Note that this only guards a stable
  configuration re-run on its own output; it does not detect columns
  orphaned by a *changed* configuration (e.g. a removed diameter cutoff or
  woody class) between two calls on the same DataFrame — `woody_debris_params`
  is a single static configuration in production and never varies between
  calls on the same table, so this is an accepted, documented scope
  boundary rather than a gap to close with fragile name-parsing heuristics.

### Tree calculations

> **Breaking change in 0.6.0: stand means.** The metric `mean` is now the standard
> (per-stem) mean, weighted by `tree_dens_ha`, and the basal-area-weighted mean is
> `mean_bawtd`. The 110 BA-weighted columns of `master_fuel_df.csv` keep their values under
> `_mean_bawtd` names, the 72 `cbh`, `dcbh`, and `fsg` columns that end in `_mean` keep
> their names but now hold per-stem means (a script reading them gets different numbers
> without any error), 38 old names are removed, and 9 new per-stem canopy bulk density
> columns are added. Copied 0.5.x configurations with `metrics: ['mean']` change meaning in
> the same way, including the fixed-name ConPyro entries. `conpyro_cbh_ovrstry` and
> `conpyro_cbh_midstry` now default to `mean` and `conpyro_fsg` to `mean_blend`, so `cbh_ovrstry`
> and `fsg` of `conpyro_df.csv` change and differ from each other; `['mean_bawtd']` on those
> entries keeps the 0.5.x values. The
> [migration table by column name](RELEASE_NOTES.md#migration-table-for-stand-means) lists
> every column.

- Height, crown base height, dead crown base height, fuel strata gap, crown depth,
  flame length, and fire-intensity means are weighted, not arithmetic means of tree
  records. Metric `mean` weights each tree by `tree_dens_ha` (standard, per-stem
  mean, Eq. 11 of the technical reference) and `mean_bawtd` by `tree_ba_ha`
  (BA-weighted mean, Eq. 12); `mean_blend` (Eq. 13) is `(mean + mean_bawtd) / 2`,
  computed in `calc_metric()` from the two per-parent means of the same mask, so it
  inherits their masks (retained dead stems, excluded plots, empty groups) and is
  missing when either is missing; `min` and `max` are the extremes of the raw values.
  The denominator is the weight of the trees that have a value for the attribute,
  so a tree with a missing value (for example, a dead tree with no crown base
  height) does not dilute either mean, and a plot where no tree has a value gets a
  missing mean instead of 0. The BA product stays in `tree_{att}_wtd`
  (`_calc_tree_weighted_attributes()`); density products are formed in
  `_calc_stand_attributes()` (`get_density_products()`, one index-aligned Series per
  source, reused across summary and DBH masks) and never stored on `tree_df`, so
  `tree_plot_2.csv` and `master_tree_df.csv` keep their columns. A retained dead stem
  whose product is missing masks its parent's numerator for both means, as for sums.
- Stand canopy bulk density is the summed canopy fuel load of the subset divided by the
  mean crown depth of the trees that have a crown depth, weighted as the metric
  requests (`mean` by density, `mean_bawtd` by BA). It is not built from the stand
  height and CBH means, and its output names end in the metric.
- Flame length and fire intensity are calculated only for burned plots
  (`treatment_type` of `burned`, ignoring case and surrounding spaces; see
  `_get_burned_plot_ids`). Trees of other plots are left missing, so unburned
  plots have missing stand values. A valid tree (one with a basal area) of a
  burned plot with no bark char height is recorded as 0, and records without a
  basal area stay missing. A bark char height recorded on a plot that is not
  burned is not used and is reported as `char_height_on_unburned_plot` in the
  Trees column of `fuelanalyst_errors.csv`. If the plot table has no
  `treatment_type` column, no plot restriction is applied.
- CBD is derived from crown fuel load and crown depth and therefore follows a
  separate aggregation path from attributes with direct per-hectare columns.
- The conifer and broadleaf dead-decay thresholds are 6 and 5 respectively and
  are centralized as module constants used by height and biomass logic.
- Dead sapling CBH is missing by design; live-only crown/FSG aggregations exclude
  those records.
- Survey value `tree_bark_char_high == 444` means full-height char. The code
  replaces it with tree height, so `444` is not treated as a physical height.
  A char height equal to the tree's own height counts as full height too
  (`full_ht_mask` in `_calc_tree_fire_attributes()`).
- Flame length is 1.8 times the char height, except for full-height trees,
  which are treated as fully engulfed (active crown fire) with a flame length
  of 2.5 times their own height (`_CROWN_FLAME_LENGTH_HEIGHT_RATIO`, after
  Tymstra et al. 2010 and Alexander and Cruz 2011). Intensity comes from the
  inverted flame length equations. `surface_fire_intensity_model` selects
  Thomas (default) or Byram for surface trees, and `crown_fire_intensity_model`
  selects Thomas (default, on the full flame length) or Butler (on the 1.5
  times height above the canopy, as that model defines flame length) for
  full-height trees. Both arguments flow from `fuel_analyst()` through
  `trees.process_trees()`. With Thomas on both sides a full-height tree always
  has higher intensity than a surface tree of the same height, whereas Byram
  grows faster with flame length and can exceed the crown value. Passive and
  intermittent crowning are not distinguished.

### Tree sampling configuration

`components/_default_configs.py` defines `default_tree_sampling_dict` with all other default configuration dictionaries. `pipeline.py` re-exports that object, and `tree_sampling.py` imports it from its sibling module and deep-copies it before validation. There is no upward or lazy import from the component to the orchestrator. The optional `tree_sampling_params` flows through `fuel_analyst()` to `trees.process_trees()` and `_calc_tree_density()`. `normalize_tree_sampling_params()` is shared, defensive and idempotent; each entry point deep-copies rather than maintaining separate validation policies. Dictionary errors use `_report_tree_sampling_error()` to log, write the report and raise before form processing.

The resolver receives only unambiguous parents referenced by surviving required records after species exclusion and sapling merging. It returns index-aligned thresholds and `sampling_issue_code`; invalid or missing protocol labels produce missing thresholds without raising. `_log_tree_sampling_issues()` logs once per affected plot and returns canonical IDs that join the existing tree-exclusion set. Protocol-invalid density stays NaN instead of taking the legacy zero-density fallback, and per-area outputs are remasked after calculations. The generic density logger skips the protocol code to avoid duplicate errors and an incorrect zero-density message.

The configured protocol column is preserved as literal text during input reading and format normalization. Labels such as `001`, `NA`, `NULL` and `NaN` retain their spelling; case and whitespace are not changed. The orchestrator's parent pre-read uses the same literal-column option and passes `parent_df` to `process_trees()` without rereading it. This applies only to the configured column: other fields retain their normal numeric and missing-value inference. Empty cells and genuine missing values still fail protocol validation for eligible plots. A value already stored as a numeric cell cannot recover leading zeros that are no longer in the source.

Measured records use configured cutoffs (defaults 5/12.5 cm); `sapling_1.csv` source records always use their counted sapling area. This deliberately corrects out-of-class sapling results even with default settings. Source provenance is assigned during input normalization/merge. Missing source markers in legacy direct helper calls retain measured-tree behavior. DBH rounding to 0.1 cm and reporting/classification bins are unchanged.

`helper.TREES_EXCLUDED_COLUMN` carries species/protocol exclusions through the shared eligibility helpers.
Species/protocol-invalid stand calculations remain missing; other model-eligibility failures preserve available
master summaries. Trees-ticked plots with unresolved tree status are omitted from ConPyro and FOFEM consumption
inputs. All-three-class absence permits substrate modelling despite protocol exclusions; sampling metadata is
irrelevant when no class is present. No sampling settings need to be duplicated in model dictionaries.
Trees form version `2026.11.06` adds hidden `sampling_protocol` metadata with default `CWC`, immediately before
`tree_large_present`. Older exports remain valid with default settings; mixed-protocol adapters must populate
the actual labels and explicitly enable protocol overrides.

### Tree presence flags

The Trees parent fields `tree_large_present`, `tree_small_present` and `sapling_present` explicitly mark sampling classes absent when set to `N` (case-insensitive, surrounding whitespace ignored). Missing, blank or unrecognized values preserve legacy processing and do not establish absence. Direct-tree classes use the configured, per-protocol DBH thresholds after the existing 0.1 cm rounding; aggregated saplings use their source-table flag regardless of DBH.

Absent-class repeat records are skipped before species validation and modelling. Conflicts produce a plot-specific Trees warning naming the source table and record IDs. When both direct-tree flags are `N`, direct records are skipped even if DBH or protocol information is missing. Ambiguous parent identities cannot authorize skipping records. A repeat table may be omitted only when every retained parent unambiguously marks its corresponding classes absent; otherwise the existing missing-table error remains.

With all three flags `N`, density, basal-area and biomass/canopy-load sums are zero, including requested size-class sums. Heights, CBH and other undefined means/extrema remain missing; no synthetic individual trees or mortality rows are created. Radius warnings are suppressed for explicitly absent classes. Blank flags with no records retain missing sums. Existing exclusion rules still leave results missing for invalid plots; downstream model-specific missing-value defaults are unchanged.

### Stand-summary configuration

`summary_permutation` supports `all`, `exact`, and `combined`. The `combined`
mode removes `total`, treats `live` plus `dead` as any status and `conifer` plus
`broadleaf` as any type, then combines remaining filters with AND. A
`total`-only combined request (`combined_summary_total_only`) and any other
`summary_permutation` value (`invalid_summary_permutation`) are rejected and reported
as Trees configuration errors before form processing. The [README configuration guide](../README.md#configuration)
shows the output groups for all nonempty status/type subsets.

`fuel_analyst()` merges ConPyro and FOFEM stand entries before applying
`_enforce_fixed_stand_summary_metrics()`. Configure those entries through
`conpyro_params` or `fofem_consume_params`; a same-named entry supplied through
`stand_summary_params` is replaced by the merge. Enforcement uses the resolved
`att_source` (or entry name when it is absent): `dens`, `ba`, `cfl`, `foliage`,
`branches`, `wood`, `bark`, `foliage_fofem`, and `branches_fofem` are sum-only. The
default `cfl` entry now emits only `_sum` columns, not `_min`, `_max`, or
`_mean`. The fixed-attribute rule takes precedence over the CBD and ConPyro rules.

The metric rules live in `components/stand_summary_metrics.py`
(`normalize_stand_summary_entry()`, `enforce_stand_summary_metrics()`), which both
`pipeline._enforce_fixed_stand_summary_metrics()` (the existing entry point) and
`trees._calc_stand_attributes()` call, so direct `process_trees()` calls are
normalized identically. Rechecking a canonical entry is silent, so a top-level run
reports each actual override once. Entries are copied, never modified.

- The six single-column ConPyro height, CBH, and FSG entries accept exactly one
  of `min`, `max`, `mean` (per-stem), `mean_bawtd`, or `mean_blend` (`SINGLE_METRIC_OPTIONS`;
  `default_conpyro_dict` requests `mean_bawtd` for the three height entries, `mean` for
  `conpyro_cbh_ovrstry` and `conpyro_cbh_midstry`, and `mean_blend` for `conpyro_fsg`). The two ConPyro CBD entries accept exactly one of `mean` or
  `mean_bawtd` (default `mean_bawtd`; `CBD_METRICS`, which excludes `mean_blend`). Duplicate
  metric names are removed first, preserving their first occurrence. A duplicate-only valid choice
  is normalized without a warning; an invalid choice is replaced with `['mean_bawtd']`
  (`SINGLE_METRIC_DEFAULT`, also for the entries whose dictionary default is `mean` or `mean_blend`) and logged
  through the Trees source (`single_metric_overridden`). A fixed-name entry whose resolved
  `att_source` cannot supply any allowed metric logs `model_field_metric_unsupported` and raises
  `StandSummaryMetricError`; `fuel_analyst()` writes the error report before re-raising.
- Ordinary `cbd` entries accept `mean`, `mean_bawtd`, or both (the default requests both), not
  `mean_blend`, which counts as an invalid metric there. A
  legacy empty request (omitted, `None`, or `[]`) becomes `['mean_bawtd']` silently; a nonempty
  request with no valid metric (for example `['sum']`) becomes `['mean_bawtd']` with one
  `fixed_metrics_overridden` warning, and a mixed list keeps its valid names with the same warning.
- Custom sources: the means (`MEAN_METRICS`: `mean`, `mean_bawtd`, `mean_blend`) are defined
  for the seven weighted attributes (`WEIGHTED_ATTRIBUTES`: `ht`, `cbh`, `dcbh`, `fsg`,
  `crwn_dpth`, `flame_length`, `fire_intensity`), and `mean` and `mean_bawtd` also for `cbd`. An
  ordinary entry whose resolved `att_source` is anything else (for example `dbh`) skips any of
  the three with one
  `unsupported_stand_metric` warning and keeps its other metrics (`['max', 'mean']` gives `max`
  only); with `override_field_name` true the same request logs `model_field_metric_unsupported`
  and raises. In 0.5.x, `mean` on such a source returned the sum.
- Output names append the metric (`stand_cbh_m_live_conifer_mean`,
  `stand_cbh_m_live_conifer_mean_bawtd`, `stand_cbh_m_live_conifer_mean_blend`,
  `stand_cbd_kgpm3_live_mean_bawtd`); `mean_bawtd` and `mean_blend` survive the global
  `.replace('_total', '')`. The default stand summary requests no `mean_blend`, and the ConPyro
  entries that do (`conpyro_fsg` by default) write fixed-name columns, so default headers are unchanged (only those
  columns' values change). Fixed-name entries use the bare key, so several metrics,
  classes, or permutations aimed at one name overwrite each other.

On a completed run, these configuration warnings appear under
`General Error` in `fuelanalyst_errors.csv` because they are not tied to a plot.

### Fuel depth, canopy averaging, and tallied woody correction

Fuel-bed depth in `plants_regen._process_top_five_spp()` is
`sum(cover_percent * height_cm) / sum(cover_percent) / 100`, after the
existing species and zero-value normalization. A shared validity mask
requires a recorded species, positive finite cover, and finite nonnegative
height. Missing heights are excluded from both sums; measured zero heights
retain their cover weight. No usable species yields `NaN`. The intermediate
column positions and functional-group biomass calculations remain unchanged.

The FOFEM consumption builder rounds this depth to two decimals and fills
missing values with 0 m. CSV reload preserves that zero, and both
`fofem_emissions.py` and `fofem_gui_emissions.py` pass it to their emissions
routes. The pyfofem adapter's `default=0.3` fills missing values, not numeric
zero. Tree FSG uses the separate field-measured `tree_fuel_bed_ht` and is
unaffected by derived plant depth.

Canopy plot percentages are arithmetic means of usable records whose
`cc_transect` is 1 or 2. A missing or wholly excluded transect receives no
weight; valid uncovered transects contribute zero. Two valid transects
receive equal weight despite differing usable-point counts. Duplicate
eligible records each receive one weight; no deduplication occurs. The six
`CC_*_t1`/`CC_*_t2` diagnostic columns retain summed values and can disagree
with means on duplicate inputs. No usable records yields `NaN`; the existing
downstream missing-cover inconsistency described below remains.

Tallied volume already divides by slope-corrected transect length. Smallest-
class biomass and both optional QMD comparison masses therefore use
`specific_gravity * volume_m3_per_ha / 10` without another slope multiplier.
Removing the repeated biomass multiplier leaves measured-piece results and QMD
estimates unchanged. The accompanying geometry correction replaces
`sqrt(1 + arctan(slope_percent / 100)^2)` with
`sqrt(1 + (slope_percent / 100)^2)`, equivalent to `1 / cos(angle)`.
It changes corrected lengths and both measured and tallied loads on sloped
plots; flat-transect results and QMD estimation remain unchanged. Plot factors
still use pooled horizontal lengths, rather than an arithmetic mean of
per-transect correction factors. These aggregation methods differ on unequal
slopes and must not be described as identical. The exact per-transect formula
is given in [USFS GTR-NC-256, equation 3.1b](https://research.fs.usda.gov/download/treesearch/13164.pdf#page=23).

### Tallied fines in woody output classes

The thinnest pieces are tallied by count, not measured (up to the first
`diameter_cutoffs` value of the protocol). Their mass is added to every output
class whose range holds the tallied size class, whatever the position of its
request in `output_request`: a class that ends at the tallied cutoff takes the
tally, and a class that spans it (such as a Canadian `lt7cm` class of 0 to 7 cm)
adds it to the measured pieces. A plot with only one of the measured and tallied
masses keeps it. A request filtered on a field the tally lacks (the FOFEM sound
and rotten requests filter on `woody_decay`) gets the tally only when it is the
first request, so the tally is not counted twice. Earlier versions added the
tally to the first request only, so `woody_kgpm2_can_lt7cm_7` left it out and
disagreed with the sum of the `can_default` classes and with ConPyro's class.

### Woody specific gravity by size

The `SG_*` columns of `tree_parameters.csv` are breakpoints along one size
trend: `SG_0.5`, `SG_0.635`, `SG_1`, `SG_2`, `SG_2.54`, `SG_3`, `SG_4`, `SG_5`,
`SG_6`, `SG_7`, `SG_7.62`, and the open-ended `SG_7.62+`. A measured piece, or a
tally class (by its upper cutoff), takes the first column whose breakpoint is at
or above its diameter: greater than the previous breakpoint and up to and
including its own. A diameter of 0.45 cm uses `SG_0.5`, 4.8 cm uses `SG_5`,
7.6 cm uses `SG_7.62`, and 20 cm uses `SG_7.62+`. The bins are the non-overlapping
`woody_debris.specific_gravity_map`, and `_get_sg_output_column()` finds the
column for a diameter. Specific gravity therefore depends on the size of the
piece and not on the protocol, and a custom tally cutoff such as 2.5 cm uses
the `SG_2.54` column instead of failing for a missing column. Earlier versions
let overlapping ranges overwrite each other, so every measured piece took its
value from the US columns.

Regenerate affected results and rebuild weather/plot merges from fresh
fuel attributes before rerunning ConPyro/FOFEM. Reusing the checked-in
`conpyro_df_wx.csv` unchanged would retain its old fuel attributes.
See the 0.1.1 [release notes](RELEASE_NOTES.md).


### Canopy cover

Missing canopy cover (`cc`) still has inconsistent downstream defaults. Missing
source cover is now reported during ConPyro attribute generation:

- `_calc_stand_density()` logs `conpyro_missing_canopy_cover` once per plot in
  the ConPyro Attributes error-report column, naming the configured source field.
  It classifies raw cover, so missing cover leaves the density class empty even
  when live trees and positive tree density are present. `gen_conpyro_df()` still
  separately fills exported `canopy_cover` with zero. The normal ConPyro runner
  skips these rows because their density class is missing. Manually supplying
  a class without correcting cover can expose the zero-cover assumption to
  ConPyro and the in-stand wind/flame calculations.
- `_log_skipped_empty_stand_plots()` distinguishes `stand_density` (L/M/H from
  cover) from `stand_type` (live species composition). It directs users to the
  raw source cover in `master_fuel_df.csv` and the Trees / ConPyro Attributes
  report columns, and to regenerate both ConPyro inputs and the weather merge.
  It does not infer the original cause from potentially zero-filled cover.
- `fbp_fuel_type.py` never fills `cc`; NaN comparisons (`cc < 10`, etc.) are
  always `False`, so a missing value falls through to the fuel-typing
  `else` branches (`BCLCS_LEVEL_2 = 'T'`, `BCLCS_LEVEL_5 = 'DE'`) —
  misclassified as a dense treed stand, the opposite default from the
  ConPyro path. The vendored `bcwft2018.py` engine's `CROWN_CLOSURE is None`
  fallback branches never trigger for a NaN float, so it also falls through
  to numeric-comparison branches silently.
- `canopy_cover.py` itself does not log missing observations; the new warning
  is emitted by `conpyro_attributes.py` when ConPyro inputs are generated.
  `fofem_mortality.py`'s `_log_and_drop_incomplete_rows()` is the only place
  that checks, logs, and drops rows for NaN `canopy_cover`, but by the time
  data reaches it, `canopy_cover` has usually already been silently
  0-filled upstream, so it rarely fires for this field in practice.

### Units

FuelAnalyst calculations are primarily SI. `gen_fofem_gui_app_tree_df()`'s FOFEM
GUI mortality preparation is unconditionally Imperial (the `.TRE` import format
has no metric mode): tree density is converted from per hectare to per acre,
DBH from centimetres to inches, height from metres to feet (`× 3.28084`).
`gen_fofem_consumption_df()`'s FOFEM consumption/emissions preparation defaults
to SI but is configurable to Imperial via `fofem_processing_units`; the
`fofem_consume_si_df.csv`/`fofem_consume_imperial_df.csv` filename encodes which
one a given file contains, since the column schema itself is fixed either way.
`run_conpyro()`'s FOFEM mortality and emissions result tables carry an explicit
unit suffix (`_m2pha`, `_kgpm2`/`_tpac`, `_cm`/`_in`, `_gpm2`/`_lbpac`, etc.) on
every physical column instead; see `fofem_units.py` and the README's Units
section for the full suffix reference.

### Weather and downstream models

`run_conpyro()` expects weather to have been supplied or merged already. It
validates the always-required `ws`, `wd`, `ffmc`, `dmc`, `bui`, `temp`, and `rh`
columns (`temp` and `rh` feed CFIS and the Cheney grass models), plus every field whose
configuration value is `"use_csv"` (by default `wx_date` and `sros_model`). Missing requirements raise a descriptive
`ValueError` before model execution.

Under CFIS the FBP fuel type feeds surface fuel consumption, but ConPyro receives the `fbp_fuel_type` values of a
run only when every plot of the same weather date and time has one. Otherwise CFIS calculates surface fuel
consumption without a fuel type, which gives the value of the other crown fire initiation models.
`_log_cfis_fuel_type_issues()` logs a warning for each CFIS plot without a fuel type (`cfis_missing_fuel_type`) and for
each plot that has one but loses it because of such a plot (`cfis_fuel_type_not_used`); both appear in the
ConPyro Fire Behavior column of `run_conpyro_errors.csv`, and the run continues.

The default fire-model configuration enables ConPyro, FOFEM mortality, and
pyFOFEM emissions. Consequently, the default call also requires tree and FOFEM
consumption input paths plus the `fofem` optional dependency.

`examples/data/weather/conpyro_df_wx.csv` is a checked-in, real weather-merged
demo input (2005-2024 NRCAN weather for the 20 example plots), tracked via Git
LFS. `examples/run_fuel_analyst_conpyro_demo.py` is the primary standalone
demo — `fuel_analyst()` then `run_conpyro()` (default `cfo_model`) against
committed data alone, no NRCAN archive access needed. It first replaces the
committed weather file's plot and fuel columns with the fresh `conpyro_df.csv`
(written as `examples/results/conpyro/conpyro_df_wx_current.csv`) and models that
file, so the committed file's stale fuel attributes are never used.
`examples/run_fuel_analyst_cfis_demo.py` is the same, but for the CFIS
(`cfo_model=10`) crown-fire model, which additionally requires a real FBP
fuel type (`examples/data/fbp_fuel_typing/fbp_prep_df.csv`, user-filled
BEC/VRI fields) and a literal `time`. The narrower, advanced
`examples/weather_pipeline/run_weather_conpyro_pipeline.py` regenerates the
committed weather-merged file itself (`--stage weather`/`--stage merge`)
against fresh/real NRCAN weather.

### Run-scoped reporting

The run guard restores FuelAnalyst logger handlers and the previous logging
level on both success and failure. An exception raised before `write_report()`
means no completed-run error CSV is produced, but it does not leave a collector
or fallback handler attached for the next invocation.

## Tests and historical documents

The active suite is split across `tests/unit`, `tests/integration`, and
`tests/regression`; see [the test guide](../tests/README.md). Run the full
default suite locally against the latest PR commit and record the result in
the PR description, as required by the
[contribution procedures](CONTRIBUTION_PROCEDURES.md). The GitHub `Tests`
workflow runs on pushed `v*` release tags or deliberate manual dispatch, not
automatically on PRs. Local, untracked planning notes (the gitignored
`development/` folder) may describe an earlier state; this file, the README,
tests, and production code define current behavior.


### ConPyro 0.3.0 vendor update

The active vendor pin is ConPyro `v0.3.0` at `b388db795b654c7ade80cf3ed342eb6e976ede67`. Run `scripts/update_vendors.sh --only conpyro` with `CONPYRO_SRC` pointing to a clean checkout of that tag to reproduce it. ConPyro 0.3 requires NumPy 2.0 or later.

`_single_run_fire_behavior()` supplies the date-derived season when the FuelAnalyst season setting is `None` and a weather date is available. ConPyro 0.3 otherwise treats missing season as missing forest moisture context and uses FFMC moisture. The wrapper passes explicit seasons and CSV selections through to the engine.

### ConPyro 0.2.0 refresh (2026-11-06, superseded by 0.3.0)

The 2026-11-06 refresh pinned ConPyro 0.2.0 at `b5d98e873402b86037ef8a2229b76888fc1cfbb3`. The generated package matches upstream `src/conpyro` with tests/caches excluded. Real `run_conpyro()` regressions cover zero-CBD surface-only outputs for crown models 1 and 2; existing default-model, CFIS and other documented surface-model tests remain in use. All 19 default comparison CSVs, including 51,968 fire rows, were byte-identical to the previous pin. Optional FOFEM execution was disabled in that comparison.

The engine's O1 grass models require `gcf`, now supplied by `grass_curing` (default 60 percent). Unknown nonempty stand labels can now follow the upstream inferred-non-fuel policy; missing classes still hit FuelAnalyst's existing skip gate. The subsequent grass integration adds automatic surface-model assignment from live-tree presence and dominant substrate, described below; the original forest `gfl` mapping is preserved. See Technical Reference section 4.2 and the 0.5.0 release notes.

`_model_flame_components()` temporarily masks the consumed fire metrics on `fire_type=0` rows while deriving flame quantities, then restores the original ConPyro metrics and dtypes. This prevents the FLAME package's 1/2/3-only fire-type validator from aborting pure or mixed non-fuel runs. Inapplicable flame outputs remain missing; callers may request `nonfuel_mask` and `inferred_nonfuel_mask` through the existing output list.

`_get_fofem_fire_csv()` filters explicit `fire_type=0` scenarios before either mortality or emissions backend is imported. Mixed runs write a filtered fire CSV in the stage output directory; the original results stay unchanged. Non-burning rows are kept out of effects merges, then restored, preventing same-plot/date scenarios from inheriting burning-row effects. Pure non-burning inputs skip the backend and add no effects columns. Fresh and reload-only runs are covered for both emissions backends; warnings identify each affected plot.

### Automatic surface-model assignment

`trees._calc_conpyro_live_density()` derives fixed density and nullable live presence independently of
stand-summary configuration. `helper.get_tree_model_eligibility()` and `helper.prepare_tree_model_inputs()`
share model routing: Trees unticked uses substrate; ticked with valid live observations uses forest; a unique
all-N parent or valid zero-live/dead-only observations covering every class permits substrate. Counts must be finite,
nonnegative integers; fractional counts cannot establish live presence or absence. Missing counts
cannot establish absence; missing/ambiguous parents and unresolved observations omit ticked plots. Species/protocol
exclusions also omit them unless explicit all-N absence overrides a protocol exclusion. Available master stand
summaries remain, except for species/protocol-invalid calculations. The orchestrator logs shared omissions once;
see [optional forms and model preparation](#optional-forms-and-model-preparation) for diagnostic ownership.
The full branch rules are in [Technical Reference section 4.2](TECHNICAL_REFERENCE.md#surface-model-assignment-and-grass-inputs).

`conpyro_attributes._calc_surface_models()` emits `surface_fuel_type` and `sros_model`. Forest uses its configured
model; `HG/HF/HE` use grass/herbs and `SL/ST` use shrubs. Model 31 is a temporary grass proxy for shrubs.
For substrate-only `BY` (bryoids, including mosses and lichens), positive `pc_flammable` (percent flammable
substrate) selects `forest_floor`, stand domain 10, and fixed model 1. The model copy has zero live-canopy geometry
and fuels. Measured duff, litter, and woody loads feed the vendored SFC component; the adapter supplies its total
explicitly to ConPyro. Spread uses FFMC-derived moisture; BUI affects consumption and intensity. BY zero
flammability selects `nonfuel`; invalid flammability selects `nonfuel_error` with an ERROR and a non-burning
fallback. That fallback does not establish observed nonfuel conditions. Unknown tree status is omitted upstream.
The runner's general numeric `stand_type=0` rule retains nonfuel rows with missing SROS model and fills missing
density with `L`.

ConPyro preparation assigns a unique positional index before shared eligibility and restores caller labels on its
outputs, so duplicate caller indexes do not affect the filter or BY assignments. The runner partitions BY internally,
preserving scenario order, duplicate caller indexes, and the original batch's
all-or-none FBP availability. It warns per plot about missing/nonfinite BY loads or BUI before worker dispatch;
consumption remains missing. The adapter explicitly selects non-CFIS SFC for BY. The deliberate 10/1 pairing
produces ConPyro's informational stand/model mismatch warning. FBP preparation and substrate fields are unchanged.
The runner defaults to `sros_model='use_csv'` and passes `grass_curing=60` as `gcf`; numeric/alias overrides remain
available for positive fuels. Numeric stand code 0 remains nonfuel with zero physical outputs under scalar overrides,
even if selected-model metadata changes. Regenerate model inputs and weather merges rather than guessing a model for stale merges.

`fofem_moisture.derive_grass_duff_moisture()` fills missing grass/herb, shrub-proxy, wheat, and stand-domain-10 BY `mc_dmc`
from weather DMC using the existing FWIS conversion and 10-200 bounds. New and reloaded results use it; both
emissions readers retain optional DMC and surface metadata. Finite moisture values remain unchanged. Unresolved
rows are skipped and logged with original plot IDs before backend execution; an empty subset skips the backend.

Terrain adjustment of FFMC defaults to `False` in `conpyro.input_params`. This can change spread rate, intensity,
and downstream fire effects on sloped plots. Flat plots are effectively unaffected because zero slope bypasses
the vendored FFMC adjustment. Terrain wind adjustment remains enabled.
Set `conpyro.input_params.model_terrain_effects_on_ffmc=True` to restore the former default, and regenerate
affected cached fire-model results.
