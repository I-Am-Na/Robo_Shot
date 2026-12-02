import { useState, type ChangeEvent, type FormEvent } from 'react';
import { Button, Input, Text } from '@/components/atoms';
import { clearAdContextOverride, setAdContextOverride } from '@/services/adService';
import type { LineNum } from '@/types/api';
import styles from './CarEntrySimulator.module.css';

export interface CarEntryValues {
  carNum: string;
  lineNum: LineNum;
  isLine: boolean;
  snapshotB64?: string;
}

const WEATHER_PRESETS = [
  { key: 'live', label: '실시간 날씨/시간' },
  { key: 'rain', label: '비 오는 오전 (12°C)', override: { time_slot: '오전', weather_label: '비', temperature_c: 12.0, is_weekend: false } },
  { key: 'cold', label: '추운 겨울밤 (-3°C)', override: { time_slot: '밤', weather_label: '맑음', temperature_c: -3.0, is_weekend: false } },
  { key: 'hot', label: '더운 여름오후 (32°C)', override: { time_slot: '오후', weather_label: '맑음', temperature_c: 32.0, is_weekend: true } },
] as const;

export interface CarEntrySimulatorProps {
  onEnter: (values: CarEntryValues) => void;
  disabled?: boolean;
  /** 직전 요청 결과 문구 (예: "11가1111 → ready") */
  result?: string | null;
}

/** 개발용: YOLO 대신 차량 진입(PUT /car)과 광고 시연용 사진/날씨를 보낸다. */
export function CarEntrySimulator({ onEnter, disabled, result }: CarEntrySimulatorProps) {
  const [carNum, setCarNum] = useState('');
  const [lineNum, setLineNum] = useState<LineNum>(1);
  const [isLine, setIsLine] = useState(true);
  const [snapshotB64, setSnapshotB64] = useState<string | null>(null);
  const [fileName, setFileName] = useState<string | null>(null);
  const [weatherPreset, setWeatherPreset] = useState<string>('live');

  const onFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) {
      setSnapshotB64(null);
      setFileName(null);
      return;
    }
    setFileName(file.name);
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result === 'string') setSnapshotB64(reader.result);
    };
    reader.readAsDataURL(file);
  };

  const onWeatherChange = (key: string) => {
    setWeatherPreset(key);
    const found = WEATHER_PRESETS.find((p) => p.key === key);
    if (!found || found.key === 'live') {
      void clearAdContextOverride().catch(() => undefined);
    } else {
      void setAdContextOverride(found.override).catch(() => undefined);
    }
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const value = carNum.trim();
    if (!value) return;
    onEnter({
      carNum: value,
      lineNum,
      isLine,
      ...(snapshotB64 ? { snapshotB64 } : {}),
    });
  };

  return (
    <form className={styles.panel} onSubmit={submit} aria-label="차량 진입 테스트">
      <div className={styles.title}>
        <Text size="sm" bold>
          차량 진입 테스트
        </Text>
        <Text size="sm" muted>
          YOLO 대신 PUT /car 요청을 보냅니다 (라인 정상 진입 시 맞춤 광고도 자동 시작 · 개발 모드 전용)
        </Text>
      </div>

      <div className={styles.fields}>
        <Input
          aria-label="차량번호"
          placeholder="차량번호 (예: 11가1111)"
          value={carNum}
          onChange={(e) => setCarNum(e.target.value)}
          maxLength={20}
        />

        <div className={styles.segment} role="radiogroup" aria-label="라인">
          {([1, 2] as const).map((n) => (
            <button
              key={n}
              type="button"
              role="radio"
              aria-checked={lineNum === n}
              className={lineNum === n ? styles.segmentOn : styles.segmentOff}
              onClick={() => setLineNum(n)}
            >
              {n}번 라인
            </button>
          ))}
        </div>

        <label className={styles.check}>
          <input type="checkbox" checked={isLine} onChange={(e) => setIsLine(e.target.checked)} />
          <Text size="sm">라인 정상 진입</Text>
        </label>

        <label className={styles.fileLabel}>
          <input type="file" accept="image/*" onChange={onFileChange} className={styles.fileInput} />
          <span className={styles.fileButton}>{fileName ? `사진: ${fileName}` : '차량 사진 첨부 (선택)'}</span>
        </label>

        <select
          aria-label="시연 날씨"
          className={styles.select}
          value={weatherPreset}
          onChange={(e) => onWeatherChange(e.target.value)}
        >
          {WEATHER_PRESETS.map((p) => (
            <option key={p.key} value={p.key}>
              {p.label}
            </option>
          ))}
        </select>

        <Button type="submit" disabled={disabled || !carNum.trim()}>
          진입
        </Button>
      </div>

      {result && (
        <Text size="sm" muted>
          {result}
        </Text>
      )}
    </form>
  );
}
