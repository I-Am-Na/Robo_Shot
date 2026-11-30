# 로봇 상태 (fueling_action_server가 주기적으로 발행). 대시보드의 "로봇 연결됨" 표시용.
uint8 MODE_IDLE    = 0
uint8 MODE_RUNNING = 1
uint8 MODE_FAULT   = 2
uint8 MODE_STOPPED = 3

builtin_interfaces/Time stamp
uint8  mode
string car_num        # 주유 중인 차량 (없으면 "")
uint8  step_index     # 0이면 단계 없음
string step
uint8  holding        # 0 없음 | 1 캡 | 2 노즐
string error_code
