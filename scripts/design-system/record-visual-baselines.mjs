// Records the Playwright visual baselines locally, in the same pinned image the CI
// `update-listen-visual` job uses. See `make visual-baselines`.
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

import { CAPTURE_IMAGE } from "./visual-capture-runtime.mjs";

export const NODE_MODULES_VOLUME = "crate-playwright-node-modules";
export const MANIFEST_PATH = "tests/visual/capture-manifest.json";

const SUITES = {
  listen: ["npm run test:listen-visual -- --update-snapshots --workers=2"],
  admin: ["npm run test:admin-e2e -- --update-snapshots --workers=2"],
};
SUITES.all = [...SUITES.listen, ...SUITES.admin];

export function suiteCommands(suite) {
  if (!Object.hasOwn(SUITES, suite)) {
    throw new Error(`SUITE must be admin, listen or all (got "${suite}").`);
  }
  return SUITES[suite];
}

export function assertLocalRecordingHost({ platform, arch }) {
  if (platform !== "linux" || arch !== "x64") {
    throw new Error(
      `Local baseline recording needs a Linux x86_64 host (got ${platform}/${arch}). Dispatch Frontend Tests with update_visual instead.`,
    );
  }
}

export function buildManifest(commit) {
  return {
    commit,
    image: CAPTURE_IMAGE,
    platform: "linux",
    arch: "x64",
    source: "local",
  };
}

export function buildDockerArgs({ repo, uid, gid, commands }) {
  const script = [
    // The container runs as root so the node_modules volume is writable; hand every
    // file it wrote in the repo back to the host user on exit.
    `trap 'chown -R ${uid}:${gid} /work/tests /work/playwright-report /work/test-results /work/app 2>/dev/null || true' EXIT`,
    "npm ci",
    ...commands,
  ].join("\n");
  return [
    "run",
    "--rm",
    "--ipc=host",
    "-e",
    "CI=true",
    "-e",
    `CRATE_PLAYWRIGHT_IMAGE=${CAPTURE_IMAGE}`,
    "-v",
    `${repo}:/work`,
    "-v",
    `${NODE_MODULES_VOLUME}:/work/node_modules`,
    "-w",
    "/work",
    CAPTURE_IMAGE,
    "bash",
    "-euo",
    "pipefail",
    "-c",
    script,
  ];
}

function run(cmd, args, options = {}) {
  return spawnSync(cmd, args, { stdio: "inherit", ...options });
}

function main() {
  const suite = process.argv[2] || "all";
  try {
    assertLocalRecordingHost(process);
    const commands = suiteCommands(suite);
    if (run("docker", ["version", "--format", "{{.Server.Version}}"], { stdio: "ignore" }).status !== 0) {
      throw new Error("Docker is required and its daemon must be reachable.");
    }
    const repo = resolve(fileURLToPath(new URL("../..", import.meta.url)));
    const commit = spawnSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8" }).stdout.trim();
    const result = run(
      "docker",
      buildDockerArgs({ repo, uid: process.getuid(), gid: process.getgid(), commands }),
    );
    if (result.status !== 0) {
      throw new Error(`Baseline recording failed (docker exit ${result.status}); manifest not written.`);
    }
    writeFileSync(
      resolve(repo, MANIFEST_PATH),
      `${JSON.stringify(buildManifest(commit), null, 2)}\n`,
    );
    console.log(`Recorded ${suite} baselines in ${CAPTURE_IMAGE}; wrote ${MANIFEST_PATH}.`);
  } catch (error) {
    console.error(error.message);
    process.exit(1);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main();
}
