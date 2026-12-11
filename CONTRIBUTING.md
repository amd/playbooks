<!--
Copyright Advanced Micro Devices, Inc.

SPDX-License-Identifier: MIT
-->

# Contributing a Playbook

We accept new playbook proposals from the community, from AMD partners and
ISVs, and from AMD employees. Every proposal goes through the same AMD review
before any code is written.

The review exists because a playbook is a supported artifact, not a blog post.
Each published playbook runs in CI on real AMD hardware across Windows and Linux,
gets translated into other languages, and is maintained as the underlying tools change.
AMD decides which topics carry that cost, and we would rather tell you no on an
issue than on a pull request you already finished.

This guide covers the whole path, from pitch to merged playbook:

1. [Propose a new playbook](#1-propose-a-new-playbook)
2. [What reviewers look for](#2-what-reviewers-look-for)
3. [Write the playbook](#3-write-the-playbook)
4. [Add tests](#4-add-tests)
5. [Preview and submit](#5-preview-and-submit)

---

## 1. Propose a new playbook

**Do not open a pull request for a new playbook first.** Start with an abstract.

1. **Submit a proposal.** Open a
   [playbook proposal](https://github.com/amd/playbooks/issues/new?template=playbook_proposal.yml).
   It is a short form: a title, a three-to-five sentence abstract, what the
   reader will learn, and the target hardware, operating systems, difficulty,
   and time. Reviewers want a pitch, not a draft.
2. **We review it.** Playbook maintainers read the proposal and label the issue:

   | Label | Meaning |
   |-------|---------|
   | `status::approved` | Go ahead and write it. Open a pull request that links back to the issue. |
   | `status::needs-info` | We have questions. Answer in a comment and we will look again. |
   | `status::declined` | Not one we will publish. The issue is closed with a reason. |

3. **Write it, tests included.** Follow [Write the playbook](#3-write-the-playbook)
   and [Add tests](#4-add-tests) below. **The author writes the tests**, in the
   same pull request. If you need help with them, say so on the issue and we
   will work through it in review.
4. **We test it.** CI runs your tests on AMD hardware through OrchestrAI. Expect
   review comments, and expect to iterate on the hardware combinations you could
   not test yourself.

A pull request that adds a playbook without an approved proposal will be closed
with a pointer back to this page.

---

## 2. What reviewers look for

- **A payoff, not a setup guide.** The reader should see something happen: an
  image appears, a model answers, a server comes alive. If the playbook ends at
  "installation complete," it is not a playbook.
- **It teaches.** Explain why the steps work, not only which buttons to click.
- **It does not duplicate what we have.** Check the
  [published playbooks](README.md#available-playbooks) first. Overlap is fine if
  you can say what this adds.
- **It runs on AMD hardware we can test.** Name the [devices](#device-specific-content)
  the playbook targets, and tell us which of them you can test on yourself. A
  gap is something we plan around, not a reason to leave the device out.
- **Its dependencies are reachable.** Gated models, click-through licenses, and
  paid services are not disqualifying, but they change how we test and how far
  the playbook reaches, so say so up front.
- **It is licensable.** Content must be yours or properly attributed, free of
  anything confidential or under NDA, and publishable under this repository's
  [MIT license](LICENSE).

---

## 3. Write the playbook

### Design principles

Readers should finish a playbook feeling they built something real, learned
something meaningful, and want to explore further.

1. **Create a moment of success.** Readers should *see something happen*: an image appears, a model responds, a server comes alive.
2. **Teach, don't just instruct.** Explain *why* things work, not just which buttons to click.
3. **Spark curiosity.** End with "Next Steps" that open doors to further exploration.
4. **Respect the reader.** Be concise, be clear, and trust them to follow along.

For a well-structured example, see
[`playbooks/core/comfyui-image-gen/README.md`](playbooks/core/comfyui-image-gen/README.md),
and [preview it](#5-preview-and-submit) in the browser to see how the tags render.

### Folder structure

```text
playbooks/
├── core/                    # Essential playbooks for getting started
├── supplemental/            # Additional playbooks for specific use cases
└── backup/                  # Unpublished/draft playbooks
```

Create your folder only once the proposal is labeled `status::approved`. Name it
after the `id` agreed in the proposal, and place it under `core/` or
`supplemental/` as directed in the review.

```text
playbook-id/
├── playbook.json            # Metadata (required)
├── README.md                # Content (required)
├── platform.md              # Platform configuration (required for core, optional for supplemental)
└── assets/                  # Images and files (optional)
```

### `playbook.json`

```json
{
  "id": "my-playbook",
  "title": "My Playbook Title",
  "description": "Brief description for the card (100-150 chars)",
  "time": 45,
  "authors": [
    {
      "name": "First Last",
      "github": "your-handle",
      "github_url": "https://github.com/your-handle",
      "type": "community"
    }
  ],
  "supported_platforms": { "halo": ["windows", "linux"] },
  "tested_platforms": { "halo": ["windows", "linux"] },
  "difficulty": "intermediate",
  "published": true,
  "tags": ["tag1", "tag2"]
}
```

| Field | Required | Description |
|-------|----------|-------------|
| `id` | Yes | Must match the folder name |
| `title` | Yes | Display title |
| `description` | Yes | Card description (100–150 characters) |
| `time` | Yes | Completion time in minutes |
| `authors` | Yes | List of credited authors (see below) |
| `supported_platforms` | Yes | Device → OS map controlling which platforms and devices appear in the UI |
| `tested_platforms` | No | Device → OS map of CI-tested combinations, e.g. `{ "halo": ["windows", "linux"], "krk": ["linux"] }` |
| `required_platforms` | No | Subset of `tested_platforms` where a CI failure blocks merges |
| `published` | Yes | Set `true` to show on the website |
| `published_date` | Auto | `YYYY-MM-DD`, stamped by CI from git history. **Do not hand-edit** |
| `difficulty` | No | `"beginner"`, `"intermediate"`, or `"advanced"` |
| `isNew` | Auto | `true` on the 3 most recently published playbooks, set by CI. **Do not hand-edit** |
| `isFeatured` | No | Displays prominently at the top |
| `tags` | No | Keywords for filtering |

**Authors.** `authors` is a list so a playbook can credit co-authors. Each entry has:

| Key | Description |
|-----|-------------|
| `name` | Display name, e.g. `"Daniel Holanda"` |
| `github` | GitHub handle, or `null` |
| `github_url` | Full profile URL, or `null`. Must match `github` (both set or both null) |
| `type` | `"amd"` for AMD authors, `"community"` for external contributors |

**Dates are automatic.** The Playbook Metadata workflow stamps `published_date`
from the first commit that added the playbook (set once, never changed), then
sets `isNew` on the 3 most recently published playbooks. Leave both out; CI fills
them in after merge. There is no "last updated" field: the site shows
**Last validated** per device, from CI runs on real hardware.

### `README.md`

Write the playbook content in Markdown. Images, tables, and code are supported.

| Section | Content |
|---------|---------|
| **Overview** | What is this tool? Why is it exciting? (2–3 sentences) |
| **What You'll Learn** | 3–5 concrete outcomes |
| **Getting Started** | First hands-on step: get readers into the tool quickly |
| **Core Concepts** | Teach the mental model (tables and diagrams help) |
| **Main Activity** | Where readers reach the payoff moment |
| **Next Steps** | 3–5 paths forward, with links to resources and official documentation |

**Writing tips**

- List prerequisites up front. Don't surprise readers mid-playbook.
- Include expected output so readers know what success looks like.
- Keep code blocks copy-friendly (no `$` or `>` prompts).
- Follow the [AMD Branding Guide](playbooks/AMD_BRANDING_GUIDE.md): full product
  name with ™ on first mention, the approved short form after that, and
  `\u2122` instead of a literal ™ in JSON files.

#### OS-specific content

Use HTML comments to mark platform-specific sections. Content outside `@os` tags
is always shown. Tag only the parts that differ.

```markdown
<!-- @os:windows -->
Windows-only content
<!-- @os:end -->

<!-- @os:linux -->
Linux-only content
<!-- @os:end -->
```

#### Device-specific content

Use `@device` tags for instructions that apply to specific hardware. Comma-separate
IDs to target several devices. Content outside `@device` tags is always shown;
`<!-- @device:all -->` marks content for all devices explicitly. A device
selector appears on the playbook page when `@device` tags are present.

```markdown
<!-- @device:halo -->
Ryzen AI Max+ only
<!-- @device:end -->

<!-- @device:rx7900xt,rx9070xt,r9700 -->
Discrete Radeon GPUs
<!-- @device:end -->
```

| Device ID | Hardware | Product Name |
|-----------|----------|--------------|
| `halo_box` | STX Halo | AMD Ryzen™ AI Halo Developer Platform |
| `halo` | STX Halo | AMD Ryzen™ AI Max+ |
| `grgh_box` | Gorgon Halo | AMD Ryzen™ AI Max+ 400 Series (Gorgon Halo Box) |
| `grgh` | Gorgon Halo | AMD Ryzen™ AI Max+ 400 Series |
| `mdsh_box` | Medusa Halo | AMD Ryzen™ AI Max+ 500 Series (Medusa Halo Box) |
| `mdsh` | Medusa Halo | AMD Ryzen™ AI Max+ 500 Series |
| `stx` | STX Point | AMD Ryzen™ AI 300 HX |
| `krk` | Krackan Point | AMD Ryzen™ AI 300 |
| `grgp` | Gorgon Point | AMD Ryzen™ AI 400 HX |
| `mdsp` | Medusa Point | AMD Ryzen™ AI 500 HX |
| `rx7900xt` | Radeon RX 7900 XT | AMD Radeon™ 7000 Series Graphics |
| `w7900` | Radeon PRO W7900 | AMD Radeon™ PRO W7900 |
| `rx9070xt` | Radeon RX 9070 XT | AMD Radeon™ 9000 Series Graphics |
| `r9700` | Radeon AI Pro R9700 | AMD Radeon™ 9000 Series Graphics |

<details>
<summary><b>Maintainers: device tags vs. tested hardware</b></summary>

Some device IDs above are declared for upcoming hardware (the Gorgon
`grgh_box`/`grgp` and Medusa `mdsh_box`/`mdsh`/`mdsp` tags) but have no CI
machines yet. A tag can be *recognized* everywhere without being *tested*. CI
runs every playbook on OrchestrAI machines
(`.github/workflows/test-playbooks-orchestrai.yml`); a device is tested only once
OrchestrAI has machines for it. When the hardware arrives, wire a new tag up in
this order:

1. **Recognition and display** (already done for the tags above):
   - `CONTRIBUTING.md`: the device table above
   - `.github/scripts/run_playbook_tests.py`: `VALID_DEVICES`
   - `.github/orchestrai-config.yml`: `device_families` (and `device_to_gfx` once the gfx target is known)
   - `.github/ISSUE_TEMPLATE/*.yml`: the hardware dropdowns
   - `website/src/types/playbook.ts` and the dashboard route/label files (internal preview only)
2. **Once OrchestrAI has machines for it** (this is what schedules CI jobs):
   - the `ORCHESTRAI_DEVICE_TAGS` repository variable: the device's machine tags
   - each playbook's `playbook.json`: add the tag under `tested_platforms` (and `required_platforms` if it should gate merges)

A device missing from `ORCHESTRAI_DEVICE_TAGS` is left out of every run, so
declaring it in `tested_platforms` early tests nothing until its machines exist.

</details>

#### Shared content tags

These tags pull in shared content from `playbooks/dependencies/`. Both reference
items defined in `registry.json`.

| Tag | Purpose | Display |
|-----|---------|---------|
| `@require` | Pre-installed software | Collapsible dropdown (optional info) |
| `@setup` | System configuration steps | Displayed directly (required steps) |

Use `@require` for software that comes pre-installed on the AMD Ryzen™ AI Halo
Developer Platform. It shows a green checkmark that expands to manual
installation instructions:

```markdown
<!-- @require:comfyui -->
<!-- @require:comfyui,pytorch -->   <!-- multiple dependencies in one dropdown -->
```

Use `@setup` for configuration steps readers need to perform:

```markdown
<!-- @setup:memory_config -->
```

### `platform.md`

Documents pre-installed software, model paths, and platform-specific
prerequisites. **Required for `core` playbooks**, which assume dependencies are
pre-installed; optional for `supplemental`. See
[`playbooks/core/comfyui-image-gen/platform.md`](playbooks/core/comfyui-image-gen/platform.md).

### Assets

Reference images with relative paths, and include screenshots at key UI moments:

```markdown
![Screenshot](assets/screenshot.png)
```

- Max 500 KB per file
- Formats: PNG, JPEG, GIF, WebP, SVG

---

## 4. Add tests

Tests are not a separate suite. You wrap the playbook's own commands in `@test`
tags, and list the device and OS combinations CI should run under
`tested_platforms` in `playbook.json`. The code readers see is the code CI runs.

### `@test` tags

The HTML comment tags are invisible on the website; the wrapped code stays
visible unless you add `hidden=true` (useful for test-only setup or checks).

````markdown
<!-- @test:id=install-deps timeout=300 -->
```bash
pip install transformers accelerate
```
<!-- @test:end -->
````

| Attribute | Required | Default | Description |
|-----------|----------|---------|-------------|
| `id` | Yes | — | Unique identifier for the test (kebab-case) |
| `timeout` | No | `300` | Maximum execution time in seconds |
| `continue_on_error` | No | `false` | If `true`, a failure won't fail the CI job |
| `hidden` | No | `false` | If `true`, hides the code block on the website |

| Language tag | Execution |
|--------------|-----------|
| `bash`, `sh`, `shell` | PowerShell on Windows, Bash on Linux |
| `cmd`, `batch` | Windows CMD |
| `powershell`, `pwsh`, `ps1` | PowerShell |
| `python` | Python interpreter |

**Platform and device are inferred** from the surrounding tags. A test inside
`<!-- @os:windows -->` runs only on Windows; inside `<!-- @device:halo,stx -->`
only on `halo` or `stx`. A test outside any `@os` or `@device` block runs
everywhere.

**Tests run in README order**, so place prerequisites first:

````markdown
<!-- @os:windows -->
<!-- @test:id=create-venv timeout=60 -->
```cmd
python -m venv myenv
myenv\Scripts\activate.bat
```
<!-- @test:end -->
<!-- @os:end -->

<!-- @test:id=install-deps timeout=300 -->
```bash
pip install transformers torch
```
<!-- @test:end -->

<!-- @test:id=run-script timeout=60 -->
```bash
python run_model.py --help
```
<!-- @test:end -->
````

**Verification-only checks** that shouldn't appear in the playbook use `hidden=true`:

````markdown
<!-- @test:id=verify-scripts timeout=30 hidden=true -->
```python
import os, sys
if not os.path.exists('run_llm.py'):
    sys.exit(1)
```
<!-- @test:end -->
````

### Device-aware values with `@var`

When one test needs a different value per device (a model ID, container tag, or
endpoint), declare a `@var` inside a `@device` block and reference it as `${name}`:

````markdown
<!-- @device:halo,halo_box -->
<!-- @var:id=lemonade_model value="gpt-oss-120b-mxfp-GGUF" -->
<!-- @device:end -->

<!-- @device:stx,krk,rx7900xt,rx9070xt -->
<!-- @var:id=lemonade_model value="gpt-oss-20b-mxfp4-GGUF" -->
<!-- @device:end -->

<!-- @test:id=chat-test hidden=true -->
```bash
curl -s http://127.0.0.1:13305/api/v1/models | grep ${lemonade_model}
```
<!-- @test:end -->
````

Only `${name}` placeholders matching a declared `@var` ID are substituted, so
ordinary shell `$variable` and `${env}` usage is untouched. A `@var` outside any
`@device` block applies to all devices. If a declared placeholder has no value
for the active `--device`, the runner fails with the test ID and var name.

### Best practices

1. **Wrap, don't duplicate.** Tag existing code blocks instead of writing separate test code.
2. **Order matters.** Prerequisites go before the steps that need them.
3. **Keep tests fast.** Most should finish in under 60 seconds; set timeouts to match.
4. **Test the happy path.** Verify the instructions work, not edge cases.

### Run tests locally

Run them before you push:

```bash
python .github/scripts/run_playbook_tests.py --playbook <your-playbook-id> --platform linux
python .github/scripts/run_playbook_tests.py --playbook <your-playbook-id> --platform windows --device halo
```

If you cannot test on a device you want to target, say so in the pull request
rather than leaving the device out.

### What CI does

- A pull request runs the playbooks whose tests it changed on AMD hardware
  through OrchestrAI: one Ryzen APU and one Radeon GPU for each OS the playbook
  is tested on, preferring a device in `required_platforms`.
- A maintainer comments `!orc` on the pull request to run every device in
  `tested_platforms`.
- A pull request from a fork is not tested automatically; a maintainer tests it
  before merging.
- The nightly run tests every playbook on every device in `tested_platforms`.
- Test results are uploaded as artifacts for debugging.

---

## 5. Preview and submit

Install [Node.js 20.19.6](https://nodejs.org/en/blog/release/v20.19.6), then run
the site locally:

```bash
cd website
npm install    # first time only
npm run dev
```

Open `http://localhost:3000/playbooks/<playbook-id>` to check that your OS and
device tags render the way you expect.

When it looks right, open a pull request that links the approved proposal issue.

## Questions

Join the [AMD Developer Discord](https://discord.com/invite/amd-dev).
