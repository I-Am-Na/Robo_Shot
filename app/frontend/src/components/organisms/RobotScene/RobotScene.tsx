import { useEffect, useId, useState } from 'react';
import styles from './RobotScene.module.css';

/**
 * rest     : 대기 위치 (노즐이 위쪽 거치대에)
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

/** 노즐 끝 위치 (그림 좌표). 위쪽 오른쪽에서 내려오는 호스 끝에 달려 있다 */
const NOZZLE: Record<ArmPose, [number, number]> = {
  rest: [1036, 112],
  approach: [994, 196],
  reach: [966, 256],
};

const GLOW: Record<SceneTone, string> = {
  normal: 'var(--k-green)',
  unknown: 'var(--k-muted)',
  warn: 'var(--k-warn)',
  stop: 'var(--k-danger)',
};

/** 네이비 세단 옆모습 + 위에서 내려오는 주유 호스. 노즐 위치는 로봇이 보고한 자세로만 바뀐다. */
export function RobotScene({ pose, carPresent, door, flowing, tone = 'normal', label, driveIn }: RobotSceneProps) {
  const [arrived, setArrived] = useState(!driveIn);
  useEffect(() => {
    if (!driveIn) return;
    const id = window.setTimeout(() => setArrived(true), 60);
    return () => window.clearTimeout(id);
  }, [driveIn]);
  const showCar = carPresent && arrived;
  const uid = useId().replace(/:/g, '');
  const [nx, ny] = NOZZLE[pose];
  const glow = GLOW[tone];
  const hose = `M 1100 0 C 1080 ${ny * 0.35}, ${nx + 40} ${ny - 70}, ${nx + 6} ${ny - 10}`;
  const atPort = pose === 'reach';

  return (
    <svg viewBox="0 0 1100 520" role="img" aria-label={label} className={styles.scene}>
      <defs>
        <linearGradient id={`body${uid}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="var(--k-car-top)" />
          <stop offset="0.35" stopColor="var(--k-car-mid)" />
          <stop offset="1" stopColor="var(--k-car-bottom)" />
        </linearGradient>
        <linearGradient id={`glass${uid}`} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#3a4f72" />
          <stop offset="0.5" stopColor="var(--k-glass)" />
          <stop offset="1" stopColor="#1a2944" />
        </linearGradient>
        <radialGradient id={`rim${uid}`} cx="0.4" cy="0.35" r="0.7">
          <stop offset="0" stopColor="#8794ab" />
          <stop offset="0.6" stopColor="#3b4660" />
          <stop offset="1" stopColor="#121a29" />
        </radialGradient>
        <filter id={`soft${uid}`} x="-20%" y="-200%" width="140%" height="500%">
          <feGaussianBlur stdDeviation="14" />
        </filter>
        <filter id={`glow${uid}`} x="-100%" y="-100%" width="300%" height="300%">
          <feGaussianBlur stdDeviation="6" />
        </filter>
      </defs>

      <line x1="0" y1="476" x2="1100" y2="476" stroke="var(--k-rule)" strokeWidth="2" />
      <line x1="150" y1="462" x2="150" y2="476" stroke="var(--k-green)" strokeWidth="4" strokeLinecap="round" />
      <text x="138" y="472" fontSize="18" fill="var(--k-muted)" textAnchor="end">정지선</text>

      <g className={styles.car} style={{ transform: showCar ? 'none' : 'translateX(760px)', opacity: showCar ? 1 : 0 }}>
        <ellipse cx="560" cy="438" rx="540" ry="20" fill="#02050b" opacity="0.95" filter={`url(#soft${uid})`} />
        <path
          d="M 40 340 C 30 310, 42 286, 84 276 L 232 246 C 300 232, 352 190, 432 152 C 502 120, 640 112, 760 124 C 862 137, 950 190, 1010 240 C 1050 256, 1074 276, 1078 306 L 1075 340 C 1070 358, 1050 366, 1030 366 L 942 366 A 84 84 0 0 0 774 366 L 314 366 A 84 84 0 0 0 146 366 L 72 366 C 52 362, 42 352, 40 340 Z"
          fill={`url(#body${uid})`}
        />
        <path d="M 318 242 C 366 210, 420 166, 482 144 C 562 130, 682 128, 762 138 C 842 150, 902 192, 946 236 Z" fill={`url(#glass${uid})`} />
        <line x1="622" y1="132" x2="616" y2="240" stroke="var(--k-car-bottom)" strokeWidth="10" />
        <path d="M 92 280 C 300 262, 700 256, 1058 282" fill="none" stroke="#c3d4f0" strokeOpacity="0.24" strokeWidth="2" />
        <path d="M 432 154 C 520 126, 660 120, 760 128" fill="none" stroke="#c3d4f0" strokeOpacity="0.2" strokeWidth="2" />
        <line x1="460" y1="252" x2="456" y2="358" stroke="#050a14" strokeOpacity="0.55" strokeWidth="2" />
        <line x1="760" y1="250" x2="772" y2="354" stroke="#050a14" strokeOpacity="0.55" strokeWidth="2" />
        <path d="M 58 292 L 128 282" stroke="#eaf3ff" strokeWidth="4" strokeLinecap="round" opacity="0.9" />
        <path d="M 58 292 L 128 282" stroke="#bfe0ff" strokeWidth="10" strokeLinecap="round" opacity="0.4" filter={`url(#glow${uid})`} />
        <path d="M 1046 268 L 1076 282" stroke="#ff5a5f" strokeWidth="4" strokeLinecap="round" opacity="0.85" />
        {[230, 858].map((cx) => (
          <g key={cx}>
            <circle cx={cx} cy="366" r="70" fill="#04070d" />
            <circle cx={cx} cy="366" r="50" fill={`url(#rim${uid})`} />
            <circle cx={cx} cy="366" r="11" fill="#2a3650" />
          </g>
        ))}
        <rect x="954" y="246" width="24" height="20" rx="4" className={`${styles.door} ${styles[door]}`} strokeWidth="2" />
        {door === 'sealed' && (
          <path d="M 960 256 l 4 4 8 -8" fill="none" stroke="var(--k-green)" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round" />
        )}
      </g>

      <path d={hose} fill="none" stroke="#24324c" strokeWidth="12" strokeLinecap="round" className={styles.hose} />
      <g className={styles.nozzle} style={{ transform: `translate(${nx}px, ${ny}px)` }}>
        {atPort && (
          <>
            <circle r="28" fill="none" stroke={glow} strokeOpacity="0.4" strokeWidth="2" className={flowing ? styles.ring : undefined} />
            <circle r="44" fill="none" stroke={glow} strokeOpacity="0.16" strokeWidth="2" className={flowing ? styles.ring2 : undefined} />
          </>
        )}
        <circle r="12" fill={glow} style={{ filter: tone === 'unknown' ? 'none' : `drop-shadow(0 0 8px ${glow})` }} />
      </g>
    </svg>
  );
}
