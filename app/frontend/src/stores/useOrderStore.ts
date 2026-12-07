import { create } from 'zustand';
import { orderFuelType } from '@/services/carService';
import { PAYMENT_GRACE_MS, PAYMENT_TIMEOUT_MS, buildPaymentUrl } from '@/services/paymentService';
import { cancelRecording, NoSpeechError, recordUtterance } from '@/services/recorder';
import { setServerVoice, speakWithBrowser } from '@/services/speech';
import { ListenCanceledError, listenOnce, stopListening } from '@/services/speechRecognition';
import {
  getVoiceStatus,
  playAudio,
  resetVoiceSession,
  sendVoiceText,
  sendVoiceTurn,
  startVoiceSession,
  stopAudio,
  type VoiceReply,
  type VoiceStatus,
} from '@/services/voiceService';
import { parseOrder, type ParsedOrder } from '@/utils/parseOrder';

/** browser: 브라우저 음성 + 규칙 해석 / agent: 서버 AI 음성(OpenAI STT·TTS + 팀 AI 에이전트) */
export type VoiceMode = 'browser' | 'agent';

/** AI 대화 한 번에 주고받는 최대 횟수 (그 뒤에는 화면 선택을 안내) */
const MAX_AGENT_TURNS = 8;
/** 대답이 없을 때 다시 묻기 전에 기다리는 시간 (ms) */
export const REASK_DELAY_MS = 2000;
/** 대답이 없으면 다시 묻는 최대 횟수 */
const MAX_NO_SPEECH = 2;

export const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/**
 * 음성 주문 단계
 * idle       : 주문 대기 (ready 차량이 생기면 시작)
 * listening  : 마이크로 듣는 중
 * processing : 인식 결과 처리·유종 저장 중
 * retry      : 유종/금액을 알아듣지 못함 → 다시 말해야 함
 * qr         : 결제 QR 표시
 */
export type OrderPhase = 'idle' | 'listening' | 'processing' | 'retry' | 'qr';

interface OrderState {
  /** 주문 받는 차량 (현재 ready 차량) */
  carNum: string | null;
  phase: OrderPhase;
  transcript: string | null;
  order: ParsedOrder | null;
  paymentUrl: string | null;
  /** 결제 QR 제한시간 (epoch ms). 지나면 서버도 결제를 거절하고, 화면은 주문 단계로 돌아간다 */
  paymentExpiresAt: number | null;
  /** 결제 시간이 지나 주문 단계로 돌아온 시각 (화면 안내용). 다시 주문하면 지워진다 */
  paymentExpiredAt: number | null;
  error: string | null;
  voiceMode: VoiceMode;
  /** AI 모드의 듣기·읽기 방식 (서버 설정) */
  voiceIO: Pick<VoiceStatus, 'stt' | 'tts'>;
  /** AI 에이전트가 마지막으로 한 말 (화면 표시용) */
  agentReply: string | null;
  /** AI 에이전트가 QR 결제 안내 음성을 이미 말했는지 (키오스크 중복 안내 방지) */
  qrSpokenByAgent: boolean;
  /** 서버 AI 음성을 쓸 수 있는지 확인해 모드를 정한다 */
  initVoice: () => Promise<VoiceMode>;
  /** AI 에이전트와 주문 대화 (첫 안내 → 듣기 → 복창 → 네/아니오 → QR). 브라우저 모드면 listen()과 같다. */
  converse: () => Promise<OrderPhase>;
  /** 주문 받을 차량을 바꾼다. 같은 차량이면 진행 상태를 유지한다. */
  setCar: (carNum: string | null) => void;
  /** 마이크로 한 번 듣고 처리한다. 처리 후 단계를 돌려준다. */
  listen: () => Promise<OrderPhase>;
  /** 인식된(또는 직접 입력한) 문장을 처리한다. */
  submit: (text: string) => Promise<OrderPhase>;
  /** 화면 버튼으로 고른 주문을 처리한다. */
  submitOrder: (order: ParsedOrder) => Promise<OrderPhase>;
  /** 같은 차량의 주문을 처음부터 다시 받는다 (주문 바꾸기). */
  restart: () => void;
}

const initial = {
  phase: 'idle' as OrderPhase,
  transcript: null,
  order: null,
  paymentUrl: null,
  paymentExpiresAt: null as number | null,
  paymentExpiredAt: null as number | null,
  error: null,
  agentReply: null,
  qrSpokenByAgent: false,
};

/** 결제 QR 제한시간 타이머 (QR을 새로 띄우거나 주문·차량이 바뀌면 지운다) */
let paymentTimer: ReturnType<typeof setTimeout> | null = null;
function clearPaymentTimer() {
  if (paymentTimer !== null) clearTimeout(paymentTimer);
  paymentTimer = null;
}

