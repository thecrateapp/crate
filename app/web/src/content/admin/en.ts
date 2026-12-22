import type { ChapterContent, PageIntro } from "../../lib/chapters";
import { HEALTH_CHECKS } from "./viz";

export interface AdminPage extends PageIntro {
  chapters: ChapterContent[];
}

export const admin: AdminPage = {
  meta: {
    title: "Admin · Crate",
    description:
      "Library health checks, staged imports, acquisition, enrichment, a signed genre taxonomy, analysis coverage, live operations, observability with a live stack map, and opt-in AI agents over MCP and in Telegram for your Crate server.",
  },
  eyebrow: "Admin",
  title: "Keep the library in shape.",
  lede: "The admin app keeps a large library clean, complete and understood, and shows every task the server runs on its behalf.",
  chapters: [
    {
      title: "Health",
      lede: ["Find what is wrong before a listener does."],
      features: [
        {
          title: `${HEALTH_CHECKS.length} checks`,
          body: "Health checks the files and the catalog together: duplicate albums and tracks, orphaned and stale rows, folders that drift from the artist layout, files on disk that were never indexed.",
        },
        {
          title: "Risk levels",
          body: "Every fix carries a risk level. Risky fixes ask for confirmation before anything changes.",
        },
        {
          title: "Library Trash",
          body: "Files a fix removes are moved to Library Trash, a quarantine folder, instead of being deleted.",
        },
      ],
    },
    {
      title: "Imports",
      lede: ["New music arrives in stages, never straight into the library."],
      features: [
        {
          title: "Staged imports",
          body: "Downloads, uploads and Bandcamp purchases land in a staging area first. A worker normalises names and folders, resolves the artist and album, then moves the files into the library and queues enrichment and analysis.",
        },
        {
          title: "Watcher and scans",
          body: "A filesystem watcher keeps the catalog fresh. Full scans reconcile it with what is really on disk.",
        },
        {
          title: "Portable metadata",
          body: "Every album folder carries its metadata in .crate/album.json, so the catalog can be rebuilt from the files alone.",
        },
      ],
    },
    {
      title: "Acquisition",
      lede: ["Keep the discographies you care about complete."],
      features: [
        {
          title: "Discography monitoring",
          body: "Crate watches the artists in your library and lists the releases you do not have yet.",
        },
        {
          title: "New releases and pre-releases",
          body: "New releases show up as they appear. Pre-releases are fetched on release day.",
        },
        {
          title: "Quality",
          body: "Downloads are filtered by quality, and fake FLAC files, lossy audio in a lossless container, are detected.",
        },
        {
          title: "Optional integrations",
          body: "Tidal and Soulseek, through slskd, are optional integrations. Neither is active until you configure it.",
        },
      ],
    },
    {
      title: "Enrichment",
      lede: ["Names, images and context for every artist and album."],
      features: [
        {
          title: "Identity",
          body: "MusicBrainz anchors artists, albums and tracks to stable IDs. Wikidata and Wikipedia add context.",
        },
        {
          title: "Artists",
          body: "Last.fm and Discogs add biographies, tags and similar artists. Spotify adds popularity.",
        },
        {
          title: "Artwork",
          body: "Covers from Cover Art Archive, artist images from Fanart.tv, with Deezer and iTunes as fallbacks.",
        },
        {
          title: "Shows and lyrics",
          body: "Setlist.fm and Ticketmaster for live music, lrclib for synced lyrics.",
        },
        {
          title: "Bandcamp",
          body: "Links between Bandcamp and the catalog, so listeners can buy from the artists they play.",
        },
        {
          title: "Artist research",
          body: "Draft artist biographies from the sources above.",
          status: "optional-llm",
        },
      ],
    },
    {
      title: "Genres",
      lede: ["A genre map you can verify, and change."],
      features: [
        {
          title: "Taxonomy",
          body: "61 seeded genres connected by four relation types. Paths and Genre rooms are built on it.",
        },
        {
          title: "Signed releases",
          body: "Taxonomy updates ship as releases signed with ed25519, so a server can check where they came from.",
        },
        {
          title: "Local overrides",
          body: "Change any genre on your server. Your overrides sit on top of the signed release.",
        },
        {
          title: "Genre EQ",
          body: "Every genre can carry an EQ curve. Subgenres inherit it from their parents.",
        },
        {
          title: "Proposals and descriptions",
          body: "Suggest new genres and relations, and write genre descriptions.",
          status: "optional-llm",
        },
        {
          title: "Facets",
          body: "A tag such as 80s hardcore carries a genre and an era. Crate keeps the original tag and adds the genre and the artist facets origin, scene, era and label beside it, so Radio, Paths, smart playlists and Home mixes can use them. Inferred values are proposals: a curator reviews them, and nothing is created on its own when you upgrade.",
        },
        {
          title: "Scenes and labels",
          body: "Scenes and labels are managed entities with aliases, a description, a country and anchors, and live in their own tabs under Genres. The artist page shows an artist's scenes and labels and lets you add or remove them.",
        },
        {
          title: "Facets from the catalog",
          body: "Crate Brain, an optional catalog service that is off by default, supplies origin, era and label facets for artists. They go through the same review, a batch can be undone, and a catalog value can be suppressed. Inferring facets reads the catalog only; a model is called when you choose to refine with AI.",
          status: "opt-in",
        },
      ],
    },
    {
      title: "Analysis & Insights",
      lede: ["See how much of the library Crate understands."],
      features: [
        {
          title: "Coverage",
          body: "Track coverage for audio features, bliss vectors, fingerprints and Smart Mix profiles.",
        },
        {
          title: "Backfills you control",
          body: "The Smart Mix profile backfill can be paused, resumed and cancelled.",
        },
        {
          title: "Insights",
          body: "Charts of the library itself: BPM distribution, energy against danceability, albums by decade, artists by country, genre footprint.",
        },
      ],
    },
    {
      title: "Operations",
      lede: ["Everything the server does, in one place."],
      features: [
        {
          title: "Live tasks",
          body: "Every background task as it runs: queued, running, finished or failed, with progress.",
        },
        {
          title: "Roles and capabilities",
          body: "Role-based access control with fine-grained capabilities, enforced by Casbin.",
        },
        {
          title: "Invites and sessions",
          body: "Invite people to the server, see their sessions and revoke them.",
        },
        {
          title: "System",
          body: "System metrics, a view of the running stack and the service logs.",
          link: { href: "#observability", label: "Observability" },
        },
        {
          title: "Backups",
          body: "Admin manages the database backups on System, Backups: destinations on a local folder, S3-compatible storage such as Cloudflare R2, Backblaze B2, SFTP, Google Drive or Dropbox; a schedule, retention by day, week and month, a run history, alerts, verification and restore drills. A drill restores a backup into a temporary database to prove it works. The backup covers the PostgreSQL database only: keep separate copies of your music, your .env file and your secrets.",
        },
        {
          title: "Recovery kit",
          body: "One encrypted file with each destination's location and repository password, the SFTP key, the restore steps and the fingerprint of the credential key. You choose its passphrase and store it away from the server, because it is the way back when the server is gone. It does not hold the other provider credentials: keep those in a password manager.",
        },
        {
          title: "Crate Agent and Crate Operator",
          body: "Look after the server from Telegram. Crate Agent diagnoses it with live evidence. Crate Operator also plans changes that run only after you approve them, and posts alerts for failed tasks, health and new releases.",
          status: "opt-in",
          link: { href: "#telegram-agent", label: "In Telegram" },
        },
        {
          title: "Language models",
          body: "Features marked like this one use a language model the operator sets up in Admin: Gemini, DeepSeek, or Ollama on your own hardware. Crate works fully without them.",
          status: "optional-llm",
        },
      ],
    },
    {
      title: "Observability",
      id: "observability",
      lede: [
        "The whole server on one screen, and every play measured.",
        "Admin draws the host and every container as a live map and records how playback goes. Readings stay on your server and carry counts rather than identities.",
      ],
    },
    {
      title: "AI agents, via MCP",
      id: "mcp",
      status: "opt-in",
      lede: [
        "Let an AI agent look after your library.",
        "Over MCP, an agent such as Claude diagnoses the collection and prepares its maintenance. Nothing changes until a person approves it.",
      ],
    },
  ],
};
