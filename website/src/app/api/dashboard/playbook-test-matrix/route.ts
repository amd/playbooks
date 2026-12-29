// Copyright Advanced Micro Devices, Inc.
//
// SPDX-License-Identifier: MIT

import { NextResponse } from "next/server";
import fs from "fs";
import path from "path";
import { loadOrchestraiResults, type OrchestraiResult } from "@/lib/orchestrai-results";

const PLAYBOOKS_ROOT = path.join(process.cwd(), "..", "playbooks");
const CATEGORY_ORDER: Record<string, number> = { core: 0, supplemental: 1, backup: 2 };
const HARDWARE_LABELS: Record<string, string> = {
  halo: "STX Halo",
  halo_box: "Halo Box",
  grgh: "Gorgon Halo",
  grgh_box: "Gorgon Halo Box",
  mdsh: "Medusa Halo",
  mdsh_box: "Medusa Halo Box",
  stx: "STX Point",
  krk: "Krackan Point",
  grgp: "Gorgon Point",
  mdsp: "Medusa Point",
  rx7900xt: "Radeon RX 7900 XT",
  rx9070xt: "Radeon RX 9070 XT",
  r9700: "Radeon AI Pro R9700",
  w7900: "Radeon PRO W7900",
};

type UnsupportedEntry = string | { platform: string; reason?: string };

interface PlaybookMeta {
  id: string;
  title?: string;
  supported_platforms?: Record<string, string[] | undefined>;
  tested_platforms?: Record<string, string[] | undefined>;
  unsupported_platforms?: Record<string, UnsupportedEntry[] | undefined>;
  developed?: boolean;
  published?: boolean;
}

interface PlaybookEntry {
  id: string;
  title: string;
  category: string;
  combinations: string[];
  unsupportedReasons: Record<string, string>;
  developed: boolean;
}

interface CellSummary {
  playbookId: string;
  platform: string;
  arch: string;
  passed: number;
  failed: number;
  skipped: number;
  totalTests: number;
  status: "pass" | "fail" | "not-run" | "interrupted";
  orchestrai: {
    outcome: string;
    runUrl: string;
    jobUrl: string;
    reason: string;
    attempt: number;
    firstOutcome: string;
    required: boolean;
    batchLabel: string;
    coveredBy: string;
  };
}

interface MatrixColumn {
  id: string;
  arch: string;
  platform: string;
  hardware: string;
  os: string;
}

// Higher wins when one playbook appears in several batches of one system.
const OUTCOME_SEVERITY: Record<string, number> = {
  PASSED: 0,
  NOT_RUN: 1,
  INTERRUPTED: 2,
  REPORTING_ERROR: 2,
  FAILED: 3,
  ERROR: 3,
};

function orchestraiStatus(outcome: string): CellSummary["status"] {
  switch (outcome) {
    case "PASSED":
      return "pass";
    case "NOT_RUN":
      return "not-run";
    case "INTERRUPTED":
    case "REPORTING_ERROR": // its result could not be read: not known to have failed
      return "interrupted";
    default:
      return "fail";
  }
}

function normalizePlatform(platform: string): string {
  return platform.toLowerCase() === "windows" ? "windows" : "linux";
}

// Archs that should never be shown as columns in the playbook status matrix.
const EXCLUDED_ARCHS = new Set(["halo_box"]);

function combinationId(arch: string, platform: string): string {
  return `${arch.toLowerCase()}|${normalizePlatform(platform)}`;
}

function isExcludedCombo(comboId: string): boolean {
  return EXCLUDED_ARCHS.has(comboId.split("|")[0]);
}

function combinationLabel(arch: string): string {
  const normalizedArch = arch.toLowerCase();
  return HARDWARE_LABELS[normalizedArch] ?? arch;
}

function parseUnsupportedReasons(
  unsupported: Record<string, UnsupportedEntry[] | undefined> | undefined
): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [device, entries] of Object.entries(unsupported ?? {})) {
    for (const entry of entries ?? []) {
      if (typeof entry === "string") {
        result[combinationId(device, entry)] = "";
      } else if (entry && typeof entry.platform === "string") {
        result[combinationId(device, entry.platform)] = entry.reason ?? "";
      }
    }
  }
  return result;
}

/** Device/OS combos that at least one playbook declares (tested/supported) or marks unsupported. */
function declaredCombos(playbooks: PlaybookEntry[]): Set<string> {
  const comboIds = new Set<string>();
  for (const pb of playbooks) {
    for (const combo of pb.combinations) comboIds.add(combo);
    for (const combo of Object.keys(pb.unsupportedReasons)) comboIds.add(combo);
  }
  return comboIds;
}

function buildColumns(comboIds: Set<string>): MatrixColumn[] {
  const hwOrder = Object.keys(HARDWARE_LABELS);
  return Array.from(comboIds)
    .filter((comboId) => !isExcludedCombo(comboId))
    .map((comboId) => {
      const [arch, platform] = comboId.split("|");
      return {
        id: comboId,
        arch,
        platform,
        hardware: combinationLabel(arch),
        os: platform === "windows" ? "Windows" : "Linux",
      };
    })
    .sort((a, b) => {
      const hwA = hwOrder.indexOf(a.arch);
      const hwB = hwOrder.indexOf(b.arch);
      const hwOrderA = hwA === -1 ? 999 : hwA;
      const hwOrderB = hwB === -1 ? 999 : hwB;
      if (hwOrderA !== hwOrderB) return hwOrderA - hwOrderB;
      if (a.hardware !== b.hardware) return a.hardware.localeCompare(b.hardware);
      return a.os.localeCompare(b.os);
    });
}

