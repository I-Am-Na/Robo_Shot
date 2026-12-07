/**
 * 실제 키오스크 창(/kiosk/1, /kiosk/2)이 열려 있는지 같은 브라우저의 다른 탭(관리자 대시보드)에 알린다.
 *
 * - localStorage heartbeat(TTL 6초) + BroadcastChannel로 즉시 동기화한다.
 * - 각 키오스크 창의 담당 lineNum을 함께 기록해, 대시보드는 열려 있는 라인의 자동 음성 안내만 건너뛴다.
 */
import type { LineNum } from '@/types/api';

const STORAGE_KEY = 'robo-shot:kiosk-presence';
const CHANNEL_NAME = 'robo-shot:kiosk-presence';
const HEARTBEAT_MS = 2000;
const TTL_MS = 6000;

interface PresenceEntry {
  lineNum: LineNum;
  expiresAt: number;
}

type PresenceMap = Record<string, PresenceEntry>;

function isLineNum(v: unknown): v is LineNum {
  return v === 1 || v === 2;
}

function readPresence(now = Date.now()): PresenceMap {
  if (typeof localStorage === 'undefined') return {};
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    const alive: PresenceMap = {};
    for (const [id, entry] of Object.entries(parsed)) {
      if (
        entry &&
        typeof entry === 'object' &&
        isLineNum((entry as Partial<PresenceEntry>).lineNum) &&
        typeof (entry as Partial<PresenceEntry>).expiresAt === 'number' &&
        (entry as PresenceEntry).expiresAt > now
      ) {
        alive[id] = {
          lineNum: (entry as PresenceEntry).lineNum,
          expiresAt: (entry as PresenceEntry).expiresAt,
        };
      }
    }
    return alive;
  } catch {
    return {};
  }
}

function writePresence(map: PresenceMap): void {
  if (typeof localStorage === 'undefined') return;
  try {
    if (Object.keys(map).length === 0) {
      localStorage.removeItem(STORAGE_KEY);
    } else {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(map));
    }
  } catch {
    // 스토리지 접근 불가 환경은 무시
  }
}

function openChannel(): BroadcastChannel | null {
  if (typeof BroadcastChannel === 'undefined') return null;
  try {
    return new BroadcastChannel(CHANNEL_NAME);
  } catch {
    return null;
  }
}

function linesKey(lines: readonly LineNum[]): string {
  return lines.join(',');
}

/** 현재 열려 있는 키오스크 창들의 담당 라인 번호 목록을 오름차순으로 반환한다. */
export function getOpenKioskLines(now = Date.now()): LineNum[] {
  const lines = new Set<LineNum>();
  for (const entry of Object.values(readPresence(now))) {
    lines.add(entry.lineNum);
  }
  return Array.from(lines).sort((a, b) => a - b);
}

/** 현재 열려 있는 키오스크 창이 있는지 반환한다. lineNum을 주면 해당 라인만 확인한다. */
export function hasOpenKiosk(lineNum?: LineNum, now = Date.now()): boolean {
  const lines = getOpenKioskLines(now);
  return lineNum === undefined ? lines.length > 0 : lines.includes(lineNum);
}

/**
 * 실제 키오스크 창이 마운트될 때 호출한다.
 * 언마운트·창 닫힘 시 자동으로 등록을 해제한다.
 */
export function announceKioskOpen(lineNum: LineNum): () => void {
  const tabId = `kiosk-${lineNum}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  const channel = openChannel();

  const beat = () => {
    const map = readPresence();
    map[tabId] = { lineNum, expiresAt: Date.now() + TTL_MS };
    writePresence(map);
    channel?.postMessage({ type: 'heartbeat', tabId, lineNum });
  };

  let closed = false;
  const leave = () => {
    if (closed) return;
    closed = true;
    const map = readPresence();
    delete map[tabId];
    writePresence(map);
    channel?.postMessage({ type: 'leave', tabId, lineNum });
  };

  beat();
  const timer = window.setInterval(beat, HEARTBEAT_MS);
  window.addEventListener('beforeunload', leave);
  window.addEventListener('pagehide', leave);

  return () => {
    window.clearInterval(timer);
    window.removeEventListener('beforeunload', leave);
    window.removeEventListener('pagehide', leave);
    leave();
    channel?.close();
  };
}

/**
 * 열려 있는 키오스크 창 라인 목록 변화를 구독한다 (관리자 대시보드용).
 */
export function subscribeKioskPresence(onChange: (openLines: LineNum[]) => void): () => void {
  let current = linesKey(getOpenKioskLines());
  const sync = () => {
    const nextLines = getOpenKioskLines();
    const next = linesKey(nextLines);
    if (next !== current) {
      current = next;
      onChange(nextLines);
    }
  };

  const channel = openChannel();
  const onMessage = () => sync();
  channel?.addEventListener('message', onMessage);

  const onStorage = (e: StorageEvent) => {
    if (e.key === null || e.key === STORAGE_KEY) sync();
  };
  window.addEventListener('storage', onStorage);
  const timer = window.setInterval(sync, HEARTBEAT_MS);

  return () => {
    window.clearInterval(timer);
    window.removeEventListener('storage', onStorage);
    channel?.removeEventListener('message', onMessage);
    channel?.close();
  };
}
