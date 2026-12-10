import { useCallback, useEffect, useState } from 'react';

import {
  fetchCompetitionDetail,
  fetchCompetitions,
} from '../services/rulesService';
import type { CompetitionConfig, CompetitionSummary } from '../types/rules';

export interface CompetitionsHookResult {
  rulebookTitle: string | null;
  competitions: CompetitionSummary[];
  selectedCompetitionId: string;
  setSelectedCompetitionId: (competitionId: string) => void;
  selectedDetail: CompetitionConfig | null;
  isLoadingList: boolean;
  isLoadingDetail: boolean;
  listError: string | null;
  detailError: string | null;
  reload: () => void;
}

export function useCompetitions(): CompetitionsHookResult {
  const [rulebookTitle, setRulebookTitle] = useState<string | null>(null);
  const [competitions, setCompetitions] = useState<CompetitionSummary[]>([]);
  const [selectedCompetitionId, setSelectedCompetitionId] = useState<string>('');
  const [selectedDetail, setSelectedDetail] = useState<CompetitionConfig | null>(null);
  const [isLoadingList, setIsLoadingList] = useState<boolean>(true);
  const [isLoadingDetail, setIsLoadingDetail] = useState<boolean>(false);
  const [listError, setListError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState<number>(0);

  const reload = useCallback(() => {
    setReloadNonce((n) => n + 1);
  }, []);

  // Load dynamic competition list from backend
  useEffect(() => {
    const controller = new AbortController();
    setIsLoadingList(true);
    setListError(null);

    fetchCompetitions(controller.signal)
      .then((res) => {
        setRulebookTitle(res.rulebook_title);
        setCompetitions(res.competitions);
        setSelectedCompetitionId((current) => {
          if (current && res.competitions.some((c) => c.competition_id === current)) {
            return current;
          }
          return res.competitions[0]?.competition_id ?? '';
        });
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const message =
          err instanceof Error ? err.message : 'Unable to load competitions registry.';
        setListError(message);
      })
      .finally(() => {
        setIsLoadingList(false);
      });

    return () => controller.abort();
  }, [reloadNonce]);

  // Load full structured rulebook configuration for selected competition
  useEffect(() => {
    if (!selectedCompetitionId) {
      setSelectedDetail(null);
      return;
    }

    const controller = new AbortController();
    setIsLoadingDetail(true);
    setDetailError(null);

    fetchCompetitionDetail(selectedCompetitionId, controller.signal)
      .then((res) => {
        setSelectedDetail(res.competition);
      })
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const message =
          err instanceof Error
            ? err.message
            : 'Unable to load competition rulebook details.';
        setDetailError(message);
        setSelectedDetail(null);
      })
      .finally(() => {
        setIsLoadingDetail(false);
      });

    return () => controller.abort();
  }, [selectedCompetitionId, reloadNonce]);

  return {
    rulebookTitle,
    competitions,
    selectedCompetitionId,
    setSelectedCompetitionId,
    selectedDetail,
    isLoadingList,
    isLoadingDetail,
    listError,
    detailError,
    reload,
  };
}
