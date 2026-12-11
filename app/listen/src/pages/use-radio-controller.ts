import { useCallback, useEffect, useReducer, useState } from "react";
import { useTranslation } from "react-i18next";
import { notify } from "@crate/ui/lib/notify";

import { usePlayerActions } from "@/contexts/PlayerContext";
import { useApi } from "@/hooks/use-api";
import { api } from "@/lib/api";
import { checkDiscoveryAvailable, startShapedRadio } from "@/lib/radio";

import {
  buildSearchResults,
  initialRadioState,
  radioReducer,
  stationLabel,
  stationSeedValue,
  type PersonalizedRadioStation,
  type PersonalizedRadioStationsResponse,
  type RadioGenre,
  type RadioFacet,
  type RadioSearchResponse,
  type SearchResult,
} from "./radio-model";

export function useRadioController() {
  const { t } = useTranslation();
  const { playAll } = usePlayerActions();
  const {
    data: stationGroups,
    loading: stationsLoading,
    error: stationsError,
    refetch: retryStations,
  } = useApi<PersonalizedRadioStationsResponse>("/api/radio/stations");
  const [searchAttempt, setSearchAttempt] = useState(0);
  const [state, dispatch] = useReducer(radioReducer, initialRadioState);

  useEffect(() => {
    checkDiscoveryAvailable().then((available) => {
      dispatch({ type: "set-discovery-available", value: available });
    });
  }, []);

  useEffect(() => {
    const query = state.query;
    if (query.length < 2) return;
    let active = true;
    const timer = window.setTimeout(async () => {
      dispatch({ type: "search-started" });
      try {
        const [searchData, genresData, facetsData] = await Promise.all([
          api<RadioSearchResponse>(
            `/api/catalog/search?q=${encodeURIComponent(query)}&limit=5`,
          ),
          api<RadioGenre[]>("/api/genres"),
          // Facets only add seeds: a failed facet read (or a server without
          // the route) must not turn a valid catalog search into an error.
          api<RadioFacet[]>("/api/facets/artists").catch(
            () => [] as RadioFacet[],
          ),
        ]);
        if (!active) return;
        dispatch({
          type: "search-succeeded",
          value: buildSearchResults(searchData, genresData, query, facetsData),
        });
      } catch {
        if (active) dispatch({ type: "search-failed" });
      } finally {
        if (active) dispatch({ type: "search-finished" });
      }
    }, 300);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [state.query, searchAttempt]);

  const onQueryChange = useCallback((query: string) => {
    dispatch({ type: "set-query", value: query });
    if (query.length < 2) dispatch({ type: "search-cleared" });
  }, []);

  const startStation = useCallback(
    async (station: PersonalizedRadioStation) => {
      dispatch({ type: "start-request" });
      const result = await startShapedRadio(
        "seeded",
        station.seed_type,
        stationSeedValue(station),
      );
      if (!result) {
        notify.error(t("radio.toasts.startFailed"));
        dispatch({ type: "start-failed" });
        return;
      }
      dispatch({
        type: "radio-started",
        sessionId: result.sessionId,
        mode: "seeded",
        seedLabel: result.seedLabel || stationLabel(station),
      });
      playAll(result.tracks, 0, result.source);
    },
    [playAll, t],
  );

  const startSeeded = useCallback(
    async (seed: SearchResult) => {
      dispatch({ type: "start-request" });
      dispatch({ type: "set-query", value: "" });
      dispatch({ type: "search-cleared" });
      const result = await startShapedRadio("seeded", seed.type, seed.value);
      if (!result) {
        notify.error(t("radio.toasts.startFailed"));
        dispatch({ type: "start-failed" });
        return;
      }
      dispatch({
        type: "radio-started",
        sessionId: result.sessionId,
        mode: "seeded",
        seedLabel: result.seedLabel,
      });
      playAll(result.tracks, 0, result.source);
    },
    [playAll, t],
  );

  const startDiscovery = useCallback(async () => {
    dispatch({ type: "start-request" });
    const result = await startShapedRadio("discovery");
    if (!result) {
      notify.error(t("radio.toasts.discoveryUnavailable"));
      dispatch({ type: "start-failed" });
      return;
    }
    dispatch({
      type: "radio-started",
      sessionId: result.sessionId,
      mode: "discovery",
      seedLabel: t("radio.discovery"),
    });
    playAll(result.tracks, 0, result.source);
  }, [playAll, t]);

  return {
    artistStations: stationGroups?.artist_stations ?? [],
    genreStations: stationGroups?.genre_stations ?? [],
    stationsLoading,
    stationsError,
    retryStations,
    searchError: state.searchError,
    retrySearch: () => setSearchAttempt((value) => value + 1),
    discoveryAvailable: state.discoveryAvailable,
    starting: state.starting,
    activeSession: state.activeSession,
    activeMode: state.activeMode,
    seedLabel: state.seedLabel,
    query: state.query,
    results: state.results,
    searching: state.searching,
    onQueryChange,
    startDiscovery,
    startSeeded,
    startStation,
  };
}
