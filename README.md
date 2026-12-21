# <img src="https://raw.githubusercontent.com/toettchlab/PyCLM/main/documentation/imgs/logo/pyclm_logo_256.png" alt="" width="56" align="absmiddle"> PyCLM

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.20385964.svg)](https://doi.org/10.5281/zenodo.20385964)
[![Documentation](https://readthedocs.org/projects/pyclm/badge/?version=latest)](https://pyclm.readthedocs.io/en/latest/)

A modular closed-loop microscopy software in Python.

PyCLM runs many optogenetic experiments at once on one microscope. Each
imaging position gets its own light pattern, projected through a DMD, that
can be fixed, change over time, follow individual cells, or respond to what
the cells are doing.

## Using PyCLM with Claude Code

PyCLM ships a plugin for [Claude Code](https://claude.com/claude-code)
that sets PyCLM up on a microscope and designs, checks, runs, follows and
exports experiments with you, using the `pyclm` commands below.
With [Claude Code installed](https://code.claude.com/docs/en/setup), add the
marketplace and install the plugin in a terminal:

```bash
claude plugin marketplace add toettchlab/PyCLM
claude plugin install pyclm@pyclm-plugins
claude plugin list                     # pyclm@pyclm-plugins should be listed
```

Inside a Claude Code session the same steps are
`/plugin marketplace add toettchlab/PyCLM` and
`/plugin install pyclm@pyclm-plugins`; `/plugin` shows what is installed.
To update: `claude plugin marketplace update pyclm-plugins`, then
`claude plugin update pyclm@pyclm-plugins`. Claude installs PyCLM itself
if it is missing; to install it by hand, see
[Install and try it yourself](#install-and-try-it-yourself).

[Setting up a new microscope with PyCLM + Claude](https://pyclm.readthedocs.io/en/latest/agent_install.html)
takes three steps to install; [A run, step by step](https://pyclm.readthedocs.io/en/latest/agent_run.html)
follows a run from description to export.

![](https://raw.githubusercontent.com/toettchlab/PyCLM/main/documentation/imgs/plugin/six_steps.svg "The six steps of a run")

## How PyCLM works

Experiments are written as short TOML files, so running a new one needs no
programming; a new kind of light rule is a small Python class. Microscope
control, segmentation, tracking, pattern generation and saving run as
separate processes in parallel, so the microscope rarely waits and the
number of simultaneous experiments is limited mainly by the hardware. Data
is written as the run goes, as OME-Zarr, and `pyclm export` writes ImageJ
hyperstacks.

![](https://raw.githubusercontent.com/toettchlab/PyCLM/main/documentation/imgs/pyclm-overview.png "PyCLM Overview")

## Start here

| I want to... | Go to |
|---|---|
| Set up and run experiments with Claude Code | **[Setting up a new microscope with PyCLM + Claude](https://pyclm.readthedocs.io/en/latest/agent_install.html)**, then [A run, step by step](https://pyclm.readthedocs.io/en/latest/agent_run.html) |
| Know what Claude asks me to approve | [What you approve](https://pyclm.readthedocs.io/en/latest/agent_approvals.html) |
| See what light patterns PyCLM can make | **[Method zoo](https://pyclm.readthedocs.io/en/latest/method_zoo.html)**: every built-in pattern method on a sample image, with a `[pattern]` table to copy |
| Try it without a microscope | The demo below |
| Set PyCLM up on my microscope | [With Claude](https://pyclm.readthedocs.io/en/latest/agent_install.html), or [by hand](https://pyclm.readthedocs.io/en/latest/first_time_setup.html) |
| Look up a command or setting | [The `pyclm` command](https://pyclm.readthedocs.io/en/latest/command_line.html), [`pyclm_config.toml`](https://pyclm.readthedocs.io/en/latest/pyclm_config.html), [Experiment TOMLs](https://pyclm.readthedocs.io/en/latest/experiment_tomls.html) |
| Write my own light rule | [Custom pattern methods](https://pyclm.readthedocs.io/en/latest/custom_pattern_methods.html) |
| Open the data from a run | [Data format and export](https://pyclm.readthedocs.io/en/latest/data_format.html) |

The full documentation is at [pyclm.readthedocs.io](https://pyclm.readthedocs.io/en/latest/).

## Install and try it yourself

```bash
pip install "closed-loop-microscopy[gui]"
pyclm new demo --demo
pyclm run demo --dry --gui
```

The package is `closed-loop-microscopy`; the import name and the command are
`pyclm`. Leave out `[gui]` for a headless install (checking, previews, dry
runs, reading data). For development, clone the repository and run `uv sync`.

The demo runs two experiments on the virtual microscope (`--dry`) with
synthetic cells: a sweeping bar of light, and a closed loop that segments the
cells and lights the outward half of each. Pick a method from the
[zoo](https://pyclm.readthedocs.io/en/latest/method_zoo.html), paste its
`[pattern]` table over the one in `demo/cells.toml` (keep `channel = "545"`,
the demo's channel), and run it again.

Running on a real microscope needs [Micro-Manager](https://micro-manager.org),
which PyCLM drives through
[pymmcore-plus](https://github.com/pymmcore-plus/pymmcore-plus); point
`config_path` in `pyclm_config.toml` at your Micro-Manager `.cfg` file. The
[installation page](https://pyclm.readthedocs.io/en/latest/installation.html)
covers the extras and matching the Micro-Manager device interface.

## Citation

If you use PyCLM in your research, please cite:

> Oatman HR, Lad BC, Nguyen L, Gubbens JH, Toettcher JE. An optogenetic smart
> microscopy platform reveals signaling dynamics-dependent control over
> collective cell migration. *Cell Systems* 17(9) (2026).
> [doi:10.1016/j.cels.2026.101674](https://doi.org/10.1016/j.cels.2026.101674)

The paper describes version 1.0.1. To record the version you used, also cite
that release: every release has its own DOI on Zenodo, all listed under
[doi:10.5281/zenodo.20385964](https://doi.org/10.5281/zenodo.20385964)
(which always resolves to the latest). GitHub's "Cite this repository" button
gives both, from `CITATION.cff`.
