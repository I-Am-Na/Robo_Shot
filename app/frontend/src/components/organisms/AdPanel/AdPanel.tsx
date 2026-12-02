import styles from './AdPanel.module.css';

/**
 * 고객 화면 1번 오른쪽 광고 영역 (960×1080, 새 창으로 연 실제 고객 화면에만 붙는다).
 * 광고 내용·방식은 협의 중: 지금은 빈 칸만. 광고를 넣을 때 .slot 안을 채우면 된다.
 * 위 띠(120px)와 아래 줄(112px)은 왼쪽 키오스크와 높이를 맞춰 한 화면처럼 보이게 한다.
 */
export function AdPanel() {
  return (
    <aside className={styles.panel} aria-label="광고 영역">
      <div className={styles.band} />
      <div className={styles.slot} />
      <div className={styles.foot} />
    </aside>
  );
}
