# Halo stack pilot

This branch exercises the English tests on Halo (gfx1151). Each row has separate
Linux and Windows targets. No version has been promoted. No GPU result is available.

| Playbook | Install profile | Linux | Windows |
| --- | --- | --- | --- |
| pytorch-rocm-llms | Shared ROCm 10.2.0 wheel set | Unverified | Unverified |
| pytorch-finetuning | Same base, separate dependencies | Unverified | Unverified |
| unsloth-llms-finetuning | Isolated ROCm 7.14.0 and a fixed Git revision | Unverified | Unverified |

The [first branch hardware request](https://github.com/amd/playbooks/actions/runs/52684720683)
was refused before allocation (`403 no_matching_rule`). The branch needs a trusted
dispatch path to collect lab results. The pilot does not change trust settings.
Other devices, translations and Halo Box are outside this coverage.

## Try it without hardware

Use the **Test Playbooks (OrchestrAI)** workflow on this branch with
`stack_mode=plan`, or run the following from a clean checkout with Python 3.12 and
PyYAML. The first two commands use local files. The last two use public indexes.

```sh
python -X utf8 .github/scripts/stack_pilot.py --out stack-results/plan.json
python -X utf8 -m unittest discover -s .github/scripts -p "test_stack*.py" -v
python -X utf8 .github/scripts/stack_candidate.py --abi cp312 --out stack-results/candidate.json
python -X utf8 .github/scripts/stack_build.py --out stack-results/wheels --verify-repeat
```

The plan resolves README step selection from the checked-out commit for all six
targets. [pilot.json](pilot.json) supplies the pilot's install commands. Only
the in-memory test blocks change. The guides and ordinary CI retain their
existing instructions. The shared consumers install fsspec 2025.9.0 before
the AMD wheels to respect fine-tuning's upper bound.

The preview finds the newest non-yanked numeric releases common to the two
platforms on the pinned ROCm line. It considers CPython and py3 wheels.
`candidate.json` lists affected targets. This is an availability check.
Dependency resolution, transitive hashes, host tests and a clean replay are
still required. Changes to the ROCm line need a reviewed source archive hash.

The ROCm metapackage selects dependencies at build time. The builder pins the
[AMD source](https://stable.repo.amd.com/rocm/whl-next/rocm/), setuptools and
wheel by SHA-256, sets `ROCM_SDK_TARGET_FAMILY=gfx1151`, builds offline after
fetching those inputs and checks wheel metadata. Each hosted OS builds twice
and compares within that OS. The offline test installs small synthetic wheels,
checks a bad hash, exercises a shared module via a .pth file, rejects a
conflicting dependency and checks the original module is unchanged. Live
jobs use independent venvs. The shared-environment experiment does not
establish GPU reuse, read-only system ACLs, or speedups.

## Record an observation

The default mode is `off`. On a trusted ref use `record`, `device=halo`,
an explicit comma-separated list of the playbook IDs above, one OS, English
(empty locale), API reporting and one machine. Select a single ID if the
controller places the requested playbooks in different batches. The workflow
uses its own commit. A plan cannot allocate a machine. Record mode cannot open
issues. No scheduled run or PR uses the pilot.

1. The controller rejects an empty or different batch. The runner rejects a
   pre-existing venv. Each playbook installs its own packages. Host software
   and provisioning are managed separately. The probe checks venv isolation,
   the torch import location, HIP, a GPU operation, driver and pip consistency.
2. Each execution emits a bounded, checksummed record in its job output.
   Raw pip reports are temporary. The collector keeps only approved fields
   and looks up the counted native job, execution and attempt. A missing,
   duplicated or truncated frame prevents verification. Checksums detect
   transport damage. They cannot authenticate the producer.
3. The batch artifact contains `<playbook>/bom.json` when collected. The
   workflow also produces `stack-report.json` and a summary. An
   `observed_pass` requires matching source, dispatch, step list, installed
   versions, GPU checks and a first-attempt native pass. Missing evidence,
   reruns and unresolved failures remain unverified. An invalid selection
   or malformed artifact fails the check.

## Reproduce a reviewed observation

Check out the exact recorded commit. Use a reviewed, first-pass shared-profile
BOM and the dispatch marker from that run. The example expects the same OS,
Python patch version, ABI, driver, kernel and GPU. Use paths that do not exist.

```sh
python .github/scripts/stack_replay.py --bom bom.json --dispatch stack-pilot/record/RUN_ID/ATTEMPT --out replay.json --venv replay-env
```

Omit `--venv` to draft only. Add `--wheelhouse DIR` for an offline set
including the locally built ROCm wheel. Otherwise the command rebuilds that
wheel and uses PyPI and AMD stable. Every non-seed distribution must have a
matching wheel hash. The replay checks the complete environment including
the interpreter's pip and setuptools seed. Git and untracked source builds
are held for separate build verification. The legacy Unsloth profile is
record-only. Review the source of any artifact before installing packages.

## Limits before automation

[Policy checks](../.github/scripts/stack_policy.py) are exercised with fixtures.
They model known-good PR and weekly replay, nightly skip and hold decisions,
and a fresh known-good control after a failed candidate. A control must have a
different workspace and run, the same host, image, interpreter and workload,
and the expected lock. A passing control implicates the candidate. Two failures
also implicate the baseline. Incomplete pairs are inconclusive.

The shared gate compares all four consumer/OS results to the proposed hashes
and clean inventories, including a common ROCm and PyTorch set on each OS.
It never authorizes a merge. The branch has no known-good seed, trusted
release store, live matched pairs, or automated promotion. Before enabling
those, verify evidence transport on real machines, replay the full workloads,
bind image and runner provenance, and validate the proposed tree from a
separate trusted controller. Keep the prior verified release for rollback.
