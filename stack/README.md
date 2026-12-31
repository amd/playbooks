# Playbook stack pilot

The [original Halo Linux validation](https://github.com/amd/playbooks/actions/runs/53021181458)
passed nine inference and thirteen fine-tuning steps. It recorded one installation
and one reuse of the same base in separate app environments. This observation
applies to that commit only. Check each subsequent run's stack report for its
own GPU evidence. No version has been promoted.

## Run the English suite

On `saman/stack-pilot` use the manual **Test Playbooks (OrchestrAI)** workflow
with `stack_mode=suite`, `stack_layout=shared`, `stack_set=current`, `platform=all`,
`machines_per_hw_group=1`, `windows_driver=public`, `reporting=api` and
`playbook_ref` set to the branch's exact commit SHA. Leave the locale, playbook
and device filters empty. The controller checks eligible English combinations
against the repository before requesting hardware. It starts one batch inside
each serial matrix job. Retries are disabled. Ordinary scheduled and PR runs
retain their previous behavior.

Only `pytorch-rocm-llms` and `pytorch-finetuning` receive the shared installer.
The other workloads run their guide steps, including Unsloth on its independent
ROCm line. Their native results appear as `guide` in `stack-report.json`.
A passing guide cannot qualify a shared installation. Missing results,
incomplete pairs, two cold installs and unverified GPU checks fail the suite.
Existing eligibility, RAM restrictions and unsupported combinations still apply.
The Zenith guide uses the configured Windows image and has no shared PyTorch claim.

| Device | Exact wheel target | Platforms |
| --- | --- | --- |
| Halo and Gorgon Halo | gfx1151 | Linux and Windows |
| Strix | gfx1150 | Linux and Windows |
| Krackan | gfx1152 | Linux and Windows |
| RX 7900 XT | gfx1100 | Linux and Windows |
| RX 9070 XT and R9700 | gfx1201 | Linux and Windows |

The exact GPU targets follow [the PyTorch guide](../playbooks/dependencies/pytorch.md).
[Device pins](device-lock.json) replace only the ROCm metapackage, device SDK
and device-specific torch and torchvision wheels in the current hosted lock.
Each platform has its own wheel hashes and complete dependency digests.
The package versions and application dependencies stay fixed. To update a GPU
target, inspect the exact torch and torchvision extras, hash their native wheels
and the SDK from the same AMD index, rebuild the pinned ROCm source with the
matching `ROCM_SDK_TARGET_FAMILY` on each OS and recompute both complete digests.
A changed input requires fresh hardware verification. Candidate testing and
the isolated Unsloth lock remain scoped to Halo.

## Interpreter and trust

The [first authorized Linux run](https://github.com/amd/playbooks/actions/runs/52842344279)
stopped before installing PyTorch because the lab image supplied Python 3.12.3.
Linux record and replay jobs now use a temporary, SHA-256-verified CPython build
from actions/python-versions for Ubuntu 24.04 x86-64. The pilot verifies Python
3.12.16 and pip 25.0.1 against the hosted lock before installing any packages.
The system interpreter and ordinary playbook environments stay unchanged.
Windows uses the locked 3.12.10 environment. For source downloads it loads
pip's public CA bundle alongside system certificates and still requires TLS
verification, hostname validation and the pinned SHA-256.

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
conflicting dependency and checks the original module is unchanged. The
cross-platform integration test also checks a second app venv, one base installation,
package origins and rejection of a modified base. Hardware evidence and
elapsed-time savings require separate measurement.

## Install the actual packages without lab access

Select `stack_mode=resolve` for the manual workflow. This is a larger check
than `plan`. Each shared-profile job downloads several GB of wheels and uses
disposable Python 3.12 environments. It has read-only repository permissions.
It does not contact the lab. Use the `stack-compatibility` artifact for
the cross-platform summary and the `stack-installs` artifacts for individual
package versions and SHA-256 hashes.

1. Resolve a common base on each OS. Constrain each consumer to that base.
   Keep its other packages fixed for the candidate. Only a changed AMD group
   triggers the second trial. Fetch the selected native AMD wheels from
   AMD and ordinary packages from PyPI. Check names and versions against
   each wheel's metadata.
2. Install the exact, hash-pinned wheels offline in clean venvs. Then install
   one base, make its files read-only, and expose it via a .pth file to a
   separate venv for each consumer. Verify the installed inventory, import
   locations, dependency consistency, rejection of `torch<2.12` and all
   base file hashes after each consumer. Times for the shared trials exclude
   the initial base install. The read-only flags do not provide a security
   boundary.
3. For Unsloth, build the ROCm 7.14.0 package and the archive of the exact
   Git commit in independent builder venvs. Verify archive and build tool
   hashes first. This profile uses gfx11 device support and rocm-bootstrap
   0.1.0 from the legacy index. Its Git revision excludes datasets 4.4.x,
   which the Windows fine-tuning playbook needs. Keep its inventory
   independent of the shared base.
4. Check a CPU tensor operation with ROCm PyTorch separately from package
   consistency. A failed CPU probe stays visible even if the package
   inventory matches. Neither result qualifies as GPU or README evidence.
   Reject missing targets, source drift, conflicting base hashes and any
   unrelated dependency change. The result always has `known_good: null`
   and `promoted: false`.

The current pins are an experimental comparison point. Only a later GPU
run can establish a known-good control.

## Replay the draft locks

[hosted-lock.json](hosted-lock.json) records the exact wheel versions, SHA-256
hashes and interpreter seeds from [the hosted resolution run](https://github.com/amd/playbooks/actions/runs/52688666832).
It contains six current targets and four changed shared targets. It has no
release authority. Linux uses CPython 3.12.16 and Windows uses 3.12.10.

Select `stack_mode=replay` to exercise the runner's two installation steps
for each of those sets. The job creates disposable venvs, checks the source
builds and downloaded wheels against the recorded digests, installs offline
with hash checking, then decodes the emitted package evidence. It checks the
CPU tensor and every installed package. It skips host provisioning, GPU
checks, model downloads and training. A missing or changed wheel blocks the
replay. It never falls forward to another version.

To refresh, run `resolve` from the new source, inspect its plan and inventories,
and download all six artifacts into a clean folder. From that same checkout
generate a new file, review the diff, then rerun `replay` on the proposed tree.

```sh
python .github/scripts/stack_frozen.py export artifacts --run RUN_ID --out proposed-lock.json
```

The exporter recomputes the compatibility report and base hashes. A new
base dependency needs an explicit review of the shared package membership.
No task in this workflow commits or promotes the resulting file.

## Test one shared pair

For a manual **Test Playbooks (OrchestrAI)** dispatch on `saman/stack-pilot`,
select `stack_mode=record`, `stack_set=current`, `stack_layout=shared`,
`playbook_id=pytorch-rocm-llms,pytorch-finetuning`, `device=halo`,
`platform=linux`, English (empty locale), API reporting and one machine.
The Halo pair fits one 128 GB batch. Substitute a device and OS from the table above for other pairs. This mode disables the controller's
automatic retry. A single compatible ID can also use the cache.

1. The first consumer on a cold machine installs the locked base wheels
   into one private, read-only site-packages directory. Its key covers the
   interpreter, pip, target and every base wheel version and SHA-256. A file
   lock serializes creation and a rename publishes the finished directory.
   A new PyTorch build gets a new directory. An app-only change reuses the base.
2. Each playbook still gets its own pinned Python and fresh venv. A local
   `.pth` processes the base's site directory, including ROCm bootstrap.
   Only the application wheels go into that venv (31 for inference, 48 for
   fine-tuning in the current Linux lock). No system packages are inherited.
3. A cache hit verifies the install receipt and tree hashes before attachment.
   The runner checks all package locations, versions and dependencies before
   the workload, then rechecks origins and base content at the end. The GPU
   probe requires torch to load from the base. The paired report requires
   the same base instance and content, distinct app environments, and at
   least one reuse in the same native run. Two matching cold installs fail.
4. The cache lives in `~/.cache/amd-pb` on the trusted runner.
   A reimaged machine starts cold. Read-only flags and a local receipt detect
   drift but cannot protect against a malicious process with the same UID.
   Keep this opt-in pilot on trusted runners. A damaged entry fails closed.
   No entry is repaired, evicted or promoted by the workflow.

Use the default `stack_layout=clean` for full independent installations,
Unsloth (ROCm 7.14), and release checks on Halo. The shared marker adds
`/shared/` before the lane in the dispatch ID. Shared observations can be
replayed in a clean venv and cannot satisfy the clean candidate gate.

## Record an observation

The default mode is `off`. On a trusted ref use `record`, `device=halo`,
`stack_set=current` or `stack_set=candidate` (shared consumers only),
an explicit comma-separated list of the playbook IDs above, one OS, English
(empty locale), API reporting and one machine. Select a single ID if the
controller places the requested playbooks in different batches. The workflow
uses its own commit. A plan cannot allocate a machine. Record mode cannot open
issues. No scheduled run or PR uses the pilot.

1. The controller rejects an empty or different batch. The runner rejects a
   pre-existing venv. By default each playbook installs its own packages. Host software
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

Check out the exact recorded commit. Use a reviewed, first-pass
BOM and the dispatch marker from that run. The example expects the same OS,
Python patch version, ABI, driver, kernel and GPU. Use paths that do not exist.

```sh
python .github/scripts/stack_replay.py --bom bom.json --dispatch stack-pilot/record/RUN_ID/ATTEMPT/current --out replay.json --venv replay-env
```

Use the actual marker ending in `current` or `candidate` from the execution.
Omit `--venv` to draft only. Add `--wheelhouse DIR` for an offline set
including locally built wheels. Otherwise the command rebuilds the pinned
sources and uses PyPI and the selected AMD index. Every non-seed distribution
must have a matching wheel hash. The replay checks the complete environment
including pip. Both the lab and hosted replay build Unsloth from the
hash-checked archive of its pinned Git commit. The legacy Unsloth profile is
ineligible for promotion. Review the source of any artifact before installing packages.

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
