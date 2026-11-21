(*
  미니공장 라인 메인 시퀀스 — 구조화 텍스트(ST), GX Works3 용 초안
  ------------------------------------------------------------------
  * 상태: 시뮬레이션 검증만 수행 (services/simulator/factory_sim/plc.py 와 동일 로직).
          실제 MELSEC CPU 에서 컴파일·실행하지 않았습니다(미검증).
  * 라벨은 plc/gxworks3_global_labels.csv (config/plc_map.yaml 에서 생성)를 가져와 사용합니다.
  * 안전: 비상정지·도어 인터락은 하드와이어 안전 회로가 출력 전원을 차단합니다.
          이 프로그램은 그 상태를 "읽어서" 시퀀스를 멈추고 표시할 뿐, 안전 기능을 대신하지 않습니다.
  * AI 예지보전 단계(PDM_LEVEL)는 표시·경보에만 쓰고 정지 조건에 넣지 않습니다(설계 결정).
  * 기종 확정(CLAUDE.md 12장 1번) 후 타이머·펄스 명령(PLS 등)은 기종 규약에 맞게 조정합니다.

  로컬 변수 (프로그램 블록 로컬 라벨):
    prevStart, prevStop, prevReset, prevInfeed, prevReject : BOOL;   (* 상승 에지 검출용 *)
    edgeStart, edgeStop, edgeReset, cmdPause, cmdResume    : BOOL;
    errCode     : INT;
    urTimer     : TON;      (* UR 시작 응답 감시 *)
    urCycTimer  : TON;      (* UR 사이클 감시 *)
    urTimeout   : BOOL;
    xferStarted, boxLeft, crateLeft : BOOL;
    feeding     : BOOL;
*)

(* ---------- 0) 입력 에지 + 상위(웹) 명령 펄스 ---------- *)
edgeStart := (START_PB AND NOT prevStart) OR CMD_START;
edgeStop  := (STOP_PB  AND NOT prevStop)  OR CMD_STOP;
edgeReset := (RESET_PB AND NOT prevReset) OR CMD_RESET;
cmdPause  := CMD_PAUSE;
cmdResume := CMD_RESUME;
prevStart := START_PB;  prevStop := STOP_PB;  prevReset := RESET_PB;
CMD_START := FALSE; CMD_STOP := FALSE; CMD_RESET := FALSE; CMD_PAUSE := FALSE; CMD_RESUME := FALSE;

(* ---------- 1) 이상 감지 (우선순위 순) ---------- *)
IF NOT ESTOP_OK THEN errCode := 1;
ELSIF NOT DOOR_OK THEN errCode := 2;
ELSIF NOT AIR_OK THEN errCode := 3;
ELSIF UR_PROTECTIVE THEN errCode := 4;
ELSIF urTimeout THEN errCode := 5;
ELSE errCode := 0;
END_IF;

(* ---------- 2) 라인 상태기계 (0 IDLE, 1 READY, 2 RUNNING, 3 PAUSED, 9 ERROR) ---------- *)
IF (errCode <> 0) AND (LINE_STATE <> 9) THEN
    LINE_STATE := 9;
    ERROR_CODE := errCode;
ELSE
    CASE LINE_STATE OF
    9:  (* ERROR: 원인이 해소된 뒤 리셋해야 READY *)
        IF edgeReset THEN
            urTimeout := FALSE;
            IF (errCode = 0) OR (errCode = 5) THEN
                LINE_STATE := 1;
                ERROR_CODE := 0;
                IF (UR_STEP = 1) OR (UR_STEP = 2) THEN   (* UR 핸드셰이크 재시도 *)
                    UR_STEP := 0; UR_START := FALSE; UR_LOAD_REQ := FALSE;
                END_IF;
            END_IF;
        END_IF;
    0:  IF AUTO_MODE THEN LINE_STATE := 1; END_IF;
    1:  IF NOT AUTO_MODE THEN LINE_STATE := 0;
        ELSIF edgeStart THEN LINE_STATE := 2;
        END_IF;
    2:  IF edgeStop THEN LINE_STATE := 1;
        ELSIF cmdPause THEN LINE_STATE := 3;
        END_IF;
    3:  IF edgeStop THEN LINE_STATE := 1;
        ELSIF edgeStart OR cmdResume THEN LINE_STATE := 2;
        END_IF;
    END_CASE;
END_IF;

(* ---------- 3) 카운터 ---------- *)
IF INFEED_SENSOR AND NOT prevInfeed THEN CNT_INFEED := CNT_INFEED + 1; END_IF;
IF REJECT_SENSOR AND NOT prevReject THEN CNT_DEFECT := CNT_DEFECT + 1; END_IF;
prevInfeed := INFEED_SENSOR;  prevReject := REJECT_SENSOR;

(* ---------- 4) 박스 시퀀스 (0 대기, 1 적재, 2 박스 교체) ----------
   박스 컨베이어 1회 인덱스 이송으로 만재 박스 → UR 픽 위치, 빈 박스 → 적재 위치가 동시에 이동.
   공급 컨베이어는 교체 중에도 정지하지 않는다. *)
