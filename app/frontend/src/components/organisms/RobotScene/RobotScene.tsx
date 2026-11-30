import { useEffect, useState } from 'react';
import styles from './RobotScene.module.css';

/**
 * rest     : 대기 위치 (팔 접힘, 노즐 아래로)
 * approach : 주유구 쪽으로 가는 중 / 빠져나오는 중
 * reach    : 노즐이 주유구에 들어간 상태
 */
export type ArmPose = 'rest' | 'approach' | 'reach';
export type DoorState = 'closed' | 'open' | 'sealed';
export type SceneTone = 'normal' | 'warn' | 'stop' | 'unknown';

export interface RobotSceneProps {
  pose: ArmPose;
  carPresent: boolean;
  door: DoorState;
  /** 연료가 흐르는 표시 (로봇이 주유 단계를 보고했을 때만) */
  flowing?: boolean;
  tone?: SceneTone;
  label: string;
  /** 처음 나타날 때 차량이 오른쪽에서 들어오는 움직임 */
  driveIn?: boolean;
}

// 어깨·팔꿈치·손목 각도 (도). 0 = 위쪽, 시계 방향이 +. 링크 길이 170 / 150 / 노즐 50.
const POSES: Record<ArmPose, [number, number, number]> = {
  rest: [8, 62, 110],
  approach: [22, 80, 60],
  reach: [35, 89.4, 25.7],
};

const JOINT: Record<SceneTone, string> = {
  normal: 'var(--k-ink)',
  unknown: 'var(--k-muted)',
  warn: 'var(--k-warn)',
  stop: 'var(--k-danger)',
};

const rot = (x: number, y: number, deg: number) => ({ transform: `translate(${x}px, ${y}px) rotate(${deg}deg)` });

/** 차량 옆모습과 산업용 로봇 팔. 자세가 바뀌면 관절이 천천히 움직인다. */
export function RobotScene({ pose, carPresent, door, flowing, tone = 'normal', label, driveIn }: RobotSceneProps) {
  const [arrived, setArrived] = useState(!driveIn);
  useEffect(() => {
    if (!driveIn) return;
    const id = window.setTimeout(() => setArrived(true), 60);
    return () => window.clearTimeout(id);
  }, [driveIn]);
  const showCar = carPresent && arrived;
  const [s, e, w] = POSES[pose];
  const joint = JOINT[tone];
  const link = tone === 'unknown' ? 'var(--k-rule2)' : 'var(--k-green-dark)';

  return (
    <svg viewBox="40 170 940 340" role="img" aria-label={label} className={styles.scene}>
      <line x1="40" y1="480" x2="980" y2="480" stroke="var(--k-rule2)" strokeWidth="3" />
      <line x1="340" y1="462" x2="340" y2="480" stroke="var(--k-yellow)" strokeWidth="4" strokeLinecap="round" />
      <text x="330" y="474" fontSize="18" fill="var(--k-muted)" textAnchor="end">정지선</text>

      <g className={styles.car} style={{ transform: showCar ? 'none' : 'translateX(640px)', opacity: showCar ? 1 : 0 }}>
        <path d="M360 440 L360 385 Q362 355 395 350 L470 345 Q520 285 590 280 L740 280 Q790 285 840 340 L910 352 Q940 360 940 392 L940 440 Z" fill="var(--k-sheet)" stroke="var(--k-ink)" strokeWidth="3" strokeLinejoin="round" />
        <path d="M492 342 Q530 297 590 293 L735 293 Q772 298 808 340 Z" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="2" />
        <line x1="650" y1="293" x2="650" y2="341" stroke="var(--k-ink)" strokeWidth="2" />
        <rect x="388" y="360" width="30" height="24" rx="4" className={`${styles.door} ${styles[door]}`} strokeWidth="2.5" />
        {door === 'sealed' && (
          <path d="M396 372l5 5 9-9" fill="none" stroke="var(--k-ink)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
        )}
        <circle cx="455" cy="440" r="40" fill="var(--k-sheet)" stroke="var(--k-ink)" strokeWidth="3" />
        <circle cx="455" cy="440" r="15" fill="none" stroke="var(--k-rule2)" strokeWidth="3" />
        <circle cx="840" cy="440" r="40" fill="var(--k-sheet)" stroke="var(--k-ink)" strokeWidth="3" />
        <circle cx="840" cy="440" r="15" fill="none" stroke="var(--k-rule2)" strokeWidth="3" />
      </g>

      <rect x="100" y="404" width="104" height="76" rx="6" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="2.5" />
      <rect x="126" y="382" width="52" height="24" rx="4" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="2.5" />

      <g className={styles.joint} style={rot(152, 380, s)}>
        <line x1="0" y1="0" x2="0" y2="-170" stroke={link} strokeWidth="20" strokeLinecap="round" className={styles.link} />
        <g className={styles.joint} style={rot(0, -170, e)}>
          <line x1="0" y1="0" x2="0" y2="-150" stroke={link} strokeWidth="16" strokeLinecap="round" className={styles.link} />
          <g className={styles.joint} style={rot(0, -150, w)}>
            <line x1="0" y1="0" x2="0" y2="-50" stroke={link} strokeWidth="9" strokeLinecap="round" className={styles.link} />
            {flowing && <line x1="0" y1="-4" x2="0" y2="-46" className={styles.flow} stroke="var(--k-sheet)" strokeWidth="3" strokeLinecap="round" />}
            <circle r="11" fill="var(--k-sheet)" stroke={joint} strokeWidth="3" className={styles.jointRing} />
          </g>
          <circle r="14" fill="var(--k-sheet)" stroke={joint} strokeWidth="3" className={styles.jointRing} />
        </g>
        <circle r="16" fill="var(--k-sheet)" stroke={joint} strokeWidth="3" className={styles.jointRing} />
      </g>
    </svg>
  );
}
