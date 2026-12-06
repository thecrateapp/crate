import { readFileSync, writeFileSync } from "node:fs";

const SOURCE_IDENTIFIER = "app.cratemusic.source";
const ICON_PATH = "app/listen/public/icons/icon-512.png";

/**
 * Describes the unsigned IPA of a release as an AltStore-format source, the
 * format SideStore reads. Every value that AltStore compares with the IPA
 * (bundle id, versions, size, permissions) comes from the built app's
 * Info.plist and the file itself, never from the environment, because a source
 * that disagrees with its IPA is refused at install time.
 */
export function buildSideStoreSource({
  tag,
  repository,
  ipaName,
  ipaBytes,
  infoPlist,
  date,
}) {
  const bundleIdentifier = required(infoPlist, "CFBundleIdentifier");
  const version = required(infoPlist, "CFBundleShortVersionString");
  const buildVersion = required(infoPlist, "CFBundleVersion");
  const minOSVersion = infoPlist.MinimumOSVersion;
  const releaseUrl = `https://github.com/${repository}/releases/download/${tag}`;
  const downloadURL = `${releaseUrl}/${ipaName}`;
  const rawUrl = `https://raw.githubusercontent.com/${repository}/${tag}`;
  const isoDate = new Date(date).toISOString();
  const privacy = Object.fromEntries(
    Object.entries(infoPlist)
      .filter(([key]) => key.endsWith("UsageDescription"))
      .sort(([a], [b]) => a.localeCompare(b)),
  );

  return {
    name: "Crate",
    identifier: SOURCE_IDENTIFIER,
    subtitle: "Listen for your Crate server",
    description:
      "Crate Listen for iPhone and iPad, installed with SideStore or AltStore Classic.",
    iconURL: `${rawUrl}/${ICON_PATH}`,
    website: "https://cratemusic.app",
    apps: [
      {
        name: "Crate",
        bundleIdentifier,
        developerName: "Crate",
        subtitle: "Your music server, in your pocket",
        localizedDescription: "Crate Listen connects to your own Crate server.",
        iconURL: `${rawUrl}/${ICON_PATH}`,
        category: "entertainment",
        // The versions array is the current format; the flat keys keep
        // clients that still read the legacy layout working.
        version,
        versionDate: isoDate,
        downloadURL,
        size: ipaBytes,
        versions: [
          {
            version,
            buildVersion,
            date: isoDate,
            downloadURL,
            size: ipaBytes,
            ...(minOSVersion ? { minOSVersion } : {}),
          },
        ],
        appPermissions: {
          // The SideStore build is signed with a personal team, which cannot
          // carry Associated Domains, so no entitlements are requested.
          entitlements: [],
          privacy,
        },
      },
    ],
    news: [],
  };
}

function required(plist, key) {
  const value = plist[key];
  if (typeof value !== "string" || value.trim() === "") {
    throw new Error(`Info.plist has no ${key}`);
  }
  return value;
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const [tag, repository, ipaPath, infoPlistJson, output] =
    process.argv.slice(2);
  if (!tag || !repository || !ipaPath || !infoPlistJson || !output) {
    throw new Error(
      "Usage: sidestore-source.mjs <tag> <owner/repo> <ipa> <Info.plist as JSON> <output>",
    );
  }
  const source = buildSideStoreSource({
    tag,
    repository,
    ipaName: ipaPath.split("/").pop(),
    ipaBytes: readFileSync(ipaPath).length,
    infoPlist: JSON.parse(readFileSync(infoPlistJson, "utf8")),
    date: new Date(),
  });
  writeFileSync(output, `${JSON.stringify(source, null, 2)}\n`);
  const [app] = source.apps;
  process.stdout.write(
    `${output}: ${app.bundleIdentifier} ${app.version} (${app.versions[0].buildVersion})\n`,
  );
}
