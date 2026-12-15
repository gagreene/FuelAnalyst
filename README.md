# FuelAnalyst™

[![Tests](https://github.com/gagreene/FuelAnalyst/actions/workflows/tests.yml/badge.svg)](https://github.com/gagreene/FuelAnalyst/actions/workflows/tests.yml)

FuelAnalyst is an open-source Python package that calculates fuel loads and fire model inputs from forest fuel inventory data. From plot, tree, understory vegetation, canopy cover, and woody debris measurements, FuelAnalyst estimates stand structure, tree biomass, canopy fuel attributes, and woody debris, shrub, herb, duff, and litter loads. The results are formatted as inputs to the Conifer Pyrometrics (ConPyro; Perrakis et al. 2023, 2026), Crown Fire Initiation and Spread (CFIS), and First Order Fire Effects (FOFEM) models. FuelAnalyst can also run these models to estimate fire behaviour, fuel consumption, smoke emissions, and tree mortality under a range of weather conditions.

Optional tools assign Canadian Forest Fire Behaviour Prediction (FBP) System (Forestry Canada Fire Danger Group 1992; Wotton et al. 2009) fuel types in British Columbia and extract fire weather from Natural Resources Canada rasters. FuelAnalyst was developed for fuel and wildfire research in Canada and the northwestern United States.

Input data are tables in a documented layout, stored as CSV, Excel, GeoPackage, SQLite, GeoJSON, Parquet, Feather, or file geodatabase. The layout follows the ArcGIS Survey123 export convention. Matching field protocols, Survey123 forms, and paper data entry forms are in [`docs/survey123/`](docs/survey123/), but tables built by other means work if they follow the same layout (see [Input data](#input-data)).

> FuelAnalyst is research software under active development. Review input schemas, units, model assumptions, and output quality before using results operationally.

> **Breaking change in 0.6.0: stand means.** In stand summaries, the metric `mean` is now the standard mean, weighted by tree density (trees per hectare), and the basal-area-weighted mean has the new name `mean_bawtd`. In the default `master_fuel_df.csv`, the 110 basal-area-weighted columns keep their values under new names that end in `_mean_bawtd`, and the 72 `cbh`, `dcbh`, and `fsg` columns that end in `_mean` keep their names but now hold per-stem means, so a script that reads them gets different numbers without any error. A configuration that requests `metrics: ['mean']` changes meaning in the same way; use `['mean_bawtd']` to keep basal-area weighting. The ConPyro canopy base height entries (`conpyro_cbh_ovrstry` and `conpyro_cbh_midstry`) now default to the standard mean, and the fuel strata gap entry (`conpyro_fsg`) to `mean_blend`, the average of the two means, so `cbh_ovrstry` and `fsg` in `conpyro_df.csv` change (and no longer hold the same value); set those entries' `metrics` to `['mean_bawtd']` to keep the 0.5.x values. The migration table by column name is in the [0.6.0 release notes](docs/RELEASE_NOTES.md#migration-table-for-stand-means).

## Contents

- [What FuelAnalyst does](#what-fuelanalyst-does)
  - [What FuelAnalyst produces](#what-fuelanalyst-produces)
  - [General Processing workflow](#general-processing-workflow)
- [How FuelAnalyst is structured](#how-fuelanalyst-is-structured)
  - [Calculation methods](#calculation-methods)
  - [Repository layout](#repository-layout)
- [How to install FuelAnalyst](#how-to-install-fuelanalyst)
  - [Requirements](#requirements)
  - [Installation](#installation)
  - [Optional fire-model dependencies](#optional-fire-model-dependencies)
  - [PhotoLoad model-development dependencies](#photoload-model-development-dependencies)
- [How to use FuelAnalyst](#how-to-use-fuelanalyst)
  - [Input data](#input-data)
  - [Run the included example](#run-the-included-example)
  - [Example results](#example-results)
  - [Run the tutorial](#run-the-tutorial)
  - [Outputs](#outputs)
  - [Units](#units)
    - [Units and column-name abbreviations](#units-and-column-name-abbreviations)
  - [Public API](#public-api)
  - [Configuration](#configuration)
    - [Tree presence](#tree-presence)
    - [Tree sampling thresholds](#tree-sampling-thresholds)
  - [Woody debris, ConPyro, and FOFEM consumption settings](#woody-debris-conpyro-and-fofem-consumption-settings)
  - [Stand mean weighting](#stand-mean-weighting)
  - [Valid `att_source` values](#valid-att_source-values)
  - [Stand summary permutations](#stand-summary-permutations)
  - [Important behavior and limitations](#important-behavior-and-limitations)
- [How to maintain/contribute to FuelAnalyst](#how-to-maintaincontribute-to-fuelanalyst)
  - [Testing](#testing)
  - [Contributing](#contributing)
- [How to cite FuelAnalyst](#how-to-cite-fuelanalyst)
- [License](#license)

For a shorter setup guide, see [QUICK_START.md](QUICK_START.md).

## What FuelAnalyst does

### What FuelAnalyst produces

FuelAnalyst-owned calculations include:

- Stable plot identities derived from treatment and survey fields
- Plot location, elevation, slope, aspect, and treatment attributes
- Understory vegetation and regeneration density and biomass
- Tree density, basal area, height, composition, biomass, and crown metrics
- Canopy fuel load, canopy bulk density, canopy base height, and fuel strata gap
- Canopy cover by vegetation type
- Duff, litter, and woody fuel loads
- Woody debris summaries for Canadian, U.S., modified, ConPyro, and FOFEM size classes
- Tree-level flame and fire-intensity attributes
- Prepared ConPyro, FBP fuel-typing, FOFEM mortality, and FOFEM consumption tables

External fire-behaviour and fire-effects calculations are separate downstream steps. The FuelAnalyst tests validate FuelAnalyst-owned preparation and orchestration without testing those dependency libraries themselves.

### General Processing workflow

```mermaid
flowchart LR
    A[Survey123 tables<br/>CSV, Excel, GeoPackage, SQLite, GeoJSON,<br/>Parquet, Feather, or geodatabase] --> B[FuelAnalyst core processing]
    B --> T[Master tree df]
    B --> D[ConPyro df]
    B --> C[Master fuel df]
    B --> P[FBP prep df]
    D --> F
    C --> F
    P --> F
    subgraph CFIS["CFIS modelling only"]
        F[FBP fuel typing]
    end
    D --> G[Merge weather data]
    F --> G
    G --> H[ConPyro fire behaviour]
    B --> E[FOFEM consumption df]
    T --> M[FOFEM mortality]
    H --> M
    H --> N
    E --> N[FOFEM emissions]
```

The normal sequence is:

1. Run `fuel_analyst()` on the Survey123 export folders.
2. Optionally calculate FBP fuel types if using CFIS to model fire behaviour. CFIS uses them only when every plot
   has one, and `run_conpyro()` warns about each plot without one.
3. Extract or supply weather records.
4. Merge weather with the prepared ConPyro table.
5. Run ConPyro and/or FOFEM models.

For a detailed breakdown of the flow between modules and conditional output files, see
[data flow and outputs in the codebase reference](docs/CODEBASE.md#data-flow-and-outputs).

## How FuelAnalyst is structured

For module responsibilities, data flow, and runtime contracts, see the
[codebase reference](docs/CODEBASE.md).

### Calculation methods

FuelAnalyst runs five component modules (one for each Survey123 form), merges their results into plot-level and
tree-level tables, and then prepares the inputs of the fire models. The summary below names the method of each
component. The equations, parameters, and every output variable are in the
[technical reference](docs/TECHNICAL_REFERENCE.md), which also lists every setting and default.

![FuelAnalyst workflow](docs/images/fig_workflow.png)

**FuelAnalyst workflow.** Input data and processing options (left) are passed
to the orchestrating `pipeline.py` module (center), which runs the selected component modules and generates core
datasets and optional model-ready datasets (right) for fire behaviour and fire effects modelling. API, application
programming interface; FBP, Canadian Forest Fire Behaviour Prediction System.

- **Plot attributes** read the primary survey table (location, plot configuration, treatment, and the flags that
  say which other forms hold data) and build a `unique_id` for each plot from treatment area, unit, type, plot ID,
  and survey year. When several observations share these values, the most recent one is kept.
  See [Section 3.1](docs/TECHNICAL_REFERENCE.md#31-plot-attributes).
- **Plants and regeneration** convert the recorded percent cover and height of up to five plant species per plot
  to biomass with species-specific equations derived from the PhotoLoad reference photographs (Keane and
  Dickinson 2007). Each species is assigned to one of nine equations and to a functional group
  (`plant_photoload.csv`), and each plot gets a dominant substrate class. See
  [Section 3.2](docs/TECHNICAL_REFERENCE.md#32-surface-vegetation).
- **Trees** compute density expansion factors, impute missing heights with the Temesgen Model 2
  height-diameter relationship, and calculate wood, bark, branch, and foliage biomass with the Canadian National
  Biomass Equations (CNBE). Dead trees lose biomass by decay class, and crown fuels, tree-level flame length and
  fireline intensity (from bark char height), and weighted stand summaries (standard and basal-area-weighted
  means) follow. See
  [Section 3.3](docs/TECHNICAL_REFERENCE.md#33-trees-and-stand-structure).
- **Canopy cover** turns line-intercept observations along two transects into total, conifer, and broadleaf cover
  (points marked as excluded are left out of the denominator). See
  [Section 3.4](docs/TECHNICAL_REFERENCE.md#34-canopy-cover).
- **Woody debris** applies the planar intercept method with Van Wagner's line intersect estimator to three
  concurrent protocols (Canadian, US, and modified diameter classes), derives the quadratic mean diameter of tallied
  classes by regression (with a Delisle and Woodard polynomial fallback), corrects for slope, and calculates duff and
  litter loads from species-specific bulk density and measured depth. See
  [Section 3.5](docs/TECHNICAL_REFERENCE.md#35-woody-debris).
- **Model-ready inputs** (`conpyro_df.csv`, the FOFEM consumption and tree mortality tables) map the calculated
  values onto the fixed column structure of ConPyro and FOFEM. See
  [Section 3.6](docs/TECHNICAL_REFERENCE.md#36-fire-model-input-variables).
- **Fire behaviour and effects** (`run_conpyro()`) run ConPyro or CFIS crown fire models, flame components, FOFEM
  tree mortality, and FOFEM emissions for every plot and weather scenario. See the
  [fire modelling workflow](docs/TECHNICAL_REFERENCE.md#4-conpyrofofem-modelling-workflow).

### Repository layout

```text
FuelAnalyst/
|-- .github/workflows/       Release-tag/manual test workflow and the PR "No AI attribution" check
|-- packages/                Optional Windows FOFEM 6.9.4 runtime wheel
|-- scripts/                 Maintenance utilities (vendor refresh, attribution check, git hook)
|-- docs/                    Technical reference, codebase reference, contribution procedures, release notes, and Survey123 forms
|-- examples/
|   |-- data/                Checked-in Survey123 example inputs
|   |-- tutorial/            Jupyter tutorial and editor setup guide
|   |-- weather_pipeline/    Weather extraction and merge regeneration script
|   |-- run_fuel_analyst_conpyro_demo.py, run_fuel_analyst_cfis_demo.py   Standalone demos
|   `-- results/             Generated example outputs (CSV files are ignored by Git)
|-- models/photoload/        Reproducible PhotoLoad model-development workflow
|-- src/fuel_analyst/
|   |-- components/          FuelAnalyst processing components
|   |   |-- _default_configs.py     Shared default configuration dictionaries
|   |   |-- canopy_cover.py          Canopy-cover summaries
|   |   |-- conpyro_attributes.py    ConPyro input attributes
|   |   |-- error_handling.py        Run-scoped issue reporting
|   |   |-- fofem_attributes.py      FOFEM input preparation
|   |   |-- fofem_emissions.py       pyFOFEM emissions
|   |   |-- fofem_gui_emissions.py   FOFEM batch backend
|   |   |-- fofem_moisture.py        FOFEM fuel moisture derivation and validation
|   |   |-- fofem_mortality.py       pyFOFEM tree mortality
|   |   |-- fofem_units.py           FOFEM unit handling
|   |   |-- fwis_moisture_content.py FWI-based fuel moisture
|   |   |-- helper.py                Shared data helpers
|   |   |-- plants_regen.py          Plants and regeneration
|   |   |-- plot_attributes.py       Plot attributes
|   |   |-- season_calendar.py       ConPyro moisture-season calendar
|   |   |-- stand_summary_metrics.py Stand-summary metric rules (mean, mean_bawtd, mean_blend, CBD)
|   |   |-- table_reader.py          Survey123 input readers (eight formats)
|   |   |-- tree_sampling.py         Tree sampling protocols and DBH cutoffs
|   |   |-- trees.py                 Trees, saplings, and stand metrics
|   |   `-- woody_debris.py          Woody and forest-floor fuels
|   |-- _vendor/             Vendored BCWFT2018 module and ConPyro package
|   |-- supporting_data/     Packaged species, plant, and ecodivision data
|   |-- tools/               Optional supporting scripts
|   |   |-- extract_nrcan_wx.py  NRCAN weather extraction
|   |   |-- fbp_fuel_type.py     BC FBP fuel typing
|   |   `-- merge_wx_data.py     Plot/weather merge
|   |-- pipeline.py          Core orchestrator (fuel_analyst()) and default re-exports
|   |-- fire_models.py       Fire-model orchestration (run_conpyro())
|   `-- fuel_analyst.py, run_conpyro.py   Deprecated aliases of pipeline.py and fire_models.py
|-- tests/                   Unit, integration, and regression suites
|-- pyproject.toml           Package metadata and dependencies
|-- QUICK_START.md           Short installation and first-run guide
|-- LICENSE.txt              Apache License 2.0
|-- NOTICE.txt, licenses/    Third-party notices (ConPyro MIT, BCWFT2018)
|-- CITATION.cff             Citation metadata
|-- uv.lock                  Generated contributor lock file
`-- README.md                Project documentation
```

## How to install FuelAnalyst

### Requirements

- Python 3.11 through 3.14
- Git, if cloning the repository
- A Survey123 export matching the expected form and repeat-table structure

The base installation includes NumPy 2.0 or later, pandas, SciPy, GeoPandas, Rasterio, PyProj, Shapely, python-dateutil, tqdm, openpyxl, pyogrio, and flame-components. ConPyro is vendored in the package. Matplotlib is not a base dependency: the `photoload` extra installs it, and the tutorial notebook needs it (see its setup guide).

FOFEM execution requires the optional `fofem` extra. It is not required to process Survey123 data or generate model-preparation CSVs.

### Installation

#### Development installation

Clone the repository and create an isolated environment:

```shell
git clone https://github.com/gagreene/FuelAnalyst.git
cd FuelAnalyst
python -m venv .venv
```

Activate it on Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Or on macOS/Linux:

```shell
source .venv/bin/activate
```

Install the core package:

```shell
python -m pip install --upgrade pip
python -m pip install -e .
```

#### Test dependencies

```shell
python -m pip install -e ".[test,photoload,fofem]"
```

The `test` extra includes `pyarrow`, so the Parquet and Feather input tests run. Install the `parquet` extra on its own
(`python -m pip install -e ".[parquet]"`) to read Parquet or Feather tables without the test tools.

The full suite collects PhotoLoad tests, so its image-analysis dependencies
must be installed even when the change does not modify PhotoLoad.

#### Contributor setup with uv (locked environment)

Contributors can reproduce the exact tested environment from `uv.lock` with
[uv](https://docs.astral.sh/uv/). This is optional: the pip commands above keep working, and uv is
never a runtime dependency of FuelAnalyst.

```shell
uv sync --locked --extra test --extra photoload --extra fofem --group dev
uv run --no-sync pytest -vv
```

- Name every extra you need: uv installs none by default. Add `--group notebook` for the tutorial
  notebook tools.
- `uv sync` is exact. It removes packages that are not in the lock, so do not run it in an
  environment that holds packages you installed by hand and want to keep.
- Use `uv run --no-sync` after the sync, so uv does not re-sync without your extras.
- `uv.lock` is generated. Change dependencies in `pyproject.toml`, then run `uv lock` (see
  [Dependency changes and `uv.lock`](docs/CONTRIBUTION_PROCEDURES.md#dependency-changes-and-uvlock)).
- The locked environment needs **macOS 15 or newer** (the locked `rasterio` for Python 3.12 and
  newer ships only macOS 15 wheels). The lock has wheels for both Apple Silicon and Intel Macs, but
  the test matrix runs on Apple Silicon only, so Intel Macs are untested. Windows and
  Linux (x86_64) are covered for Python 3.11 through 3.14. Installing FuelAnalyst with pip is not
  affected by these limits.

#### Optional fire-model dependencies

ConPyro is vendored in the package (`src/fuel_analyst/_vendor/conpyro`), and `run_conpyro()` also uses
`flame-components>=0.1.1,<0.2`, which installs with the core package, so `run_conpyro()` needs no
separate ConPyro install.

Install pyFOFEM support:

```shell
python -m pip install -e ".[fofem]"
```

The `fofem` extra installs the bounded
`pyfofem-fire-effects==0.1.2` distribution from PyPI (no Git checkout needed) for the
default `model_select='pyfofem'` emissions backend, which works on Windows, Linux, and macOS.

The `model_select='fof_gui'` backend runs the official USFS FOFEM 6.9.4 batch application
(`runfofem.exe`) instead. It runs on Windows x64 and on Linux x64 through Wine
(validated with Wine 9.0 on Ubuntu 24.04). For Windows, install its
separate, optional runtime package with:

```shell
python -m pip install ./packages/fofem694-runtime
```

After the Windows runtime wheel is published to PyPI, it can instead be installed with:

```shell
python -m pip install fuel-analyst-fofem694-runtime
```

`fuel-analyst-fofem694-runtime` is a platform-specific wheel (`py3-none-win_amd64`) that
carries the official executable and its two reference CSVs; it is never pulled in as a
dependency of the main `fuel-analyst` package on any platform, so a Linux/macOS install (or a
Windows install that never selects `fof_gui`) is unaffected. `runfofem.exe` also requires the
[Microsoft Visual C++ Redistributable (x64)](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)
to be installed separately on the host - it is not bundled in either wheel. Without it,
`runfofem.exe` fails to start and FuelAnalyst reports one clear error naming the missing
runtime rather than a raw subprocess failure.

On Linux, install Wine and winetricks, then provision a 64-bit Wine prefix:

```shell
export WINEPREFIX="$HOME/.wine-fofem694"
export WINEARCH=win64
winetricks -q vcrun2022
export FUEL_ANALYST_FOFEM_DIR="$(pwd)/src/fuel_analyst/supporting_data/fofem_694"
```

**Prefer the latest `winetricks` script over your distro's packaged version** for the
`vcrun2022` step above (`curl -fsSL -o winetricks https://raw.githubusercontent.com/Winetricks/winetricks/master/src/winetricks && chmod +x winetricks && ./winetricks -q vcrun2022`).
Microsoft serves the Visual C++ Redistributable from a stable URL that it updates in place,
so `winetricks`' pinned SHA-256 hash for it goes stale between `winetricks` releases, and
distro packaging lags further still - verified directly on both Ubuntu 24.04 and 26.04, whose
packaged `winetricks` both reported a hash mismatch that the current upstream script did not.
`tests/manual/fofem694_linux_wine_smoke.sh` does this automatically by default.

Run FuelAnalyst with these environment variables and `wine` on PATH. Use the
source-checkout bundle above or an external FOFEM 6.9.4 bundle containing
`runfofem.exe`, `Emission_Factors.csv`, and `fof_spp.csv`; the Windows runtime wheel
cannot be installed on Linux. FuelAnalyst invokes Wine explicitly, so no
`binfmt_misc` registration or executable permission on the EXE is required. Validated
end to end (FuelAnalyst's real opt-in test suite against the actual bundled EXE) on
Ubuntu 24.04.5 LTS with Wine 9.0 and Ubuntu 26.04.1 LTS with Wine 10.0.

`_get_fofem_dir()` resolves the runtime directory in order: the `FUEL_ANALYST_FOFEM_DIR`
environment variable (an external FOFEM 6.9.4 installation, for overriding either of the
paths below); the installed `fuel-analyst-fofem694-runtime` package; then, for a Git source
checkout only, the bundled `src/fuel_analyst/supporting_data/fofem_694` directory. See
[the codebase reference](docs/CODEBASE.md#package-and-repository-layout) for the full
resolution order and provenance details. The repository has no Git submodules. BC fuel typing
(`bcwft2018.py`) and ConPyro are vendored from their upstream repositories the same way: the
maintainer runs `bash scripts/update_vendors.sh`, which clones each upstream default branch from
GitHub and regenerates the vendored files, so users never need access to those repositories.

#### PhotoLoad model-development dependencies

The reproducible PhotoLoad image-analysis workflow is separate from the core
Survey123 pipeline:

```shell
python -m pip install -e ".[photoload]"
```

See [models/photoload/README.md](models/photoload/README.md) for its source-data,
calibration, and output contracts.

## How to use FuelAnalyst

### Input data

The input data are organized as five related forms:

- Plot attributes
- Plants and regeneration
- Trees and saplings
- Canopy cover
- Woody debris and forest-floor measurements

Plot attributes are always read. The other four forms are processed for the plots that select them (see
[Form selection](#form-selection)).

#### Required directory layout

FuelAnalyst recognizes the following directory and file names:

```text
Survey123_Data/
|-- 1_Plot_Attributes/
|   `-- survey_0.csv
|-- 2_Plants_Regeneration/
|   |-- survey_0.csv
|   `-- regeneration_1.csv
|-- 3_Trees/
|   |-- survey_0.csv
|   |-- sapling_1.csv
|   `-- tree_plot_2.csv
|-- 4_Canopy_Cover/
|   |-- survey_0.csv
|   `-- canopy_cover_1.csv
`-- 5_Woody_Debris/
    |-- survey_0.csv
    |-- spp_comp_manual_1.csv
    |-- t1_woody_2.csv
    `-- t2_woody_3.csv
```

#### Supported file formats

Each form folder can hold its tables in any of the formats below. FuelAnalyst detects the format of each form, so no setting is
needed. Three of them (CSV, Excel, and file geodatabase) are the downloads ArcGIS Survey123 and ArcGIS Online offer; the others suit
data that were cleaned in QGIS, ArcGIS Pro, Python, or R.

| Format | What the form folder holds | Table names |
|--------|----------------------------|-------------|
| CSV | One `.csv` file per table, as in the layout above | the file name: `survey_0`, `tree_plot_2` |
| Parquet | One `.parquet` file per table | the file name, like CSV |
| Feather | One `.feather` (or `.arrow`) file per table | the file name, like CSV |
| GeoJSON | One `.geojson` file per table: the parent table (`survey_0`) as point features, repeat tables as features without geometry | the file name, like CSV |
| Excel | One workbook (`.xlsx` or `.xlsm`, any file name) | one sheet per table |
| GeoPackage | One `.gpkg` file | one layer per table |
| SQLite | One `.sqlite`, `.sqlite3`, or `.db` file with plain tables | one table per table |
| File geodatabase | One unzipped `.gdb` folder (in the form folder or one folder below it) | one layer per table |

How tables are matched in the containers (Excel, GeoPackage, SQLite, geodatabase): by the full name first (`survey_0`), then by the
name without the table number (`survey`, as ArcGIS geodatabases name their layers), ignoring case. So a geodatabase layer `tree_plot`
and an Excel sheet `tree_plot_2` both hold the table `tree_plot_2`.

Rules that apply to every format:

- **One format per form is enough, and forms can differ.** A run can read, for example, the plot form from Excel and the trees form
  from a geodatabase.
- **If one form folder holds several formats** (unusual, but handled), exactly one is used, chosen in this order: CSV, Parquet,
  Feather, GeoJSON, Excel, GeoPackage, SQLite, geodatabase. The run prints a note naming the formats it found and the one it used. A
  `.sqlite` or `.db` file that holds GeoPackage tables is read as a GeoPackage. Keep one file of a kind per form: a table found in two
  workbooks, two GeoPackages, two SQLite files, or two geodatabases is an error that names both files, and so is a table file that
  exists twice in the same family (for example `survey_0.feather` and `survey_0.arrow`). File extensions are matched ignoring case.
- **Downloads must be unzipped.** A form folder that holds only a zipped download raises an error that says to unzip it.
- **Only the container changes.** The tables must still use the Survey123 field names (`ObjectID`, `GlobalID`, `ParentGlobalID`,
  `_date`, `x`, `y`, and so on), whatever the format. Excel and Parquet or Feather files, and SQLite tables, need `x` and `y` columns
  where the CSV has them (the plot form).
- **GeoJSON** coordinates are WGS84 degrees by definition. Keep the parent table as point features, give repeat tables features with
  `null` geometry, and store `ObjectID` as a property (otherwise the feature's id is used); the other fields are properties.
- **From a geodatabase or GeoPackage:** the object ID becomes `ObjectID` (an `ObjectID` field wins over the row ID, which QGIS and
  ArcGIS Pro renumber when you edit), `globalid` and `parentglobalid` become `GlobalID` and `ParentGlobalID` (lower case, without
  braces), and point geometry becomes `x` and `y` in WGS84 degrees unless the layer already has those fields. A layer in another
  coordinate system (for example a projected one such as BC Albers) is reprojected to EPSG:4326; a layer with no coordinate system
  is accepted only if its coordinates are valid longitudes and latitudes, and otherwise raises an error asking you to define one.
- **Dates** in Excel, Parquet, Feather, GeoPackage, and geodatabase files are read as dates rather than text, and SQLite and GeoJSON
  date text (ISO such as `2026-09-21 19:00:00`, or the CSV formats) is parsed. Time zones are dropped (UTC clock time is kept; timestamps
  with different offsets, such as daylight-saving and standard time, are converted to UTC).
- **Outputs and their file names are the same for every input format** (the result tables are always written as CSV), so existing
  workflows do not change.
- **Packages:** `openpyxl` (Excel) and `pyogrio` (GeoPackage and geodatabase) install with FuelAnalyst; SQLite uses Python's built-in
  `sqlite3`. Parquet and Feather need `pyarrow`, an optional extra: `python -m pip install -e ".[parquet]"` from the repository root (or
  `pip install pyarrow`). Without it, reading a Parquet or Feather table says how to install it.

To see each layout, run `python examples/generate_multiformat_example_datasets.py`. It writes the example dataset in every format
to the git-ignored `examples/results/survey123_formats/`, one complete input folder per format (`csv/`, `excel/`, `gdb/`, `gpkg/`,
`sqlite/`, `geojson/`, `parquet/`, `feather/`) that you can pass as `in_dir`, plus an `all_formats/` bundle with every format in each form folder.
It reads the committed CSV examples in `examples/data/Survey123_Data` and never changes them. Choose formats with `--formats` (for
example `--formats gpkg sqlite`), skip the bundle with `--no-bundle`, and pick the output folder with `--out`.

The included [example dataset](examples/data/Survey123_Data) is the best schema reference for a complete run. Output variables are described in Section 3 of the [Technical Reference](docs/TECHNICAL_REFERENCE.md#3-fuelanalyst-variable-descriptions).

#### Common identity fields

Parent survey tables use these fields to construct a plot identity:

- `_date`
- `treatment_area`
- `treatment_unit`
- `treatment_type`
- `plot_id`

The generated identity is:

```text
treatment_area_treatment_unit_treatment_type_plot_id_year
```

Accepted `_date` formats are:

- `MM/DD/YYYY HH:MM` using 24-hour time
- `MM/DD/YYYY HH:MM:SS AM/PM` using 12-hour time

If multiple records produce the same identity within a year, FuelAnalyst keeps the record with the latest parsed `_date`. Unparseable values raise a `ValueError` rather than silently choosing a record.

Parent forms are deduplicated independently. Review warnings about plot IDs
present in one form but absent from another.

#### Form selection

The Plot Attributes `form_select` value determines whether the plants, trees, cover, and woody components are expected for each plot. Missing component folders are skipped, with a warning when a plot selected that form. Trees uses the model-specific diagnostics below when model inputs are requested.

`gen_conpyro_df=True` requires Plants and Regeneration, Canopy Cover, and Woody Debris. FOFEM consumption preparation requires Plants and Regeneration and Woody Debris. A missing Trees folder is ignored for plots with Trees unticked in `form_select`; ticked plots have unresolved tree observations and are omitted from both model tables with a Trees ERROR. The files may be empty with normal headers. Missing Trees alone does not abort these exports. Whenever the FOFEM GUI mortality export is requested, missing, empty, or unmatched Trees parents also produce per-plot GUI warnings. Combined requests retain both the shared Trees eligibility error and the separate GUI warning. No GUI mortality file is generated without a processed `master_tree_df`.

### Run the included example

From the repository root, run:

```shell
python -m fuel_analyst.pipeline
```

The module's example routine reads `examples/data/Survey123_Data` and writes processed files beneath `examples/results/fuel_analyst`.

A similar call, which also writes the FOFEM GUI tree-mortality file, is:

```python
from pathlib import Path

from fuel_analyst import fuel_analyst

root = Path.cwd()

fuel_analyst(
    in_dir=str(root / "examples" / "data" / "Survey123_Data"),
    out_dir=str(root / "examples" / "results" / "fuel_analyst"),
    surface_fire_intensity_model="Thomas",
    gen_conpyro_df=True,
    gen_fofem_gui_app_tree_df=True,
    gen_fofem_consume_df=True,
)
```

This generates model input tables but does not execute ConPyro or FOFEM. The FOFEM consumption
table's output units and filename (`fofem_consume_si_df.csv` or `fofem_consume_imperial_df.csv`)
are set by `fofem_consume_params`'s `fofem_processing_units` key (default `'SI'`); see
[Units](#units) and [Configuration](#configuration).


### Example results

The example dataset has twenty plots: ten burned and ten unburned (five treated and five untreated). The two figures
below show results from the included example. The
[tutorial notebook](examples/tutorial/FuelAnalyst_Tutorial.ipynb) rebuilds them in its last section.

![Char-derived flame length and fireline intensity of the burned plots](docs/images/fig_burned_plots.png)

**Estimated flame length and fireline intensity for the ten burned plots.** Values are back-calculated from
measured bark char height, independent of any weather-driven fire behaviour model.

![Predicted fire behaviour and fire effects of the unburned plots](docs/images/fig_unburned_plots.png)

**Predicted fire behaviour and fire effects for the ten unburned plots across each plot's 85th to 95th
percentile Fire Weather Index band.** Conifer Pyrometrics and FOFEM predictions are compared between treated (blue) and
untreated (grey) plots. (a) Head fire intensity. (b) Total CO2 emissions, flaming plus smoldering (kg/m²), are shown as
box plots of each plot's scenarios; boxes span the interquartile range, lines mark the median, and whiskers extend to
1.5 times the interquartile range. (c) The share of scenarios in each fire type per plot. (d) The share of scenarios in
each fire severity class per plot, defined by the proportion of basal area killed according to the FOFEM crown scorch
mortality model.

### Run the tutorial

For a guided walkthrough of the example data, FBP fuel typing, weather
merging, and ConPyro/FOFEM, start with the
[FuelAnalyst tutorial](examples/tutorial/README.md). Its notebook and setup
instructions use the same checked-in example data.

### Outputs

The output directory mirrors processed form folders and may contain these top-level files:

| File | Created when | Purpose |
| --- | --- | --- |
| `master_fuel_df.csv` | Every completed run | One plot-level table containing selected FuelAnalyst outputs |
| `fuelanalyst_errors.csv` | Every completed run | Collected data-quality issues by plot and reporting source |
| `master_tree_df.csv` | Tree data are processed | Per-tree attributes for FOFEM mortality: species, status, decay class, crown class, density, DBH, basal area, height, crown depth, and bark thickness (all trees and saplings, live and dead; live fields are 0 for dead trees). The full processed tree table is `3_Trees/tree_plot_2.csv` in the output folder |
| `conpyro_df.csv` | `gen_conpyro_df=True` | Prepared ConPyro input attributes |
| `fbp_prep_df.csv` | `gen_conpyro_df=True` | Additional attributes required by BC FBP fuel typing |
| `fofem_gui_app_tree_mortality_df.csv` | `gen_fofem_gui_app_tree_df=True` and processed tree data | Tree-mortality input formatted for the standalone FOFEM GUI application |
| `fofem_consume_si_df.csv` or `fofem_consume_imperial_df.csv` | `gen_fofem_consume_df=True` | FOFEM consumption and emissions input table; filename encodes `fofem_processing_units` (default SI) |

Processed copies of each Survey123 parent table are written under their corresponding numbered output folders. Detailed repeat-table outputs may also be generated by individual components.

Stand means of tree attributes are weighted by tree density (`_mean`, the standard per-stem mean) or by basal area
(`_mean_bawtd`), or average those two (`_mean_blend`, the default of the ConPyro fuel strata gap input), not simple averages of tree records; see [Stand mean weighting](#stand-mean-weighting). Every output variable, with the
equation that produces it, is described in the [technical reference](docs/TECHNICAL_REFERENCE.md#3-fuelanalyst-variable-descriptions).

Every `fuel_analyst()` run that completes writes `fuelanalyst_errors.csv`
alongside `master_fuel_df.csv`. It lists every data-quality issue encountered
during the run - invalid tree-density inputs, ID mismatches between forms,
species-composition or percent-flammable fallbacks, and species that are not in
the species tables - one row per affected plot, one column per reporting source, with a `General Error` row for issues
not tied to any specific plot. Known sources use stable display names; unknown
sources retain their full logger names to prevent column collisions. Invalid
plot radii remain missing during tree-density
validation, and the density of only the affected tree records is assigned `0`
so one bad plot does not stop the batch; check `fuelanalyst_errors.csv`'s
Trees column for the reason. A plant species that is not in `plant_photoload.csv` (or is recorded as `OTHER` with
no alternate code and no functional group) adds no biomass and is reported in the Plants and Regeneration column. A
species recorded as `OTHER` that is not in the table but has a functional group is estimated as the average of the
table species of that group at its cover and height, and is reported as an estimate. A plot that records a
tree or sapling species that is not in `tree_parameters.csv` is left out of the tree calculations: its tree
columns remain missing; when Trees is ticked, it has no row in `conpyro_df.csv` or the FOFEM
consumption file. The species ERROR also explains that model omission; no duplicate eligibility ERROR is added. With Trees unticked, model preparation ignores tree data and uses the substrate. A species code in `SPECIES_CD_1` to `SPECIES_CD_6` that is not in `tree_parameters.csv` leaves
that plot's stand type empty (ConPyro Attributes column).

The other logging-enabled entry points write their own completed-run reports:

- `extract_weather_data()` writes `<out_file_name>_errors.csv` beside its CSV
  and shapefile outputs.
- `run_conpyro()` writes `run_conpyro_errors.csv` in its output directory.

FuelAnalyst respects a host application's existing package or root logging
handler. If none is configured, it installs a run-scoped fallback console
handler; a lone `logging.NullHandler` does not suppress that fallback.

#### Units

FuelAnalyst calculations are primarily metric. Examples include centimetres for measured diameters, metres for heights and transects, trees per hectare, square metres per hectare, kilograms per square metre, and kilograms per cubic metre.

`fofem_gui_app_tree_mortality_df.csv` (the standalone FOFEM GUI's tree-mortality input) is always
written in the FOFEM GUI application's own required Imperial units, since that legacy `.TRE`
import format has no metric mode; its column names are FOFEM's own field names, not FuelAnalyst's
naming convention. The FOFEM consumption table (`fofem_consume_si_df.csv` or
`fofem_consume_imperial_df.csv`) and the FOFEM emissions result columns written
by `run_conpyro()` default to SI but can be configured to Imperial (FOFEM mortality results are always SI); see
[Configuration](#configuration) for the `fofem_processing_units`/`emissions_units` settings that
control this. The FOFEM consumption table's own column names and order are fixed regardless of
units - only its values and filename change; the FOFEM result columns carry an explicit unit
suffix instead, while ConPyro outputs keep ConPyro's own names (for example `hfi`, in kW/m). Do not assume every generated CSV uses the same units;
consult the result-field reference and the tables below before downstream analysis.

##### Units and column-name abbreviations

Physical result columns separate the variable name from its unit with an underscore
(`PM25F_gpm2`), using `p` inside an abbreviation to mean "per" (`kgpm2`, not `kg_m2`). Identifiers,
dates, categorical labels, equation codes, and boolean/binary flags never carry a unit suffix.
`_pct` denotes a 0-100 scale value; `_prop` denotes a 0-1 scale value.

The tables below list the unit abbreviations used in result column names. Two input-preparation
tables keep short names without unit suffixes, because their consumers fix them: `conpyro_df.csv`
(ConPyro inputs) and `master_tree_df.csv` (FOFEM mortality inputs; `_ha` marks per-hectare values).
Weather percentile-rank columns from `extract_weather_data()` end in `_prcnt` (0-100).

###### SI units

| Suffix | Meaning | Quantity | Example column |
| --- | --- | --- | --- |
| `m` | metres | Length/depth | `fuel_bed_depth_m` |
| `cm` | centimetres | Length/depth | `stand_duff_depth_cm` |
| `m2pha` | square metres per hectare | Basal area per hectare | `stand_ba_m2pha_broadleaf_sum` |
| `m3pha` | cubic metres per hectare | Volume per hectare (intermediate; not carried into `master_fuel_df.csv`) | `woody_volume_m3pha` |
| `kgpm3` | kilograms per cubic metre | Bulk density | `stand_cbd_kgpm3_live_mean_bawtd` |
| `kgpm2` | kilograms per square metre | Fuel load | `stand_foliage_fofem_kgpm2_sum` |
| `tpha` | trees per hectare | Tree density | `stand_dens_tpha_sum` |
| `gpm2` | grams per square metre | FOFEM SI smoke-emission mass | `PM25F_gpm2` |
| `mps` | metres per second | Speed | `instand_ws_mps` |
| `kWpm` | kilowatts per metre | Fireline intensity | `stand_fire_intensity_kWpm_mean_bawtd` |
| `kWpm2` | kilowatts per square metre | Burnup ignition intensity | `burnup_ign_intensity_kWpm2` |
| `deg` | degrees | Angle | `flame_tilt_deg` |
| `degC` | degrees Celsius | Temperature (FOFEM soil-heating results; always Celsius, not converted by `emissions_units`) | `Lay0_degC` |
| `sec` | seconds | Duration | `flame_res_time_sec` |
| `min` | minutes | Duration | `flame_res_time_min` |
| `pct` | percent (0-100 scale) | Various | `plot_slope_pct` |
| `prop` | proportion (0-1 scale) | Various | `prob_mortality_crnsch_prop` |

###### Imperial units

| Suffix | Meaning | Quantity | Example column |
| --- | --- | --- | --- |
| `in` | inches | Depth | `DufDepPre_in` |
| `tpac` | US short tons per acre (not metric tonnes) | Fuel load | `LitPre_tpac` |
| `lbpac` | pounds per acre | FOFEM Imperial smoke-emission mass | `PM25F_lbpac` |
| `pct` | percent (0-100 scale) | Various | shared with SI |
| `prop` | proportion (0-1 scale) | Various | shared with SI |
| `sec` | seconds | Duration | shared with SI (unit-system-independent) |

Only two output contracts use Imperial values at all: the standalone FOFEM GUI's mortality
preparation file (always Imperial, native FOFEM field names, not this suffix convention) and the
configurable FOFEM consumption/emissions tables described above. No other Imperial length, area,
or speed abbreviation (`ft`, `ac`, `tpa`, `mph`, `Btu`, `degF`, etc.) is currently emitted or
accepted anywhere in first-party FuelAnalyst code.

### Public API

FuelAnalyst exposes five public functions, all importable from the package root (for example `from fuel_analyst import fuel_analyst, run_conpyro`). The orchestrators live in `fuel_analyst.pipeline` (`fuel_analyst()`) and `fuel_analyst.fire_models` (`run_conpyro()`); import from those modules for the default dictionaries or to patch module attributes in tests. The old module paths `fuel_analyst.fuel_analyst` and `fuel_analyst.run_conpyro` still work but are deprecated.

| Function | Purpose |
| --- | --- |
| `fuel_analyst()` | Process Survey123 forms and create master/model-preparation tables |
| `process_fbp_fuel_type()` | Assign BC FBP fuel types and update a ConPyro table |
| `extract_weather_data()` | Sample NRCAN weather rasters for plot locations |
| `merge_weather_data()` | Join or cross-join weather records to plot data |
| `run_conpyro()` | Execute configured ConPyro and optional FOFEM workflows |

For the responsibilities and relationships of the underlying modules, see
[core modules in the codebase reference](docs/CODEBASE.md#core-modules).

#### Core Survey123 processing

```python
from fuel_analyst import fuel_analyst

fuel_analyst(
    in_dir="path/to/Survey123_Data",
    out_dir="path/to/results/fuel_analyst",
    surface_fire_intensity_model="Thomas",  # "Thomas" (default) or "Byram"
    crown_fire_intensity_model="Thomas",  # "Thomas" (default) or "Butler"
    gen_conpyro_df=True,
    gen_fofem_gui_app_tree_df=True,
    gen_fofem_consume_df=True,
)
```

Configuration arguments may be left as `None` to use package defaults.

On burned plots, flame length and fireline intensity are estimated for each tree from bark char height. Flame length is 1.8 times the char height, or 2.5 times the tree's own height where char reached the full height of the tree (a fully engulfed tree, treated as active crown fire). `surface_fire_intensity_model` and `crown_fire_intensity_model` choose the equation that converts flame length to intensity, and both default to Thomas (1963). Byram (1959) and Butler et al. (2004) are available as options for surface and crown fire. Byram's equation grows faster with flame length than Thomas or Butler, so it overestimates surface fire intensity relative to crown fire intensity. See [Section 3.3.9](docs/TECHNICAL_REFERENCE.md#339-fire-behaviour-attributes-flame-length-and-fire-line-intensity).

#### FBP fuel typing

```python
from fuel_analyst import process_fbp_fuel_type

process_fbp_fuel_type(
    master_fuel_df_path="results/fuel_analyst/master_fuel_df.csv",
    fbp_prep_df_path="results/fuel_analyst/fbp_prep_df.csv",
    conpyro_df_path="results/fuel_analyst/conpyro_df.csv",
    out_dir="results/fbp_fuel_typing",
    season="growing",  # "growing" or "dormant"
)
```

This writes a file such as `conpyro_df_fbp.csv`. Existing non-null fuel-type assignments in the ConPyro table are preserved.

#### Weather extraction

`extract_weather_data()` samples gridded NRCAN weather rasters for CSV or spatial plot inputs and writes CSV, shapefile, and `<out_file_name>_errors.csv` outputs. It supports explicit `MMDD` season bounds or BC Wildfire Service season dates based on plot ecodivisions.

Common weather variables include `temp`, `pcp`, `rh`, `ws`, `wd`, `ffmc`, `dmc`, `dc`, `bui`, `isi`, and `fwi`. The weather directory must contain the corresponding variable directories and dated raster files expected by `extract_nrcan_wx.py`.

Weather extraction requires a local NRCAN raster archive; those large raster
datasets are not included in the repository.

#### Merge weather with plot data

```python
from fuel_analyst import merge_weather_data

merge_weather_data(
    plot_data_path="results/fbp_fuel_typing/conpyro_df_fbp.csv",
    plot_merge_col_name="unique_id",
    wx_data_path="results/weather/wx_data.csv",
    wx_merge_col_name="unique_id",
    wx_merge_vars=None,
    out_path="results/weather/conpyro_df_wx.csv",
    add_season=True,
    refine_fbp_seasonally=True,
    summer_start=615,
    fall_start=915,
)
```

With `add_season=True`, the merged table gets two season columns. `season` (`Spring`, `Summer`, `Fall`) follows `summer_start` and `fall_start` and drives the FBP fuel-type refinement. `conpyro_season` (`Sp`, `Sp-Su`, `Su`, `F`) follows ConPyro's own moisture-season calendar (inclusive cutoffs 31 May, 15 June, 31 August, and 31 December, so 1 September is `F`) and ignores `summer_start` and `fall_start`. A missing or invalid `wx_date` leaves `conpyro_season` blank and is logged. With `season: 'use_csv'`, `run_conpyro()` reads `conpyro_season`; a CSV merged by an earlier version, with only the three-season `season` label, still runs, because each row then takes the ConPyro season of its `wx_date`. Rows with no usable season are logged in `run_conpyro_errors.csv` and run with ConPyro's FFMC-only moisture fallback.

Set `wx_merge_col_name=None` to create a Cartesian product in which every weather row is applied to every plot. Use this only when the weather table intentionally represents shared scenarios rather than plot-specific observations.

#### Run ConPyro and FOFEM

```python
from fuel_analyst import run_conpyro

run_conpyro(
    out_dir="results/conpyro",
    in_conpyro_csv_path="results/weather/conpyro_df_wx.csv",
    in_tree_csv_path="results/fuel_analyst/master_tree_df.csv",
    in_fofem_consume_csv_path="results/fuel_analyst/fofem_consume_si_df.csv",
)
```

The default modelling configuration runs ConPyro, FOFEM mortality, and pyFOFEM emissions. Install the `fofem` extra before using this default. ConPyro input must already include the weather fields `ws`, `wd`, `ffmc`, `dmc`, `bui`, `temp`, `rh`, and `wx_date` (and `dc` for FOFEM emissions), plus the `sros_model` and `surface_fuel_type` columns written by `fuel_analyst()`. `sros_model` is required under the runner default `sros_model='use_csv'`; `surface_fuel_type` is not checked, but without it the forest-floor (BY) consumption and the shrub contribution to the grass fuel load are silently skipped, so keep both when merging; `time` or other model-selection columns are needed only for the settings that use them.

`in_fofem_consume_csv_path` must be one of `fuel_analyst()`'s two unit-bearing filenames, and
must match `default_fire_modelling_dict['fofem_emissions']['emissions_units']` (default `'SI'`);
`run_conpyro()` validates this before running either FOFEM emissions backend and raises a clear
error on a mismatch rather than silently misinterpreting the file.

Every completed `run_conpyro()` call also writes `run_conpyro_errors.csv`, with one column per reporting source.
A CFIS run (`cfo_model` 10) on plots without an FBP fuel type, and each plot left out of the run because its
`stand_density` or `stand_type` is empty, is logged per plot in its ConPyro Fire Behavior column; the run continues. Under `sros_model='use_csv'`, rows with no assigned surface model (other than stand type 0) are also skipped and logged as `conpyro_missing_surface_model`. Any numeric `stand_type=0` is treated as nonfuel and retained with a missing SROS model; missing density is filled with `L`. Substrate-only `BY` (the bryoid dominant-substrate class, including mosses and lichens) is the main generated case. Unresolved tree status on Trees-ticked plots is omitted upstream and never receives stand zero.

The refreshed engine produces surface-only fire metrics for valid forest scenarios with zero canopy bulk density.
Explicit non-burning scenarios (`fire_type=0`) retain zero fire metrics and missing flame quantities. FOFEM skips
these scenarios, logs the skip, and leaves their fire effects unmodelled. An unrecognized, nonempty stand label can
be interpreted as non-fuel by ConPyro, so check stand codes when interpreting zero results.

Surface models are assigned while preparing `conpyro_df.csv`, using
`default_conpyro_dict['sros_model'] = {'forest': 13, 'grass_herbs': 31, 'shrubs': 31}`.
With Trees unticked in `form_select`, model preparation ignores tree data and uses substrate. With Trees ticked,
valid live observations select forest; one unique parent with all three presence flags `N`, or valid zero-live/dead-only
observations covering every sampling class, permits substrate modelling. Unresolved tree status omits the plot from
ConPyro and FOFEM consumption inputs. Available master stand summaries remain, except where species or protocol
errors invalidate their calculations. Trees errors explain omissions without adding duplicate eligibility errors.
If every plot is omitted, `fuel_analyst()` adds an ERROR to the General Error row of `fuelanalyst_errors.csv`
during input preparation when either export is requested.

Grass/herb and shrub substrates use their configured models; model 31 (O1b) is a temporary grass proxy for shrubs.
Substrate-only BY with positive `pc_flammable` (percent flammable substrate) uses model 1 and measured forest-floor/woody
consumption. Zero flammability gives nonfuel; invalid flammability gives a logged non-burning fallback, which does not
establish measured nonfuel conditions. Missing consumption inputs are reported and remain missing. Regenerate model
inputs and weather merges to apply this classification. See [Technical Reference section 4.2](docs/TECHNICAL_REFERENCE.md#surface-model-assignment-and-grass-inputs)
for the complete routing, diagnostics, and fallback rules.

Direct DataFrame builders also report unresolved sampled Trees with class-specific eligibility errors. An absent
`form_select` column preserves legacy tree inputs and reports `tree_model_inputs_form_select_missing`; it does not
mean Trees was unticked. Ordinary Survey123 runs carry the form-selection column.

Terrain adjustment of FFMC now defaults to `False`. This can change spread rate, fireline intensity, and downstream
fire effects on sloped plots; flat plots are effectively unaffected. Terrain effects on wind remain enabled.
To reproduce the former default, set `conpyro.input_params.model_terrain_effects_on_ffmc=True` in the fire-model dictionary.
Regenerate affected cached fire-model results when adopting this change.

Since 0.6.0, rate of spread smoothing is off by default (`conpyro.input_params.smooth_ros=False`; set it to `True` to
restore the former smoothing), ladder fuel processing stays off (`process_ladder=False`), and `cf_thresh=0.5` sets the
crown fire occurrence probability at which a scenario is classed as crown fire (a number from 0 to 1, or `"use_csv"`
to read a `cf_thresh` column row by row). Values other than 0.5 need a bundled ConPyro that accepts `cf_thresh`. For
custom (enabled) midstory size classes, `conpyro_df.csv` keeps unknown midstory loads missing rather than zero, and
writes zero where the sampled trees put no stem in the class, so those plots run as without ladder fuels; see
[Technical Reference section 4.1](docs/TECHNICAL_REFERENCE.md#41-overview) for the ladder input rules.

FuelAnalyst 0.6.0 bundles ConPyro 0.4.0, which bounds forest FFMC to 80-99 and DMC to 5-250 before calculating fuel
moisture (ConPyro 0.3.0 used 80-97 and 10-200), and its moisture calendar now places 1 September in fall. On the
example dataset (61,139 weather scenarios across 20 plots), these engine changes altered the fire type of 41 scenarios.
Turning smoothing off changed the head fire rate of spread of 49,679 scenarios but no fire type, since the crown fire
probability and the threshold are unchanged. The `mean_blend` default for the ConPyro fuel strata
gap input lowered `fsg` on 15 of the 17 plots with live trees (by 0.04 to 1.40 m, median 0.65 m) and raised it on 2,
which changed the fire type of 1,670 scenarios (1,590 from surface to crown fire). Regenerate cached fire-model results
when adopting this release.

`run_conpyro()` now defaults to `sros_model='use_csv'` and
`default_fire_modelling_dict['conpyro']['input_params']['grass_curing']=60` (percent, passed as `gcf`).
An explicit scalar SROS setting changes the selected model for positive-fuel rows. Numeric `stand_type=0` remains
nonfuel with zero physical fire outputs even when a scalar override changes its model metadata. Older weather-merged inputs without `sros_model`
must be regenerated, or used with an explicit model selection. The standalone demo refreshes its plot inputs
against committed weather automatically. See the
[ConPyro modelling reference](docs/TECHNICAL_REFERENCE.md#42-conpyro-fire-behaviour-modelling) for fuel-load mappings and limitations.

### Configuration

Default dictionaries are defined in `src/fuel_analyst/components/_default_configs.py` and imported from:

- `fuel_analyst.pipeline.default_stand_summary_dict`
- `fuel_analyst.pipeline.default_tree_sampling_dict`
- `fuel_analyst.pipeline.default_woody_debris_dict`
- `fuel_analyst.pipeline.default_conpyro_dict`
- `fuel_analyst.pipeline.default_fofem_consume_dict` (includes `fofem_processing_units`, default `'SI'`)
- `fuel_analyst.fire_models.default_fire_modelling_dict` (includes `fofem_emissions.emissions_units`, default `'SI'`)

The [stand summary configuration reference](docs/CODEBASE.md#stand-summary-configuration)
explains how these entries are merged and which metrics are fixed.

> **Breaking change in 0.6.0: stand means.** The metric `mean` now selects the standard (per-stem) mean and `mean_bawtd` the basal-area-weighted mean. A copied 0.5.x dictionary with `metrics: ['mean']` silently changes meaning, including the six fixed-name ConPyro height, canopy base height, and fuel strata gap entries (`conpyro_ht_*`, `conpyro_cbh_*`, `conpyro_fsg`), whose values feed ConPyro under an unchanged column name. Change `['mean']` to `['mean_bawtd']` to keep basal-area weighting. See [Stand mean weighting](#stand-mean-weighting) and the [migration table](docs/RELEASE_NOTES.md#migration-table-for-stand-means).

Use a deep copy before changing nested settings:

```python
from copy import deepcopy

from fuel_analyst.pipeline import default_woody_debris_dict, fuel_analyst

woody_config = deepcopy(default_woody_debris_dict)
woody_config["woody_debris_classes"]["modified"]["process_classes"] = False

fuel_analyst(
    in_dir="path/to/Survey123_Data",
    out_dir="path/to/results",
    surface_fire_intensity_model="Thomas",
    woody_debris_params=woody_config,
)
```

Important configuration areas include:

- Stand-summary attributes, classes, permutations, metrics, and units
- Woody-debris protocols, diameter cutoffs, transect lengths, and requested outputs
- ConPyro stand attributes and woody-debris mappings
- FOFEM canopy fuels, woody classes, region, season, moisture regime, and soil heating
- Fire-model switches, worker count, model selections, weather overrides, outputs, and emissions backend

Treat configuration schema as part of the scientific model. Change one setting at a time and retain the configuration used to create analysis outputs.

#### Tree presence

Set the Trees parent flags `tree_large_present`, `tree_small_present` and `sapling_present` to `N` for confirmed absence. FuelAnalyst skips records for those classes and reports any conflict. All three `N` flags produce zero density, basal-area and biomass sums; height/CBH summaries remain missing. Blank or missing flags preserve legacy handling. See [Tree presence flags](docs/TECHNICAL_REFERENCE.md#227-tree-presence-flags) for missing-repeat and mixed-protocol behavior.

#### Tree sampling thresholds

`tree_sampling_params` controls which plot radius supplies the expansion factor. It is independent of `stand_summary_params` DBH output classes. All default dictionary definitions live in `components/_default_configs.py`. The public default remains available as `default_tree_sampling_dict` in `fuel_analyst.pipeline`.

```python
from copy import deepcopy
from fuel_analyst.pipeline import default_tree_sampling_dict, fuel_analyst

tree_sampling = deepcopy(default_tree_sampling_dict)
tree_sampling['protocol_column'] = 'sampling_protocol'
tree_sampling['protocol_overrides'] = {
    'CWC': {},  # Register the label and inherit the default 5 / 12.5 cm cutoffs.
    'NFI': {'large_tree_min': 9.0},
}
fuel_analyst(
    in_dir='data/Survey123_Data', out_dir='results',
    surface_fire_intensity_model='Thomas', tree_sampling_params=tree_sampling,
)
```

By default, `dbh_thresholds_cm` is `{'small_tree_min': 5.0, 'large_tree_min': 12.5}`, `protocol_column` is `None`, and `protocol_overrides` is empty. For one protocol, set the base thresholds and leave protocol selection disabled. With overrides enabled, the named column must be present in the Trees parent table (`3_Trees/survey_0`). The Trees form now supplies hidden `sampling_protocol` metadata defaulting to `CWC`; older exports may need this column added, and imported non-CWC records need their actual protocol label. Every label used by an eligible plot must be explicitly registered, including the base label as `{}`. Labels are case-sensitive and are not trimmed: `NFI ` and `nfi` do not match a registered `NFI` label. Unknown labels never silently inherit the base.

Measured trees below the small cutoff use `sapling_plot_radius`; those at or above it but below the large cutoff use `smtree_plot_radius`; those at or above the large cutoff use `lgtree_plot_radius`. **Records from `sapling_1` always use the sapling radius**, because that is where their counts were collected, regardless of measured or imputed DBH. This corrects prior results when sapling DBH crossed a cutoff and radii differed.

Factors are still calculated from radii. For an NFI design, supply 11.28 m for large trees and 3.99 m for both smaller radius fields; changing cutoffs does not change radii or impose height-inclusion rules. The pipeline rounds measured DBH to 0.1 cm before comparison. Threshold precision is retained, so 9.05 has an effective cutoff of 9.1 cm on that grid.

The configured protocol column is preserved as literal text during input reading and format normalization. Labels such as `001`, `NA`, `NULL` and `NaN` retain their spelling; case and whitespace are not changed. This applies only to the configured column: other fields retain their normal numeric and missing-value inference. Empty cells and genuine missing values still fail protocol validation for eligible plots. A value already stored as a numeric cell cannot recover leading zeros that are no longer in the source.

Malformed dictionaries stop the run and write an error report. A missing column or invalid protocol label is a per-plot data error: affected tree-derived results remain missing, the Trees error names the plot, and other plots continue. Unused, species-excluded and ambiguous parents do not require labels. Model exporters omit Trees-ticked plots with unresolved tree status instead of substituting zero canopy fuel. Trees-unticked plots use substrate only; all-N absence remains eligible even with sampling/protocol exclusions. See [Tree sampling configuration](docs/TECHNICAL_REFERENCE.md#226-tree-sampling-configuration) for validation details.

#### Woody debris, ConPyro, and FOFEM consumption settings

Besides the stand summary dictionary, three dictionaries have fixed top-level keys: `fuel_analyst()` needs every key
(except `sros_model` and `fofem_processing_units`, which fall back to their defaults), so change a deep copy of the default instead of passing a partial dictionary. The tables list each key and its default.
Every setting, option, and effect is in the [technical reference](docs/TECHNICAL_REFERENCE.md#2-configuration-dictionaries).

**Woody debris** (`woody_debris_params`, [Section 2.3](docs/TECHNICAL_REFERENCE.md#23-woody-debris-dictionary))

| Key | Default | Controls |
| --- | --- | --- |
| `protocol_transect_params` | `size_classes` `[0.5, 7, 30, inf]` cm, `transect_lengths` `[4, 10, 20, 30]` m | Transect length assigned to each individually measured piece by its diameter |
| `woody_debris_classes` | Three protocols, `canadian`, `us`, and `modified`, each with `process_classes: True` | Per protocol: `class_extension`, `diameter_cutoffs` (Canadian `[0.5, 1, 3, 5, 7]` cm, US `[0.635, 2.54, 7.62]` cm, modified `[0.5, 1, 2, 3, 4, 5, 6, 7]` cm), `transect_lengths`, and `output_request` (the output classes written as `woody_kgpm2_*` columns) |
| `measure_vs_tally_qmd_comparison` | `True` | Writes a second set of `compare_woody_` columns that use measured piece diameters instead of tallied counts; `False` omits them |

**ConPyro** (`conpyro_params`, [Section 2.4](docs/TECHNICAL_REFERENCE.md#24-conpyro-dictionary)); used only when `gen_conpyro_df=True`

| Key | Default | Controls |
| --- | --- | --- |
| `stand_attributes` | 11 entries with fixed ConPyro column names (canopy fuel load, bulk density, dead branch fuel load, heights, canopy base height, and fuel strata gap, by overstory and midstory) | The source attribute, summary, and metric of each ConPyro stand column. The height, canopy base height, and fuel strata gap entries accept one metric (`min`, `max`, `mean` for the per-stem mean, `mean_bawtd` for the basal-area-weighted mean, or `mean_blend` for the average of those two means; default `mean` for `conpyro_cbh_ovrstry` and `conpyro_cbh_midstry`, `mean_blend` for `conpyro_fsg`, and `mean_bawtd` for the three height entries), and the two canopy bulk density entries accept `mean` or `mean_bawtd` (default `mean_bawtd`; not `mean_blend`). `conpyro_fsg` reads `cbh` of live conifers unless `att_source` is `fsg`. To keep the 0.5.x basal-area-weighted canopy base height and fuel strata gap, set the `metrics` of those three entries to `['mean_bawtd']`; a copied 0.5.x dictionary with `['mean']` now selects the per-stem mean, so use `['mean_bawtd']` there too |
| `vegetative_fuel_loads` | `herbaceous`: grass and herb/forb, `grass`: grass, `shrub`: shrubs | Which plant fuel fields are summed into each load. An empty list sets the load to 0. The herbaceous load, plus the shrub load on shrub-substrate plots, is passed to ConPyro as its grass fuel load; the grass load is written to `conpyro_df.csv` only |
| `sros_model` | `forest: 13`, `grass_herbs: 31`, `shrubs: 31` | Surface model by observed live-tree presence and dominant substrate; shrubs use the O1b proxy. Flammable treeless BY uses fixed model 1 outside this mapping |
| `canopy_cover_attribute` | `"cc"` | Canopy cover estimate passed to ConPyro: `"cc"` (total), `"cc_cnfr"` (conifer), or `"cc_brdlf"` (broadleaf); it also sets the stand density class |
| `woody_debris_classes` | One `conpyro` protocol with a single `lt7cm` output | Woody fuel load of pieces up to 7 cm. Fixed: the ConPyro input reads `woody_kgpm2_conpyro_lt7cm_7` |

**FOFEM consumption** (`fofem_consume_params`, [Section 2.5](docs/TECHNICAL_REFERENCE.md#25-fofem-consumption-dictionary)); used only when `gen_fofem_consume_df=True`

| Key | Default | Controls |
| --- | --- | --- |
| `canopy_fuels` | Foliage and branches (fixed) | Crown foliage load from live conifers and branch load from all conifers and dead broadleaves (CNBE biomass) |
| `woody_debris_classes` | US protocol `fofem`, sound and rotten fractions (fixed) | Woody fuel fields `wfl1Hour` to `wfl20plusR`. Do not change the names: the consumption file reads them |
| `region` | `"InteriorWest"` | FOFEM region, written to the file unchanged (`"InteriorWest"`, `"PacificWest"`, `"NorthEast"`, or `"SouthEast"`) |
| `season` | `"Summer"` | FOFEM season, written unchanged (`"Spring"`, `"Summer"`, `"Fall"`, or `"Winter"`) |
| `moisture_regime` | `"Very Dry"` | Duff, 10-hour, 1000-hour, and soil moisture contents: `"Wet"`, `"Moderate"`, `"Dry"`, or `"Very Dry"`. Any other value becomes `"Very Dry"` without a warning |
| `soil_heating` | `use_soil_heating: False` | Whether `SoilFamily` is read from the plot table (`True`, which needs a `SoilFamily` column in the input) or set to `"NA"` |
| `fofem_processing_units` | `"SI"` | Unit system of the consumption file: `"SI"` or `"Imperial"`. It must match `emissions_units` of `run_conpyro()` |

#### Stand mean weighting

Heights, crown base heights, dead crown base heights, fuel strata gaps, crown depths, flame lengths, and fireline intensities are averaged over the trees of a plot with a tree weight, not as a simple average of tree records. The `metrics` list of a stand summary entry selects the weighting:

| Metric | Tree weight | Meaning | Output name ends in |
| --- | --- | --- | --- |
| `mean` | Trees per hectare (`tree_dens_ha`) | Standard (per-stem) mean: every stem counts once, so a record that represents several stems, such as a sapling record, counts for each of them | `_mean` |
| `mean_bawtd` | Basal area per hectare (`tree_ba_ha`) | Basal-area-weighted mean: larger trees count in proportion to their basal area | `_mean_bawtd` |
| `mean_blend` | Both of the above | Arithmetic average of the two means of the same trees, (`mean` + `mean_bawtd`) / 2; missing when either mean is missing | `_mean_blend` |
| `min`, `max` | None | Smallest and largest raw tree value | `_min`, `_max` |

`min` and `max` are raw tree values, not weighted: they cover every tree of the subset that has a value, except records with a stem count of zero, which are left out of the extremes. A tree whose density could not be calculated (for example a missing plot radius) is a measured tree and stays in `min` and `max`, while it carries no weight in either mean.

Both weighted means are taken over the trees that have a value for the attribute, so a tree without a value (for example, a dead tree with no crown base height) does not dilute the mean, and a plot where no tree has a value gets a missing mean, not 0. Any of the three means can be requested for any of the weighted attributes (`ht`, `cbh`, `dcbh`, `fsg`, `crwn_dpth`, `flame_length`, and `fire_intensity`), and one entry can request several. `mean_blend` is calculated from the same two per-plot means, so it follows the same missing-data rules (trees without a value, retained dead stems whose contribution is unknown, plots left out of the tree calculations, and empty groups) and is missing wherever either mean is missing. For a tree with a valid diameter, basal area per hectare is density times pi (DBH / 200)^2, so both weights select the same trees; only their relative influence differs (for a 20 cm tree at 25 trees/ha and a 10 cm tree at 100 trees/ha, heights of 20 m and 10 m give a standard mean of 12 m, a basal-area-weighted mean of 15 m, and a blend of 13.5 m).

Canopy bulk density (`cbd`) is the summed canopy fuel load of the subset divided by the mean crown depth of its trees that have a crown depth. Its `metrics` choose the crown-depth weighting: `mean` for the per-stem mean crown depth and `mean_bawtd` for the basal-area-weighted one (`mean_blend` is not available for `cbd`). The stand value is not built from the stand height and crown base height means.

The stand summary defaults keep basal-area-weighted values as the principal result; the ConPyro canopy base height inputs default to the standard mean and the fuel strata gap input to the blend:

| Attribute | Default `metrics` |
| --- | --- |
| `ht` | `max`, `mean_bawtd` |
| `cbh`, `dcbh`, `fsg` | `min`, `max`, `mean_bawtd`, `mean` |
| `flame_length`, `fire_intensity` | `min`, `max`, `mean_bawtd` |
| `cbd` | `mean_bawtd`, `mean` |
| The three ConPyro height entries and the two ConPyro `cbd` entries | `mean_bawtd` (one metric each), so `ht_ovrstry_live`, `ht_midstry_live`, `ht_midstry_dead`, `cbd_ovrstry`, and `cbd_midstry` of `conpyro_df.csv` are unchanged |
| `conpyro_cbh_ovrstry` and `conpyro_cbh_midstry` | `mean` (one metric each), so `cbh_ovrstry` of `conpyro_df.csv` changes from 0.5.x (`cbh_midstry` holds no trees by default); set these entries' `metrics` to `['mean_bawtd']` to keep the 0.5.x values |
| `conpyro_fsg` | `mean_blend` (one metric), so `fsg` of `conpyro_df.csv` changes from 0.5.x and differs from `cbh_ovrstry`; set its `metrics` to `['mean_bawtd']` to keep the 0.5.x value |

The stand summary requests no `mean_blend`, so its default output columns are the same with or without it; add it to an entry's `metrics` to write `_mean_blend` columns (for example `stand_cbh_m_live_conifer_mean_blend`). The ConPyro canopy base height and fuel strata gap entries (default `mean` and `mean_blend`) write fixed-name columns that do not carry the metric, so the default column names are unchanged; only their values differ.

Output names add the metric: `stand_cbh_m_live_conifer_mean` (per-stem) and `stand_cbh_m_live_conifer_mean_bawtd`, or `stand_cbd_kgpm3_live_conifer_mean` and `stand_cbd_kgpm3_live_conifer_mean_bawtd`. A `_mean_bawtd` suffix filter selects all 110 basal-area-based outputs of the default run, and a `_mean` suffix filter selects the 81 per-stem fields (the 72 `cbh`, `dcbh`, and `fsg` columns and the 9 canopy bulk density ratios).

To average crown depth, add an entry with `att_source` set to `crwn_dpth`:

```python
from copy import deepcopy

from fuel_analyst.pipeline import default_stand_summary_dict, fuel_analyst

stand_config = deepcopy(default_stand_summary_dict)
stand_config['crown_depth'] = {
    'att_source': 'crwn_dpth',
    'override_field_name': False,
    'summary': ['live', 'conifer'],
    'summary_permutation': 'combined',
    'metrics': ['mean', 'mean_bawtd'],
    'units': 'm',
    'classes': {},
}
# Writes stand_crown_depth_m_live_conifer_mean and stand_crown_depth_m_live_conifer_mean_bawtd
fuel_analyst(in_dir='path/to/Survey123_Data', out_dir='path/to/results', stand_summary_params=stand_config)
```

To retain 0.5.x basal-area weighting, request `mean_bawtd` wherever the old configuration requested `mean`, and read the `_mean_bawtd` columns where the old script read `_mean` (or an unsuffixed `stand_cbd_kgpm3_*` column). The [release notes](docs/RELEASE_NOTES.md#migration-table-for-stand-means) list every renamed, reused, removed, and new column. The equations are in the [technical reference](docs/TECHNICAL_REFERENCE.md#3310-tree-weighting-and-stand-level-summaries).

#### Valid `att_source` values

Each stand-summary entry reads one per-tree column from the master tree table.
`att_source` names that attribute; if it is omitted, the entry's dictionary key is
used. The output column name is built from the dictionary key, not from
`att_source`, so two entries may summarize the same attribute under different
names. `_calc_stand_attributes()` in
[`trees.py`](src/fuel_analyst/components/trees.py) adds a suffix by attribute group:

| `att_source` | Tree column read | Notes |
| --- | --- | --- |
| `dens`, `ba` | `tree_dens_ha`, `tree_ba_ha` | Per-hectare density and basal area. |
| `cfl`, `foliage`, `branches`, `wood`, `bark` | `tree_<att>_cnbe_ha` | Crown fuel loads per hectare from the CNBE biomass equations. |
| `ht`, `cbh`, `dcbh`, `fsg`, `crwn_dpth`, `flame_length`, `fire_intensity` | `tree_<att>` for `min`, `max`, and `mean` (times `tree_dens_ha`, formed while averaging and not stored); `tree_<att>_wtd` (`tree_<att>` times `tree_ba_ha`) for `mean_bawtd` and `sum`; both for `mean_blend` | Weighted attributes. `mean` is the standard (per-stem) mean, `mean_bawtd` the basal-area-weighted mean, and `mean_blend` the average of the two, each taken over the trees that have a value (a plot where no tree has a value gets a missing mean, not 0). `sum` is the sum of value times basal area per hectare. `flame_length` and `fire_intensity` are calculated only for burned plots (`treatment_type` is `burned`): unburned plots are missing, and a valid tree of a burned plot with no bark char height is recorded as 0. |
| `cbd` | `tree_cfl_cnbe_ha` and `tree_crwn_dpth` | Special case: the summed canopy fuel load divided by the mean crown depth of the trees that have a crown depth. `metrics` accepts `mean` (per-stem crown depth), `mean_bawtd` (basal-area-weighted crown depth), or both, and the output name ends in the metric. |
| `foliage_fofem`, `branches_fofem` | `tree_<att>` | Used by `default_fofem_consume_dict`; these entries omit `att_source`, so the key is used. |

For `dens`, `ba`, `cfl`, `foliage`, `branches`, `wood`, `bark`, `foliage_fofem`, and
`branches_fofem`, `metrics` is fixed to `['sum']`. If a
dictionary requests different metrics, FuelAnalyst replaces them with the fixed value and records a
warning (`fixed_metrics_overridden`) in `fuelanalyst_errors.csv`. This also applies to the ConPyro and FOFEM entries, which
are configured through `conpyro_params` and `fofem_consume_params`: a same-named key in
`stand_summary_params` is replaced when those entries are merged in. The weighted
attributes (`ht`, `cbh`, `dcbh`, `fsg`, `crwn_dpth`, `flame_length`, `fire_intensity`) accept `min`, `max`,
`mean` (per-stem), `mean_bawtd` (basal-area-weighted), and `mean_blend` (their average), alone or together. The six ConPyro height,
canopy base height, and fuel strata gap
(`conpyro_ht_*`, `conpyro_cbh_*`, `conpyro_fsg`) entries each produce a single column, so
they accept exactly one of `min`, `max`, `mean`, `mean_bawtd`, or `mean_blend`; no metric, several different metrics, or
an unknown metric is replaced with `['mean_bawtd']` (also for the canopy base height entries, whose default is `['mean']`, and `conpyro_fsg`, whose default is `['mean_blend']`) and a warning (`single_metric_overridden`) is recorded.
The two ConPyro `cbd` entries (`conpyro_cbd_ovrstry`, `conpyro_cbd_midstry`) likewise accept exactly one of
`mean` or `mean_bawtd` (a `mean_blend` request falls back to `['mean_bawtd']` with the same warning). Ordinary `cbd` entries accept `mean`, `mean_bawtd`, or both, and not `mean_blend`; an empty, `None`, or omitted
`metrics` (the 0.5.x convention, in which `cbd` ignored `metrics`) is read as `['mean_bawtd']` without a warning, and a
nonempty request with no valid metric, such as `['sum']` or `['mean_blend']`, is also replaced with `['mean_bawtd']` and a
`fixed_metrics_overridden` warning (a request that mixes valid and invalid metrics keeps the valid ones, with the same warning). A metric listed more
than once counts once, so `['max', 'max']` is read as `['max']` without a warning. By default,
`conpyro_fsg` is filled with the crown base height of live conifers (`att_source: 'cbh'`,
`summary: ['live', 'conifer']`), the same trees as `conpyro_cbh_ovrstry`, averaged with `mean_blend` where
`conpyro_cbh_ovrstry` takes the standard `mean`, so the two values differ; set `att_source` to
`'fsg'` to use the tree-level fuel strata gap instead.

Any other value must match an existing `tree_<value>` column in the master tree
table. Otherwise pandas raises a `KeyError` when the trees are grouped. For such a custom source,
`sum`, `min`, and `max` are available. The means are defined only for the weighted attributes
(`mean` and `mean_bawtd` also for `cbd`), so a request for `mean`, `mean_bawtd`, or `mean_blend` on another source (for example `att_source`
`'dbh'`) is skipped with one `unsupported_stand_metric` warning and the entry's other metrics are kept
(`['max', 'mean']` gives `max` only). In 0.5.x, `mean` on such a source returned the sum, so an entry that
relied on it loses that column. A fixed-name entry (`override_field_name` true) that needs a mean its source
cannot supply stops the run with a `model_field_metric_unsupported` error. Which
trees contribute to each value is set by `summary` and `summary_permutation`,
described next.

#### Stand summary permutations

In the `default_stand_summary_dict`, the `summary` list chooses tree groups. `summary_permutation` controls which
groups become separate output summaries (`'all'`, `'exact'`, or `'combined'`; any other value stops the run with a configuration error). A joined name such as `live_conifer`
means **live AND conifer**. In `'combined'` mode, both statuses together mean
any status, and both tree types together mean any type. These settings are used by
[`_calc_stand_attributes()`](src/fuel_analyst/components/trees.py) and the
default dictionaries in [`components/_default_configs.py`](src/fuel_analyst/components/_default_configs.py).

As an example of how the permutation types work, consider a plot with four trees:

| Tree | Status | Type |
| --- | --- | --- |
| 1 | Live | Conifer |
| 2 | Live | Broadleaf |
| 3 | Dead | Conifer |
| 4 | Dead | Broadleaf |

Tree IDs 1–4 let the examples show which records each summary selects.
`'all'` creates every valid individual group and cross-group pair, `'exact'`
creates one output per input item, and `'combined'` simplifies complete
status or type pairs before joining the remaining filters with AND. The table
covers all 15 nonempty subsets of the four non-`total` groups. Names in the
output columns are the summary suffixes;
the full output name also contains the attribute and metric, such as
`stand_dens_tpha_live_conifer_sum`.

| `summary`<br>input list | `'all'`<br>outputs → matching trees | `'exact'`<br>outputs → matching trees | `'combined'`<br>output → matching trees |
| --- | --- | --- | --- |
| `live` | `live` → 1, 2 | `live` → 1, 2 | `live` → 1, 2 |
| `dead` | `dead` → 3, 4 | `dead` → 3, 4 | `dead` → 3, 4 |
| `conifer` | `conifer` → 1, 3 | `conifer` → 1, 3 | `conifer` → 1, 3 |
| `broadleaf` | `broadleaf` → 2, 4 | `broadleaf` → 2, 4 | `broadleaf` → 2, 4 |
| `live, dead` | `live` → 1, 2; `dead` → 3, 4 | `live` → 1, 2; `dead` → 3, 4 | `total` → 1, 2, 3, 4 |
| `live, conifer` | `live` → 1, 2; `conifer` → 1, 3; `live_conifer` → 1 | `live` → 1, 2; `conifer` → 1, 3 | `live_conifer` → 1 |
| `live, broadleaf` | `live` → 1, 2; `broadleaf` → 2, 4; `live_broadleaf` → 2 | `live` → 1, 2; `broadleaf` → 2, 4 | `live_broadleaf` → 2 |
| `dead, conifer` | `dead` → 3, 4; `conifer` → 1, 3; `dead_conifer` → 3 | `dead` → 3, 4; `conifer` → 1, 3 | `dead_conifer` → 3 |
| `dead, broadleaf` | `dead` → 3, 4; `broadleaf` → 2, 4; `dead_broadleaf` → 4 | `dead` → 3, 4; `broadleaf` → 2, 4 | `dead_broadleaf` → 4 |
| `conifer, broadleaf` | `conifer` → 1, 3; `broadleaf` → 2, 4 | `conifer` → 1, 3; `broadleaf` → 2, 4 | `total` → 1, 2, 3, 4 |
| `live, dead, conifer` | `live` → 1, 2; `dead` → 3, 4; `conifer` → 1, 3; `live_conifer` → 1; `dead_conifer` → 3 | `live` → 1, 2; `dead` → 3, 4; `conifer` → 1, 3 | `conifer` → 1, 3 |
| `live, dead, broadleaf` | `live` → 1, 2; `dead` → 3, 4; `broadleaf` → 2, 4; `live_broadleaf` → 2; `dead_broadleaf` → 4 | `live` → 1, 2; `dead` → 3, 4; `broadleaf` → 2, 4 | `broadleaf` → 2, 4 |
| `live, conifer, broadleaf` | `live` → 1, 2; `conifer` → 1, 3; `broadleaf` → 2, 4; `live_conifer` → 1; `live_broadleaf` → 2 | `live` → 1, 2; `conifer` → 1, 3; `broadleaf` → 2, 4 | `live` → 1, 2 |
| `dead, conifer, broadleaf` | `dead` → 3, 4; `conifer` → 1, 3; `broadleaf` → 2, 4; `dead_conifer` → 3; `dead_broadleaf` → 4 | `dead` → 3, 4; `conifer` → 1, 3; `broadleaf` → 2, 4 | `dead` → 3, 4 |
| `live, dead, conifer, broadleaf` | `live` → 1, 2; `dead` → 3, 4; `conifer` → 1, 3; `broadleaf` → 2, 4; `live_conifer` → 1; `live_broadleaf` → 2; `dead_conifer` → 3; `dead_broadleaf` → 4 | `live` → 1, 2; `dead` → 3, 4; `conifer` → 1, 3; `broadleaf` → 2, 4 | `total` → 1, 2, 3, 4 |

The table assumes the listed input order. Where two filters remain, the
output suffix follows that order; for example, `['conifer', 'live']` produces
`conifer_live` in `'combined'` mode. Several ConPyro defaults use
`['live', 'conifer']` with `'combined'` to summarize live conifers in one
output column.

##### Adding `total`

`total` alone produces `total` → 1, 2, 3, 4 in both `'all'` and `'exact'`.
Its full output name omits `_total` (for example, `stand_dens_tpha_sum`).
Adding `total` to any table row adds `total` → 1, 2, 3, 4 in `'all'` and
`'exact'`.
In contrast, `'combined'` removes `total` before joining the remaining groups,
so adding it to any table row leaves that row's combined result unchanged.
If `total` is the *only* item in a `'combined'` list, FuelAnalyst records a
Trees configuration error in `fuelanalyst_errors.csv` and raises `ValueError`.
If you wish to include a summary for `total`, use `'all'` or `'exact'` instead
of `'combined'`.

The default tree-density input is
`['total', 'live', 'dead', 'conifer', 'broadleaf']`. With `'all'`, it produces
the eight valid outputs shown by the last row plus `total`. With `'exact'`,
it produces those five individual groups. With `'combined'`, `total` is
removed and the four remaining groups simplify to `total` → 1, 2, 3, 4.

##### Complete status and type groups

`'combined'` treats `live` plus `dead` as all statuses, and `conifer` plus
`broadleaf` as all tree types. Supplying
`['live', 'conifer', 'dead', 'conifer']` creates
`conifer` → 1, 3, and supplying
`['live', 'broadleaf', 'dead', 'broadleaf']` creates
`broadleaf` → 2, 4. Supplying all four groups creates `total` → 1, 2, 3, 4.
The repeated type names in these examples are removed during simplification.
`['total']` remains invalid for `'combined'` by itself; specify at least one
status or type group to obtain a combined summary.

### Important behavior and limitations

A completed run can include plot-level input warnings, fallbacks, and plots that are left out of a calculation
(their results are empty, not zero). Inspect `fuelanalyst_errors.csv` and the other error reports before
interpreting its outputs. External fire models have their own assumptions, validation scope,
and licenses; consult their documentation when interpreting model results.

See [runtime contracts and gotchas](docs/CODEBASE.md#runtime-contracts-and-gotchas)
for the input, form selection, and downstream model details behind these limits.

## How to maintain/contribute to FuelAnalyst

### Testing

Install test dependencies and run all FuelAnalyst tests:

```shell
python -m pip install -e ".[test,photoload,fofem]"
python -m pytest -vv
```

Or, in the locked uv environment described under Installation:

```shell
uv sync --locked --extra test --extra photoload --extra fofem --group dev
uv run --no-sync pytest -vv
```

Run a specific tier:

```shell
python -m pytest tests/unit -vv
python -m pytest tests/integration -vv
python -m pytest tests/regression -vv
```

Skip tests marked as slow:

```shell
python -m pytest -m "not slow" -vv
```

The suite is organized into:

- Unit tests for FuelAnalyst calculations and transformations
- Integration tests for interactions among FuelAnalyst components
- Regression tests for confirmed defects and compatibility behavior

The GitHub Actions test workflow is configured for version-tag and manual runs; pull requests run only the "No AI attribution" check. Run the full suite locally before each PR merge. See [tests/README.md](tests/README.md) for fixture and generated-result conventions.

### Contributing

See [Contribution procedures](docs/CONTRIBUTION_PROCEDURES.md) for the
repository's commit, pull-request, and test rules.

Every pull request targets `pre_release`, the integration branch for the next
release. `master` holds released code only: the repository owner promotes
`pre_release` into `master` through a PR, chooses the version at that moment, and
tags it. An urgent fix to released code uses a `hotfix/` branch from `master` and
is merged back into `pre_release`.

Before submitting a change:

1. Create a focused branch.
2. Install the test extra.
3. Add or update tests for FuelAnalyst-owned behavior.
4. Run `python -m pytest -vv`.
5. Keep generated analysis files out of the commit.
6. Describe scientific assumptions, unit changes, schema changes, and regression risks in the pull request.

Generated CSV results are ignored by Git. Put stable test fixtures
under `tests/test_data`.

Avoid writing tests that merely retest ConPyro, pyFOFEM, flame-components, pandas, GeoPandas, or other dependencies. Fake optional dependencies when the goal is to verify FuelAnalyst wrapper behavior.

#### Updating the species tables

Species-specific values live in two tables in `src/fuel_analyst/supporting_data/`, keyed on the species codes recorded
in the field (codes are case-sensitive):

- `plant_photoload.csv` assigns each recorded plant species to a PhotoLoad biomass equation (`pl_code`) and to a
  functional group (the group at the start of `label`).
- `tree_parameters.csv` holds each tree species' type (`TreeType`, the only record of whether a species is a
  conifer) and its height-diameter, biomass, FOFEM, ConPyro stand type, and specific gravity values.

A code that is missing from a table does not stop a run. `fuel_analyst()` reports it for each affected plot in
`fuelanalyst_errors.csv`: a missing plant species adds no biomass (an `OTHER` species with a functional group is estimated from the group
average instead), and a species-excluded plot is left out of the tree calculations and, when Trees is ticked,
the model inputs. With Trees unticked, model preparation uses the substrate. Protocol errors can separately invalidate
tree calculations; other model-eligibility failures preserve available master stand summaries. To add a species:

1. Add one row to the table, with every value the code reads. Take the coefficients, or the PhotoLoad series, from a
   published source or from the closest listed species in growth form.
2. Add the species to the Survey123 forms. Copy `plant_photoload.csv` unchanged to the media folder of the Plants and
   Regen form. For a tree species, add it to the `list_tree_species` choices of every form that uses it and to
   `Tree_Types.csv` in the Trees form. Update the manual-entry forms, then republish the forms.
3. Pass the full test suite (add a test for a new tree species), and state the species, the source of each
   coefficient or series, and the reason in the pull request.

[Updating plant_photoload.csv and tree_parameters.csv](docs/CONTRIBUTION_PROCEDURES.md#updating-plant_photoloadcsv-and-tree_parameterscsv)
lists the columns to fill and the checks for each table. It also covers changes to existing values, which need a line
in `docs/RELEASE_NOTES.md`.

## How to cite FuelAnalyst

If you use FuelAnalyst in research, reports, or products, please cite it and state the version you used. GitHub's
"Cite this repository" button reads the metadata in [CITATION.cff](CITATION.cff). Each release is archived on Zenodo
with its own DOI (the concept DOI [10.5281/zenodo.24413988](https://doi.org/10.5281/zenodo.24413988) always resolves
to the latest version). Please also keep the copyright and license notices when you redistribute FuelAnalyst or a
modified version, and consider contributing improvements back through a pull request (see
[Contributing](#contributing)).

## License

FuelAnalyst's own code is available under the [Apache License 2.0](LICENSE.txt). The distribution
includes [ConPyro under MIT](licenses/MIT.txt) and
[BCWFT2018 under Apache 2.0](licenses/BCWFT2018-NOTICE.txt). The MIT notice also records the terms for
FuelAnalyst material previously distributed under MIT.

FuelAnalyst™ is an unregistered trademark. The license covers the code and does not grant rights to use the name,
except to describe where the software comes from.
