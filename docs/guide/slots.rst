The project interface
=====================

:doc:`project.dv <../reference/project_dv>` declares a small set of tasks a
project is expected to implement, and then holds the project to them. That is
the whole value of a shared archetype: the same command means the same thing
in every project built this way.

.. list-table::
   :header-rows: 1
   :widths: 22 78

   * - Slot
     - What a project puts in it
   * - :dvf:task:`src-rtl`
     - The project's synthesizable Verilog RTL
   * - :dvf:task:`src-spl`
     - The project's sequential-process-level SystemVerilog sources
   * - :dvf:task:`lint-rtl`
     - The lint flow, wired downstream of ``src-rtl``
   * - :dvf:task:`tests`
     - The cases and suites the regression runs
   * - :dvf:task:`smoke`
     - A quick subset of those cases -- what CI runs on every commit
   * - :dvf:task:`coverage`
     - Nothing -- it merges the coverage of a ``tests`` run
   * - :dvf:task:`profile`
     - Nothing -- it ranks the cases and modules of a profiled ``tests`` run
   * - :dvf:task:`tests-info`
     - Nothing -- it reads its inventory off ``tests``

A project fills a slot with ``override:``:

.. code-block:: yaml

   tasks:
   - override: src-rtl
     needs: [rtl]

An empty slot is worse than a missing one
-----------------------------------------

A task declared and never implemented **runs and reports success**. For a
shared interface that is the worst available outcome, because it makes
``dfm run src-rtl`` mean something in one project and nothing in the next, and
nothing about the failure is visible until something downstream is mysteriously
empty.

So the slots with no useful empty meaning carry a requirement:

.. code-block:: yaml

   requires:
   - std.check.Implemented:
       hint: |
         `src-rtl` must be wired to the task(s) providing this project's
         synthesizable RTL. Typically:

             - override: src-rtl
               needs: [rtl]

The check fails the run, and the hint tells the reader what to wire rather
than only that something is wrong. You do not have to run one to find out:
``dfm run`` marks what is still open.

.. code-block:: text

   my-project.lint-rtl   - Entrypoint for running lint on RTL sources  [unimplemented]
   my-project.tests      - Entrypoint for running tests defined by the project

   [unimplemented] run `dfm run <task>` for details on how to implement it.

Why ``Implemented`` and not a type check
----------------------------------------

The obvious alternative is ``Needs: {produces: std.FileSet}`` -- assert that
something upstream produces filesets. It does not work here.

``produces:`` matches what a task **declares**, and ``std.FileSet`` tasks emit
filesets at runtime without declaring anything. A produces-check on ``src-rtl``
would therefore fail a correctly wired project. Keyed checks suit a marker type
a producer declares deliberately; they do not suit a ubiquitous type nobody
annotates.

Declining a slot: ``std.NotProvided``
-------------------------------------

Not every project has a lint flow. A project that does not says so:

.. code-block:: yaml

   - override: lint-rtl
     uses: std.NotProvided

That takes ``lint-rtl`` out of ``dfm run`` entirely -- this project does not
offer that verb -- while ``dfm show task lint-rtl`` still reports that the slot
exists and was declined on purpose. Naming it anyway fails saying so:

.. code-block:: text

   $ dfm run lint-rtl
   error: my-project does not provide 'lint-rtl'

A project that has answered should not keep being asked, which is why the slot
leaves the listing rather than sitting there flagged.

.. warning::

   Do **not** reach for ``requires: [{std.check.Implemented: {severity: off}}]``
   here. That silences the check and leaves a task that reports success --
   which is the exact failure the check exists to prevent, now with the warning
   removed as well.

   ``severity: off`` is for declining a check you disagree with.
   ``std.NotProvided`` is for declaring a slot inapplicable. They look
   interchangeable and are opposites: one removes the diagnostic, the other
   records the decision.

The source slots carry the sources
----------------------------------

:dvf:task:`src-rtl` **is** the aggregated RTL source for the project, not a
marker pointing at it. A consumer wired the way the archetype's own
``lint-rtl`` is receives the filesets:

.. code-block:: yaml

   - name: lint
     uses: hdllint.Rtl
     needs: [src-rtl]          # gets the filesets, not an empty input set

This is what ``passthrough: all`` on the slot is for. Without it the slot
forwards nothing -- an ``export:`` task with no implementation passes through
none of its inputs by default -- and every consumer receives an empty input
set while the run still reports success. That is the same class of quiet
failure ``std.check.Implemented`` exists to prevent, one step further along,
and it is pinned by ``test_src_rtl_forwards_its_sources_to_consumers`` in the
library's own suite.

``tests`` is the gate
---------------------

:dvf:task:`tests` is not a wrapper around the suite; it **is** the suite, via
``hdlsim.SimSuiteReport``. Its status is the CI gate: nonzero if and only if a
case failed, errored, or nothing was selected -- that last one mattering more
than it looks, because a typo'd ``--tests`` filter that silently ran nothing
is otherwise a green build.

Command-line selection prunes the graph at build time, so a deselected case --
and any simulation image only it needed -- is never built.

