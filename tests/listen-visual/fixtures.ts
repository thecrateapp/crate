import { expect, test as base, type Route } from "@playwright/test";

type AppearancePreset = "default" | "crateRed";
type ColorMode = "dark" | "light" | "system";
interface FunctionalPreferences {
  motion: "system" | "reduced";
  density: "comfortable" | "compact";
  effects: "off" | "subtle" | "expressive";
}

interface ListenVisualFixtures {
  failOnConsoleErrors: void;
  openListenPage: (
    path: string,
    options?: {
      mode?: ColorMode;
      player?: boolean;
      playerIdentity?: {
        title?: string;
        artist?: string;
        album?: string;
        source?: string;
      };
      smartEq?: boolean;
      preset?: AppearancePreset;
      preferences?: Partial<FunctionalPreferences>;
    },
  ) => Promise<void>;
}

const ART_COLORS = ["#06b6d4", "#ef4444", "#8b5cf6", "#0f172a"];

function svgDataUrl(label: string, index = 0): string {
  const foreground = ART_COLORS[index % ART_COLORS.length];
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="640" viewBox="0 0 640 640"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="${foreground}"/><stop offset="1" stop-color="#09090f"/></linearGradient></defs><rect width="640" height="640" fill="url(#g)"/><circle cx="440" cy="170" r="130" fill="#ffffff" fill-opacity=".12"/><path d="M0 470L190 280l120 120 90-90 240 240v90H0z" fill="#020617" fill-opacity=".72"/><text x="40" y="590" fill="#fff" font-family="Arial,sans-serif" font-size="48" font-weight="700">${label}</text></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

function binarySvg(): Buffer {
  return Buffer.from(
    '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#06b6d4"/><stop offset=".45" stop-color="#172033"/><stop offset="1" stop-color="#06070c"/></linearGradient></defs><rect width="1280" height="720" fill="url(#g)"/><circle cx="880" cy="260" r="220" fill="#fff" fill-opacity=".08"/><path d="M0 610L330 260l240 230 190-170 520 400H0z" fill="#03040a" fill-opacity=".72"/></svg>',
  );
}

function silentWav(): Buffer {
  const sampleRate = 8_000;
  const samples = sampleRate;
  const dataSize = samples * 2;
  const buffer = Buffer.alloc(44 + dataSize);
  buffer.write("RIFF", 0);
  buffer.writeUInt32LE(36 + dataSize, 4);
  buffer.write("WAVEfmt ", 8);
  buffer.writeUInt32LE(16, 16);
  buffer.writeUInt16LE(1, 20);
  buffer.writeUInt16LE(1, 22);
  buffer.writeUInt32LE(sampleRate, 24);
  buffer.writeUInt32LE(sampleRate * 2, 28);
  buffer.writeUInt16LE(2, 32);
  buffer.writeUInt16LE(16, 34);
  buffer.write("data", 36);
  buffer.writeUInt32LE(dataSize, 40);
  return buffer;
}

const artistPage = {
  artist: {
    id: 7,
    entity_uid: "artist-high-vis",
    global_artist_uid: "global-high-vis",
    slug: "high-vis",
    name: "High Vis",
    has_photo: true,
    updated_at: "2026-09-08T12:00:00Z",
    albums: [
      {
        id: 71,
        entity_uid: "album-guided-tour",
        slug: "guided-tour",
        name: "Guided Tour",
        display_name: "Guided Tour",
        tracks: 10,
        formats: ["FLAC"],
        size_mb: 284,
        year: "2024",
        has_cover: true,
      },
      {
        id: 72,
        entity_uid: "album-blending",
        slug: "blending",
        name: "Blending",
        display_name: "Blending",
        tracks: 9,
        formats: ["FLAC"],
        size_mb: 251,
        year: "2022",
        has_cover: true,
      },
    ],
    total_tracks: 19,
    total_size_mb: 535,
    primary_format: "FLAC",
    genres: ["hardcore", "post-punk"],
    genre_profile: [
      { name: "hardcore", weight: 1 },
      { name: "post-punk", weight: 0.82 },
    ],
    issue_count: 0,
  },
  info: {
    bio: "High Vis bring together the urgency of hardcore and the widescreen melodies of post-punk. Their songs turn everyday pressure into something communal and defiant.",
    tags: ["hardcore", "post-punk"],
    similar: [
      {
        id: 8,
        slug: "militarie-gun",
        name: "Militarie Gun",
        match: 0.91,
        image_url: svgDataUrl("MG", 1),
      },
    ],
    listeners: 184300,
    playcount: 8120000,
    image_url: svgDataUrl("HIGH VIS"),
    url: "https://example.test/high-vis",
  },
  top_tracks: Array.from({ length: 5 }, (_, index) => ({
    id: `High Vis/Guided Tour/${index + 1}.flac`,
    global_track_uid: `global-track-${index + 1}`,
    track_id: index + 1,
    artist_id: 7,
    artist_slug: "high-vis",
    album_id: 71,
    album_slug: "guided-tour",
    title: [
      "Mob DLA",
      "Mind's a Lie",
      "Drop Me Out",
      "Deserve It",
      "Trauma Bonds",
    ][index],
    artist: "High Vis",
    album: "Guided Tour",
    duration: 198 + index * 13,
    track: index + 1,
    format: "FLAC",
    sample_rate: 44100,
    bit_depth: 16,
  })),
  shows: { configured: true, events: [], source: "fixture" },
  appears_on: [],
  enrichment: {},
  artist_hot_rank: 3,
};

const upcomingItems = [
  {
    id: 501,
    event_key: "show-high-vis-london",
    type: "show",
    date: "2026-10-18",
    time: "20:00",
    artist: "High Vis",
    artist_id: 7,
    artist_slug: "high-vis",
    title: "Electric Ballroom",
    subtitle: "London, United Kingdom",
    cover_url: svgDataUrl("LIVE"),
    status: "onsale",
    is_upcoming: true,
    venue: "Electric Ballroom",
    city: "London",
    country: "United Kingdom",
    country_code: "GB",
    lineup: ["High Vis", "Militarie Gun"],
    genres: ["hardcore"],
    probable_setlist: [
      { title: "Mob DLA", artist: "High Vis" },
      { title: "Trauma Bonds", artist: "High Vis" },
      { title: "Guided Tour", artist: "High Vis" },
    ],
    probable_setlist_context: {
      model_version: 2,
      mode: "recent",
      source_show_count: 12,
      source_date_from: "2026-08-01",
      source_date_to: "2026-09-10",
    },
    probable_setlist_status: "ready",
    user_attending: true,
  },
  {
    id: 601,
    release_id: 601,
    type: "release",
    date: "2026-10-25",
    artist: "Militarie Gun",
    artist_id: 8,
    artist_slug: "militarie-gun",
    album_id: 81,
    album_slug: "new-music",
    title: "New Music",
    subtitle: "Album",
    cover_url: svgDataUrl("NEW", 1),
    status: "pre-release",
    is_upcoming: true,
  },
  {
    id: 602,
    release_id: 602,
    type: "release",
    date: "2026-08-14",
    artist: "Fiddlehead",
    artist_id: 9,
    artist_slug: "fiddlehead",
    album_id: 91,
    album_slug: "death-is-nothing-to-us",
    title: "Death Is Nothing to Us",
    subtitle: "Album",
    cover_url: svgDataUrl("DIN", 2),
    status: "released",
    is_upcoming: false,
  },
] as const;

const homeDiscovery = {
  snapshot: {
    scope: "home",
    subject_key: "user:1",
    version: 7,
    stale: false,
    generation_ms: 12,
  },
  hero: {
    id: 7,
    entity_uid: "artist-high-vis",
    slug: "high-vis",
    name: "High Vis",
    genres: ["hardcore", "post-punk"],
    genre_profile: [
      { name: "hardcore", weight: 1 },
      { name: "post-punk", weight: 0.82 },
    ],
    listeners: 184300,
    scrobbles: 8120000,
    album_count: 2,
    track_count: 19,
    bio: "Urgent, melodic hardcore from London.",
    artwork_provenance: "fallback",
  },
  recently_played: [],
  custom_mixes: [],
  suggested_albums: [
    {
      album_id: 71,
      album_slug: "guided-tour",
      artist_name: "High Vis",
      artist_id: 7,
      artist_slug: "high-vis",
      album_name: "Guided Tour",
      year: "2024",
      cover_url: svgDataUrl("GUIDED"),
    },
  ],
  recommended_tracks: [],
  radio_stations: [],
  favorite_artists: [],
  essentials: [],
  recent_global_artists: [],
  upcoming: {
    items: upcomingItems.slice(0, 2),
    insights: [],
    summary: {
      followed_artists: 2,
      show_count: 1,
      release_count: 1,
      attending_count: 1,
      insight_count: 0,
    },
  },
  replay: {
    window: "month:2026-09",
    title: "Crate DNA",
    subtitle: "September 2026",
    track_count: 0,
    minutes_listened: 0,
    items: [],
  },
  // "Your map": one tile of each kind, a cover and a two-artist mosaic. Every
  // tile is a facet the user plays (`reason: "heard"`); a near scene would
  // change the committed Home baselines, which only CI refreshes.
  facet_map: [
    {
      kind: "genre",
      slug: "hardcore",
      name: "Hardcore",
      artist_count: 12,
      cover_url: svgDataUrl("HARDCORE"),
      top_artist_ids: [7],
      reason: "heard",
    },
    {
      kind: "scene",
      slug: "london-hardcore",
      name: "London hardcore",
      artist_count: 5,
      cover_url: null,
      top_artist_ids: [7, 8],
      reason: "heard",
    },
    {
      kind: "label",
      slug: "dais-records",
      name: "Dais Records",
      artist_count: 4,
      cover_url: svgDataUrl("DAIS", 2),
      top_artist_ids: [],
      reason: "heard",
    },
  ],
};

const explorePage = {
  playlists: [],
  moods: [
    { name: "Focused", track_count: 42 },
    { name: "Energetic", track_count: 31 },
  ],
  filters: {
    genres: [
      {
        name: "Hardcore",
        slug: "hardcore",
        count: 12,
        description: "Fast, urgent and built around community pressure.",
        top_artists: ["High Vis", "Fiddlehead", "Militarie Gun"],
        cover_url: svgDataUrl("HARDCORE"),
      },
      {
        name: "Post-punk",
        slug: "post-punk",
        count: 9,
        description: "Tense rhythms, open space and nocturnal guitars.",
        top_artists: ["Protomartyr", "Shame"],
        cover_url: svgDataUrl("POST-PUNK", 2),
      },
    ],
    decades: ["1980s", "1990s", "2000s", "2010s"],
  },
  scenes: [
    {
      kind: "scene",
      slug: "madchester",
      name: "Madchester",
      artist_count: 23,
      cover_url: svgDataUrl("MADCHESTER", 1),
      top_artist_ids: [],
    },
    {
      kind: "scene",
      slug: "london-hardcore",
      name: "London hardcore",
      artist_count: 5,
      cover_url: null,
      top_artist_ids: [7, 8],
    },
  ],
  labels: [
    {
      kind: "label",
      slug: "factory-records",
      name: "Factory Records",
      artist_count: 9,
      cover_url: svgDataUrl("FACTORY", 3),
      top_artist_ids: [],
    },
  ],
};

const genreDetail = {
  id: 1,
  name: "hardcore",
  slug: "hardcore",
  canonical_slug: "hardcore",
  description: "Fast, urgent and built around community pressure.",
  cover_url: svgDataUrl("HARDCORE"),
  artist_count: 6,
  album_count: 6,
  track_count: 68,
  artists: Array.from({ length: 6 }, (_, index) => ({
    artist_id: index + 7,
    artist_name: [
      "High Vis",
      "Fiddlehead",
      "Militarie Gun",
      "Drug Church",
      "Mindforce",
      "Praise",
    ][index],
    artist_slug: [
      "high-vis",
      "fiddlehead",
      "militarie-gun",
      "drug-church",
      "mindforce",
      "praise",
    ][index],
    album_count: index + 2,
    track_count: 10 + index,
    has_photo: true,
    photo_url: svgDataUrl(`A${index + 1}`, index),
    listeners: 100000 - index * 8000,
    membership: "direct",
  })),
  albums: Array.from({ length: 5 }, (_, index) => ({
    album_id: index + 71,
    album_slug: `genre-album-${index + 1}`,
    artist: [
      "High Vis",
      "Fiddlehead",
      "Militarie Gun",
      "Drug Church",
      "Mindforce",
    ][index],
    name: [
      "Guided Tour",
      "Between the Richness",
      "Life Under the Gun",
      "Hygiene",
      "New Lords",
    ][index],
    year: String(2024 - index),
    track_count: 10 + index,
    has_cover: true,
    cover_url: svgDataUrl(`R${index + 1}`, index + 1),
    membership: "direct",
  })),
  related_genres: [],
  shows: [],
};

function statsDay(offset: number): string {
  const day = new Date(Date.UTC(2026, 8, 12) - offset * 86_400_000);
  return day.toISOString().slice(0, 10);
}

const statsTapePoints = Array.from({ length: 30 }, (_, index) => {
  const offset = 29 - index;
  const minutes = 40 + ((index * 37) % 90) + (index % 7 === 6 ? 70 : 0);
  return { bucket: statsDay(offset), minutes, plays: Math.round(minutes / 4) };
});

const statsDashboard = {
  window: "30d",
  overview: {
    window: "30d",
    play_count: 812,
    complete_play_count: 700,
    skip_count: 40,
    minutes_listened: 3420,
    active_days: 27,
    skip_rate: 0.05,
    top_artist: null,
  },
  trends: { window: "30d", points: [] },
  top_tracks: {
    window: "30d",
    items: ["Mob DLA", "Trauma Bonds", "Fever Dream"].map((title, index) => ({
      track_id: index + 1,
      track_path: `High Vis/Guided Tour/0${index + 1} ${title}.flac`,
      title,
      artist: "High Vis",
      artist_id: 7,
      artist_slug: "high-vis",
      album: "Guided Tour",
      album_id: 71,
      album_slug: "guided-tour",
      play_count: 40 - index * 7,
      complete_play_count: 30,
      minutes_listened: 120 - index * 20,
    })),
  },
  top_artists: {
    window: "30d",
    items: [
      {
        artist_name: "High Vis",
        artist_id: 7,
        artist_slug: "high-vis",
        play_count: 204,
        complete_play_count: 180,
        minutes_listened: 720,
      },
    ],
  },
  top_albums: {
    window: "30d",
    items: ["Guided Tour", "Blending", "No Sense No Feeling"].map(
      (album, index) => ({
        artist: "High Vis",
        artist_id: 7,
        album,
        album_id: 71 + index,
        play_count: 90 - index * 20,
        complete_play_count: 60,
        minutes_listened: 300,
      }),
    ),
  },
  top_genres: { window: "30d", items: [] },
  replay: {
    window: "30d",
    title: "Replay this month",
    subtitle: "The tracks that defined your last 30 days.",
    title_key: "stats.replay.thisMonth.title",
    subtitle_key: "stats.replay.thisMonth.subtitle",
    track_count: 0,
    minutes_listened: 0,
    items: [],
  },
  story: {
    window: "30d",
    movers: [],
    discoveries: [
      {
        artist_name: "High Vis",
        artist_id: 7,
        artist_slug: "high-vis",
        play_count: 42,
        minutes_listened: 120,
        first_played_at: "2026-08-20T21:00:00Z",
      },
    ],
    comebacks: [],
    rhythm: { peak_hour_play_count: 0, peak_weekday_play_count: 0 },
    audio_profile: { energy: 0.79, danceability: 0.32, valence: 0.5, bpm: 137 },
    monthly_snapshots: [],
  },
  timezone: "UTC",
  provisional: true,
  metrics_version: "listening-v1",
  tape: {
    granularity: "day",
    start: statsDay(29),
    end: statsDay(-1),
    points: statsTapePoints,
    mood: statsTapePoints.map((point, index) => ({
      bucket: point.bucket,
      energy: 0.55 + ((index * 13) % 30) / 100,
      valence: 0.4,
    })),
    peaks: [
      {
        kind: "obsession",
        bucket: statsDay(9),
        day: statsDay(9),
        value: 31,
        track: { title: "Mob DLA", artist: "High Vis", album: "Guided Tour" },
      },
    ],
    months: [
      { month: "2026-09", minutes: 2100, plays: 500, top_artist: "High Vis" },
    ],
  },
  highlights: {
    artist_count: 64,
    longest_streak: { days: 21, start: "2026-08-20", end: "2026-09-09" },
    current_streak: { days: 3 },
    new_artists: { count: 9, share: 0.21 },
    longest_session: {
      minutes: 260,
      started_at: "2026-09-05T18:00:00Z",
      track_count: 61,
    },
    obsession: {
      day: statsDay(9),
      plays: 31,
      minutes: 120,
      track: {
        title: "Mob DLA",
        artist: "High Vis",
        album: "Guided Tour",
        album_id: 71,
      },
    },
  },
  artist_of_period: {
    artist_name: "High Vis",
    artist_id: 7,
    artist_slug: "high-vis",
    plays: 204,
    minutes: 720,
    active_days: 18,
    first_day_in_period: "2026-08-14",
    top_album: { album: "Guided Tour", plays: 80, album_id: 71 },
  },
  heatmap: {
    cells: Array.from({ length: 7 }, (_, weekday) =>
      Array.from({ length: 24 }, (_, hour) =>
        hour >= 20 || hour < 2
          ? 40 + weekday * 5
          : hour >= 8 && hour <= 10
            ? 20
            : 3,
      ),
    ),
    peak: { weekday: 6, hour: 22 },
    night_share: 0.38,
  },
  music_age: {
    median_year: 2019,
    decades: [
      { decade: 2000, share: 0.1 },
      { decade: 2010, share: 0.6 },
      { decade: 2020, share: 0.3 },
    ],
    oldest_album: { album: "Guided Tour", year: 2008 },
  },
  genre_trend: [
    {
      genre_name: "Hardcore",
      slug: "hardcore",
      share: 0.44,
      delta_vs_previous: 0.06,
    },
    {
      genre_name: "Post-Punk",
      slug: "post-punk",
      share: 0.2,
      delta_vs_previous: -0.02,
    },
  ],
};

const statsRange = {
  start: statsDay(29),
  end: statsDay(0),
  available: true,
  hidden_reason: null,
  top_artists: [
    {
      artist_name: "High Vis",
      artist_id: 7,
      artist_slug: "high-vis",
      minutes: 720,
      plays: 204,
      share: 0.21,
    },
  ],
  top_albums: statsDashboard.top_albums.items.map((album) => ({
    album: album.album,
    artist: album.artist,
    plays: album.play_count,
    album_id: album.album_id,
    minutes: album.minutes_listened,
  })),
  top_tracks: statsDashboard.top_tracks.items.map((track) => ({
    track_id: track.track_id,
    track_path: track.track_path,
    title: track.title,
    artist: track.artist,
    artist_id: track.artist_id,
    artist_slug: track.artist_slug,
    album: track.album,
    album_id: track.album_id,
    album_slug: track.album_slug,
    format: "FLAC",
    duration: 198,
    plays: track.play_count,
    minutes: track.minutes_listened,
  })),
  discoveries: [
    {
      artist_name: "High Vis",
      artist_id: 7,
      artist_slug: "high-vis",
      first_day: "2026-08-20",
      minutes: 120,
    },
  ],
};

const smartEqGains = [2, 1, 0, -1, 0, 1, 2, 1, 0, -1];

function userPlaylist(id: number, overrides: Record<string, unknown>) {
  return {
    id,
    name: `Shared mix ${id}`,
    description: "Picked by Jane.",
    cover_data_url: null,
    user_id: 9,
    owner_username: "jane",
    owner_name: "Jane",
    visibility: "public",
    is_collaborative: true,
    is_smart: false,
    track_count: 0,
    total_duration: 0,
    created_at: "2026-09-01T12:00:00Z",
    updated_at: "2026-09-01T12:00:00Z",
    artwork_tracks: [],
    tracks: [],
    is_followed: false,
    follower_count: 3,
    ...overrides,
  };
}

function responseFor(pathname: string): unknown {
  if (pathname === "/api/auth/me" || pathname === "/api/me") {
    return {
      id: 1,
      email: "visual@crate.test",
      name: "Visual Review",
      role: "admin",
      roles: ["admin"],
      capabilities: ["admin"],
      avatar: svgDataUrl("VR", 2),
    };
  }
  if (pathname === "/api/i18n/listen/manifest") {
    return {
      app: "listen",
      fallbackLocale: "en",
      sourceVersion: "local-v1",
      bundles: [],
    };
  }
  if (pathname === "/api/me/home/discovery") return homeDiscovery;
  if (pathname === "/api/me/stats/dashboard") return statsDashboard;
  if (pathname === "/api/me/stats/range") return statsRange;
  if (pathname === "/api/me/stats/today") {
    return { day: "2026-09-12", timezone: "UTC", minutes: 38, plays: 9 };
  }
  if (pathname === "/api/me/playlists-page") {
    return {
      playlists: [
        userPlaylist(43, { name: "Van rides", access: "collaborator" }),
      ],
      followed_playlists: [
        userPlaylist(42, { name: "Late shift", is_followed: true }),
      ],
      followed_curated_playlists: [],
    };
  }
  if (pathname === "/api/playlists/42") {
    return userPlaylist(42, {
      name: "Late shift",
      access: "public",
      can_edit: false,
    });
  }
  if (pathname === "/api/playlists/42/follow") {
    return { ok: true, is_followed: true, follower_count: 4 };
  }
  if (pathname === "/api/playlists/43") {
    return userPlaylist(43, {
      name: "Van rides",
      access: "collaborator",
      can_edit: true,
      members: [],
    });
  }
  if (pathname === "/api/catalog/me/albums") return [];
  if (pathname === "/api/artists/7/top-tracks") return artistPage.top_tracks;
  if (pathname === "/api/artist-slugs/high-vis/top-tracks") {
    return artistPage.top_tracks;
  }
  if (pathname === "/api/me/follows/artists/7") return {};
  if (
    pathname === "/api/tracks/1/info" ||
    /^\/api\/catalog\/tracks\/global-track-[1-5]\/info$/.test(pathname)
  ) {
    return {
      title: "Mob DLA",
      artist: "High Vis",
      album: "Guided Tour",
      format: "FLAC",
      bitrate: 1040,
      sample_rate: 44100,
      bit_depth: 16,
      bpm: null,
      audio_key: null,
      audio_scale: null,
      energy: null,
      danceability: null,
      valence: null,
      acousticness: null,
      instrumentalness: null,
      loudness: null,
      dynamic_range: null,
      mood_json: null,
      lastfm_listeners: null,
      lastfm_playcount: null,
      popularity: null,
      rating: null,
      bliss_signature: null,
    };
  }
  if (
    pathname === "/api/tracks/1/playback" ||
    /^\/api\/catalog\/tracks\/global-track-[1-5]\/playback$/.test(pathname)
  ) {
    const quality = {
      format: "FLAC",
      codec: "flac",
      bitrate: 1040,
      sample_rate: 44100,
      bit_depth: 16,
      bytes: 28_000_000,
      lossless: true,
    };
    return {
      stream_url: "/api/tracks/1/stream",
      requested_policy: "original",
      effective_policy: "original",
      source: quality,
      delivery: quality,
      transcoded: false,
      cache_hit: true,
      preparing: false,
      task_id: null,
      variant_id: null,
      variant_status: null,
      playback_session: "visual-session",
      content_origin: "local",
    };
  }
  if (pathname === "/api/playback/prepare") return {};
  if (pathname === "/api/tracks/1/eq") {
    return {
      trackId: 1,
      trackEntityUid: null,
      albumId: 71,
      albumEntityUid: null,
      gains: smartEqGains,
      source: "genre_taxonomy_preset",
      label: "Hardcore",
      reasoning: "Inherited from Rock",
      scope: "instance",
      targetType: "track",
      targetEntityUid: null,
      userId: null,
      genre: { slug: "hardcore", name: "Hardcore", canonical: true },
      inheritedFrom: { slug: "rock", name: "Rock" },
    };
  }
  if (pathname === "/api/tracks/1/eq/curves") {
    return [
      {
        source: "genre_taxonomy_preset",
        gains: smartEqGains,
        label: "Hardcore",
        reasoning: "",
        genre: { slug: "hardcore", name: "Hardcore", canonical: true },
      },
      {
        source: "flat",
        gains: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        label: "",
        reasoning: "",
        genre: null,
      },
    ];
  }
  if (pathname === "/api/me/now-playing") return {};
  if (pathname === "/api/me/play-events") return {};
  if (pathname === "/api/bandcamp/links/artist/by-entity/artist-high-vis") {
    return {};
  }
  if (pathname === "/api/browse/explore-page") return explorePage;
  if (pathname === "/api/catalog/genres/hardcore") return genreDetail;
  // The user's own listening on the facet: no plays here, so the genre page
  // shows neither the listening line nor the Heard / New to you filter and its
  // committed baseline stays as it is.
  if (pathname === "/api/me/facets/genre/hardcore/summary") {
    return {
      kind: "genre",
      slug: "hardcore",
      window: "90d",
      plays: 0,
      heard_artists: 0,
      total_artists: 6,
      new_artists: 6,
      last_played_at: null,
    };
  }
  if (pathname === "/api/me/facets/genre/hardcore/artists") return [];
  if (pathname.startsWith("/api/artist-slugs/high-vis/page")) {
    return artistPage;
  }
  if (pathname === "/api/artist-slugs/high-vis") {
    return { ...artistPage.artist, is_v2: true, bio: artistPage.info.bio };
  }
  if (pathname === "/api/me/upcoming") {
    return {
      items: upcomingItems,
      summary: {
        followed_artists: 6,
        show_count: 1,
        release_count: 2,
        attending_count: 1,
        insight_count: 0,
      },
    };
  }
  if (pathname === "/api/catalog/me/follows") {
    return [
      {
        artist_id: 7,
        global_artist_uid: "global-high-vis",
        artist_slug: "high-vis",
        artist_name: "High Vis",
        created_at: "2026-01-01T00:00:00Z",
      },
    ];
  }
  if (pathname === "/api/me/likes") return [];
  if (pathname === "/api/catalog/me/albums/saved") return [];
  if (pathname === "/api/me/devices") return { devices: [] };
  if (pathname === "/api/me/connect/preferences") return { enabled: false };
  if (pathname === "/api/auth/providers") return {};
  if (pathname === "/api/auth/access-tokens") return [];
  if (pathname === "/api/auth/device-tokens") return [];
  if (pathname === "/api/auth/config") {
    return { registration_enabled: false, password_login_enabled: true };
  }
  if (pathname === "/api/capabilities") {
    return { smart_mix: { available: false, stems: { playlists: false } } };
  }
  if (pathname === "/api/auth/subsonic-token") {
    return { configured: false };
  }
  if (pathname === "/api/me/location") {
    return {
      city: "Madrid",
      country: "Spain",
      country_code: "ES",
      latitude: 40.4168,
      longitude: -3.7038,
      show_location_mode: "profile",
      show_radius_km: 100,
    };
  }
  if (pathname === "/api/me/scrobble/status") {
    return { lastfm: { connected: false }, listenbrainz: { connected: false } };
  }
  if (pathname === "/api/me/scrobble/preferences") {
    return { enabled: false };
  }
  if (pathname === "/api/bandcamp/me/status") {
    return { connected: false, username: null };
  }
  if (
    pathname === "/api/bandcamp/me/collection" ||
    pathname === "/api/bandcamp/me/wishlist" ||
    pathname === "/api/bandcamp/me/following"
  ) {
    return { total: 0, items: [] };
  }
  if (pathname === "/api/me/export") {
    return { export: null };
  }
  if (pathname === "/api/me/account/deletion") {
    return {
      requires_password: true,
      recent_sign_in: false,
      recent_sign_in_window_seconds: 600,
    };
  }
  throw new Error(`Unhandled JSON API fixture: ${pathname}`);
}

async function fulfillApi(route: Route): Promise<void> {
  const request = route.request();
  const url = new URL(request.url());
  if (request.resourceType() === "media" || url.pathname.endsWith("/stream")) {
    await route.fulfill({
      status: 200,
      contentType: "audio/wav",
      body: silentWav(),
    });
    return;
  }
  if (
    request.resourceType() === "image" ||
    /\/(?:cover|photo|background)$/.test(url.pathname)
  ) {
    await route.fulfill({
      status: 200,
      contentType: "image/svg+xml",
      body: binarySvg(),
    });
    return;
  }
  await route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(responseFor(url.pathname)),
  });
}

