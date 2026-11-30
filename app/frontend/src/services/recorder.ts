// 마이크로 한 문장을 녹음한다. 말이 끝나고 잠시 조용하면 자동으로 멈춘다.

export interface RecordOptions {
  /** 말이 끝났다고 볼 조용한 시간 (ms) */
  silenceMs?: number;
  /** 말을 시작하지 않으면 포기하는 시간 (ms) */
  startTimeoutMs?: number;
  /** 최대 녹음 시간 (ms) */
  maxMs?: number;
  /** 말소리로 볼 음량 (0~1, RMS) */
  threshold?: number;
}

export class NoSpeechError extends Error {
  constructor() {
    super('말소리가 들리지 않았습니다.');
    this.name = 'NoSpeechError';
  }
}

let abortCurrent: (() => void) | null = null;

export function isRecordingSupported(): boolean {
  return typeof navigator !== 'undefined' && !!navigator.mediaDevices?.getUserMedia && typeof MediaRecorder !== 'undefined';
}

/** 지금 녹음 중이면 멈추고 버린다 (차량 바뀜·주문 바꾸기). */
export function cancelRecording(): void {
  abortCurrent?.();
}

/** 한 문장 녹음 → Blob (audio/webm 등). 말이 없으면 NoSpeechError. */
export async function recordUtterance(opts: RecordOptions = {}): Promise<Blob> {
  const { silenceMs = 2000, startTimeoutMs = 8000, maxMs = 20000, threshold = 0.02 } = opts;
  if (!isRecordingSupported()) throw new Error('이 브라우저는 녹음을 지원하지 않습니다.');

  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 },
    });
  } catch {
    throw new Error('마이크 권한이 없거나 마이크를 찾을 수 없습니다.');
  }

  const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/ogg;codecs=opus', 'audio/mp4'].find(
    (m) => MediaRecorder.isTypeSupported?.(m),
  );
  const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
  const chunks: Blob[] = [];
  recorder.ondataavailable = (e) => e.data.size > 0 && chunks.push(e.data);

  const ctx = new AudioContext();
  const analyser = ctx.createAnalyser();
  analyser.fftSize = 1024;
  ctx.createMediaStreamSource(stream).connect(analyser);
  const buf = new Float32Array(analyser.fftSize);

  return new Promise<Blob>((resolve, reject) => {
    let spoke = false;
    let aborted = false;
    let lastVoice = performance.now();
    const started = performance.now();

    const cleanup = () => {
      clearInterval(timer);
      abortCurrent = null;
      stream.getTracks().forEach((t) => t.stop());
      void ctx.close();
    };
    const finish = () => {
      if (recorder.state !== 'inactive') recorder.stop();
    };
    recorder.onstop = () => {
      cleanup();
      if (aborted) return reject(new Error('녹음을 취소했습니다.'));
      if (!spoke) return reject(new NoSpeechError());
      resolve(new Blob(chunks, { type: recorder.mimeType || mime || 'audio/webm' }));
    };
    abortCurrent = () => {
      aborted = true;
      finish();
    };

    const timer = setInterval(() => {
      analyser.getFloatTimeDomainData(buf);
      let sum = 0;
      for (const v of buf) sum += v * v;
      const rms = Math.sqrt(sum / buf.length);
      const now = performance.now();
      if (rms > threshold) {
        spoke = true;
        lastVoice = now;
      }
      if (spoke && now - lastVoice > silenceMs) finish();
      else if (!spoke && now - started > startTimeoutMs) finish();
      else if (now - started > maxMs) finish();
    }, 100);

    recorder.start(250);
  });
}
