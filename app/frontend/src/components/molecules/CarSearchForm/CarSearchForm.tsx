import { useState } from 'react';
import type { FormEvent } from 'react';
import { Button, Input } from '@/components/atoms';
import styles from './CarSearchForm.module.css';

export interface CarSearchFormProps {
  onSearch: (carNum: string) => void;
  /** 검색 중이면 버튼을 비활성화 */
  loading?: boolean;
}

/** 차량번호 입력 + 검색 버튼. 데이터는 props로만 받는다. */
export function CarSearchForm({ onSearch, loading }: CarSearchFormProps) {
  const [value, setValue] = useState('');

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = value.trim();
    if (!trimmed) return;
    onSearch(trimmed);
  };

  return (
    <form className={styles.form} onSubmit={handleSubmit}>
      <Input
        className={styles.input}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        placeholder="차량번호 입력 (예: 12가3456)"
        aria-label="차량번호"
      />
      <Button type="submit" disabled={loading || !value.trim()}>
        검색
      </Button>
    </form>
  );
}
