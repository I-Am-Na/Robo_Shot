import { create } from 'zustand';
import { triggerAdRecommendation } from '@/services/adService';
import { completeFueling, leaveCar, listCars, visitCar } from '@/services/carService';
import { resetData, type ResetScope } from '@/services/devService';
import type { CarItem, LineNum } from '@/types/api';

interface CarState {
  cars: CarItem[];
  loading: boolean;
  /** 마지막으로 조회에 성공한 시각 */
  lastFetchedAt: Date | null;
  error: string | null;
  /** 주유 완료·대기열 빼기 요청 중인 차량번호 */
  completing: string | null;
  /** 차량 진입 요청 중 여부 */
  entering: boolean;
  /** 직전 진입/완료 요청 결과 문구 (테스트 패널 표시용) */
  lastAction: string | null;
  /** 완료(done) 차량을 표에서 숨길지 (화면 표시만, 브라우저에 기억) */
  hideDone: boolean;
  /** 초기화 요청 중 */
  resetting: boolean;
  fetchCars: () => Promise<void>;
  setHideDone: (hide: boolean) => void;
  reset: (scope: ResetScope) => Promise<void>;
  complete: (carNum: string) => Promise<void>;
  leave: (carNum: string) => Promise<void>;
  enter: (carNum: string, lineNum: LineNum, isLine: boolean, snapshotB64?: string | null) => Promise<void>;
}

const errorMessage = (e: unknown) => (e instanceof Error ? e.message : String(e));

const HIDE_DONE_KEY = 'robo-shot:hide-done';
const loadHideDone = () => typeof localStorage !== 'undefined' && localStorage.getItem(HIDE_DONE_KEY) === 'true';

export const useCarStore = create<CarState>((set, get) => ({
  cars: [],
  loading: false,
  lastFetchedAt: null,
  error: null,
  completing: null,
  entering: false,
  lastAction: null,
  hideDone: loadHideDone(),
  resetting: false,
  setHideDone: (hide) => {
    localStorage.setItem(HIDE_DONE_KEY, String(hide));
    set({ hideDone: hide });
  },
  reset: async (scope) => {
    set({ resetting: true });
    try {
      const r = await resetData(scope);
      set({
        lastAction:
          scope === 'status'
            ? `상태 초기화: 차량 ${r.cars}대 (로봇 기록 ${r.robot_actions}건 삭제)`
            : `전체 삭제: 차량 ${r.cars}대, 방문기록 ${r.payments}건, 로봇 기록 ${r.robot_actions}건`,
      });
    } catch (e) {
      set({ error: errorMessage(e), lastAction: `초기화 실패: ${errorMessage(e)}` });
    } finally {
      set({ resetting: false });
      await get().fetchCars();
    }
  },
  fetchCars: async () => {
    set({ loading: true });
    try {
      const cars = await listCars();
      set({ cars, loading: false, error: null, lastFetchedAt: new Date() });
    } catch (e) {
      // 실패해도 직전 목록은 그대로 두고 화면에 에러 문구는 띄우지 않는다.
      set({ loading: false, error: errorMessage(e) });
    }
  },
  complete: async (carNum) => {
    set({ completing: carNum });
    try {
      const next = await completeFueling(carNum);
      set({ lastAction: `${carNum} 주유 완료 → 다음 차량: ${next ?? '없음'}` });
    } catch (e) {
      set({ error: errorMessage(e), lastAction: `${carNum} 완료 실패: ${errorMessage(e)}` });
    } finally {
      set({ completing: null });
      await get().fetchCars();
    }
  },
  leave: async (carNum) => {
    set({ completing: carNum });
    try {
      const res = await leaveCar(carNum);
      set({
        lastAction:
          res.message === 'ignored'
            ? `${carNum}: 주유 중이라 대기열에서 빼지 않았습니다`
            : `${carNum} 대기열에서 뺌 → 다음 차량: ${res.next_car_num ?? '없음'}`,
      });
    } catch (e) {
      set({ error: errorMessage(e), lastAction: `${carNum} 대기열 빼기 실패: ${errorMessage(e)}` });
    } finally {
      set({ completing: null });
      await get().fetchCars();
    }
  },
  enter: async (carNum, lineNum, isLine, snapshotB64 = null) => {
    set({ entering: true });
    try {
      const res = await visitCar(carNum, lineNum, isLine, snapshotB64);
      if (isLine && !snapshotB64 && (res.status === 'ready' || res.status === 'waiting')) {
        void triggerAdRecommendation({ sessionId: carNum, carNum, lineNum }).catch(() => undefined);
      }
      set({ lastAction: `${carNum} (${lineNum}번 라인) → ${res.message}, 상태: ${res.status ?? '-'}` });
    } catch (e) {
      set({ error: errorMessage(e), lastAction: `${carNum} 진입 실패: ${errorMessage(e)}` });
    } finally {
      set({ entering: false });
      await get().fetchCars();
    }
  },
}));
