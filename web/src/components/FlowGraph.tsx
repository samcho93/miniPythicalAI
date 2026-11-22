// ERP ↔ MES 연동 노드 그래프(외부 라이브러리 없이 SVG). 열(그룹) 단위 계층 배치 + 곡선 엣지.
// 노드에 마우스를 올리면 연결된 노드 · 엣지만 강조합니다. 키보드로도 노드를 선택할 수 있습니다.
import { useMemo, useState } from 'react';

export interface GraphNode {
  id: string;
  group: string;
  label: string;
  sub?: string;
  count?: number;
  unit?: string;
  hex?: string;
  /** 열(왼쪽 → 오른쪽 흐름). 없으면 그룹의 열 */
  col?: number;
}
export interface GraphEdge {
  source: string;
  target: string;
  label?: string;
}

/** 그룹 → 열 순서 · 색 · 이름 */
export const GROUPS: Record<string, { col: number; color: string; name: string }> = {
  // 모듈 보기
  ERP: { col: 0, color: '#2f6fd6', name: 'ERP' },
  MES: { col: 1, color: '#7a4fd1', name: 'MES' },
  PLANT: { col: 2, color: '#2fae5b', name: '현장 설비' },
  AI: { col: 2, color: '#d9822b', name: '예지보전 AI' },
  // 문서 보기
  SO: { col: 0, color: '#2f6fd6', name: '수주(ERP)' },
  PS: { col: 1, color: '#2f6fd6', name: '생산계획서(ERP)' },
  PP: { col: 2, color: '#2f6fd6', name: '생산계획(ERP)' },
  PO: { col: 0, color: '#0f8a8a', name: '구매(ERP)' },
  ITEM: { col: 1, color: '#0f8a8a', name: '자재 재고(ERP)' },
  PRO: { col: 3, color: '#1d4fa8', name: '생산오더(ERP)' },
  WO: { col: 4, color: '#7a4fd1', name: '작업지시(MES)' },
  CELL: { col: 5, color: '#2fae5b', name: '설비' },
  LOT: { col: 6, color: '#7a4fd1', name: 'LOT · 검사(MES)' },
  SH: { col: 7, color: '#2f6fd6', name: '출고(ERP)' },
  ALERT: { col: 6, color: '#d9822b', name: '예지보전 알람' },
  MO: { col: 7, color: '#7a4fd1', name: '정비 오더(MES)' },
};

const NODE_W = 152;
const NODE_H = 46;
const GAP_X = 48;
const GAP_Y = 16;
const PAD = 16;

