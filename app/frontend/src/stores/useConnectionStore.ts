import { create } from 'zustand';

/**
 * 서버 연결 상태. apiClient 가 모든 요청 결과를 여기에 적는다.
 * - 응답을 받음(2xx·4xx): 서버가 살아 있다 → okAt
 * - 연결 실패·5xx: 서버(또는 DB)가 응답하지 못함 → failAt
 */
interface ConnectionState {
  okAt: number | null;
  failAt: number | null;
  markOk: () => void;
  markFail: () => void;
}

export const useConnectionStore = create<ConnectionState>((set) => ({
  okAt: null,
  failAt: null,
  markOk: () => set({ okAt: Date.now() }),
  markFail: () => set({ failAt: Date.now() }),
}));
