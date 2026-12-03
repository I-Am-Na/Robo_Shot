// 백엔드(FastAPI) 응답 타입. 백엔드 schemas.py와 맞춘다.

export type FuelType = '휘발유' | '경유';
export type LineNum = 1 | 2;

export interface BaseResponse {
  success: boolean;
  message: string;
}

export interface FuelLine {
  line_num: LineNum;
  is_fueling: boolean;
  car_num: string | null;
  updated_at: string | null;
}

export interface FuelLineGetResponse extends BaseResponse {
  line: FuelLine | null;
}

/** GET /car 목록의 한 행 */
export interface CarItem {
  car_num: string;
  is_line: boolean;
  line_num: LineNum;
  fuel_type: FuelType | null;
  /** 'ready'(주유 준비) | 'paid'(결제 완료·주유 중) | 'waiting'(대기) | 'done'(완료) | null */
  status: string | null;
  updated_at: string;
  status_updated_at: string | null;
}

export interface CarListResponse extends BaseResponse {
  cars: CarItem[];
}

export interface CarVisitResponse extends BaseResponse {
  /** created | updated */
  message: string;
  status: string | null;
}

export interface CompleteFuelingResponse extends BaseResponse {
  next_car_num: string | null;
}

/** PUT /car/{car_num}/leave. message: 'left'(대기열에서 빠짐) | 'ignored'(주유 중이라 무시) */
export interface LeaveCarResponse extends BaseResponse {
  status: string | null;
  next_car_num: string | null;
}

export interface CarDetail {
  car_num: string;
  is_line: boolean;
  line_num: LineNum;
  fuel_type: FuelType | null;
  updated_at: string;
  visit_count: number;
}

export interface CarGetResponse extends BaseResponse {
  car: CarDetail | null;
}

/** GET /robot/actions 의 한 행 (로봇 주유 실행 기록) */
export interface RobotAction {
  id: number;
  car_num: string;
  line_num: LineNum;
  fuel_type: string;
  amount: number;
  /** requested | running | succeeded | failed | canceled | rejected */
  status: string;
  step: string | null;
  step_index: number | null;
  step_count: number | null;
  message: string | null;
  /** 모의 주유 금액(원). 로봇이 6단계에서 올리며 보고 */
  dispensed_amount?: number | null;
  /** 모의 주유량(L) = 금액 / 모의 단가 (실제 계량값 아님) */
  dispensed_liters?: number | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface RobotActionListResponse extends BaseResponse {
  actions: RobotAction[];
}

/** GET /robot/actions/{id}/logs 의 한 행 (주유 건 하나의 단계별 로그) */
export interface RobotActionLog {
  id: number;
  robot_action_id: number;
  /** 원래 Fueling.action 값. 1,2,3,4,5,7,8,9,10 중 하나 (6=DISPENSE, 11=HOME 은 로그에 없음) */
  step_index: number;
  /** 9단계 중 순번 (1~9). 화면에 "n/9"로 그대로 쓴다 */
  step_seq: number;
  /** 한글 단계명 (예: "커버 열기"). 서버가 계산해서 내려준다 */
  step_name: string;
  status: 'succeeded' | 'failed';
  /** 실패 이유 */
  message: string | null;
  completed_at: string;
}

export interface RobotActionLogListResponse extends BaseResponse {
  /** 주유 건 요약 (헤더용) */
  action: RobotAction | null;
  /** step_seq 오름차순. 성공 시 9개, 실패 시 더 적을 수 있음 */
  logs: RobotActionLog[];
}

/** GET /fuel-prices: 모의 주유에 쓰는 단가 (한국석유공사 전국 평균 판매가, 1시간마다 갱신) */
export interface FuelPriceResponse extends BaseResponse {
  gasoline: number;
  diesel: number;
  /** knoc(한국석유공사 전국 평균 판매가) | default(설정 기본값) */
  source: string;
  /** 가격 기준일 YYYY-MM-DD */
  trade_date: string | null;
  fetched_at: string | null;
}

/** 관리자 호출 종류: help(도움 요청) | emergency(긴급 정지 화면) | fault(로봇 주유 실패, 서버 자동) */
export type AlertKind = 'help' | 'emergency' | 'fault';
/** open(호출됨) | acknowledged(관리자 확인) | resolved(처리 끝) */
export type AlertStatus = 'open' | 'acknowledged' | 'resolved';

export interface Alert {
  id: number;
  kind: AlertKind;
  line_num: number;
  car_num: string | null;
  message: string | null;
  status: AlertStatus;
  created_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
}

export interface AlertResponse extends BaseResponse {
  alert: Alert | null;
}

export interface AlertListResponse extends BaseResponse {
  alerts: Alert[];
}

/** 화면 긴급 정지: requested(로봇 응답 대기) | confirmed(로봇이 멈춤 확인) | failed(정지 실패) | released(해제) */
export interface RobotStop {
  id: number;
  line_num: number;
  car_num: string | null;
  status: 'requested' | 'confirmed' | 'failed' | 'released';
  message: string | null;
  requested_at: string;
  acked_at: string | null;
  released_at: string | null;
}

export interface RobotStopResponse extends BaseResponse {
  stop: RobotStop | null;
}

/** 로봇 연결: 로봇 PC가 마지막으로 GET /robot/task 를 부른 지 얼마나 됐는지 */
export interface RobotLinkResponse extends BaseResponse {
  /** connected | lost(끊김) | never(서버가 켜진 뒤 한 번도 안 옴) */
  message: 'connected' | 'lost' | 'never';
  connected: boolean;
  last_seen_at: string | null;
  seconds_since: number | null;
  timeout_seconds: number;
}

/** 대시보드 '오늘 현황' (GET /robot/stats/today) */
export interface TodayStatsResponse extends BaseResponse {
  count: number;
  succeeded: number;
  failed: number;
  amount: number;
  liters: number;
  fail_rate: number;
}

/** 상황 인식 맞춤형 광고 추천 상태 */
export type AdRecommendationStatus = 'pending' | 'running' | 'completed' | 'fallback' | 'failed';

export interface AdItem {
  id: string;
  search_document: string;
  product_name: string;
  category: string;
  price: number;
  image_url: string;
  video_url: string;
  ad_copy_hint: string;
  fallback_tts_template: string;
}

export interface MatchedAd {
  ad: AdItem;
  similarity: number;
  distance: number;
}

export interface AdEnvironmentContext {
  mode: 'live' | 'override';
  date: string;
  day_of_week: string;
  is_weekend: boolean;
  hour: number;
  time_slot: string;
  temperature_c: number;
  weather_code: number | null;
  weather_label: string;
  weather_stale: boolean;
  weather_source: string;
}

export interface AdSituationAnalysis {
  vehicle_type: string;
  vehicle_features: string[];
  situation_summary: string;
  search_query: string;
}

export interface AdRecommendation {
  session_id: string;
  car_num: string | null;
  line_num: LineNum | null;
  status: AdRecommendationStatus;
  context: AdEnvironmentContext | null;
  analysis: AdSituationAnalysis | null;
  matched_ad: MatchedAd | null;
  candidates: MatchedAd[];
  tts_message: string;
  used_fallback_tts: boolean;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdRecommendationResponse extends BaseResponse {
  recommendation: AdRecommendation | null;
}
