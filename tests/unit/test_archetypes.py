#****************************************************************************
#* test_archetypes.py
#*
#* What a project gets by inheriting an archetype.
#*
#* These are contract tests, not coverage: each one pins something a project
#* built on this library depends on and would have no way to notice breaking
#* until a regression run. The archetypes are almost all declaration, so the
#* things that can break are the interface (which names exist, and where), the
#* knobs (which flags exist, and what they reach), and scope (which building
#* blocks a leaf can name).
#****************************************************************************
import glob
import json
import os
import shutil
import subprocess
import sys
import textwrap

import pytest


# A project that inherits the UVM archetype and fills in its slots. `imports:`
# alongside `uses:` is required, not decoration: `uses:` says which package to
# inherit from, the import is what puts it in scope to be found.
LEAF = '''\
package:
    name: leaf
    uses: project.dv.uvm
    imports:
    - project.dv.uvm

    tasks:
    - override: src-rtl
      needs: [my-rtl]
    - override: lint-rtl
      uses: std.NotProvided

    - name: my-rtl
      uses: std.Message
      with: {msg: "rtl"}

    - root: show
      uses: std.Message
      with: {msg: "sim=${{ sim }} build=${{ build }} cov=${{ cov }} prof=${{ prof }}"}
'''


def _record(d):
    """The run record `dfm run` wrote (rundir/out/latest/results.json)."""
    with open(d / "rundir" / "out" / "latest" / "results.json") as fp:
        return json.load(fp)


def _dfm(d, *args):
    return subprocess.run(
        [sys.executable, "-m", "dv_flow.mgr", "run"] + list(args),
        cwd=str(d), capture_output=True, text=True)


@pytest.fixture
def leaf(tmp_path):
    (tmp_path / "flow.yaml").write_text(textwrap.dedent(LEAF))
    return tmp_path


# ---------------------------------------------------------------------------
# The interface
# ---------------------------------------------------------------------------

def test_the_archetype_supplies_the_project_entrypoints(leaf):
    """`tests`, `tests-info` and `lint-rtl` are the verbs a project built on
    this library answers to. They are the whole point of a shared archetype: the
    same command means the same thing in every project that inherits it."""
    proc = _dfm(leaf)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for verb in ("leaf.tests", "leaf.smoke", "leaf.coverage", "leaf.profile",
                 "leaf.tests-info"):
        assert verb in proc.stdout, proc.stdout
    # `lint-rtl` is inherited too, but the LEAF fixture declares it
    # not-provided -- see the not-provided tests below.


def test_inherited_tasks_are_named_for_the_inheriting_project(leaf):
    """`project.dv` is a DOTTED package name, and the leaf inherits it through
    `project.dv.uvm`. The inherited task is the leaf's own, under a plain short
    name -- not filed under a namespace made out of the base's name. Requires
    the fix in dv-flow-mgr 1.19."""
    proc = _dfm(leaf)
    assert "leaf.tests" in proc.stdout
    assert "leaf.dv.tests" not in proc.stdout
    assert "leaf.uvm.tests" not in proc.stdout


def test_an_unimplemented_slot_fails_rather_than_passing_quietly(tmp_path):
    """The reason the slots carry `std.check.Implemented`. A declared-and-never-
    filled task otherwise RUNS AND REPORTS SUCCESS, which is the worst outcome
    for a shared interface: `dfm run src-rtl` would mean something in one
    project and nothing in the next."""
    (tmp_path / "flow.yaml").write_text(textwrap.dedent('''\
    package:
        name: leaf
        uses: project.dv.uvm
        imports:
        - project.dv.uvm
        tasks:
        - root: use-rtl
          uses: std.Message
          needs: [src-rtl]
          with: {msg: hi}
    '''))
    proc = _dfm(tmp_path, "use-rtl")
    assert proc.returncode != 0
    out = proc.stdout + proc.stderr
    assert "src-rtl" in out
    # The hint tells the reader what to wire, rather than only that something
    # is wrong.
    assert "override: src-rtl" in out, out


def test_an_unfilled_smoke_slot_fails_rather_than_passing(leaf):
    """`smoke` is what CI runs on every commit, so an unfilled one passing
    would be a green build that tested nothing. It carries no
    `std.check.Implemented` (its `uses:` already counts as an implementation);
    the guarantee comes from SimSuiteReport refusing a run in which no test
    ran."""
    proc = _dfm(leaf, "smoke")
    assert proc.returncode != 0
    assert "no tests ran" in proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# The knobs