function buildRows(
  playbooks: PlaybookEntry[],
  columns: MatrixColumn[],
  byPlaybookAndCombo: Map<string, CellSummary>
) {
  return playbooks.map((pb) => {
    const cells: Record<string, CellSummary> = {};
    for (const col of columns) {
      const existing = byPlaybookAndCombo.get(`${pb.id}::${col.id}`);
      if (existing) cells[col.id] = existing;
    }
    return {
      playbookId: pb.id,
      title: pb.title,
      category: pb.category,
      developed: pb.developed,
      unsupportedReasons: pb.unsupportedReasons,
      cells,
    };
  });
}

function orchestraiCell(r: OrchestraiResult): CellSummary {
  return {
    playbookId: r.playbookId,
    platform: r.platform,
    arch: r.arch,
    passed: r.passed,
    failed: r.failed,
    skipped: r.skipped,
    totalTests: r.totalTests,
    status: orchestraiStatus(r.outcome),
    orchestrai: {
      outcome: r.outcome,
      runUrl: r.runUrl,
      jobUrl: r.jobUrl,
      reason: r.reason,
      attempt: r.attempt,
      firstOutcome: r.firstOutcome,
      required: r.required,
      batchLabel: r.batchLabel,
      coveredBy: r.coveredBy,
    },
  };
}

/** The matrix from an OrchestrAI CI run (test-playbooks-orchestrai.yml), for one locale. */
async function orchestraiMatrix(
  token: string,
  playbooks: PlaybookEntry[],
  runId: number | undefined,
  locale: string
) {
  const loaded = await loadOrchestraiResults(token, runId);
  const comboIds = declaredCombos(playbooks);
  const byPlaybookAndCombo = new Map<string, CellSummary>();
  const locales = new Set<string>([""]);

  for (const r of loaded?.results ?? []) {
    locales.add(r.locale);
    if (r.locale !== locale) continue;
    const comboId = combinationId(r.arch, r.platform);
    comboIds.add(comboId);
    const key = `${r.playbookId}::${comboId}`;
    const prev = byPlaybookAndCombo.get(key)?.orchestrai;
    const prevSeverity = prev ? OUTCOME_SEVERITY[prev.outcome] ?? 3 : -1;
    if ((OUTCOME_SEVERITY[r.outcome] ?? 3) > prevSeverity) {
      byPlaybookAndCombo.set(key, orchestraiCell(r));
    }
  }

  const columns = buildColumns(comboIds);
  return {
    locale,
    locales: Array.from(locales).sort(),
    run: loaded
      ? {
          id: loaded.run.id,
          htmlUrl: loaded.run.html_url,
          createdAt: loaded.run.created_at,
          event: loaded.run.event,
        }
      : null,
    columns,
    rows: buildRows(playbooks, columns, byPlaybookAndCombo),
  };
}

function loadPlaybooks(): PlaybookEntry[] {
  const categories = ["core", "supplemental"];
  const rows: PlaybookEntry[] = [];

  for (const category of categories) {
    const categoryPath = path.join(PLAYBOOKS_ROOT, category);
    if (!fs.existsSync(categoryPath)) continue;
    const folders = fs.readdirSync(categoryPath, { withFileTypes: true });

    for (const folder of folders) {
      if (!folder.isDirectory()) continue;
      const jsonPath = path.join(categoryPath, folder.name, "playbook.json");
      if (!fs.existsSync(jsonPath)) continue;

      try {
        const meta = JSON.parse(fs.readFileSync(jsonPath, "utf-8")) as PlaybookMeta;
        if (meta.published === false) continue;

        let combos: string[] = [];
        const tested = meta.tested_platforms ?? {};
        const testedKeys = Object.keys(tested);

        if (testedKeys.length === 0) {
          const shown = meta.supported_platforms ?? {};
          for (const [device, platformList] of Object.entries(shown)) {
            for (const platform of platformList ?? []) {
              combos.push(combinationId(device, platform));
            }
          }
          if (combos.length === 0) combos = [combinationId("halo", "windows"), combinationId("halo", "linux")];
        } else {
          for (const [device, platformList] of Object.entries(tested)) {
            for (const platform of platformList ?? []) {
              combos.push(combinationId(device, platform));
            }
          }
        }

        combos = Array.from(new Set(combos));

        const unsupportedReasons = parseUnsupportedReasons(meta.unsupported_platforms);

        const developed = meta.developed === true;

        rows.push({
          id: meta.id,
          title: meta.title || meta.id,
          category,
          combinations: combos,
          unsupportedReasons,
          developed,
        });
      } catch {
        // Ignore unreadable playbooks
      }
    }
  }

  rows.sort((a, b) => {
    const categoryDiff = (CATEGORY_ORDER[a.category] ?? 99) - (CATEGORY_ORDER[b.category] ?? 99);
    if (categoryDiff !== 0) return categoryDiff;
    return a.title.localeCompare(b.title);
  });

  return rows;
}

export async function GET(request: Request) {
  const token = process.env.DASHBOARD_GITHUB_TOKEN?.trim();
  if (!token) {
    return NextResponse.json(
      {
        error:
          "DASHBOARD_GITHUB_TOKEN is not set. Add it in website/.env.local with repo Actions read access.",
      },
      { status: 500 }
    );
  }

  const { searchParams } = new URL(request.url);
  const runIdParam = searchParams.get("run_id");
  const runId = runIdParam ? parseInt(runIdParam, 10) : undefined;

  try {
    const locale = searchParams.get("locale") ?? "";
    return NextResponse.json(await orchestraiMatrix(token, loadPlaybooks(), runId, locale));
  } catch (error) {
    console.error("Failed to build playbook matrix:", error);
    return NextResponse.json(
      { error: error instanceof Error ? error.message : "Failed to build playbook matrix" },
      { status: 500 }
    );
  }
}
