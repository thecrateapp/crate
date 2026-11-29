/** Capability that gates each page an overview problem or subsystem points to. */
const PAGE_CAPABILITIES: Record<string, string> = {
  "/stack": "ops.runtime.manage",
  "/tasks": "ops.tasks.manage",
  "/system": "ops.health.view",
  "/playback": "ops.health.view",
  "/errors": "ops.errors.view",
  "/backups": "system.backups.manage",
  "/analysis": "library.analysis.manage",
  "/federation": "federation.nodes.view",
  "/imports": "library.import.manage",
};

/** Returns the href when the viewer may open it, otherwise null (render plain text). */
export function overviewLink(
  href: string | null | undefined,
  hasCapability: (capability: string) => boolean,
): string | null {
  if (!href || !href.startsWith("/")) return null;
  const page = `/${href.slice(1).split(/[/?#]/, 1)[0]}`;
  const capability = PAGE_CAPABILITIES[page];
  return capability && hasCapability(capability) ? href : null;
}
