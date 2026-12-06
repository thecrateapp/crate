import { describe, expect, it } from "vitest";

import {
  getPlaybackDeliveryProvenance,
  getReportablePlaybackSession,
  setPlaybackDeliveryProvenance,
  setPlaybackSession,
} from "@/lib/playback-provenance";

function sessionToken(iat: number, exp: number): string {
  const encode = (value: object) =>
    btoa(JSON.stringify(value))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
  return `${encode({ alg: "HS256" })}.${encode({ iat, exp })}.signature`;
}

describe("reportable playback session", () => {
  const issuedAt = Date.parse("2026-12-06T08:00:00.000Z") / 1000;
  const expiresAt = issuedAt + 6 * 60 * 60;
  const iso = (seconds: number) => new Date(seconds * 1000).toISOString();

  function trackWithSession(id: string, token: string, origin?: "remote") {
    const track = {
      id,
      globalTrackUid: `global-${id}`,
      title: "T",
      artist: "A",
      ...(origin ? { origin } : {}),
    };
    setPlaybackSession(track, token);
    return track;
  }

  it("keeps a session that covers the moment the play started", () => {
    const token = sessionToken(issuedAt, expiresAt);
    const track = trackWithSession("covered", token);

    expect(getReportablePlaybackSession(track, iso(issuedAt + 3600))).toBe(
      token,
    );
  });

  it("keeps a session inside the five minute leeway the API allows", () => {
    const token = sessionToken(issuedAt, expiresAt);
    const track = trackWithSession("leeway", token);

    expect(getReportablePlaybackSession(track, iso(expiresAt + 4 * 60))).toBe(
      token,
    );
  });

  it("leaves out an expired session of a local track so the play is not rejected", () => {
    const track = trackWithSession(
      "expired-local",
      sessionToken(issuedAt, expiresAt),
    );

    expect(
      getReportablePlaybackSession(track, iso(expiresAt + 10 * 60)),
    ).toBeNull();
  });

  it("keeps an expired session of a remote track because it carries the origin", () => {
    const token = sessionToken(issuedAt, expiresAt);
    const track = trackWithSession("expired-remote", token, "remote");

    expect(getReportablePlaybackSession(track, iso(expiresAt + 3600))).toBe(
      token,
    );
  });

  it("keeps a token it cannot read and lets the API decide", () => {
    const track = trackWithSession("opaque", "not-a-jwt");

    expect(getReportablePlaybackSession(track, iso(expiresAt + 3600))).toBe(
      "not-a-jwt",
    );
  });

  it("returns null for a track without a session", () => {
    const track = {
      id: "none",
      globalTrackUid: "global-none",
      title: "T",
      artist: "A",
    };

    expect(getReportablePlaybackSession(track, iso(issuedAt))).toBeNull();
  });
});

describe("playback delivery provenance", () => {
  it("keeps only the policy and origin needed for aggregate QoE", () => {
    const track = {
      id: "track-1",
      globalTrackUid: "global-track-1",
      title: "Private title that must not be telemetry",
      artist: "Private artist",
    };

    setPlaybackDeliveryProvenance(track, {
      requested_policy: "data_saver",
      effective_policy: "balanced",
      content_origin: "remote",
    });

    expect(getPlaybackDeliveryProvenance(track)).toEqual({
      requestedPolicy: "data_saver",
      effectivePolicy: "balanced",
      origin: "remote",
    });
  });
});
