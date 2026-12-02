// 브라우저 내장 음성 인식(Web Speech API, 크롬 지원) 래퍼.
// 크롬은 음성을 Google 서버로 보내 인식하므로 인터넷 연결이 필요하다.

interface RecognitionResultEvent {
  resultIndex: number;
  results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }>;
}

interface RecognitionErrorEvent {
  error: string;
}

interface Recognition {
  lang: string;
  interimResults: boolean;
  maxAlternatives: number;
  continuous: boolean;
  onresult: ((e: RecognitionResultEvent) => void) | null;
  onerror: ((e: RecognitionErrorEvent) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type RecognitionCtor = new () => Recognition;

function getCtor(): RecognitionCtor | undefined {
  if (typeof window === 'undefined') return undefined;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition;
}

export function isRecognitionSupported(): boolean {
  return getCtor() !== undefined;
}

const ERROR_MESSAGES: Record<string, string> = {
  'no-speech': '말소리가 들리지 않았습니다.',
  'audio-capture': '마이크를 찾을 수 없습니다.',
  'not-allowed': '마이크 권한이 없습니다. 브라우저 주소창에서 마이크를 허용해주세요.',
  network: '음성 인식 서버에 연결할 수 없습니다 (인터넷 필요).',
};

/** stopListening()으로 듣기를 취소했을 때. 인식 실패가 아니므로 '다시 말해 주세요'로 처리하지 않는다. */
export class ListenCanceledError extends Error {
  constructor() {
    super('듣기를 취소했습니다.');
    this.name = 'ListenCanceledError';
  }
}

let current: Recognition | null = null;
/** 지금 듣고 있는 listenOnce 를 취소로 끝낸다 */
let cancelCurrent: (() => void) | null = null;

export interface ListenOptions {
  /** 말이 멈춘 뒤 이만큼 조용하면 끝 (ms). 크롬 기본은 너무 짧아 "휘발유… 오만원"이 잘린다 */
  silenceMs?: number;
  /** 말을 시작하지 않으면 포기하는 시간 (ms) */
  startTimeoutMs?: number;
  /** 최대 듣기 시간 (ms) */
  maxMs?: number;
}

/** 손님이 말을 시작해서 끝낼 때까지 기다린 기본값 */
export const LISTEN_SILENCE_MS = 3000;
export const LISTEN_START_TIMEOUT_MS = 8000;

/** 한 문장을 듣고 인식한 텍스트를 돌려준다. 말이 멈춘 뒤 silenceMs 동안 조용하면 끝낸다. */
export function listenOnce(opts: ListenOptions = {}): Promise<string> {
  const { silenceMs = LISTEN_SILENCE_MS, startTimeoutMs = LISTEN_START_TIMEOUT_MS, maxMs = 20000 } = opts;
  const Ctor = getCtor();
  if (!Ctor) return Promise.reject(new Error('이 브라우저는 음성 인식을 지원하지 않습니다. 크롬을 사용해주세요.'));

  stopListening(); // 앞의 듣기는 취소로 끝낸다
  const recognition = new Ctor();
  current = recognition;
  recognition.lang = 'ko-KR';
  recognition.interimResults = true; // 말하는 중에도 결과를 받아 '아직 말하는 중'인지 안다
  recognition.maxAlternatives = 1;
  recognition.continuous = true; // 잠깐 쉬어도 끊지 않고, 아래 silenceMs 로 직접 끝낸다

  return new Promise((resolve, reject) => {
    let settled = false;
    let finalText = '';
    let interimText = '';
    let timer: ReturnType<typeof setTimeout> | undefined;
    const started = Date.now();

    const text = () => `${finalText} ${interimText}`.replace(/\s+/g, ' ').trim();
    const finish = (err?: Error) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      clearTimeout(maxTimer);
      if (current === recognition) {
        current = null;
        cancelCurrent = null;
      }
      recognition.onresult = recognition.onerror = recognition.onend = null;
      try {
        recognition.stop();
      } catch {
        // 이미 끝남
      }
      if (err) reject(err);
      else if (text()) resolve(text());
      else reject(new Error(ERROR_MESSAGES['no-speech']));
    };
    const waitSilence = (ms: number) => {
      clearTimeout(timer);
      timer = setTimeout(() => finish(), ms);
    };

    recognition.onresult = (e) => {
      interimText = '';
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) finalText += ` ${r[0]?.transcript ?? ''}`;
        else interimText += ` ${r[0]?.transcript ?? ''}`;
      }
      waitSilence(silenceMs); // 말소리가 들어올 때마다 다시 3초 기다림
    };
    recognition.onerror = (e) => {
      if (e.error === 'no-speech' && !text() && Date.now() - started < startTimeoutMs) {
        return; // 크롬이 8초 전에 no-speech를 보내도 onend에서 다시 듣도록 둔다
      }
      if (e.error === 'no-speech' || e.error === 'aborted') return finish(); // 들은 게 있으면 그걸로
      finish(new Error(ERROR_MESSAGES[e.error] ?? `음성 인식 오류: ${e.error}`));
    };
    recognition.onend = () => {
      // 크롬이 스스로 끝낸 경우: 아직 기다릴 시간이 남았으면 다시 듣는다
      if (settled) return;
      if (!text() && Date.now() - started < startTimeoutMs) {
        try {
          recognition.start();
          return;
        } catch {
          // 다시 시작 못 하면 그대로 끝
        }
      }
      finish();
    };

    cancelCurrent = () => finish(new ListenCanceledError());
    const maxTimer = setTimeout(() => finish(), maxMs);
    waitSilence(startTimeoutMs); // 말을 시작하기 전까지는 8초 기다림
    recognition.start();
  });
}

/** 듣기 취소: 대기 중인 listenOnce 는 ListenCanceledError 로 끝난다 (들은 글자로 처리하지 않음). */
export function stopListening(): void {
  const cancel = cancelCurrent;
  const rec = current;
  cancelCurrent = null;
  current = null;
  cancel?.(); // 먼저 취소로 끝내야 abort()의 'aborted' 오류가 들은 글자로 처리되지 않는다
  try {
    rec?.abort();
  } catch {
    // 이미 끝남
  }
}
