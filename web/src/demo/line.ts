// 정적 데모(VITE_DEMO=1)의 공용 라인.
// 모든 탭 · 2분할 화면의 iframe 이 같은 시작 시각(localStorage)에서 같은 시드로 같은 간격만큼 진행하므로
// 어느 화면에서 보더라도 라인 상태(카운터 · 출고 수)가 같습니다. 3D 화면과 데모 백엔드가 이 인스턴스를 함께 씁니다.
import { DEFAULT_LINE_CONFIG } from '../twin/config';
import { MockLine } from '../twin/mockSource';
import { kv } from './storage';

const EPOCH_KEY = 'factory.demo.epoch.v1';
const SEED = 20261121;
const STEP_S = 0.02;
/** 이보다 오래되면 새 근무조로 시작합니다(첫 화면 진입 시 빨리 감기 시간을 제한). */
export const SHIFT_S = 30 * 60;

let line: MockLine | null = null;
let lineEpoch = 0;
let steps = 0;

/** 공용 시작 시각(ms). 없거나 근무조 길이를 넘으면 지금으로 새로 정합니다. */
export function demoEpoch(now = Date.now()): number {
  const saved = Number(kv.get(EPOCH_KEY));
  if (Number.isFinite(saved) && saved > 0 && saved <= now && now - saved < SHIFT_S * 1000) {
    return saved;
  }
  kv.set(EPOCH_KEY, String(now));
  return now;
}

/** 지금 시각까지 진행한 공용 라인. */
export function demoLine(now = Date.now()): { line: MockLine; epoch: number } {
  const epoch = demoEpoch(now);
  if (!line || epoch !== lineEpoch) {
    line = new MockLine(DEFAULT_LINE_CONFIG, SEED);
    lineEpoch = epoch;
    steps = 0;
  }
  const target = Math.floor((now - epoch) / 1000 / STEP_S);
  for (; steps < target; steps++) line.step(STEP_S);
  return { line, epoch };
}

/** 3D 화면용 실시간 소스: hz 주기로 공용 라인의 스냅샷을 보냅니다. 반환값은 정지 함수. */
export function startDemoSource(
  onSnapshot: (snap: ReturnType<MockLine['snapshot']>) => void,
  hz = 10,
): () => void {
  onSnapshot(demoLine().line.snapshot());
  const timer = setInterval(() => onSnapshot(demoLine().line.snapshot()), 1000 / hz);
  return () => clearInterval(timer);
}

/** 테스트용: 모듈 상태 초기화 */
export function resetDemoLine(): void {
  line = null;
  lineEpoch = 0;
  steps = 0;
}
