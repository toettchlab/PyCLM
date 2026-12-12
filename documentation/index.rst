PyCLM
=====

PyCLM runs many optogenetic experiments at once on one microscope. Each
imaging position gets its own light pattern, projected through a DMD, that can
be fixed, change over time, follow individual cells, or respond to what the
cells are doing. Experiments are written as short TOML files, so running a new
one needs no programming; a new kind of light rule is a small Python class.

.. image:: imgs/pyclm-overview.png
   :alt: PyCLM overview

.. _start-here:

Start here
----------

PyCLM is meant to be used with Claude Code: the PyCLM plugin sets PyCLM up on
a microscope and designs, checks, runs, follows and exports experiments with
you, while the decisions about the science stay with you.

.. code-block:: bash

   claude plugin marketplace add toettchlab/PyCLM
   claude plugin install pyclm@pyclm-plugins

- **With Claude Code:** :doc:`agent_skills` (install and lab setup), then
  :doc:`agent_run`. :doc:`agent_approvals` says what stays with you.
- **See what it can do:** the :doc:`method_zoo` shows every built-in pattern
  method on a sample image, with a ``[pattern]`` table to copy.
- **Try it without a microscope:**

  .. code-block:: bash

     pip install "closed-loop-microscopy[gui]"
     pyclm new demo --demo
     pyclm run demo --dry --gui

- **Reference:** the :doc:`command_line`, :doc:`pyclm_config`,
  :doc:`experiment_tomls`, :doc:`viewer` and :doc:`data_format`; what Claude
  works from, and what you need to run PyCLM yourself.
- **Without the plugin:** :doc:`installation`, :doc:`first_time_setup` and
  :doc:`usage`.

.. toctree::
   :maxdepth: 2
   :caption: With Claude Code

   agent_skills
   agent_run
   agent_approvals
   agent_microscope_setup
   light_checks
   agent_remote

.. toctree::
   :maxdepth: 2
   :caption: Reference

   command_line
   pyclm_config
   experiment_tomls
   viewer
   data_format
   method_zoo
   custom_pattern_methods
   tracking
   troubleshooting
   api/index

.. toctree::
   :maxdepth: 2
   :caption: Without the plugin

   installation
   first_time_setup
   usage
