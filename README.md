# PALS Facility Configuration

This repository contains the code for the PALS Facility Configuration, which provides access to schemas and ontologies for the NARAD project.
The services are built using LinkML and are designed to facilitate the integration and use of accelerator operations data across various applications.

## Prerequisites
Install [uv](https://docs.astral.sh/uv/), which manages the Python version,
virtual environment, and Python dependencies for this project:

```console
pipx install uv
```

See the [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)
for alternatives to `pipx`. For detailed best practices for Python environments
with uv, see the [Berkeley BOP guide](https://berkeleybop.org/best_practice/python_environments).

Install [Just](https://github.com/casey/just), which provides the repository's
build and generation commands:

```console
uv tool install rust-just
```

The project requires Python 3.10 or later. `uv` can provision a compatible
Python version when needed.

## Environment Setup

Run from the NARAD-DataServices repository root:

```console
uv sync
```

The project installs [PALSParserPy](https://github.com/pals-project/PALSParserPy)
from PyPI (version 0.0.2 or later). Published wheels bundle the native parser
and its dependencies, so supported platforms need no separate PALSParserCpp
checkout, CMake, or C++ build. `uv.lock` records the resolved package version.

Upstream wheels support Python 3.10+ on Linux x86-64 (glibc 2.28+), macOS
Intel/Apple silicon (11+), and Windows x86-64. Other platforms may build from
the source distribution, which requires CMake and a C++17 compiler (GCC 9+).
See the [upstream installation instructions](https://github.com/pals-project/PALSParserPy#installation).

If upgrading from the previous local checkout setup, run `uv sync` to replace
the editable installation with the locked PyPI package. Remove any old
`PALS_PARSER_CPP_DIR` or `PALS_PARSER_CPP_LIB` exports from your shell setup to
use the bundled native library instead of an external override.

Verify the complete environment with:

```console
uv run python -c "import palsparserpy; print(palsparserpy.__file__)"
uv run pytest
```

## PALS-to-NARAD Workflow

Generated instance IDs are bare local identifiers, such as `QV1`,
`QV1/MagneticMultipoleP`, and `bta-qv1-ps:setpointS`. Relations reference these
IDs exactly, matching the JLab examples. RDF export adds absolute identifiers
through `src/resolve_instance_ids.py`. Regenerate older skeletons before running
the enrichment workflow to replace the former `inst:` convention.

Translator code and facility enrichment rules are kept in `src/translators/`.
PALS inputs are tracked in `examples/pals_inputs/`, while final NARAD instances
remain directly under `examples/`.
Reproducible skeletons are written to the ignored
`.local/translation/skeletons/` workspace.

The generated Python data model is also not tracked. Before running the
translators, generate it locally from `src/narad/schema/narad.yaml` with:

```console
just gen-python
```

This creates `src/narad/datamodel/narad_pydantic.py`, which the translators use
for NARAD model construction and validation. The generated `datamodel/`
directory is ignored and should be regenerated whenever the schema changes.

[![PALS-to-NARAD workflow: translate a PALS lattice into a NARAD skeleton, optionally add Twiss data, and enrich it into a final NARAD instance](pals_narad_workflow.png)](pals_narad_workflow.png)

*PALS-to-NARAD translation and validation workflow. Click the diagram to view
it at full resolution.*

Skeletons are intermediate facility payloads and intentionally do not carry
instance versions, creation dates, or change logs. The facility enricher owns
that lifecycle metadata and creates the tracked final instance at version
`0.0.0` with a facility-specific initial change-log entry.

### BtA example

Generate the PALSParserPy-based NARAD skeleton, add the available Twiss data,
and create the enriched BtA instance with:

```console
uv run python src/translators/palsparserpy_to_narad.py \
  -input examples/pals_inputs/bta.pals.yaml
uv run python src/translators/update_twiss.py \
  --twiss src/translators/resources/bta_twiss.dat \
  --input .local/translation/skeletons/bta_narad_skeleton_palsparserpy.yaml
uv run python src/translators/enrichers/bta.py
```

### Toy ring example

Generate the hypothetical EIC toy ring instance with fictional EPICS PVs using:

```console
uv run python src/translators/palsparserpy_to_narad.py \
  -input examples/pals_inputs/toy_ring.pals.yaml
uv run python src/translators/enrichers/toy_ring.py
```

This reads `.local/translation/skeletons/toy_ring_narad_skeleton_palsparserpy.yaml`
and writes `examples/toy_ring_narad_instance.yaml`. Naming rules and signal semantics
are configured at the top of the script. Each corrector gets H and V supply
status, current setpoint, current readback, and minimum/maximum allowed setpoint
signals (`Current-SP.DRVL` / `Current-SP.DRVH`, current in A); each BPM
gets X and Y position readbacks in mm. Use `--input` and `--output` to override
the default paths.

### Twiss-table importer

`src/translators/update_twiss.py` also works with Booster and other NARAD YAML files:

```console
uv run python src/translators/update_twiss.py \
  --twiss src/translators/resources/booster_twiss.dat \
  --input .local/translation/skeletons/booster_narad_skeleton_palsparserpy.yaml \
  --output /tmp/booster_with_twiss.yaml
```

Both `--input` and `--twiss` are required. Omit `--output` to update the input
in place. The importer reads column names from a header containing `name` and
`s`, supports reordered or additional columns and Fortran `D` exponents, and
stops before `Lord Elements:`. It updates only matching YAML components (names
are case insensitive; repeated names match in occurrence order). Unmatched
components and table rows are left alone. Supported Twiss fields present in
the table overwrite those fields in YAML; existing extra fields, group IDs,
and values marked `---` in the table are preserved. Positions are updated only
for component kinds supporting `LongitudinalPlacementP`. The result is validated
against the NARAD model before writing.

## Known PALS-to-NARAD Gaps

The PALSParserPy translator currently produces a flattened, control-neutral
NARAD skeleton. PALSParserPy resolves expressions and expands the selected
lattice before NARAD mapping, but not every source concept has a corresponding
NARAD representation yet.

| PALS feature | Current behavior | Remaining gap |
| --- | --- | --- |
| Multiple branches | PALSParserPy expands all branches, including branches created by forks. | The translator currently requires exactly one branch per lattice. NARAD occurrence identity and relations across multiple beamlines still need to be defined. |
| Forks | PALSParserPy resolves fork destinations and creates the resulting branches. | NARAD has a `Fork` function value and `HasConnectingBranch` relation, but no concrete `Fork` component or `ForkP` parameter group. Fork elements and their connectivity are therefore not translated. |
| Multipass beamlines | The translator preserves the beamline-level `multipass` flag and emits a warning. | NARAD does not yet distinguish a shared physical component from its separate pass occurrences or relate those occurrences across passes. |
| Constants and variables | PALSParserPy evaluates them, and translated component parameters contain the resulting numeric values. | Named constants, variables, original expressions, and evaluation provenance are not retained in NARAD. |
| Controllers | PALSParserPy evaluates controller expressions before translation, so the controlled parameter values are present in the generated components. | Controller entities, knob variables, expressions, control types, and parameter-level dependencies are not represented. The existing NARAD `Controls` relation only describes component-to-component control. |
| Includes, inheritance, repeats, and expressions | These are resolved during PALS expansion, and their expanded component values and order are translated. | The generated skeleton does not preserve the original authoring constructs or their provenance. |
| Other unsupported element kinds | Unsupported expanded elements are reported and omitted. No precedence relation is created across the resulting gap. | Each kind needs an explicit NARAD class/mapping decision before the skeleton can represent the complete lattice. |

Until these gaps are addressed, generated skeletons should be treated as
resolved lattice snapshots rather than lossless round-trip representations of
the original PALS source.


## Repository Structure

* [docs/](docs/) — maintained documentation and schema reference pages generated in CI.
* [examples/](examples/) — final NARAD instances that validate against the
  current schema.
  * [pals_inputs/](examples/pals_inputs/) — PALS source lattices used by the
    translators.
* [src/narad/schema/](src/narad/schema/) — the authoritative LinkML schema.
* [src/translators/](src/translators/) — temporary in-repository PALS-to-NARAD
  translation and facility-enrichment workflow.
* [tests/](tests/) — translator, enrichment, and schema regression tests and
  their small test fixtures.

The `project/`, `src/narad/datamodel/`, `docs/elements/`, and `docs/schema/` directories are
generated locally and ignored by Git. Translation skeletons and other
intermediates are written under `.local/translation/`, which is also ignored.

## Using the Schemas
* `just gen-project`
  * Generates project artifacts under `project/` and Python models under
    `src/narad/datamodel/`. These outputs are reproducible and are not tracked.

* `just gen-doc`
  * Generates documentation from the schema into `docs/elements/`. The recipe
    takes no arguments; the following generator flags are set in the `gen-doc`
    recipe in `justfile`:
    * `--truncate-descriptions False`
    * `--diagram-type er_diagram`
    * `--subfolder-type-separation`, which generates documentation in
      subfolders for compatibility with mkdocs
    * `--template-directory docs/templates-linkml`
  * To pass extra flags, set `LINKML_GENERATORS_DOC_ARGS` in
    `config.public.mk`.
  * Generated reference pages are not committed. CI rebuilds them for pull requests
    into `main` and publishes the site at
    https://pals-project.github.io/pals-facility-config/ after merges to `main`.
    Run `just testdoc` to preview locally.
  * Templates in `docs/templates-linkml/` override LinkML defaults, including
    a fix for slots with units. `just gen-doc` sets `PYTHONHASHSEED=0` for stable output.

* `just gen-python`
  * Generates Python classes in `src/narad/datamodel/` from the LinkML schema.

* Validate a final instance:

  ```console
  uv run linkml-validate \
    --schema src/narad/schema/narad.yaml \
    examples/bta_narad_instance.yaml
  ```

  Replace the instance path with any other tracked instance, including
  `examples/booster_narad_instance.yaml`,
  `examples/toy_ring_narad_instance.yaml`,
  `examples/GUN_thru_MV.linkml.yaml`, or `examples/INJECTOR.linkml.yaml`.

* Generate the OWL schema into the ignored project directory:

  ```console
  mkdir -p project/owl
  uv run gen-owl src/narad/schema/narad.yaml > project/owl/narad.owl.ttl
  ```
