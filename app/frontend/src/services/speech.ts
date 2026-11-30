// 음성 안내 (TTS).
// 서버 AI 음성(OpenAI TTS)을 쓸 수 있으면 그것으로, 아니면(또는 실패하면) 브라우저 내장 음성(Web Speech API)으로 말한다.
import { playAudio, stopAudio, ttsAudio } from './voiceService';

let serverVoice = false;

/** 서버 AI 음성 사용 여부 (GET /voice/status 결과로 정한다) */
export function setServerVoice(enabled: boolean): void {
  serverVoice = enabled;
}

export function isServerVoice(): boolean {
  return serverVoice;
}

export const FUELING_START_MESSAGE = '주유를 시작합니다. 유종과 금액을 말씀해주세요';
export const ORDER_RETRY_MESSAGE = '잘 듣지 못했습니다. 유종과 금액을 다시 말씀해주세요';
export const PAYMENT_QR_MESSAGE = '화면의 QR 코드로 결제해주세요';
export const PAID_MESSAGE = '결제가 완료되었습니다. 주유를 시작합니다';
export const DONE_MESSAGE = '주유가 끝났습니다. 안녕히 가세요';
export const WAITING_MESSAGE = '앞 차량 주유가 끝나면 바로 시작합니다. 잠시 기다려 주세요';
export const FAULT_MESSAGE = '주유를 마치지 못했습니다. 관리자가 확인할 때까지 차 안에서 기다려 주세요';
export const EMERGENCY_MESSAGE = '긴급 정지를 요청했습니다. 차에서 내리지 말고 기다려 주세요';

export function isSpeechSupported(): boolean {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

function koreanVoice(): SpeechSynthesisVoice | undefined {
  return window.speechSynthesis.getVoices().find((v) => v.lang.toLowerCase().startsWith('ko'));
}

/** 말하기. 다 말하면(또는 실패하면) resolve된다. */
export async function speak(text: string): Promise<void> {
  if (serverVoice) {
    try {
      const audio = await ttsAudio(text);
      if (audio) return playAudio(audio);
    } catch {
      // 서버 음성이 실패하면 아래 브라우저 음성으로
    }
  }
  return speakWithBrowser(text);
}

/** 브라우저 내장 음성으로만 말하기 (AI 에이전트 답을 읽을 때) */
export function speakWithBrowser(text: string): Promise<void> {
  return new Promise((resolve) => {
    if (!isSpeechSupported()) return resolve();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'ko-KR';
    const voice = koreanVoice();
    if (voice) utterance.voice = voice;
    utterance.onend = () => resolve();
    utterance.onerror = () => resolve();
    window.speechSynthesis.speak(utterance);
  });
}

/**
 * 브라우저는 사용자가 한 번 클릭하기 전에는 소리를 막는다.
 * "음성 안내 켜기" 클릭 시 호출해 이후 자동 안내가 나오게 한다.
 */
export function unlockSpeech(): void {
  stopAudio();
  if (!isSpeechSupported()) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(''));
}