:dvf:task:`tests-info` reports the inventory that selection draws from and
builds nothing. It reads that inventory off ``tests``'s own ``needs:`` at graph
build, so it cannot drift: a project that adds a suite gets it in
``tests-info`` for free, with nothing to keep in sync.

``smoke`` is the quick gate
---------------------------

:dvf:task:`smoke` is the same kind of task as ``tests`` -- a
``hdlsim.SimSuiteReport``, with the same gate and the same reports -- over a
small selection of the cases: the one to run before pushing, and the one CI
runs on every commit alongside ``lint-rtl``. A project names the suite and the
cases to take from it:

.. code-block:: yaml

   - override: smoke
     needs: [uvm-tests]
     with:
       tests: [sw_copy, pss_hello]

The selection prunes the graph exactly as ``--tests`` does, so the cases left
out -- and any image only they needed -- are never built. An unfilled
``smoke`` fails rather than passing, for the same reason an empty ``tests``
does: no test ran.

Both suite tasks write ``junit.xml`` and ``ctrf.json`` into their rundir. CTRF
is also what ``hdllint`` writes for lint, so a CI reporter such as
``ctrf-io/github-test-reporter`` shows a project's lint and its smoke tests
side by side.

``coverage`` merges a regression's coverage
-------------------------------------------

:dvf:task:`coverage` runs ``tests`` and merges the coverage databases its cases
wrote into one, with the simulator's own merge utility. A project wires
nothing into it: it follows ``tests``.

.. code-block:: text

   $ dfm run coverage --cov code                  # the regression, merged
   $ dfm run coverage --cov func -D tests=arb,err # a selection, merged

``tests --cov <level>`` already gives each case's coverage, and the best case
per kind in the suite summary. What ``coverage`` adds is the merged database
and its totals, which is the figure that answers "what did the regression
cover".

* Coverage has to be asked for. At the default ``--cov none`` no run writes a
  database, and ``coverage`` fails saying so rather than passing with nothing
  merged.
* ``--tests`` and ``--views`` are flags of the task named on the command line,
  so here the selection is spelled ``-D tests=...``, which reaches ``tests``
  all the same.
* Merging is available on vlt, vcs and mti. On other simulators,
  ``tests --cov <level>`` still reports per-case coverage, but ``coverage``
  fails.

``profile`` ranks a regression's costs
--------------------------------------

:dvf:task:`profile` runs ``tests`` and rolls up its cases' profiles
(``hdlsim.SimProfReport``). It writes ``prof_report.txt`` and
``prof_report.json`` with the cases ranked by CPU time, the time per category
(design, testbench, solver, DPI, ...) summed over the cases, and the modules
that cost the most. At ``--prof mem`` it ranks by peak memory instead.

.. code-block:: text

   $ dfm run profile --prof time                   # the regression, profiled
   $ dfm run profile --prof mem -D tests=arb,err   # a selection

* Profiling has to be asked for. At the default ``--prof none`` no run writes a
  profile, and ``profile`` fails saying so.
* The selection is spelled ``-D tests=...``, as for ``coverage``.
* The report works for any simulator, but profiling doesn't: vcs, xcm and mti
  profile ``time`` and ``mem``, vlt only ``time``. A case on any other
  simulator is built and run without a profile and counted as unprofiled.

What each verb reports
----------------------

Every ``dfm run`` writes a run record, ``rundir/out/<run-id>/results.json``
(read it with ``dfm show results``; see dv-flow-mgr's *Run Results*). Each
root of the interface puts one result at its root:

==============  ==============================  =================================================
root            result                          what it holds
==============  ==============================  =================================================
``tests``       ``hdlsim.SuiteResult``          a child per case (grouped as the suites group
                                                them); a failing case names its failing checks
                                                and its log line; a case a failed build blocked
                                                is ``notrun`` naming that task, and the task
                                                itself is under ``_tasks``
``smoke``       ``hdlsim.SuiteResult``          as for ``tests``, over the smoke selection
``coverage``    ``hdlsim.SimCovMergeResult``    the merged ``cov_<kind>_pct`` as metrics, the
                                                merged database as a ``cov`` artifact, and with
                                                ``-D goal=90`` a ``coverage_goal`` check
``profile``     ``hdlsim.SimProfReportResult``  the run counts and CPU time; the report files
``tests-info``  ``std.TaskResult``              the inventory, ``tests-info.json``, as a report
==============  ==============================  =================================================

A failing case does not fail ``coverage`` or ``profile``: they read what
``tests`` collected. ``tests`` declares a Result, so it hands ``coverage``
only its Results (dv-flow-mgr's root-task rule); the merge reaches each
case's coverage database through them (``results.api.artifacts``), so every
database arrives with its case's name and seed. ``src-rtl`` and
``lint-rtl`` produce FileSets and declare no Result yet: ``dfm validate``
warns about them, and their outputs pass through unfiltered. ``project.dv.uvm.utils.run`` runs its test in ``mode:
test`` and checks it with ``hdlsim.SimUVMCheck``, so a case built from it
reports a verdict like any other.

