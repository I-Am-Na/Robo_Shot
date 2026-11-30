import styles from './LineOverview.module.css';

export interface LineOverviewProps {
  myLine: 1 | 2;
  /** 로봇이 지금 작업 중인 라인. 없으면 null */
  busyLine: 1 | 2 | null;
}

/** 위에서 본 주유소: 라인 2개와 가운데 로봇 1대. 로봇이 어느 차를 주유 중인지 보여준다. */
export function LineOverview({ myLine, busyLine }: LineOverviewProps) {
  const lane = (n: 1 | 2) => {
    const x = n === 1 ? 60 : 600;
    const mine = n === myLine;
    const busy = n === busyLine;
    return (
      <g key={n}>
        <rect x={x} y="40" width="340" height="440" rx="10" fill="none" stroke="var(--k-rule2)" strokeWidth="2" />
        <text x={x + 170} y="84" textAnchor="middle" fontSize="26" fill={mine ? 'var(--k-ink)' : 'var(--k-muted)'} fontWeight={mine ? 600 : 400}>
          {n}번 라인{mine ? ' · 고객님' : ''}
        </text>
        {(mine || busy) && (
          <g className={styles.car}>
            <rect x={x + 90} y="120" width="160" height="320" rx="34" fill="var(--k-sheet)" stroke={mine ? 'var(--k-warn)' : 'var(--k-ink)'} strokeWidth={mine ? 4 : 3} />
            <rect x={x + 110} y="170" width="120" height="70" rx="12" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="2" />
            <rect x={x + 110} y="330" width="120" height="60" rx="12" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="2" />
          </g>
        )}
      </g>
    );
  };
  // 로봇 팔 끝: 작업 중인 라인 차량 옆쪽
  const tip = busyLine === 1 ? { x: 322, y: 365 } : busyLine === 2 ? { x: 678, y: 365 } : { x: 500, y: 240 };
  const mid = { x: (500 + tip.x) / 2, y: (300 + tip.y) / 2 + (busyLine ? 0 : -10) };

  return (
    <svg viewBox="0 0 1000 520" role="img" aria-label={busyLine ? `로봇이 ${busyLine}번 라인 차량을 주유 중입니다` : '로봇이 대기 중입니다'} className={styles.scene}>
      {lane(1)}
      {lane(2)}
      <circle cx="500" cy="300" r="44" fill="var(--k-soft)" stroke="var(--k-ink)" strokeWidth="3" />
      <polyline points={`500,300 ${mid.x},${mid.y} ${tip.x},${tip.y}`} fill="none" stroke="var(--k-green-dark)" strokeWidth="14" strokeLinecap="round" strokeLinejoin="round" className={styles.arm} />
      <circle cx="500" cy="300" r="14" fill="var(--k-sheet)" stroke="var(--k-ink)" strokeWidth="3" />
      <text x="500" y="390" textAnchor="middle" fontSize="24" fill="var(--k-muted)">주유 로봇</text>
    </svg>
  );
}
