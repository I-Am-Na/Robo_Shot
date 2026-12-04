import { useState } from 'react';
import { RobotScene } from '@/components/organisms/RobotScene';
import type { OrderPhase } from '@/stores/useOrderStore';
import type { FuelType } from '@/types/api';
import { formatWon, type ParsedOrder } from '@/utils/parseOrder';
import styles from './KioskPanels.module.css';
import { Check, ScenePanel } from './ScenePanel';

const FUELS: FuelType[] = ['휘발유', '경유'];
const PRESETS = [30000, 50000, 70000];
const STEP = 10000;
const MIN = 10000;
const MAX = 300000;

export interface OrderPanelProps {
  carNum: string;
  lineNum: number;
  isLine: boolean;
  /** 지난 방문에 저장된 유종 */
  lastFuel: FuelType | null;
  phase: OrderPhase;
  transcript: string | null;
  error: string | null;
  /** AI 음성 주문: 에이전트가 마지막으로 한 말 */
  agentReply?: string | null;
  canListen: boolean;
  onListen: () => void;
  onSubmitOrder: (order: ParsedOrder) => void;
}

function voiceLine(p: OrderPanelProps): { text: string; tone: '' | 'live' | 'warn' } {
  if (p.phase === 'listening') return { text: '듣고 있습니다. 유종과 금액을 말씀해 주세요', tone: 'live' };
  if (p.phase === 'processing') return { text: '말씀하신 주문을 확인하고 있습니다', tone: 'live' };
  if (p.phase === 'retry' || p.error) return { text: p.error ?? '잘 듣지 못했습니다. 다시 말씀해 주세요', tone: 'warn' };
  if (p.agentReply) return { text: `안내: ${p.agentReply}`, tone: '' };
  return { text: '말로 주문해도 됩니다. 예: “휘발유, 5만 원”', tone: '' };
}

/**
 * 1 · 차량 확인 · 주문: 화면에서 유종과 금액을 고르는 것이 중심, 음성은 보조.
 * 각 줄의 높이를 고정해 상태가 바뀌어도 칸 밖으로 넘치지 않는다.
 */
export function OrderPanel(p: OrderPanelProps) {
  const [fuel, setFuel] = useState<FuelType | null>(p.lastFuel);
  const [preset, setPreset] = useState<number | null>(null);
  const [custom, setCustom] = useState<number | null>(null);
  const busy = p.phase === 'listening' || p.phase === 'processing';
  const amount = custom ?? preset;
  const ready = Boolean(fuel && amount);
  const voice = voiceLine(p);

  return (
    <>
      <ScenePanel
        scene={<RobotScene pose="rest" carPresent driveIn door="closed" label="차량이 정지선에 섰고, 로봇 팔은 접힌 대기 자세입니다" />}
        title={p.isLine ? `${p.lineNum}번 라인에 정차했습니다` : '정차 위치를 확인하고 있습니다'}
        text={
          p.isLine
            ? '카메라로 차량 번호와 정차 위치를 확인했습니다. 로봇은 대기 위치에서 주문을 기다립니다.'
            : '카메라로 차량 번호를 확인했습니다. 정지선에 맞춰 서 주세요.'
        }
      />

      <section className={styles.task} aria-label="주문">
        <h1 className={styles.title}>유종과 금액을 선택해 주세요</h1>
        <p className={styles.lead}>
          {p.lastFuel ? `지난 방문 때 넣은 ${p.lastFuel}를 먼저 골라 두었습니다.` : '화면에서 고르거나 말로 주문할 수 있습니다.'}
        </p>

        <div role="group" aria-labelledby="k-fuel" className={styles.group} style={{ marginTop: 32 }}>
          <div className={styles.labelRow}><p id="k-fuel" className={styles.label}>유종</p></div>
          <div className={styles.grid2}>
            {FUELS.map((f) => (
              <button key={f} type="button" className={`${styles.opt} ${styles.tall}`} aria-pressed={fuel === f} onClick={() => setFuel(f)}>
                {f}
                {fuel === f && <Check className={styles.ck} />}
              </button>
            ))}
          </div>
        </div>

        <div role="group" aria-labelledby="k-amount" className={styles.group} style={{ marginTop: 24 }}>
          <div className={styles.labelRow}>
            <p id="k-amount" className={styles.label}>금액</p>
            {custom !== null && (
              <button type="button" className={styles.linkBtn} onClick={() => setCustom(null)}>정해진 금액으로</button>
            )}
          </div>
          {custom === null ? (
            <div className={styles.grid4}>
              {PRESETS.map((a) => (
                <button key={a} type="button" className={styles.opt} aria-pressed={preset === a} onClick={() => setPreset(a)}>
                  {a / 10000}만 원
                  {preset === a && <Check className={styles.ck} />}
                </button>
              ))}
              <button type="button" className={`${styles.opt} ${styles.small}`} aria-pressed={false} onClick={() => setCustom(preset ?? MIN)}>
                직접 입력
              </button>
            </div>
          ) : (
            <div className={styles.grid4}>
              <button type="button" className={styles.opt} aria-label="1만 원 빼기" disabled={custom <= MIN} onClick={() => setCustom(custom - STEP)}>
                − 1만
              </button>
              <span className={styles.amountValue} aria-live="polite" aria-label={`직접 입력 금액 ${formatWon(custom)}`}>
                {custom / 10000}만 원
              </span>
              <button type="button" className={styles.opt} aria-label="1만 원 더하기" disabled={custom + STEP > MAX} onClick={() => setCustom(custom + STEP)}>
                + 1만
              </button>
              <button type="button" className={styles.opt} aria-label="5만 원 더하기" disabled={custom + 5 * STEP > MAX} onClick={() => setCustom(custom + 5 * STEP)}>
                + 5만
              </button>
            </div>
          )}
        </div>

        <div className={styles.grow} />

        <div className={styles.confirm}>
          <div className={styles.summary} aria-live="polite">
            <span className={styles.label} style={{ fontWeight: 500 }}>선택한 주문</span>
            {ready ? (
              <span className={styles.summaryValue}>{fuel} · {formatWon(amount!)}</span>
            ) : (
              <span className={`${styles.summaryValue} ${styles.empty}`}>{fuel ? '금액을 골라 주세요' : '유종을 골라 주세요'}</span>
            )}
          </div>
          <button
            type="button"
            className={styles.primary}
            disabled={!ready || busy}
            onClick={() => fuel && amount && p.onSubmitOrder({ fuelType: fuel, amount })}
          >
            결제하기
          </button>
        </div>

        {p.canListen && (
          <div className={styles.voice}>
            <svg width="32" height="32" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flex: 'none', color: 'var(--k-muted)' }}>
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
            </svg>
            <div className={styles.voiceBody} aria-live="polite">
              <span className={`${styles.voiceText} ${voice.tone ? styles[voice.tone] : ''}`}>{voice.text}</span>
              <span className={styles.voiceHeard}>
                {p.transcript ? `내 말씀: “${p.transcript}”` : '\u00A0'}
              </span>
            </div>
            <button type="button" className={styles.secondary} disabled={busy} onClick={p.onListen}>
              {busy ? '듣는 중' : p.phase === 'retry' ? '다시 말하기' : '음성으로 주문'}
            </button>
          </div>
        )}
      </section>
    </>
  );
}
