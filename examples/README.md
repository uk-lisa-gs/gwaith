# Example Data Generation

This folder contains a reproducible generator for a simple 1-month synthetic dataset:
- non-white colored noise from a PSD model
- one constant offset
- five sine waves at distinct frequencies

All parameters are configured in `example_generation_config.yaml`.

## Run

From repository root:

```bash
python examples/generate_example_data.py
```

Or with a custom config:

```bash
python examples/generate_example_data.py --config path/to/config.yaml
```

## Outputs

By default files are written to `examples/example_data/`:
- `example_data.h5` with dataset `data` and attrs `epoch`, `delta_t`
- `example_truth.yaml` containing injected offset/sine parameters and metadata

Use `example_data.h5` as workflow input and estimate PSD during the workflow.

## Build Workflow Scripts

After generating `example_data.h5`, create workflow scripts with:

```bash
gwaith_build_workflow --config examples/workflow_config.yaml
```

This creates per-round bash files for:
- noise estimation
- offset fit
- sine fit
- residual combination/subtraction

It also creates final scripts for parameter consolidation and final noise
estimation, plus a master runner script (`run_workflow.sh`) in the generated
workflow directory.

## Universal Workflow Generator

Use the template-based workflow generator to emit scheduler-specific artifacts
from a split YAML definition. The top-level workflow topology is in
`workflow.yaml`; per-stream configs live under `streams/`:

```bash
gwaith_generate_universal_workflow \
  --config examples/workflow.yaml \
  --exporter slurm \
  --output-dir examples/generated_workflow
```

Replace `--exporter slurm` with `--exporter snakemake`, `--exporter pegasus`,
or `--exporter all` to target a different scheduler.

This generates:
- Slurm job scripts (`.sh` with `#SBATCH` headers)
- a Snakemake `Snakefile`
- HTCondor submit files (`.sub`)

## Run the example through asimov

gwaith can hand the scheduling, monitoring and retrying of a fit to
[asimov](https://github.com/etive-io/asimov), instead of using the generated
`run_workflow.sh`. This needs an asimov which has strategy plugins (the 0.9 series), and
gwaith installed with it:

```bash
pip install -e ".[asimov]"   # until asimov 0.9 is on PyPI: pip install "asimov @ git+https://github.com/etive-io/asimov" && pip install -e .
cd examples/workflow
./run_with_asimov.sh            # makes ./asimov_project, applies the fit and runs it to the end
./run_with_asimov.sh my_project 4   # a different directory, and only 4 rounds
```

The script writes a blueprint like this and applies it:

```yaml
kind: analysis
name: globalfit
strategy:
  type: round-robin
  config-files:            # the same configuration files as for gwaith_build_global_fit_workflow
    - /path/to/config_files/workflow.yaml
    - /path/to/config_files/central.yaml
    - ...
  rounds: 12               # optional: replaces workflow.rounds
  subject-prefix: fit-     # optional: the default is "<name>-", here "globalfit-"
  typed: true              # optional: see below
```

asimov then holds the whole fit as analyses: one subject for each stream (`globalfit-central`,
`globalfit-noise` and one for each component), and one analysis for each step, such as
`globalfit-sine_low_band/fit-r003` or `globalfit-central/combined-residual-r003`, each
with `needs:` on the steps which write what it reads. For the example that is 96 analyses.
Each step runs in a directory of its own and reads what the steps it needs wrote.

A step which runs one of gwaith's own tools uses the asimov pipeline for that tool
(`gwaith-fit-sine`, `gwaith-fit-offset`, `gwaith-fit-sine-gaussian`, `gwaith-estimate-psd`,
`gwaith-subtract-signals`, `gwaith-consolidate-params`, and `gwaith-copy` for the plain copy
which starts each component's data). Each pipeline fixes the executable, so **the project does
not have to enable asimov's `[pipelines.command]`** to run the fit; says what kinds of file its
tool makes, so a step wired up wrongly is refused when it is built; and counts a step as
complete only when the files it wrote can be read. The arguments still come from the blueprint,
so this limits what can be run, not what a tool can be asked to do. A tool of your own, named
in `executables:`, runs as a plain `command`, which the project must allow; `typed: false`
does that for every step.

Useful commands, from inside the project:

```bash
asimov apply --dry-run -f globalfit.yaml   # what would be made, without making it
asimov report status                       # where every analysis is
asimov monitor --chain --until-idle        # run until nothing can make progress
```

Applying the same blueprint again changes nothing, and with a larger `rounds` it adds only the
new rounds and a new pair of final steps for the new last round.