function appearancePreferences(
  mode: ColorMode,
  preset: AppearancePreset,
  preferences: Partial<FunctionalPreferences> = {},
) {
  return {
    version: 2,
    mode,
    preset,
    overrides: { effects: preferences.effects ?? "subtle" },
    presentation: { density: preferences.density ?? "comfortable" },
    accessibility: { motion: preferences.motion ?? "reduced" },
  };
}

function playerSnapshot(
  identity: {
    title?: string;
    artist?: string;
    album?: string;
    source?: string;
  } = {},
) {
  return {
    queue: [
      {
        id: "High Vis/Guided Tour/01 Mob DLA.flac",
        libraryTrackId: 1,
        path: "High Vis/Guided Tour/01 Mob DLA.flac",
        title: identity.title ?? "Mob DLA",
        artist: identity.artist ?? "High Vis",
        artistId: 7,
        artistSlug: "high-vis",
        album: identity.album ?? "Guided Tour",
        albumId: 71,
        albumSlug: "guided-tour",
        albumCover: svgDataUrl("GUIDED"),
        duration: 198,
      },
    ],
    playSource: identity.source
      ? { type: "playlist", name: identity.source, id: 10 }
      : null,
    currentIndex: 0,
    currentTime: 42,
    wasPlaying: false,
    shuffle: false,
    unshuffledQueue: null,
    savedAt: "2026-09-12T12:00:00Z",
  };
}

