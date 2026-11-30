import { create } from 'zustand';
import { orderFuelType } from '@/services/carService';
import { buildPaymentUrl } from '@/services/paymentService';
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
  error: string | null;
  voiceMode: VoiceMode;
  /** AI 모드의 듣기·읽기 방식 (서버 설정) */
  voiceIO: Pick<VoiceStatus, 'stt' | 'tts'>;
  /** AI 에이전트가 마지막으로 한 말 (화면 표시용) */
  agentReply: string | null;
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
  error: null,
  agentReply: null,
};

/** 에이전트 답 읽기: 서버 음성이 있으면 재생, 없으면 브라우저 음성으로 */
function speakReply(r: Pick<VoiceReply, 'audio_b64' | 'reply_text'>): Promise<void> {
  if (r.audio_b64) return playAudio(r.audio_b64);
  return r.reply_text ? speakWithBrowser(r.reply_text) : Promise.resolve();
}

/** 차량별 AI 대화를 이미 시작했는지 (첫 안내를 다시 하지 않게) */
let agentStartedFor: string | null = null;
/** 대화 중 차량이 바뀌거나 주문을 다시 받으면 진행 중인 대화를 버리기 위한 번호 */
let conversation = 0;

function stopVoice() {
  stopListening();
  cancelRecording();
  stopAudio();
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
    stopVoice();
    if (voiceMode === 'agent' && carNum) void resetVoiceSession(carNum).catch(() => undefined);
    agentStartedFor = null;
    set({ ...initial });
  },

  setCar: (carNum) => {
    if (get().carNum === carNum) return;
    stopVoice();
    agentStartedFor = null;
    set({ carNum, ...initial });
  },

  converse: async () => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
    if (get().voiceMode !== 'agent') return get().listen();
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

        set({ phase: 'processing', transcript: typeof heard === 'string' ? heard : null });
        const r =
          typeof heard === 'string' ? await sendVoiceText(carNum, heard) : await sendVoiceTurn(carNum, heard);
        if (heard !== '') silent = 0;
        if (!alive()) return get().phase;
        set({ transcript: r.transcript, agentReply: r.reply_text, phase: 'idle' });

        if (r.should_show_qr && r.fuel_type && r.amount) {
          // 유종은 서버가 이미 저장했다 (고객이 '네'로 확정한 시점)
          const order = { fuelType: r.fuel_type, amount: r.amount };
          agentStartedFor = null;
          set({ phase: 'qr', order, paymentUrl: buildPaymentUrl(carNum, order.fuelType, order.amount) });
          await speakReply(r);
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
    }
  },

  listen: async () => {
    const carNum = get().carNum;
    if (!carNum) return get().phase;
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

    set({ phase: 'qr', order, paymentUrl: buildPaymentUrl(carNum, order.fuelType, order.amount) });
    return 'qr';
  },
}));
