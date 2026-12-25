<p align="center"><img src="assets/saturncad-precision-hero.svg" alt="SaturnCAD — editable 2D CAD and evidence-led verification" width="100%"></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1683b8?style=flat-square" alt="MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/Python-3.10%2B-1683b8?style=flat-square" alt="Python 3.10+"></a>
  <a href="SKILL.md"><img src="https://img.shields.io/badge/Agent-Codex-1683b8?style=flat-square" alt="Codex"></a>
  <a href="https://github.com/Haruhi764/SaturnCAD-Skill/stargazers"><img src="https://img.shields.io/github/stars/Haruhi764/SaturnCAD-Skill?style=flat-square" alt="Stars"></a>
  <a href="https://github.com/Haruhi764/SaturnCAD-Skill/forks"><img src="https://img.shields.io/github/forks/Haruhi764/SaturnCAD-Skill?style=flat-square" alt="Forks"></a>
</p>

<h1 align="center">SaturnCAD-Skill — AI CAD Automation &amp; Automatic CAD Drawing</h1>

<p align="center"><strong>Don't just draw. Verify with evidence.</strong></p>

<p align="center"><a href="README.md">中文</a> · <a href="SKILL.md">Agent Skill</a> · <a href="references/v11.md">Workflow</a> · <a href="references/validation.md">Validation</a> · <a href="CHANGELOG.md">Changelog</a></p>

SaturnCAD is an open-source CAD automation skill for Codex, combining editable 2D DXF drafting, scoped drawing revisions and evidence-driven engineering QA (OQA). It can publish native DWG and PDF through supported full AutoCAD on Windows. Its Python DXF workflow does not require AutoCAD.

