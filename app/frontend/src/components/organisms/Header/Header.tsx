import { NavLink } from 'react-router-dom';
import styles from './Header.module.css';

export function Header() {
  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg width="40" height="40" viewBox="0 0 40 40" aria-hidden="true">
          <circle cx="20" cy="20" r="19.25" fill="var(--color-surface-2)" stroke="var(--color-border)" strokeWidth="1.5" />
          <path d="M20 12c3.2 4 5.3 6.8 5.3 9.6a5.3 5.3 0 0 1-10.6 0c0-2.8 2.1-5.6 5.3-9.6z" fill="none" stroke="var(--color-text)" strokeWidth="1.8" strokeLinejoin="round" />
        </svg>
        <h1 className={styles.title}>Robo-Shot</h1>
        <span className={styles.role}>관리자</span>
      </div>
      <nav className={styles.nav}>
        <NavLink to="/" end className={({ isActive }) => (isActive ? styles.active : styles.link)}>
          대시보드
        </NavLink>
        <NavLink to="/history" className={({ isActive }) => (isActive ? styles.active : styles.link)}>
          주유 기록
        </NavLink>
        <a href="/kiosk/1" target="_blank" rel="noreferrer" className={styles.link}>
          고객 화면 1번 ↗
        </a>
        <a href="/kiosk/2" target="_blank" rel="noreferrer" className={styles.link}>
          고객 화면 2번 ↗
        </a>
      </nav>
    </header>
  );
}