export function FlowGraph(props: {
  nodes: GraphNode[];
  edges: GraphEdge[];
  onSelect?: (node: GraphNode) => void;
  /** 열 안에서 노드를 위에서부터 몇 개까지(넘치면 생략) */
  maxPerCol?: number;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const layout = useMemo(() => {
    const cols = new Map<number, GraphNode[]>();
    for (const n of props.nodes) {
      const col = n.col ?? GROUPS[n.group]?.col ?? 0;
      const list = cols.get(col) ?? [];
      if (list.length < (props.maxPerCol ?? 14)) list.push(n);
      cols.set(col, list);
    }
    const pos = new Map<string, { x: number; y: number; n: GraphNode }>();
    const colIds = [...cols.keys()].sort((a, b) => a - b);
    let height = 0;
    colIds.forEach((col, ci) => {
      const list = cols.get(col)!;
      // 같은 열 안: 그룹별로 모아서(열을 직접 준 노드는 주어진 순서대로)
      if (list.every((n) => n.col === undefined))
        list.sort((a, b) => a.group.localeCompare(b.group));
      list.forEach((n, i) => {
        pos.set(n.id, { x: PAD + ci * (NODE_W + GAP_X), y: PAD + i * (NODE_H + GAP_Y), n });
      });
      height = Math.max(height, PAD * 2 + list.length * (NODE_H + GAP_Y));
    });
    const width = PAD * 2 + colIds.length * (NODE_W + GAP_X) - GAP_X;
    return { pos, width, height };
  }, [props.nodes, props.maxPerCol]);

  const linked = useMemo(() => {
    if (!hover) return null;
    const s = new Set([hover]);
    for (const e of props.edges) {
      if (e.source === hover) s.add(e.target);
      if (e.target === hover) s.add(e.source);
    }
    return s;
  }, [hover, props.edges]);

  const legend = [...new Set(props.nodes.map((n) => n.group))];
  return (
    <div className="flow-graph">
      <div className="flow-legend" aria-label="범례">
        {legend.map((g) => (
          <span key={g}>
            <i style={{ background: GROUPS[g]?.color ?? '#888' }} aria-hidden="true" />
            {GROUPS[g]?.name ?? g}
          </span>
        ))}
      </div>
      <div className="flow-scroll">
        <svg
          width={layout.width}
          height={layout.height}
          role="img"
          aria-label="ERP 와 MES 연동 그래프"
        >
          <defs>
            <marker
              id="flow-arrow"
              viewBox="0 0 10 10"
              refX="9"
              refY="5"
              markerWidth="7"
              markerHeight="7"
              orient="auto-start-reverse"
            >
              <path d="M0,0 L10,5 L0,10 z" fill="currentColor" />
            </marker>
          </defs>
          {props.edges.map((e, i) => {
            const a = layout.pos.get(e.source);
            const b = layout.pos.get(e.target);
            if (!a || !b) return null;
            const forward = b.x > a.x;
            const x1 = forward ? a.x + NODE_W : a.x;
            const x2 = forward ? b.x : b.x + NODE_W;
            const y1 = a.y + NODE_H / 2;
            const y2 = b.y + NODE_H / 2;
            const same = a.x === b.x;
            const dx = same ? 60 : Math.max(30, Math.abs(x2 - x1) / 2);
            const d = same
              ? `M${a.x + NODE_W},${y1} C${a.x + NODE_W + dx},${y1} ${b.x + NODE_W + dx},${y2} ${b.x + NODE_W},${y2}`
              : `M${x1},${y1} C${x1 + (forward ? dx : -dx)},${y1} ${x2 - (forward ? dx : -dx)},${y2} ${x2},${y2}`;
            const on = !linked || (linked.has(e.source) && linked.has(e.target));
            return (
              <g key={i} className={!linked ? 'flow-edge' : on ? 'flow-edge on' : 'flow-edge off'}>
                <path d={d} markerEnd="url(#flow-arrow)" />
                {e.label && on && linked && (
                  <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 - 4} textAnchor="middle">
                    {e.label}
                  </text>
                )}
                {e.label && <title>{e.label}</title>}
              </g>
            );
          })}
          {[...layout.pos.values()].map(({ x, y, n }) => {
            const color = GROUPS[n.group]?.color ?? '#888';
            const dim = linked && !linked.has(n.id);
            return (
              <g
                key={n.id}
                transform={`translate(${x},${y})`}
                className={dim ? 'flow-node dim' : 'flow-node'}
                tabIndex={0}
                role="button"
                aria-label={`${n.label} ${n.sub ?? ''}`}
                onMouseEnter={() => setHover(n.id)}
                onMouseLeave={() => setHover(null)}
                onFocus={() => setHover(n.id)}
                onBlur={() => setHover(null)}
                onClick={() => props.onSelect?.(n)}
                onKeyDown={(ev) => {
                  if (ev.key === 'Enter') props.onSelect?.(n);
                }}
              >
                <rect width={NODE_W} height={NODE_H} rx={8} style={{ stroke: color }} />
                <rect width={6} height={NODE_H} rx={3} style={{ fill: color }} />
                {n.hex && (
                  <rect
                    x={NODE_W - 16}
                    y={8}
                    width={9}
                    height={9}
                    rx={2}
                    style={{ fill: n.hex, stroke: 'rgba(0,0,0,.3)' }}
                  />
                )}
                <text x={14} y={19} className="flow-label">
                  {n.label}
                </text>
                <text x={14} y={36} className="flow-sub">
                  {n.count !== undefined ? `${n.count.toLocaleString()} ${n.unit ?? ''}` : n.sub}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