export const test = base.extend<ListenVisualFixtures>({
  failOnConsoleErrors: [
    async ({ page }, provide) => {
      const errors: string[] = [];
      page.on("console", (message) => {
        if (message.type() === "error") errors.push(message.text());
      });
      page.on("pageerror", (error) => errors.push(error.message));
      await provide();
      expect(errors, "Listen emitted browser errors").toEqual([]);
    },
    { auto: true },
  ],
  openListenPage: async ({ page }, provide) => {
    await page.clock.install({ time: new Date("2026-09-12T12:00:00Z") });
    await page.route("**/api/**", fulfillApi);
    await page.addInitScript(() => {
      class StableEventSource {
        readonly readyState = 1;
        readonly url: string;
        onerror: ((event: Event) => void) | null = null;
        onmessage: ((event: MessageEvent) => void) | null = null;
        onopen: ((event: Event) => void) | null = null;

        constructor(url: string | URL) {
          this.url = String(url);
          queueMicrotask(() => this.onopen?.(new Event("open")));
        }

        addEventListener() {}
        close() {}
        dispatchEvent() {
          return true;
        }
        removeEventListener() {}
      }
      Object.defineProperty(window, "EventSource", {
        configurable: true,
        value: StableEventSource,
      });
    });

    await provide(async (path, options = {}) => {
      const mode = options.mode ?? "dark";
      const preset = options.preset ?? "default";
      await page.addInitScript(
        ({ appearance, player, smartEq }) => {
          if (sessionStorage.getItem("crate-visual-preferences-seeded")) return;
          sessionStorage.setItem("crate-visual-preferences-seeded", "true");
          localStorage.clear();
          localStorage.setItem(
            "crate.listen.appearance.v2",
            JSON.stringify(appearance),
          );
          localStorage.setItem(
            "crate.listen.theme-skin",
            JSON.stringify({ mode: appearance.mode, skin: appearance.preset }),
          );
          localStorage.setItem("crate-listen-sidebar-expanded", "true");
          localStorage.setItem("i18nextLng", "en");
          localStorage.setItem("crate-listen-locale", "en");
          localStorage.setItem("listen-eq-smart", String(smartEq));
          localStorage.setItem("listen-eq-enabled", String(smartEq));
          if (player) {
            localStorage.setItem(
              "listen-player-state:v1",
              JSON.stringify(player),
            );
          }
        },
        {
          appearance: appearancePreferences(mode, preset, options.preferences),
          player: options.player
            ? playerSnapshot(options.playerIdentity)
            : null,
          smartEq: options.smartEq ?? false,
        },
      );
      await page.goto(path);
      await page.waitForFunction(() => document.fonts.status === "loaded");
      await expect(page.getByTestId("listen-content")).toBeVisible();
    });
  },
});

export { expect };
