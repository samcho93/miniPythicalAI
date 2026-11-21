import { useEffect, useRef, useState, type RefObject } from 'react';
import { parseTs } from '../lib/format';
import { pushSnapshot, type TimedSnapshot } from './interpolate';
import { startDemoSource } from '../demo/line';
import { DEMO } from '../lib/demo';
import { startMockSource } from './mockSource';
import type { LineConfig, LineSnapshot } from './types';

export type ConnStatus = 'connecting' | 'open' | 'closed' | 'mock';

export interface LineFeed {
  /** 3D 보간용 버퍼(렌더 루프에서 직접 읽음) */
  bufferRef: RefObject<TimedSnapshot[]>;
  /** 패널 표시용 최신 스냅샷(초당 약 4회 갱신) */
  latest: LineSnapshot | null;
  status: ConnStatus;
  /** 스냅샷 타임스탬프 기준 지연(ms). 알 수 없으면 null */
  lagMs: number | null;
}

const PANEL_REFRESH_MS = 250;
const STALE_MS = 3000;

/** WebSocket(/api/line/ws) 또는 목 소스에서 스냅샷을 받아 버퍼에 쌓습니다. 끊기면 자동 재연결. */
export function useLineSnapshots(cfg: LineConfig, mock: boolean): LineFeed {
  const bufferRef = useRef<TimedSnapshot[]>([]);
  const lastRef = useRef<{ snap: LineSnapshot; at: number } | null>(null);
  const [latest, setLatest] = useState<LineSnapshot | null>(null);
  const [status, setStatus] = useState<ConnStatus>(mock ? 'mock' : 'connecting');
  const [lagMs, setLagMs] = useState<number | null>(null);

  useEffect(() => {
    const onSnapshot = (snap: LineSnapshot) => {
      pushSnapshot(bufferRef.current, { t: performance.now(), snap });
      lastRef.current = { snap, at: Date.now() };
    };
    let stop = () => {};

    if (mock) {
      setStatus('mock');
      // 정적 데모: 데모 백엔드와 같은 공용 라인(대시보드 · MES · ERP 숫자와 일치)
      stop = DEMO ? startDemoSource(onSnapshot) : startMockSource(cfg, onSnapshot);
    } else {
      let ws: WebSocket | null = null;
      let retry: ReturnType<typeof setTimeout> | undefined;
      let delay = 1000;
      let closed = false;
      const connect = () => {
        setStatus('connecting');
        const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
        ws = new WebSocket(`${scheme}://${window.location.host}/api/line/ws?hz=10`);
        ws.onopen = () => {
          delay = 1000;
          setStatus('open');
        };
        ws.onmessage = (ev) => {
          try {
            onSnapshot(JSON.parse(String(ev.data)) as LineSnapshot);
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
  }, [cfg, mock]);

  return { bufferRef, latest, status, lagMs };
}