BOX_CONV_RUN := FALSE;
CASE BOX_STEP OF
0:  IF BOX_AT_STATION THEN BOX_COUNT := 0; BOX_STEP := 1; END_IF;
1:  IF DELTA_PLACE_DONE THEN
        DELTA_PLACE_DONE := FALSE;
        BOX_COUNT := BOX_COUNT + 1;
        CNT_GOOD := CNT_GOOD + 1;
    END_IF;
    IF BOX_COUNT >= BOX_CAPACITY THEN BOX_STEP := 2; END_IF;
2:  IF NOT xferStarted AND NOT BOX_AT_UR THEN      (* UR 픽 위치가 비어야 이송 *)
        xferStarted := TRUE;  boxLeft := FALSE;
    END_IF;
    IF xferStarted THEN
        IF NOT BOX_AT_STATION THEN boxLeft := TRUE; END_IF;
        IF boxLeft AND BOX_AT_STATION THEN           (* 새 빈 박스 도착 *)
            xferStarted := FALSE;  BOX_COUNT := 0;  BOX_STEP := 1;
        ELSE
            BOX_CONV_RUN := (LINE_STATE = 2);
        END_IF;
    END_IF;
END_CASE;

(* ---------- 5) UR 핸드셰이크: UR_START(Y4) → UR_RUNNING(X11) → UR_DONE(X15) ---------- *)
UR_LOAD_DONE := FALSE;
urTimer(IN := (UR_STEP = 1) AND (LINE_STATE = 2), PT := T#5S);
urCycTimer(IN := (UR_STEP = 2) AND (LINE_STATE = 2), PT := T#30S);
CASE UR_STEP OF
0:  IF (LINE_STATE = 2) AND BOX_AT_UR AND CRATE_PRESENT AND (SHIP_STEP = 0)
       AND (CRATE_COUNT < CRATE_TARGET) AND NOT UR_DONE THEN
        UR_START := TRUE;  UR_LOAD_REQ := TRUE;  UR_STEP := 1;
    END_IF;
1:  IF UR_RUNNING THEN UR_STEP := 2;
    ELSIF urTimer.Q THEN urTimeout := TRUE;
    END_IF;
2:  IF UR_DONE THEN
        UR_START := FALSE;  UR_LOAD_REQ := FALSE;  UR_LOAD_DONE := TRUE;
        CRATE_COUNT := CRATE_COUNT + 1;  UR_STEP := 3;
    ELSIF urCycTimer.Q THEN urTimeout := TRUE;
    END_IF;
3:  IF NOT UR_DONE THEN UR_STEP := 0; END_IF;
END_CASE;

(* ---------- 6) 출고 (0 대기, 1 출고 중) ---------- *)
SHIP_DRIVE := FALSE;
IF (SHIP_STEP = 0) AND (LINE_STATE = 2)
   AND ((CRATE_COUNT >= CRATE_TARGET) OR CRATE_FULL) AND ((UR_STEP = 0) OR (UR_STEP = 3)) THEN
    SHIP_REQ := TRUE;  crateLeft := FALSE;  SHIP_STEP := 1;
END_IF;
IF SHIP_STEP = 1 THEN
    SHIP_DRIVE := (LINE_STATE = 2);
    IF NOT CRATE_PRESENT THEN crateLeft := TRUE;
    ELSIF crateLeft THEN                              (* 빈 적재함 정위치 *)
        SHIP_DRIVE := FALSE;  SHIP_REQ := FALSE;
        CRATE_COUNT := 0;  CRATES_SHIPPED := CRATES_SHIPPED + 1;  SHIP_STEP := 0;
    END_IF;
END_IF;

(* ---------- 7) 출력 ---------- *)
feeding := (LINE_STATE = 2);
CONV_RUN := feeding;              (* 운전 중 항상 공급 — 박스 교체 중에도 정지하지 않음 *)
DELTA_PERMIT := feeding;          (* 박스가 없으면 델타가 파지한 채 대기(배치는 BOX_STEP=1 에서만) *)
CAM_LIGHT := (LINE_STATE = 2);
VACUUM_ON := DELTA_VAC_REQ AND AIR_OK;       (* 이상 시에도 파지 유지(낙하 방지) *)
VACUUM_BLOW := DELTA_BLOW_REQ AND AIR_OK;
LAMP_GREEN := (LINE_STATE = 2);
LAMP_YELLOW := (LINE_STATE = 1) OR (LINE_STATE = 3) OR (PDM_LEVEL >= 1);
LAMP_RED := (LINE_STATE = 9);
BUZZER := (LINE_STATE = 9) OR (PDM_LEVEL >= 2);
AUTO_RUNNING := (LINE_STATE = 2);
PAUSED := (LINE_STATE = 3);
FAULT := (LINE_STATE = 9);
