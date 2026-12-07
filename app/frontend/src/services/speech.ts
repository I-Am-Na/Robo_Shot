// 음성 안내 (TTS).
// 서버 AI 음성(OpenAI TTS)을 쓸 수 있으면 그것으로, 아니면(또는 실패하면) 브라우저 내장 음성(Web Speech API)으로 말한다.
import { notifyAutoplayBlocked, playAudio, stopAudio, ttsAudio } from './voiceService';

let serverVoice = false;
/** 안내 음성이 겹쳐 서로 끊지 않도록 직렬로 이어서 재생한다 */
let speechQueue: Promise<void> = Promise.resolve();
let speechGen = 0;

/** 서버 AI 음성 사용 여부 (GET /voice/status 결과로 정한다) */
export function setServerVoice(enabled: boolean): void {
  serverVoice = enabled;
}

export const FUELING_START_MESSAGE = '주유를 시작합니다. 유종과 금액을 말씀해주세요';
export const ORDER_RETRY_MESSAGE = '잘 듣지 못했습니다. 유종과 금액을 다시 말씀해주세요';
export const PAYMENT_QR_MESSAGE = '화면의 QR 코드로 결제해주세요';
export const PAID_MESSAGE = '결제가 완료되었습니다. 주유를 시작합니다';
export const DONE_MESSAGE = '주유가 끝났습니다. 안녕히 가세요';
export const WAITING_MESSAGE = '앞 차량 주유가 끝나면 바로 시작합니다. 잠시 기다려 주세요';
export const MISALIGNED_MESSAGE = '주차선에 제대로 정차되지 않았습니다. 정지선에 맞춰 다시 정차해 주세요';
export const FAULT_MESSAGE = '주유를 마치지 못했습니다. 관리자가 확인할 때까지 차 안에서 기다려 주세요';
export const EMERGENCY_MESSAGE = '긴급 정지를 요청했습니다. 차에서 내리지 말고 기다려 주세요';

export function isSpeechSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

function koreanVoice(): SpeechSynthesisVoice | undefined {
  return window.speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith('ko'));
}

async function speakNow(text: string, gen: number): Promise<void> {
  if (gen !== speechGen) return;
  if (serverVoice) {
    try {
      const audio = await ttsAudio(text);
      if (gen !== speechGen) return;
      if (audio) {
        await playAudio(audio);
        return;
      }
    } catch {
      // 서버 음성이 실패하면 아래 브라우저 음성으로
    }
  }
  if (gen !== speechGen) return;
  await speakWithBrowser(text);
}

/** 말하기. 이미 재생 중인 음성이 있으면 끝난 뒤 이어서 말한다. */
export function speak(text: string): Promise<void> {
  const gen = speechGen;
  const run = speechQueue.then(() => speakNow(text, gen));
  speechQueue = run.catch(() => undefined);
  return run;
}

/** 브라우저 내장 음성으로만 말하기 (AI 에이전트 답을 읽을 때). 정상 완료하면 true, 실패하면 false */
export function speakWithBrowser(text: string): Promise<boolean> {
  return new Promise((resolve) => {
    if (!isSpeechSupported()) return resolve(false);
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'ko-KR';
    const voice = koreanVoice();
    if (voice) utterance.voice = voice;
    utterance.onstart = () => notifyAutoplayBlocked(false);
    utterance.onend = () => resolve(true);
    utterance.onerror = (e) => {
      if (e.error === 'not-allowed') notifyAutoplayBlocked(true);
      resolve(false);
    };
    window.speechSynthesis.speak(utterance);
  });
}

/**
 * 브라우저는 사용자가 한 번 클릭하기 전에는 소리를 막는다.
 * 화면 터치 또는 "음성 안내 켜기" 클릭 시 호출해 이후 자동 안내가 나오게 한다.
 */
export function unlockSpeech(): void {
  speechGen += 1;
  stopAudio();
  notifyAutoplayBlocked(false);
  if (!isSpeechSupported()) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(''));
}
