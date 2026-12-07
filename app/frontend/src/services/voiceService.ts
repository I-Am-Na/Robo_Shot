// 서버 AI 음성 주문 (OpenAI STT·TTS + 팀 AI 에이전트). 백엔드 /voice API.
import type { BaseResponse } from '@/types/api';
import { request } from './apiClient';

/** 음성 주문(OpenAI 인식·주문 에이전트·음성 합성)은 수 초~십수 초 걸린다: 기본 제한시간(8초) 대신 */
export const VOICE_TIMEOUT_MS = 30 * 1000;

export interface VoiceReply extends BaseResponse {
  reply_text: string | null;
  /** mp3 (base64). TTS 실패 시 null */
  audio_b64: string | null;
  /** collecting | confirming | confirmed | canceled */
  phase: string | null;
  intent: string | null;
  /** 음성 인식 결과 */
  transcript: string | null;
  /** 고객이 '네'로 확정: 유종은 서버가 저장했고, 결제 QR을 보여준다 */
  should_show_qr: boolean;
  fuel_type: '휘발유' | '경유' | null;
  amount: number | null;
  liters: number | null;
}

export interface VoiceStatus {
  /** AI 에이전트로 주문을 받을 수 있는지 */
  enabled: boolean;
  /** 듣기: browser(크롬 음성 인식 → 글자) | openai(녹음 → 서버) */
  stt: 'browser' | 'openai';
  /** 읽기: browser(브라우저 내장 음성) | openai(서버 mp3) */
  tts: 'browser' | 'openai';
}

/** 서버 AI 음성 주문 상태. 실패하면 꺼짐 (기존 방식으로) */
export async function getVoiceStatus(): Promise<VoiceStatus> {
  try {
    const res = await request<BaseResponse & Partial<VoiceStatus>>('/voice/status');
    return {
      enabled: !!res.enabled,
      stt: res.stt === 'openai' ? 'openai' : 'browser',
      tts: res.tts === 'openai' ? 'openai' : 'browser',
    };
  } catch {
    return { enabled: false, stt: 'browser', tts: 'browser' };
  }
}

export function startVoiceSession(carNum: string): Promise<VoiceReply> {
  return request<VoiceReply>('/voice/session/start', {
    method: 'POST',
    body: JSON.stringify({ car_num: carNum }),
    timeoutMs: VOICE_TIMEOUT_MS,
  });
}

export async function sendVoiceTurn(carNum: string, audio: Blob): Promise<VoiceReply> {
  return request<VoiceReply>('/voice/session/turn', {
    method: 'POST',
    body: JSON.stringify({ car_num: carNum, audio_b64: await blobToBase64(audio), mime_type: audio.type || 'audio/webm' }),
    timeoutMs: VOICE_TIMEOUT_MS,
  });
}

/** 브라우저가 인식한 글자를 에이전트에 보낸다 (stt=browser) */
export function sendVoiceText(carNum: string, text: string): Promise<VoiceReply> {
  return request<VoiceReply>('/voice/session/turn', {
    method: 'POST',
    body: JSON.stringify({ car_num: carNum, text }),
    timeoutMs: VOICE_TIMEOUT_MS,
  });
}

export function resetVoiceSession(carNum: string): Promise<VoiceReply> {
  return request<VoiceReply>('/voice/session/reset', {
    method: 'POST',
    body: JSON.stringify({ car_num: carNum }),
    timeoutMs: VOICE_TIMEOUT_MS,
  });
}

export async function ttsAudio(text: string): Promise<string | null> {
  const res = await request<BaseResponse & { audio_b64: string | null }>('/voice/tts', {
    method: 'POST',
    body: JSON.stringify({ text }),
    timeoutMs: VOICE_TIMEOUT_MS,
  });
  return res.audio_b64;
}

let current: HTMLAudioElement | null = null;
let currentDone: ((ok: boolean) => void) | null = null;
let autoplayBlocked = false;
const autoplayListeners = new Set<(blocked: boolean) => void>();

export function notifyAutoplayBlocked(blocked: boolean): void {
  if (autoplayBlocked === blocked) return;
  autoplayBlocked = blocked;
  for (const fn of autoplayListeners) fn(blocked);
}

export function isAutoplayBlocked(): boolean {
  return autoplayBlocked;
}

export function subscribeAutoplayBlocked(fn: (blocked: boolean) => void): () => void {
  autoplayListeners.add(fn);
  return () => autoplayListeners.delete(fn);
}

/** mp3(base64) 재생. 정상 완료하면 true, 실패·중단되면 false로 resolve */
export function playAudio(b64: string | null): Promise<boolean> {
  if (!b64 || typeof Audio === 'undefined') return Promise.resolve(false);
  stopAudio();
  return new Promise((resolve) => {
    const audio = new Audio(`data:audio/mpeg;base64,${b64}`);
    let settled = false;
    const done = (ok: boolean) => {
      if (settled) return;
      settled = true;
      audio.onended = null;
      audio.onerror = null;
      if (current === audio) {
        current = null;
        currentDone = null;
      }
      resolve(ok);
    };
    current = audio;
    currentDone = done;
    audio.onended = () => done(true);
    audio.onerror = () => done(false);
    const playPromise = audio.play();
    if (playPromise && typeof playPromise.then === 'function') {
      playPromise
        .then(() => notifyAutoplayBlocked(false))
        .catch((err: unknown) => {
          if (err && typeof err === 'object' && 'name' in err && (err as { name?: string }).name === 'NotAllowedError') {
            notifyAutoplayBlocked(true);
          }
          done(false);
        });
    }
  });
}

export function stopAudio(): void {
  const audio = current;
  const done = currentDone;
  current = null;
  currentDone = null;
  audio?.pause();
  done?.(false);
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '');
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}