[Quick start](#quick-start) · [Drawing portfolio](#drawing-portfolio) · [Evidence-driven engineering](#evidence-driven-engineering) · [Scope and limitations](#-scope-and-limitations) · [Evidence index](references/evidence-index.md)

## 1.5.0 · Dimension fidelity across edits and reopens

In a mixed-unit AutoCAD 2023 test, a plate modelled in metres retained its 200 mm and 100 mm labels after editing, restoring, saving and reopening. A separate A-02 test compared all 12 rotated dimensions against a refresh-only control. Initial regeneration can still change text gaps. See [evidence and limits](references/engineering-compatibility.md).

Both detail crops come from reopened DXF layouts. The same 16 spans retain all 32 witness coordinates and the 652 mm overall width. Adjacent tier changes drop from 15 to zero for this chain. That number describes one alignment property, not whole-drawing quality.

![Dimension chain before and after a constrained layout pass](assets/engineering/chain.png)

[Install 1.5.0](references/engineering-preview.md) · [Original fixtures](examples/engineering/README.md) · [Engineering scope](references/engineering-matrix.md) · [Architecture](references/engineering-architecture.md) · [A/B measurements](references/performance.md) · [Validation boundaries](references/engineering-compatibility.md)

SaturnCAD can reload a DXF to check whether linear dimensions regenerate in place with the intended readings. It also traces edit dependencies and checks multiple viewports and glyph outlines. Engineering approval remains independent.

**V1.2.0** adds bounded native jobs, hash-verified checkpoints, acceptance profiles for five drawing disciplines, and page-by-page print comparison. See [installation and compatibility](references/install-v12.md).

**V1.3.0 — Engineering Reliability & Intelligent Dimensioning Update** ships the OmniGB catalog and five drafting profiles. Plan selected dimensions and leaders around hatch regions and extension-line conflicts, then use OQA to check measurements, dimension chains, text, sheets, and process links. The release supports five model units, editable CAD entities, and vector PDF extraction and overlays. Engineering inputs, clause applicability, and sign-off require professional review. [Installation and drafting QA](references/drafting-v13.md)

See the [OmniGB audit and compatibility matrix](references/omnigb-rc1-audit.md) for the tested AutoCAD scope and limits of dimension associativity.

## Drawing showcase

<p align="center"><img src="assets/SaturnCAD-light(1).gif" alt="SaturnCAD automated flange drafting showcase" width="100%"></p>

<p align="center"><sub>Actual SaturnCAD-generated DXF geometry, animated replay with OQA evidence; not a live AutoCAD recording.</sub></p>

## Drawing portfolio

Native AutoCAD 2023 plots reproduced from synthetic repository inputs. Click either drawing to inspect the original preview.

| 01 / Transmission shaft | 02 / Boss flange |
| :---: | :---: |
| [![Stepped shaft engineering drawing](examples/previews/shaft-c.png)](examples/previews/shaft-c.png) | [![Flange engineering drawing](examples/previews/flange-b.png)](examples/previews/flange-b.png) |
| 240 mm overall · 5 lands · keyway and sections | Ø160 mm · Ø50 bore · 6 × Ø12 on PCD 120 |
| [Source parameters](examples/shaft-c.json) · [Validation](references/validation.md) | [Source parameters](examples/flange-b.json) · [Validation](references/validation.md) |

Other practical work includes industrial layouts, process diagrams and roof drainage plans. Private client drawings are not published.

## Evidence-driven engineering

<p align="center"><img src="assets/saturncad-evidence-crystal.svg" alt="Evidence-driven CAD: geometric measurement, acceptance gates and traceable delivery" width="100%"></p>

A drawing can look right while its dimensions are wrong. SaturnCAD verifies measured geometry against reviewed requirements, rather than trusting the drawing's appearance or the agent's own assessment.

| Evidence layer | Verification |
| :--- | :--- |
| **01 / Geometry & dimensions** | Entity structure, coordinates, lengths, radii, closure and measured dimensions versus displayed values. |
| **02 / Native CAD & publication** | DWG reopening, reversible editing, DXF readback, PDF structure, paper size and independent replot comparison. |
| **03 / Traceability & review** | Artifact hashes, visual evidence and unresolved engineering requirements. |

**A hard failure cannot be offset by a high score. Missing required evidence remains pending.** Automated checks do not replace professional engineering review.

`publish` produces candidate files. Formal delivery requires [operator-controlled approval](references/release-authority.md), with a pinned reviewer policy, exact artifact hashes and a single-use challenge. See the [third-round evidence and limits](references/engineering-evolution-round3.md).


### Designed to detect failure, not just produce output

| What can go wrong | How SaturnCAD checks it |
| --- | --- |
| A dimension label is correct but its geometry is not | Compare measured native geometry with the reviewed contract. |
| A requested edit changes unrelated entities | Compare same-lineage drawings against the allowed revision scope. |
| A previously approved drawing is modified | Bind review evidence to artifact hashes; stale evidence cannot authorize delivery. |
| AutoCAD stalls or returns an invalid artifact | Bound native execution, preserve checkpoints and require host review before circuit reset. |

These are implemented regression scenarios, not new performance claims. See the [public evidence index](references/evidence-index.md) for source parameters, relevant test files and verification boundaries.

#### V1.2.0 · Recorded evidence

| **43** offline tests | **AutoCAD 2023** | **5** acceptance profiles |
| :---: | :---: | :---: |
| Release record · Windows / Python 3.12 | Native bracket smoke test | Mechanical · Civil · Architecture · Food process · Workshop layout |

[Validation records](references/validation.md) · [Acceptance rules](references/acceptance-v12.md) · [Live CI status](https://github.com/Haruhi764/SaturnCAD-Skill/actions)

## Features

- Architectural and civil 2D drafting: grids, walls, openings, components and annotations.
- Mechanical drafting: stepped shafts, flanges, sections, keyways, chamfers and tolerances.
- Scoped DXF revisions, comparisons and OQA checks.
- Native DWG and PDF publication with supported Windows AutoCAD.

## 📌 Scope and limitations

> **Important | Read before use**
>
> SaturnCAD is a 2D CAD drafting assistant for AI agents, not an autonomous engineering design system. It is best suited to tasks with a defined drawing target, dimensions and output format. Open-ended engineering design requires a reviewed design scheme and professional input.

| Level | Typical task (illustrative quantities only) | Current scope |
| :--- | :--- | :--- |
| L1 · Basic | One simple part, one view, basic dimensions | 🟢 Priority for reliability |
| L2 · Routine | 1–3 routine views, dimensioned redraws, layer organization, simple plans | 🟢 Recommended |
| L3 · Combined | Multiple views, equipment layouts (e.g. 10–30 units), process diagrams | 🟡 Conditional; split when useful |
| L4 · Complex | Interdependent construction sheets, large site layouts, specialist component libraries | 🟠 Exploratory; reliable delivery not promised |
| L5 · Engineering design | Autonomous design from scratch, structural calculations, simulation, comprehensive code compliance | 🔴 Outside current scope |

The quantities illustrate task scale; **they are not benchmarked capacity limits, success rates or delivery guarantees**. Complexity also depends on geometry, input completeness, discipline requirements and human involvement. Acceptance coverage for a drawing category does not establish autonomous design capability for that discipline.

- **Inputs:** Provide clear references, key dimensions and units, target format, and the content to preserve or change. Do not invent missing critical parameters.
- **Environment:** Model capability, agent platform, CAD version, permissions and plotting configuration affect outcomes. Other platforms and versions are not automatically validated; see [recorded validation](references/validation.md).
- **Delivery:** First-pass success, fixed runtime and token usage are not guaranteed. Automated checks do not replace professional review; drawings for construction, manufacturing or engineering safety require qualified review.
- **Feedback:** Drafting errors, runtime faults and inefficiencies within core scope remain defects to investigate. Out-of-scope requests are evaluated separately. Scope boundaries are not an excuse for existing defects.

## Quick start

Use a dedicated Python 3.10+ environment. Install the base package for DXF, add `intake` for PDF checks, and add `autocad` when using a licensed full Windows AutoCAD for native DWG and plotting. Run `python -m saturncad doctor --workspace .` before the first native job. See the [installation and diagnostics guide](references/install-v12.md).

See the [1.5.0 installation and rollback guide](references/engineering-preview.md).

**Using Codex? Start here.**

1. Extract the [current SaturnCAD source ZIP](https://github.com/Haruhi764/SaturnCAD-Skill/archive/refs/heads/main.zip) into a new directory. Open the folder containing `SKILL.md` and `pyproject.toml`.
2. Install in a fresh Python 3.10+ environment with the [installation guide](references/engineering-preview.md). Run `python -m saturncad doctor --workspace .`.
3. Enable this Skill folder and its interpreter together. Keep the previous pair for rollback.

**Naming change.** Historical releases retain their original archive names, module names and checksums. Follow the bundled instructions for those releases. The `saturncad` commands below apply to the current source tree.

[Download release](https://github.com/Haruhi764/SaturnCAD-Skill/releases/tag/v1.5.0) · [Install / upgrade / rollback](references/engineering-preview.md) · [LT experimental guide](references/lt-compatibility.md)

<details>
<summary><strong>Developer walkthrough — build, check and publish a reproducible drawing</strong></summary>

From the extracted 1.5.0 source on Windows, use a separate Python 3.10+ environment. The final step requires a licensed, available native host and permission to run the job.

```bash
py -3 -m venv .venv-saturncad
.venv-saturncad/Scripts/python.exe -m pip install ".[intake,autocad]"
.venv-saturncad/Scripts/python.exe -m saturncad mechanical examples/shaft-c.json job.json
.venv-saturncad/Scripts/python.exe -m saturncad build job.json drawing.dxf
.venv-saturncad/Scripts/python.exe -m saturncad oqa drawing.dxf --job job.json --domain mechanical --mode standard
.venv-saturncad/Scripts/python.exe -m saturncad publish job.json drawing.dxf publication --verify-native
```

</details>

The base package supports DXF without AutoCAD. PDF and image intake use the `intake` extra; native DWG/PDF requires licensed full Windows AutoCAD and suitable plot settings. Poppler is required for render comparison. Native delivery still requires visual and engineering review.

## Compatibility at a glance

See the [compatibility matrix](references/engineering-compatibility.md) for evidence and limitations.

| Environment | Status |
| --- | --- |
| Python DXF workflow | Implemented; no AutoCAD required |
| Full AutoCAD 2023 on Windows | Native edit and restore checks on the A-02 elevation and mixed-unit plate. Drawing approval remains independent |
| AutoCAD 2021 / other versions | Native verification pending |
| AutoCAD LT | Experimental DXF exchange; native LT 2027 verification pending |
| macOS | Native Windows COM route unavailable; local DXF workflow not independently verified |

## Frequently asked questions

<details>
<summary><strong>Can I use SaturnCAD without AutoCAD?</strong></summary>

Yes, for the Python-based editable DXF workflow. Native DWG/PDF publication is a separate workflow requiring a supported Windows AutoCAD installation.

</details>

<details>
<summary><strong>Can it revise existing drawings?</strong></summary>

Scoped revisions of supported DXF entities and same-lineage drawing comparisons are implemented. Arbitrary legacy DWG editing and preservation of all proprietary objects are not guaranteed.

</details>

<details>
<summary><strong>Does it support simulation, 3D assembly, BIM or CNC?</strong></summary>

These are not established capabilities of the current release. SaturnCAD focuses on editable 2D drawings and their verification.

</details>

## Roadmap

- [x] AutoCAD 2D drafting and verification
- [ ] AutoCAD LT compatibility (Experimental opt-in DXF exchange, LT 2027 native verification pending)
- [x] SolidWorks modeling and assembly — [standalone OmniSolidWorks Skill](https://github.com/Haruhi764/OmniSolidWorks-Skill)
- [ ] Revit BIM modeling

Planned integrations are not part of the current release. See [validation](references/validation.md) for tested scope.

## Feedback and contributions

Open an [issue](https://github.com/Haruhi764/SaturnCAD-Skill/issues) with your software version and a sanitized reproduction. See the [existing workflow](references/v11.md), [V1.2 acceptance guide](references/acceptance-v12.md) and [contribution guide](CONTRIBUTING.md). AutoCAD LT users are invited to try the [Experimental kit](references/lt-compatibility.md). Engineering judgment requires human review.

[MIT license](LICENSE) · [Third-party provenance](references/provenance.md). Star the project if you find it useful.


## Community & Support

<p align="center"><img src="assets/saturncad-community-card.svg" width="560" alt="SaturnCAD official QQ community — 313181842"></p>

**SaturnCAD official QQ technical community — `313181842`**

Join the group for installation questions, bug reports, compatibility testing and feature suggestions. For reproducible issues, please also use [GitHub Issues](https://github.com/Haruhi764/SaturnCAD-Skill/issues), including your CAD version, operating system and sanitized examples. Do not share confidential drawings or license information.

---

<p align="center"><img src="assets/saturncad-precision-crystal.svg" width="96" alt="SaturnCAD logo"></p>
<p align="center"><strong>SaturnCAD · Draft / Verify / Deliver</strong></p>
<p align="center"><a href="CONTRIBUTING.md">Contribute</a> · <a href="https://github.com/Haruhi764/SaturnCAD-Skill/issues">Report an issue</a> · <a href="https://github.com/Haruhi764/SaturnCAD-Skill/releases">Releases</a></p>

## Related projects · 2D drafting and 3D modeling

| <img src="assets/saturncad-precision-crystal.svg" width="88" alt="SaturnCAD"> | <a href="https://github.com/Haruhi764/OmniSolidWorks-Skill"><img src="https://raw.githubusercontent.com/Haruhi764/OmniSolidWorks-Skill/main/assets/brand/omnisw-logo.svg" width="88" alt="OmniSolidWorks"></a> |
| :---: | :---: |
| **SaturnCAD** | **[OmniSolidWorks](https://github.com/Haruhi764/OmniSolidWorks-Skill)** |
| 2D engineering drawings · Draft / Verify / Deliver | 3D mechanical design · Model / Assemble / Verify |

The [update center](references/update-center.md) checks for releases. Use the installation ZIP or wheel for this version. Production-signed managed installation is unavailable.
