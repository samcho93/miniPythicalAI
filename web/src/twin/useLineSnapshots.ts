import { useEffect, useRef, useState, type RefObject } from 'react';
import { startDemoSource } from '../demo/line';
import { parseTs } from '../lib/format';
import { DEMO } from '../lib/demo';
import { pushSnapshot, type TimedSnapshot } from './interpolate';
import { startMockFactory } from './mockSource';
import type { FactorySnapshot, LineConfig, LineSnapshot } from './types';

export type ConnStatus = 'connecting' | 'open' | 'closed' | 'mock';

export interface FactoryFeed {
  /** 설비 번호 → 3D 보간용 버퍼(렌더 루프에서 직접 읽음) */
  buffersRef: RefObject<Record<number, TimedSnapshot[]>>;
  /** 패널 표시용 최신 공장 스냅샷(초당 약 4회 갱신) */
  latest: FactorySnapshot | null;
  status: ConnStatus;
  /** 스냅샷 타임스탬프 기준 지연(ms). 알 수 없으면 null */
  lagMs: number | null;
}

const PANEL_REFRESH_MS = 250;
const STALE_MS = 3000;

/**
 * 공장 전체 스냅샷(WebSocket /api/line/ws?all=1, 또는 목 소스)을 받아 설비별 버퍼에 쌓습니다.
 * 끊기면 자동 재연결. 목 모드는 mockCells 대의 설비를 브라우저에서 모사합니다.
 */
export function useFactorySnapshots(
  cfg: LineConfig,
  mock: boolean,
  mockCells = 2,
  /** 목 모드에서 처음(대기) 상태로 멈춤 — CAD 내보내기 · 스크린샷용 */
  frozen = false,
): FactoryFeed {
  const buffersRef = useRef<Record<number, TimedSnapshot[]>>({});
  const lastRef = useRef<{ snap: FactorySnapshot; at: number } | null>(null);
  const [latest, setLatest] = useState<FactorySnapshot | null>(null);
  const [status, setStatus] = useState<ConnStatus>(mock ? 'mock' : 'connecting');
  const [lagMs, setLagMs] = useState<number | null>(null);

  useEffect(() => {
    buffersRef.current = {};
    const onFactory = (snap: FactorySnapshot) => {
      const now = performance.now();
      const live = new Set<number>();
      for (const cell of snap.cells) {
        const no = cell.cell_no ?? 1;
        live.add(no);
        const buf = (buffersRef.current[no] ??= []);
        pushSnapshot(buf, { t: now, snap: cell });
      }
      for (const key of Object.keys(buffersRef.current))
        if (!live.has(Number(key))) delete buffersRef.current[Number(key)];
      lastRef.current = { snap, at: Date.now() };
    };
    const single = (cell: LineSnapshot) =>
      onFactory({ ts: cell.ts, cell_count: 1, max_cells: 1, cells: [cell] });
    let stop = () => {};

    if (mock) {
      setStatus('mock');
      // 정적 데모: 데모 백엔드와 같은 공용 라인 1대(대시보드 · MES · ERP 숫자와 일치)
      stop = DEMO
        ? startDemoSource(single)
        : startMockFactory(cfg, mockCells, onFactory, 10, frozen);
    } else {
      let ws: WebSocket | null = null;
      let retry: ReturnType<typeof setTimeout> | undefined;
      let delay = 1000;
      let closed = false;
      const connect = () => {
        setStatus('connecting');
        const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
        ws = new WebSocket(`${scheme}://${window.location.host}/api/line/ws?hz=10&all=1`);
        ws.onopen = () => {
          delay = 1000;
          setStatus('open');
        };
        ws.onmessage = (ev) => {
          try {
            const data = JSON.parse(String(ev.data)) as FactorySnapshot | LineSnapshot;
            if ('cells' in data) onFactory(data);
            else single(data); // 이전 서버(설비 1대) 호환
          } catch {
            /* 형식이 다른 메시지는 무시 */
          }
        };
        ws.onclose = () => {
          if (closed) return;
          setStatus('closed');
          retry = setTimeout(connect, delay);
          delay = Math.min(delay * 2, 5000);
        };
        ws.onerror = () => ws?.close();
      };
      connect();
      stop = () => {
        closed = true;
        if (retry) clearTimeout(retry);
        ws?.close();
      };
    }

    const timer = setInterval(() => {
      const last = lastRef.current;
      if (!last) return;
      setLatest((prev) => (prev === last.snap ? prev : last.snap));
      const sent = parseTs(last.snap.ts).getTime();
      const age = Date.now() - last.at;
      // 수신이 멎으면 지연이 계속 늘어나도록 경과 시간을 더합니다.
      setLagMs(
        Number.isNaN(sent) ? null : Math.max(0, last.at - sent) + (age > STALE_MS ? age : 0),
      );
    }, PANEL_REFRESH_MS);

    return () => {
      clearInterval(timer);
      stop();
    };
  }, [cfg, mock, mockCells, frozen]);

  return { buffersRef, latest, status, lagMs };
}
