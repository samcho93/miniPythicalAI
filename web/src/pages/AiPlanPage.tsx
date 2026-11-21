// AI 로 생산계획 구성하기: 챗봇으로 오늘 계획을 말하면 계획서 초안 · 설비 배정이 만들어지고,
// 사람이 검토해 [계획 확정] → [생산 시작](MES 작업지시 · 설비 기동)을 누릅니다.
import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';
import { AiChat, AiKeyPanel } from '../components/Ai';
import { Card, QueryState } from '../components/ui';
import { errorMessage, get } from '../lib/api';
import { ScheduleEditor, type Schedule } from './erp/Schedules';

export function AiPlanPage() {
  const [sid, setSid] = useState<number | null>(null);
  const sc = useQuery({
    queryKey: ['erp-schedules', 'one', sid],
    queryFn: () => get<Schedule>(`/api/erp/schedules/${sid}`),
    enabled: sid !== null,
    refetchInterval: 5000,
  });
  return (
    <div className="ai-plan">
      <div className="page-head">
        <h1>AI 로 생산계획 구성하기</h1>
      </div>
      <p className="muted small">
        오늘 만들 제품을 말하면 ERP 생산계획서 초안을 만들고, 설비 몇 대를 돌릴지 · 설비별로 무엇을
        얼마나 · 어떤 순서로 만들지 자동 배정합니다. 내용을 검토 · 편집한 뒤{' '}
        <strong>계획 확정(생산 계획 완료)</strong> → <strong>생산 시작</strong>을 누르면 MES
        작업지시가 내려가고 설비가 계획대로 기동합니다. AI 는 초안까지만 만들며 확정 · 시작은 사람이
        합니다.
      </p>
      <div className="ai-plan-grid">
        <Card title="계획 대화">
          <AiKeyPanel compact />
          <AiChat channel="PLAN" onSchedule={setSid} height={520} />
        </Card>
        <div>
          {sid === null ? (
            <Card title="생산계획서">
              <p className="state">
                대화에서 계획을 만들면 여기에 계획서 · 설비 배정이 표시됩니다.
              </p>
            </Card>
          ) : (
            <QueryState loading={sc.isLoading} error={sc.isError ? errorMessage(sc.error) : null}>
              {sc.data && (
                <ScheduleEditor
                  key={sc.data.id}
                  schedule={sc.data}
                  onDeleted={() => setSid(null)}
                />
              )}
            </QueryState>
          )}
        </div>
      </div>
    </div>
  );
}
