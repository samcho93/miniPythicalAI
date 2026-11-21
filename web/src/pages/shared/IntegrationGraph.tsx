// ERP ↔ MES 연동 그래프 화면(ERP · MES 공용): 모듈 흐름 / 최근 문서 추적.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { FlowGraph, type GraphEdge, type GraphNode } from '../../components/FlowGraph';
import { Card, QueryState } from '../../components/ui';
import { errorMessage, get } from '../../lib/api';

interface Graph {
  view: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export function IntegrationGraph() {
  const [view, setView] = useState<'modules' | 'documents'>('modules');
  const [picked, setPicked] = useState<GraphNode | null>(null);
  const q = useQuery({
    queryKey: ['integration-graph', view],
    queryFn: () => get<Graph>(`/api/integration/graph?view=${view}&limit=10`),
    refetchInterval: 5000,
  });
  const g = q.data;
  const out = g && picked ? g.edges.filter((e) => e.source === picked.id) : [];
  const inc = g && picked ? g.edges.filter((e) => e.target === picked.id) : [];
  const name = (id: string) => g?.nodes.find((n) => n.id === id)?.label ?? id;
  return (
    <Card
      title="ERP ↔ MES 연동 그래프"
      actions={
        <div className="seg" role="radiogroup" aria-label="보기">
          <button
            type="button"
            aria-pressed={view === 'modules'}
            onClick={() => {
              setView('modules');
              setPicked(null);
            }}
          >
            모듈 흐름
          </button>
          <button
            type="button"
            aria-pressed={view === 'documents'}
            onClick={() => {
              setView('documents');
              setPicked(null);
            }}
          >
            문서 추적(최근)
          </button>
        </div>
      }
    >
      <p className="muted small">
        {view === 'modules'
          ? 'ERP 와 MES · 현장 설비 · 예지보전 AI 가 어떤 데이터로 이어지는지와 지금까지의 건수입니다. 노드에 마우스를 올리면 연결만 강조됩니다.'
          : '최근 수주 · 생산계획서부터 작업지시 → 설비 → 적재함 LOT → 출고, 구매 → 자재, 예지보전 알람 → 정비 오더까지 실제 문서를 따라갑니다.'}
      </p>
      <QueryState
        loading={q.isLoading}
        error={q.isError && !q.data ? errorMessage(q.error) : null}
        empty={!g || g.nodes.length === 0}
        emptyText="아직 연결된 문서가 없습니다. 수주 · 생산계획을 만들어 보세요."
      >
        {g && <FlowGraph nodes={g.nodes} edges={g.edges} onSelect={setPicked} />}
      </QueryState>
      {picked && (
        <div className="flow-detail" role="status">
          <strong>{picked.label}</strong> <span className="muted small">{picked.sub}</span>
          <div className="grid cols-2" style={{ marginTop: 6 }}>
            <div>
              <h3>들어오는 데이터</h3>
              <ul className="list small">
                {inc.length === 0 && <li className="muted">없음</li>}
                {inc.map((e, i) => (
                  <li key={i}>
                    {name(e.source)} → <em>{e.label || '연결'}</em>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3>나가는 데이터</h3>
              <ul className="list small">
                {out.length === 0 && <li className="muted">없음</li>}
                {out.map((e, i) => (
                  <li key={i}>
                    <em>{e.label || '연결'}</em> → {name(e.target)}
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}
    </Card>
  );
}
