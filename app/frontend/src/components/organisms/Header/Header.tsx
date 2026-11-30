import { NavLink } from 'react-router-dom';
import styles from './Header.module.css';

export function Header() {
  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg width="32" height="32" viewBox="0 0 44 44" aria-hidden="true">
          <rect x="2" y="2" width="40" height="40" rx="11" fill="var(--color-primary)" />
          <path d="M22 9c5 7 9 11.5 9 16.5a9 9 0 0 1-18 0C13 20.5 17 16 22 9z" fill="var(--color-accent)" />
        </svg>
        <h1 className={styles.title}>Robo-Shot</h1>
      </div>
      <nav className={styles.nav}>
        <NavLink to="/" end className={({ isActive }) => (isActive ? styles.active : styles.link)}>
          대시보드
        </NavLink>
        <a href="/kiosk/1" target="_blank" rel="noreferrer" className={styles.link}>
          고객 화면 1번
        </a>
        <a href="/kiosk/2" target="_blank" rel="noreferrer" className={styles.link}>
          고객 화면 2번
        </a>
      </nav>
    </header>
  );
}