/** 대시보드 탭 ↔ 키오스크 새 창(/kiosk/1) 간 결제 QR 상태 동기화용 localStorage 키 */
const ACTIVE_QR_KEY = 'robo-shot:active-qr';
/** 두 탭(관제창·키오스크)에서 음성이 동시에 켜져도 한 탭만 마이크를 쓰도록 막는 락 */
const VOICE_LOCK_KEY = 'robo-shot:voice-lock';
const VOICE_LOCK_TTL_MS = 30_000;
const TAB_ID = `tab-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

interface VoiceLock {
  tabId: string;
  carNum: string;
  expiresAt: number;
}

function tryAcquireVoiceLock(carNum: string): boolean {
  if (typeof localStorage === 'undefined') return true;
  try {
    const raw = localStorage.getItem(VOICE_LOCK_KEY);
    if (raw) {
      const existing = JSON.parse(raw) as Partial<VoiceLock>;
      if (
        existing.carNum === carNum &&
        existing.tabId &&
        existing.tabId !== TAB_ID &&
        typeof existing.expiresAt === 'number' &&
        existing.expiresAt > Date.now()
      ) {
        return false;
      }
    }
    const lock: VoiceLock = { tabId: TAB_ID, carNum, expiresAt: Date.now() + VOICE_LOCK_TTL_MS };
    localStorage.setItem(VOICE_LOCK_KEY, JSON.stringify(lock));
    return true;
  } catch {
    return true;
  }
}

function releaseVoiceLock() {
  if (typeof localStorage === 'undefined') return;
  try {
    const raw = localStorage.getItem(VOICE_LOCK_KEY);
    if (!raw) return;
    const existing = JSON.parse(raw) as Partial<VoiceLock>;
    if (existing.tabId === TAB_ID) localStorage.removeItem(VOICE_LOCK_KEY);
  } catch {
    // 무시
  }
}

interface StoredQr {
  carNum: string;
  order: ParsedOrder;
  paymentUrl: string;
  paymentExpiresAt: number;
  qrSpokenByAgent?: boolean;
}

function readAnyStoredQr(): StoredQr | null {
  if (typeof localStorage === 'undefined') return null;
  try {
    const raw = localStorage.getItem(ACTIVE_QR_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<StoredQr>;
    if (
      typeof parsed.carNum !== 'string' ||
      !parsed.carNum ||
      !parsed.order ||
      typeof parsed.paymentUrl !== 'string' ||
      typeof parsed.paymentExpiresAt !== 'number'
    ) {
      return null;
    }
    if (parsed.paymentExpiresAt + PAYMENT_GRACE_MS <= Date.now()) {
      localStorage.removeItem(ACTIVE_QR_KEY);
      return null;
    }
    return parsed as StoredQr;
  } catch {
    return null;
  }
}

function readStoredQr(carNum: string | null): StoredQr | null {
  if (!carNum) return null;
  const parsed = readAnyStoredQr();
  return parsed && parsed.carNum === carNum ? parsed : null;
}

function writeStoredQr(qr: StoredQr | null, expectedCarNum?: string | null) {
  if (typeof localStorage === 'undefined') return;
  try {
    if (qr) {
      localStorage.setItem(ACTIVE_QR_KEY, JSON.stringify(qr));
    } else if (!expectedCarNum) {
      localStorage.removeItem(ACTIVE_QR_KEY);
    } else {
      const current = readStoredQr(expectedCarNum);
      if (current) localStorage.removeItem(ACTIVE_QR_KEY);
    }
  } catch {
    // 스토리지 접근 불가 환경은 무시
  }
}

/** 에이전트 답 읽기: 서버 음성이 있으면 재생, 없으면 브라우저 음성으로. 정상 완료 여부를 반환한다. */
function speakReply(r: Pick<VoiceReply, 'audio_b64' | 'reply_text'>): Promise<boolean> {
  if (r.audio_b64) return playAudio(r.audio_b64);
  return r.reply_text ? speakWithBrowser(r.reply_text) : Promise.resolve(false);
}

/** 차량별 AI 대화를 이미 시작했는지 (첫 안내를 다시 하지 않게) */
let agentStartedFor: string | null = null;
/** 대화 중 차량이 바뀌거나 주문을 다시 받으면 진행 중인 대화를 버리기 위한 번호 */
let conversation = 0;

function stopVoice() {
  stopListening();
  cancelRecording();
  stopAudio();
  releaseVoiceLock();
  conversation += 1;
}

export const useOrderStore = create<OrderState>((set, get) => ({
  carNum: null,
  voiceMode: 'browser',
  voiceIO: { stt: 'browser', tts: 'browser' },
  ...initial,

  initVoice: async () => {
    const status = await getVoiceStatus();
    const mode: VoiceMode = status.enabled ? 'agent' : 'browser';
    setServerVoice(mode === 'agent' && status.tts === 'openai'); // 다른 안내 방송도 서버 음성으로
    set({ voiceMode: mode, voiceIO: { stt: status.stt, tts: status.tts } });
    return mode;
  },

  restart: () => {
    const { carNum, voiceMode } = get();
    clearPaymentTimer();
    stopVoice();
    writeStoredQr(null, carNum);
    if (voiceMode === 'agent' && carNum) void resetVoiceSession(carNum).catch(() => undefined);
    agentStartedFor = null;
    set({ ...initial });
  },

  setCar: (carNum) => {
    const prevCar = get().carNum;
    if (prevCar === carNum) {
      if (carNum && get().phase !== 'qr') {
        const synced = readStoredQr(carNum);
        if (synced) applyQrState(synced.carNum, synced.order, synced.paymentUrl, synced.paymentExpiresAt, false, !!synced.qrSpokenByAgent);
      }
      return;
    }
    clearPaymentTimer();
    stopVoice();
    if (prevCar && !carNum) writeStoredQr(null, prevCar);
    agentStartedFor = null;
    const synced = readStoredQr(carNum);
    if (synced) {
      applyQrState(synced.carNum, synced.order, synced.paymentUrl, synced.paymentExpiresAt, false, !!synced.qrSpokenByAgent);
      return;
    }
    set({ carNum, ...initial });
  },

  converse: async () => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
    if (get().voiceMode !== 'agent') return get().listen();
    if (!tryAcquireVoiceLock(carNum)) return get().phase;
    const id = ++conversation;
    const alive = () => id === conversation && get().carNum === carNum;

    try {
      if (agentStartedFor !== carNum) {
        set({ phase: 'processing', error: null });
        const hello = await startVoiceSession(carNum);
        if (!alive()) return get().phase;
        agentStartedFor = carNum;
        set({ phase: 'idle', agentReply: hello.reply_text });
        await speakReply(hello);
      }

      let silent = 0;
      for (let turn = 0; turn < MAX_AGENT_TURNS && alive(); turn++) {
        if (!tryAcquireVoiceLock(carNum)) return get().phase; // 다른 탭이 락을 획득했으면 중복 입력 중단
        set({ phase: 'listening', error: null });
        const browserStt = get().voiceIO.stt === 'browser';
        let heard: Blob | string;
        try {
          heard = browserStt ? await listenOnce() : await recordUtterance();
        } catch (e) {
          if (!alive()) return get().phase;
          if (!(e instanceof NoSpeechError || (browserStt && e instanceof Error && e.message.includes('들리지')))) throw e;
          // 대답이 없음: REASK_DELAY_MS(2초) 기다렸다가 에이전트가 다시 묻는다 (빈 말 → "다시 말씀해주세요")
          if (++silent > MAX_NO_SPEECH) {
            set({ phase: 'retry', error: '말소리가 들리지 않았습니다. 다시 말하기를 누르거나 화면에서 골라 주세요.' });
            return 'retry';
          }
          set({ phase: 'idle' });
          await wait(REASK_DELAY_MS);
          if (!alive()) return get().phase;
          heard = '';
        }
        if (!alive()) return get().phase;

        set({ phase: 'processing', transcript: typeof heard === 'string' && heard ? heard : get().transcript });
        const r =
          typeof heard === 'string' ? await sendVoiceText(carNum, heard) : await sendVoiceTurn(carNum, heard);
        if (heard !== '') silent = 0;
        if (!alive()) return get().phase;
        set({ transcript: r.transcript || get().transcript, agentReply: r.reply_text, phase: 'idle' });

        if (r.should_show_qr && r.fuel_type && r.amount) {
          // 유종은 서버가 이미 저장했다 (고객이 '네'로 확정한 시점)
          const order = { fuelType: r.fuel_type, amount: r.amount };
          agentStartedFor = null;
          showQr(carNum, order, true);
          const spoke = await speakReply(r);
          if (!spoke) {
            const cur = get();
            if (cur.phase === 'qr' && cur.carNum === carNum && cur.qrSpokenByAgent) {
              set({ qrSpokenByAgent: false });
              const stored = readStoredQr(carNum);
              if (stored) writeStoredQr({ ...stored, qrSpokenByAgent: false });
            }
          }
          return 'qr';
        }
        await speakReply(r);
        if (r.phase === 'canceled') {
          agentStartedFor = null;
          set({ phase: 'idle' });
          return 'idle';
        }
      }
      if (alive()) set({ phase: 'retry', error: '음성 주문이 길어졌습니다. 화면에서 유종과 금액을 골라 주세요.' });
      return get().phase;
    } catch (e) {
      if (!alive()) return get().phase;
      set({ phase: 'retry', error: e instanceof Error ? e.message : String(e) });
      return 'retry';
    } finally {
      releaseVoiceLock();
    }
  },

  listen: async () => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
    if (!tryAcquireVoiceLock(carNum)) return get().phase;
    // 듣는 동안 차량 변경·주문 다시 받기·화면 주문이 일어나면 이 결과는 버린다
    const id = conversation;
    const alive = () => id === conversation && get().carNum === carNum;
    set({ phase: 'listening', error: null });
    try {
      const text = await listenOnce();
      if (!alive()) return get().phase;
      return await get().submit(text);
    } catch (e) {
      if (!alive() || e instanceof ListenCanceledError) return get().phase;
      set({ phase: 'retry', error: e instanceof Error ? e.message : String(e) });
      return 'retry';
    } finally {
      releaseVoiceLock();
    }
  },

  submit: async (text) => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
    set({ phase: 'processing', transcript: text, error: null });

    const order = parseOrder(text);
    if (!order) {
      set({ phase: 'retry', error: '유종(휘발유/경유)과 금액(예: 5만원)을 함께 말씀해주세요.' });
      return 'retry';
    }
    return get().submitOrder(order);
  },

  submitOrder: async (order) => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
    stopVoice(); // 화면으로 고르면 진행 중인 음성 대화는 멈춘다
    set({ phase: 'processing', error: null });
    try {
      await orderFuelType(carNum, order.fuelType); // 유종만 DB에 저장
    } catch (e) {
      set({ phase: 'retry', error: `유종 저장 실패: ${e instanceof Error ? e.message : String(e)}` });
      return 'retry';
    }
    // 다른 차량으로 바뀌었으면 결과를 버린다.
    if (get().carNum !== carNum) return get().phase;

    showQr(carNum, order);
    return 'qr';
  },
}));

/**
 * 결제 QR을 띄우고 제한시간(PAYMENT_TIMEOUT_MS, 2분)을 건다.
 * 시간이 지나면 주문 단계로 돌아간다. 서버도 그 뒤 결제를 거절하므로(410) 예전 QR로는 로봇이 움직이지 않는다.
 * 돌아가는 건 PAYMENT_GRACE_MS 뒤: 마지막 순간 결제가 차량 목록 조회(1.5초)로 화면에 잡힐 시간을 준다.
 * 결제가 되면 차량이 paid 가 되어 화면이 setCar(null)을 부르므로 타이머가 지워진다.
 */
function applyQrState(
  carNum: string,
  order: ParsedOrder,
  paymentUrl: string,
  expiresAt: number,
  persist: boolean,
  qrSpokenByAgent = false,
) {
  clearPaymentTimer();
  stopVoice();
  agentStartedFor = null;
  if (persist) {
    writeStoredQr({ carNum, order, paymentUrl, paymentExpiresAt: expiresAt, qrSpokenByAgent });
  }
  useOrderStore.setState({
    carNum,
    phase: 'qr',
    order,
    paymentExpiresAt: expiresAt,
    paymentExpiredAt: null,
    paymentUrl,
    error: null,
    qrSpokenByAgent,
  });
  const remaining = Math.max(0, expiresAt + PAYMENT_GRACE_MS - Date.now());
  paymentTimer = setTimeout(() => {
    paymentTimer = null;
    const s = useOrderStore.getState();
    if (s.phase !== 'qr' || s.carNum !== carNum || s.paymentExpiresAt !== expiresAt) return;
    s.restart();
    useOrderStore.setState({ paymentExpiredAt: Date.now() });
  }, remaining);
}

function showQr(carNum: string, order: ParsedOrder, qrSpokenByAgent = false) {
  const expiresAt = Date.now() + PAYMENT_TIMEOUT_MS;
  const paymentUrl = buildPaymentUrl(carNum, order.fuelType, order.amount, expiresAt);
  applyQrState(carNum, order, paymentUrl, expiresAt, true, qrSpokenByAgent);
}

if (typeof window !== 'undefined') {
  window.addEventListener('beforeunload', releaseVoiceLock);
  window.addEventListener('storage', (e) => {
    if (e.key !== ACTIVE_QR_KEY) return;
    const currentCar = useOrderStore.getState().carNum;
    const synced = readAnyStoredQr();
    if (synced && (!currentCar || currentCar === synced.carNum)) {
      applyQrState(synced.carNum, synced.order, synced.paymentUrl, synced.paymentExpiresAt, false, !!synced.qrSpokenByAgent);
    } else if (!synced && useOrderStore.getState().phase === 'qr') {
      clearPaymentTimer();
      stopVoice();
      useOrderStore.setState({ ...initial });
    }
  });
}