# ---------------------------------------------------------------------------

def test_the_project_knobs_are_inherited_as_flags(leaf):
    """`--sim` and `--build` are declared once, in `project.dv`, with their
    value sets and per-value help. A leaf restates none of it."""
    proc = _dfm(leaf)
    assert "Project options" in proc.stdout
    assert "--sim" in proc.stdout
    assert "--build" in proc.stdout
    assert "--cov" in proc.stdout
    assert "--prof" in proc.stdout
    # The per-value documentation comes with them.
    assert "Verilator" in proc.stdout
    assert "waveform tracing" in proc.stdout
    assert "toggle and FSM" in proc.stdout
    assert "where the CPU time goes" in proc.stdout


def test_the_knobs_are_readable_as_variables(leaf):
    """The flags and the variables have to arrive together: a leaf reads
    `${{ build }}` to name its flag holder, so inheriting the flag without the
    variable would leave the flag with nothing to set."""
    proc = _dfm(leaf, "show")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "sim=vlt build=opt cov=none prof=none" in proc.stdout


@pytest.mark.parametrize("args,expect", [
    (["--build", "dbg"], "sim=vlt build=dbg cov=none prof=none"),
    (["--sim", "mti"], "sim=mti build=opt cov=none prof=none"),
    (["-D", "build=dbg"], "sim=vlt build=dbg cov=none prof=none"),
    (["--cov", "code"], "sim=vlt build=opt cov=code prof=none"),
    (["--build", "dbg", "--cov", "func"], "sim=vlt build=dbg cov=func prof=none"),
    (["--prof", "time"], "sim=vlt build=opt cov=none prof=time"),
    (["--cov", "func", "-D", "prof=mem"], "sim=vlt build=opt cov=func prof=mem"),
])
def test_a_knob_can_be_set_from_the_command_line(leaf, args, expect):
    proc = _dfm(leaf, "show", *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert expect in proc.stdout


def test_a_leaf_can_change_a_default_without_restating_the_declaration(tmp_path):
    """The value-only override. A project whose regressions should default to
    debug says so in one line and keeps the archetype's type, value set and
    help."""
    (tmp_path / "flow.yaml").write_text(textwrap.dedent('''\
    package:
        name: leaf
        uses: project.dv.uvm
        imports:
        - project.dv.uvm
        with:
          build: dbg
        tasks:
        - root: show
          uses: std.Message
          with: {msg: "build=${{ build }}"}
    '''))
    proc = _dfm(tmp_path, "show")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "build=dbg" in proc.stdout
    # ... and the declaration survived: the value set is still enforced.
    bad = _dfm(tmp_path, "show", "-D", "build=nosuch")
    assert bad.returncode != 0


@pytest.mark.parametrize("knob", ["--build", "--cov", "--prof"])
def test_an_unknown_knob_value_is_rejected(leaf, knob):
    proc = _dfm(leaf, "show", knob, "nosuch")
    assert proc.returncode != 0
    assert "invalid choice" in proc.stderr


# ---------------------------------------------------------------------------
# Flag holders
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("stage", ["comp", "elab", "run"])
@pytest.mark.parametrize("variant", ["opt", "dbg"])
def test_a_flag_holder_exists_for_every_stage_and_variant(leaf, stage, variant):
    """Consumers name a holder by the knob -- `needs: ["flags-comp-${{ build }}"]`
    -- so a missing (stage, variant) pair is not a missing convenience, it is an
    unresolvable reference in every project that selects that variant."""
    proc = _dfm(leaf, "flags-%s-%s" % (stage, variant))
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_a_flag_holder_resolves_its_simulator_backend(leaf):
    """The holders are abstract hdlsim tasks: an elaborator reads their `sim`
    parameter to pick the backend. Inherited two packages deep, that parameter
    has to survive the chain -- when it did not, the backend selector reported
    'no simulator selected' for a project that had chosen one. Requires the fix
    in dv-flow-mgr 1.19."""
    proc = _dfm(leaf, "flags-run-opt")
    assert "No simulator selected" not in (proc.stdout + proc.stderr)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _outputs(d, task):
    """The items `task` emitted, read back from its exec_data record. The
    holders are DataItem tasks: what they emit is all there is to check."""
    paths = glob.glob(os.path.join(
        str(d), "rundir", "*.%s" % task, "*.%s.exec_data.json" % task))
    assert len(paths) == 1, paths
    with open(paths[0]) as fp:
        return json.load(fp)["output"]["output"]


@pytest.mark.parametrize("args,level", [
    ([], "none"),
    (["--cov", "func"], "func"),
    (["--cov", "full"], "full"),
    (["-D", "cov=code"], "code"),
])
def test_the_coverage_holder_follows_the_knob(leaf, args, level):
    """ONE holder for every level, not one per value: the request is a
    sim-neutral item whose level is a field, so the knob is threaded into the
    field rather than used to pick a name. A level that did not reach the item
    would build every image uninstrumented while the flag appeared to work."""
    proc = _dfm(leaf, "flags-cov", *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    items = _outputs(leaf, "flags-cov")
    assert [(i["type"], i["level"]) for i in items] == \
        [("hdlsim.SimCovArgs", level)]


def test_the_cov_flag_reaches_a_bare_hdlsim_request(tmp_path):
    """`--cov` binds every package declaring `cov`, hdlsim included, so a bare
    `uses: hdlsim.SimCovArgs` -- whose level defaults to `hdlsim.cov` --
    follows the project flag with no holder in between."""
    (tmp_path / "flow.yaml").write_text(textwrap.dedent('''\
    package:
        name: leaf
        uses: project.dv
        imports:
        - project.dv
        tasks:
        - root: bare-cov
          uses: hdlsim.SimCovArgs
    '''))
    proc = _dfm(tmp_path, "bare-cov", "--cov", "func")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [i["level"] for i in _outputs(tmp_path, "bare-cov")] == ["func"]


@pytest.mark.parametrize("args,mode", [
    ([], "none"),
    (["--prof", "time"], "time"),
    (["-D", "prof=mem"], "mem"),
])
def test_the_profiling_holder_follows_the_knob(leaf, args, mode):
    """Profiling has one holder too, for the same reason as coverage: the mode
    is a field of a sim-neutral item."""
    proc = _dfm(leaf, "flags-prof", *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    items = _outputs(leaf, "flags-prof")
    assert [(i["type"], i["mode"]) for i in items] == \
        [("hdlsim.SimProfArgs", mode)]


def test_the_prof_flag_reaches_a_bare_hdlsim_request(tmp_path):
    """`--prof` matches `hdlsim.prof` by name, so a bare
    `uses: hdlsim.SimProfArgs` follows the project flag."""
    (tmp_path / "flow.yaml").write_text(textwrap.dedent('''\
    package:
        name: leaf
        uses: project.dv
        imports:
        - project.dv
        tasks:
        - root: bare-prof
          uses: hdlsim.SimProfArgs
    '''))
    proc = _dfm(tmp_path, "bare-prof", "--prof", "mem")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert [i["mode"] for i in _outputs(tmp_path, "bare-prof")] == ["mem"]


@pytest.mark.parametrize("build", ["opt", "dbg"])
def test_the_image_bundle_forwards_every_image_flag(leaf, build):
    """`flags-img` is what an image needs so that a knob added later reaches it
    without the image's own `needs:` changing. It has to forward the items, not
    just depend on them -- a bundle that passed nothing through would leave
    every image built with no flags at all while the run reported success."""
    proc = _dfm(leaf, "flags-img", "--build", build, "--cov", "code",
                "--prof", "time")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    items = _outputs(leaf, "flags-img")
    by_type = {i["type"]: i for i in items}
    assert sorted(by_type) == [
        "hdlsim.SimCompileArgs", "hdlsim.SimCovArgs", "hdlsim.SimElabArgs",
        "hdlsim.SimProfArgs"]
    assert by_type["hdlsim.SimCovArgs"]["level"] == "code"
    assert by_type["hdlsim.SimProfArgs"]["mode"] == "time"
    srcs = sorted(i["src"] for i in items)
    assert srcs == sorted([
        "project.dv.flags-comp-%s" % build,
        "project.dv.flags-elab-%s" % build,
        "project.dv.flags-cov",
        "project.dv.flags-prof"])


IMG_LEAF = '''\
package:
    name: leaf
    uses: project.dv
    imports:
    - project.dv
    tasks:
    - name: rtl
      uses: std.FileSet
      with: {type: systemVerilogSource, include: top.sv}
    - root: img
      uses: hdlsim.SimImage
      needs: [rtl, flags-img]
      with: {sim: vlt, top: [top]}
'''


@pytest.mark.skipif(shutil.which("verilator") is None,
                    reason="verilator is not on PATH")
def test_the_cov_flag_instruments_an_image_built_on_the_bundle(tmp_path):
    """End to end on Verilator: `--cov` -> `flags-cov` -> `flags-img` ->
    SimImage. The image records the level it was built at in `cov.json`, which
    is what its runs read, so this is the whole of the project-side wiring."""
    (tmp_path / "flow.yaml").write_text(textwrap.dedent(IMG_LEAF))
    (tmp_path / "top.sv").write_text(
        "module top; initial begin $display(\"hi\"); $finish; end endmodule\n")
    proc = _dfm(tmp_path, "img", "--cov", "code")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    with open(tmp_path / "rundir" / "leaf.img" / "cov.json") as fp:
        assert json.load(fp)["level"] == "code"


COV_LEAF = '''\
package:
    name: leaf
    uses: project.dv
    imports:
    - project.dv
    tasks:
    - override: src-rtl
      needs: [rtl]
    - override: lint-rtl
      uses: std.NotProvided
    - name: rtl
      uses: std.FileSet
      with: {type: systemVerilogSource, include: top.sv}
    - name: img
      uses: hdlsim.SimImage
      needs: [src-rtl, flags-img]
      with: {sim: "${{ sim }}", top: [top]}
    - name: run-a
      uses: hdlsim.SimRun
      needs: [img, "flags-run-${{ build }}"]
      with: {sim: "${{ sim }}", mode: test}
    - name: a
      uses: hdlsim.SimCheck
      needs: [run-a]
      tags: [{std.Test: {name: a}}]
    - name: run-b
      uses: hdlsim.SimRun
      needs: [img, "flags-run-${{ build }}"]
      with: {sim: "${{ sim }}", mode: test}
    - name: b
      uses: hdlsim.SimCheck
      needs: [run-b]
      tags: [{std.Test: {name: b}}]
    - override: tests
      needs: [a, b]
'''

FAIL_TOP = """\
module top;
  initial begin
    if ($test$plusargs("fail")) $error("forced failure");
    $display("done");
    $finish;
  end
endmodule
"""


@pytest.mark.skipif(shutil.which("verilator") is None,
                    reason="verilator is not on PATH")
def test_tests_records_a_failing_case(tmp_path):
    """`dfm run tests` with one forced failure: the record's root is the
    suite, one case passes, the other fails with the simulator's error as
    its headline and a `log` at the error's line."""
    leaf = COV_LEAF.replace(
        "      with: {sim: \"${{ sim }}\", mode: test}\n    - name: b",
        "      with: {sim: \"${{ sim }}\", mode: test, plusargs: [fail]}\n    - name: b")
    assert "plusargs: [fail]" in leaf
    (tmp_path / "flow.yaml").write_text(textwrap.dedent(leaf))
    (tmp_path / "top.sv").write_text(FAIL_TOP)
    proc = _dfm(tmp_path, "tests")
    assert proc.returncode != 0                 # the suite is the CI gate
    assert "Results: rundir/out/" in proc.stdout
    rec = _record(tmp_path)
    r = rec["result"]
    assert r["type"] == "hdlsim.SuiteResult" and r["name"] == "tests"
    s = rec["summary"]
    assert s["status"] == "fail"
    assert (s["counts"]["total"], s["counts"]["pass"], s["counts"]["fail"]) == (2, 1, 1)
    (f,) = s["failures"]
    # A SimCheck without a `name` names its case after its rundir
    assert f["path"] == "tests/leaf.b"
    assert "forced failure" in f["msg"]
    assert f["log"]["path"].endswith("sim.log") and f["log"]["line"]
    assert "sim_errors" in [c["name"] for c in f["checks"]]   # vlt: also assertions, sim_exit


COV_TOP = """\
module top;
  logic [3:0] count = 0;
  initial begin
    repeat (4) begin
      #1 count = count + 1;
      if (count[0]) $display("odd"); else $display("even");
    end
    $finish;
  end
endmodule
"""


@pytest.fixture
def cov_leaf(tmp_path):
    (tmp_path / "flow.yaml").write_text(textwrap.dedent(COV_LEAF))
    (tmp_path / "top.sv").write_text(COV_TOP)
    return tmp_path


@pytest.mark.skipif(shutil.which("verilator") is None,
                    reason="verilator is not on PATH")
@pytest.mark.parametrize("args,merged", [
    (["--cov", "code"], 2),
    (["--cov", "func", "-D", "tests=a"], 1),
])
def test_coverage_merges_the_cases_tests_ran(cov_leaf, args, merged):
    """`coverage` is `tests` plus a merge of what its cases collected. The
    selection reaches `tests` as `-D tests=...`, since `--tests` is a flag of
    the task named on the command line, and the merge covers only the cases
    that ran."""
    proc = _dfm(cov_leaf, "coverage", *args)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "merged %d coverage database(s)" % merged in proc.stdout, proc.stdout
    assert (cov_leaf / "rundir" / "leaf.coverage" / "coverage.dat").is_file()

    # The run record's root is the coverage Result: the merged percentages as
    # metrics and the merged database as a `cov` artifact.
    rec = _record(cov_leaf)
    r = rec["result"]
    assert r["type"] == "hdlsim.SimCovMergeResult"
    assert "std.Result" in r["types"] and r["status"] == "pass"
    if "code" in args:
        assert any(k.startswith("cov_") and k.endswith("_pct") for k in r["metrics"])
    cov = [a for a in r["artifacts"] if a["role"] == "cov"]
    assert cov and cov[0]["files"] == ["coverage.dat"]
    assert r["attrs"]["inputs"] == merged


@pytest.mark.skipif(shutil.which("verilator") is None,
                    reason="verilator is not on PATH")
def test_coverage_without_a_level_fails_and_says_why(cov_leaf):
    """At the default `--cov none` no run writes a database. A merge of
    nothing must fail -- a green `coverage` with no coverage would be the
    quiet-success failure the slots are built to avoid -- and the message has
    to point at the missing level."""
    proc = _dfm(cov_leaf, "coverage")
    assert proc.returncode != 0
    assert "coverage level" in proc.stdout + proc.stderr


# The first simulator here that profiles `time`. Verilator comes last: on a
# host whose default g++ predates coroutines it can't build a timed design.
PROF_SIM = next((sim for sim, exe in (("vcs", "vcs"), ("xcm", "xrun"),
                                      ("mti", "vsim"), ("vlt", "verilator"))
                 if shutil.which(exe)), None)


@pytest.mark.skipif(PROF_SIM is None, reason="no profiling simulator on PATH")
def test_profile_ranks_the_cases_tests_ran(cov_leaf):
    """`profile` is `tests` plus a roll-up of the cases' profiles. `--prof`
    reaches the image through `flags-img`, the image records it in
    `prof.json`, and its runs follow."""
    proc = _dfm(cov_leaf, "profile", "--sim", PROF_SIM, "--prof", "time")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    with open(cov_leaf / "rundir" / "leaf.img" / "prof.json") as fp:
        assert json.load(fp)["mode"] == "time"
    with open(cov_leaf / "rundir" / "leaf.profile" / "prof_report.json") as fp:
        report = json.load(fp)
    assert report["runs"] == 2 and report["time"]["weighted"] == 2


@pytest.mark.skipif(PROF_SIM is None, reason="no profiling simulator on PATH")
def test_profile_without_a_mode_fails_and_says_why(cov_leaf):
    """At the default `--prof none` no run writes a profile; the report must
    fail rather than pass with nothing in it, and say what is missing."""
    proc = _dfm(cov_leaf, "profile", "--sim", PROF_SIM)
    assert proc.returncode != 0
    assert "profiling mode" in proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("compound", ["env-base", "tb-img", "tb-base", "run", "lib"])
def test_the_uvm_compounds_are_in_scope(leaf, compound):
    """`project.dv.uvm` imports `project.dv.uvm.utils` so that a project
    inheriting the archetype can instantiate the UVM blocks without importing
    them itself."""
    proc = subprocess.run(
        [sys.executable, "-m", "dv_flow.mgr", "show", "task",
         "project.dv.uvm.utils.%s" % compound],
        cwd=str(leaf), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert compound in proc.stdout


def test_the_filesets_are_inherited(leaf):
    proc = subprocess.run(
        [sys.executable, "-m", "dv_flow.mgr", "show", "task", "leaf.sv-package"],
        cwd=str(leaf), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

def test_every_registered_package_resolves_to_a_file_that_declares_it():
    """The entry-point map is the only thing tying a dotted package name to a
    file. A name that points at the wrong file, or at a file declaring a
    different package, fails far from here."""
    import os
    import yaml
    from dv_flow.libproject.__ext__ import dvfm_packages

    for name, path in dvfm_packages().items():
        assert os.path.isfile(path), "%s -> missing %s" % (name, path)
        with open(path) as fp:
            declared = yaml.safe_load(fp)["package"]["name"]
        assert declared == name, \
            "%s is registered as '%s' but declares '%s'" % (path, name, declared)


def test_declaring_the_lint_slot_not_provided_removes_the_verb(leaf):
    """The LEAF fixture has no lint flow and says so. The slot then leaves the
    listing entirely rather than sitting there flagged: a project that has
    answered should not keep being asked."""
    proc = _dfm(leaf)
    assert "[unimplemented]" not in proc.stdout, proc.stdout
    assert "lint-rtl" not in proc.stdout, proc.stdout


def test_a_not_provided_slot_refuses_rather_than_passing(leaf):
    """What makes this a real answer rather than a way of silencing the check:
    typing the verb says the project does not provide it. Silencing the check
    instead would leave a task that reports success -- the failure the
    requirement exists to catch."""
    proc = _dfm(leaf, "lint-rtl")
    assert proc.returncode != 0
    assert "does not provide 'lint-rtl'" in proc.stdout + proc.stderr


def test_a_not_provided_slot_is_still_discoverable(leaf):
    proc = subprocess.run(
        [sys.executable, "-m", "dv_flow.mgr", "show", "task", "leaf.lint-rtl"],
        cwd=str(leaf), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "not provided by this project" in proc.stdout


# ---------------------------------------------------------------------------
# The source slots carry sources
# ---------------------------------------------------------------------------

SRC_LEAF = '''\
package:
    name: leaf
    uses: project.dv.uvm
    imports:
    - project.dv.uvm

    tasks:
    - override: src-rtl
      needs: [my-rtl]
    - override: lint-rtl
      uses: std.NotProvided

    - name: my-rtl
      uses: std.FileSet
      with:
        type: verilogSource
        base: rtl
        include: "*.v"

    - root: consume-rtl
      uses: std.Publish
      needs: [src-rtl]
'''


def test_src_rtl_forwards_its_sources_to_consumers(tmp_path):
    """`src-rtl` IS the aggregated RTL source for the package, not a marker
    pointing at it -- so a consumer wired the way the archetype's own
    `lint-rtl` is (`needs: [src-rtl]`) receives the filesets.

    This needs `passthrough: all` on the slot. Without it the slot forwards
    nothing (an `export:` task with no implementation defaults to passing
    through none of its inputs), and every consumer gets an empty input set
    while the run still reports success -- the same class of quiet failure
    that `std.check.Implemented` exists to prevent, one step further along.
    """
    (tmp_path / "flow.yaml").write_text(textwrap.dedent(SRC_LEAF))
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "dut.v").write_text("module dut; endmodule\n")

    proc = _dfm(tmp_path, "consume-rtl")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # Not the run record's link tree (out/<id>/results/), which links rundirs
    published = [p for p in (tmp_path / "rundir" / "out").rglob("dut.v")
                 if "results" not in p.relative_to(tmp_path / "rundir" / "out").parts]
    assert published, (
        "src-rtl did not forward its fileset to the consumer\n"
        + proc.stdout + proc.stderr)


@pytest.mark.skipif(shutil.which("xrun") is None, reason="xcelium is not on PATH")
def test_a_deep_profiler_is_a_holder_the_project_adds(cov_leaf):
    """No knob selects a deep profiler: a project adds the simulator's typed
    request next to `flags-img`. Here xProf rides along with `--prof time`,
    whose roll-up still works, xProf's summary standing in for -profile's."""
    flow = cov_leaf / "flow.yaml"
    flow.write_text(flow.read_text().replace(
        "    - override: tests\n",
        "    - name: xprof\n"
        "      uses: hdlsim.XcmProfArgs\n"
        "      with: {xprof: true}\n"
        "    - override: tests\n").replace(
        "needs: [src-rtl, flags-img]", "needs: [src-rtl, flags-img, xprof]"))
    proc = _dfm(cov_leaf, "profile", "--sim", "xcm", "--prof", "time")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    with open(cov_leaf / "rundir" / "leaf.img" / "prof.json") as fp:
        assert json.load(fp) == {"mode": "time", "deep": {"xprof": True}}
    assert (cov_leaf / "rundir" / "leaf.run-a" / "xprof_category.txt").is_file()
    with open(cov_leaf / "rundir" / "leaf.profile" / "prof_report.json") as fp:
        assert json.load(fp)["runs"] == 2
