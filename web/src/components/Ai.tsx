// AI 공용 화면 조각: 키 등록 패널 · 대화(ERP/MES 도우미 · AI 생산계획) · 떠 있는 도우미 창.
// 키는 서버가 암호화해 보관하고, 화면에는 가린 값만 보입니다(원문은 다시 받지 않음).
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { del, errorMessage, get, post } from '../lib/api';
import { fmtTime } from '../lib/format';
import { useAction } from '../lib/hooks';
import { ErrorNote, ToneBadge } from './ui';

export interface AiStatus {
  provider: 'anthropic' | 'rules';
  model: string;
  llm: boolean;
  source: 'file' | 'env' | null;
  key_registered: boolean;
  key_masked: string | null;
  key_label: string | null;
  key_updated_at: string | null;
  encryption: string;
  forced_rules: boolean;
  note: string;
}
export type Channel = 'ERP' | 'MES' | 'PLAN';
interface Msg {
  role: 'user' | 'assistant';
  content: string;
  ts?: string;
  provider?: string;
  tools?: string[];
  status?: string;
  schedule_id?: number;
}
interface ConvBrief {
  id: number;
  channel: Channel;
  title: string;
  updated_at: string;
  count: number;
}
interface ChatResp {
  conversation_id: number;
  reply: string;
  provider: string;
  status: string;
  error: string | null;
  tools: string[];
  schedule: { id: number } | null;
}

const TOOL_KO: Record<string, string> = {
  list_products: '제품 목록',
  erp_summary: 'ERP 요약',
  list_sales_orders: '수주',
  get_inventory: '재고',
  get_mrp: 'MRP',
  list_schedules: '생산계획서',
  list_work_orders: '작업지시',
  get_dispatch_board: '디스패치',
  get_factory_status: '설비 상태',
  get_oee: 'OEE',
  list_alarms_and_maintenance: '알람 · 정비',
  create_schedule_draft: '계획 초안 작성',
  reallocate_schedule: '설비 재배정',
};

export function useAiStatus() {
  return useQuery({
    queryKey: ['ai-status'],
    queryFn: () => get<AiStatus>('/api/ai/status'),
    refetchInterval: 30000,
  });
}

export function AiBadge({ status }: { status: AiStatus | undefined }) {
  if (!status) return null;
  return status.llm ? (
    <ToneBadge tone="ok" icon="✦">
      Claude · {status.model}
    </ToneBadge>
  ) : (
    <ToneBadge tone="idle" icon="⚙">
      규칙 기반(키 없음)
    </ToneBadge>
  );
}

/** API 키 파일 등록 · 상태 · 삭제. 키 파일: 키 한 줄 / ANTHROPIC_API_KEY=… / {"api_key": "…"} */
export function AiKeyPanel({ compact }: { compact?: boolean }) {
  const status = useAiStatus();
  const fileRef = useRef<HTMLInputElement>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const upload = useAction(
    (f: { content: string; label: string }) => post<AiStatus>('/api/ai/key', f),
    ['ai-status'],
    () => setMsg('키를 등록했습니다. 이제 이 PC 의 플랫폼 전체에서 Claude 를 씁니다.'),
  );
  const remove = useAction(
    () => del<AiStatus>('/api/ai/key'),
    ['ai-status'],
    () => setMsg('키를 삭제했습니다. 규칙 기반으로 동작합니다.'),
  );
  const s = status.data;
  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setMsg(null);
    if (file.size > 20000) {
      setMsg('키 파일이 너무 큽니다(20KB 이하).');
      return;
    }
    upload.run({ content: await file.text(), label: file.name });
    if (fileRef.current) fileRef.current.value = '';
  };
  return (
    <div className={compact ? 'ai-key compact' : 'ai-key'}>
      <div className="ai-key-row">
        <AiBadge status={s} />
        {s?.key_registered ? (
          <span className="small muted">
            등록된 키 {s.key_masked} {s.key_label ? `(${s.key_label})` : ''} · {s.encryption}
          </span>
        ) : s?.source === 'env' ? (
          <span className="small muted">.env 의 ANTHROPIC_API_KEY 사용 중</span>
        ) : (
          <span className="small muted">키를 등록하면 대화형 AI(Claude)로 바뀝니다.</span>
        )}
      </div>
      {status.isError && <ErrorNote message={errorMessage(status.error)} />}
      {s?.forced_rules && (
        <p className="small muted">
          LLM_PROVIDER=rules 로 고정되어 있어 키가 있어도 규칙 기반입니다.
        </p>
      )}
      <div className="ai-key-row">
        <label className="btn-sm file-btn">
          🔑 키 파일 올리기
          <input
            ref={fileRef}
            type="file"
            accept=".txt,.key,.env,.json,text/plain,application/json"
            onChange={(e) => void onFile(e.target.files?.[0])}
          />
        </label>
        {s?.key_registered && (
          <button
            type="button"
            className="btn-sm"
            disabled={remove.pending}
            onClick={() => {
              if (window.confirm('등록된 AI 키를 이 PC 에서 삭제할까요?')) remove.run(undefined);
            }}
          >
            키 삭제
          </button>
        )}
      </div>
      {!compact && (
        <p className="small muted">
          키 파일 형식: 키 한 줄, <code>ANTHROPIC_API_KEY=…</code> 줄, 또는{' '}
          <code>{'{"api_key": "…"}'}</code>. 키는 이 PC 에 하나만, 암호화해 보관하며 화면 · 로그 ·
          저장소 어디에도 원문이 남지 않습니다.
        </p>
      )}
      {msg && <p className="small">{msg}</p>}
      <ErrorNote message={upload.error ?? remove.error} />
    </div>
  );
}

const SUGGEST: Record<Channel, string[]> = {
  ERP: ['미출고 수주와 납기 임박 알려줘', '자재 부족 품목은?', '오늘 생산계획 상태는?'],
  MES: ['지금 설비별 진행 상황은?', '대기 중인 작업지시 순서 알려줘', '알람과 정비 오더 정리해줘'],
  PLAN: [
    '오늘 레드 20, 블루 10, 화이트 15 만들자',
    '미출고 수주 전부 오늘 처리할 계획 세워줘',
    '그린 40 설비 2대 6시간',
  ],
};

/** 대화 창. onSchedule: AI 가 계획서를 만들거나 바꾸면 그 id 를 알려 줌(AI 생산계획). */
export function AiChat(props: {
  channel: Channel;
  onSchedule?: (id: number) => void;
  height?: number | string;
}) {
  const { channel, onSchedule } = props;
  const qc = useQueryClient();
  const [cid, setCid] = useState<number | null>(null);
  const [text, setText] = useState('');
  const [pending, setPending] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const status = useAiStatus();
  const convs = useQuery({
    queryKey: ['ai-convs', channel],
    queryFn: () => get<ConvBrief[]>(`/api/ai/conversations?channel=${channel}`),
  });
  const conv = useQuery({
    queryKey: ['ai-conv', cid],
    queryFn: () => get<{ messages: Msg[] }>(`/api/ai/conversations/${cid}`),
    enabled: cid !== null,
  });
  const listRef = useRef<HTMLDivElement>(null);
  const msgs = cid === null ? [] : (conv.data?.messages ?? []);
  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [msgs.length, pending]);

  const send = async (message: string) => {
    const m = message.trim();
    if (!m || pending) return;
    setPending(m);
    setError(null);
    setText('');
    try {
      const r = await post<ChatResp>('/api/ai/chat', {
        channel,
        message: m,
        conversation_id: cid,
      });
      setCid(r.conversation_id);
      await qc.invalidateQueries({ queryKey: ['ai-conv', r.conversation_id] });
      void qc.invalidateQueries({ queryKey: ['ai-convs', channel] });
      if (r.schedule) {
        void qc.invalidateQueries({ queryKey: ['erp-schedules'] });
        onSchedule?.(r.schedule.id);
      }
    } catch (e) {
      setError(errorMessage(e));
      setText(m);
    } finally {
      setPending(null);
    }
  };

  return (
    <div className="ai-chat" style={{ height: props.height }}>
      <div className="ai-chat-head">
        <AiBadge status={status.data} />
        <select
          aria-label="지난 대화"
          value={cid ?? ''}
          onChange={(e) => setCid(e.target.value ? Number(e.target.value) : null)}
        >
          <option value="">＋ 새 대화</option>
          {(convs.data ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {fmtTime(c.updated_at)} · {c.title}
            </option>
          ))}
        </select>
      </div>
      <div className="ai-chat-list" ref={listRef} aria-live="polite">
        {msgs.length === 0 && !pending && (
          <div className="ai-suggest">
            <p className="small muted">
              {channel === 'PLAN'
                ? '오늘 무엇을 얼마나 만들지 말해 주세요. 계획서 초안과 설비 배정을 만들어 드립니다.'
                : '궁금한 것을 물어보세요. ERP · MES 데이터를 조회해 답합니다.'}
            </p>
            {SUGGEST[channel].map((s) => (
              <button key={s} type="button" className="btn-sm" onClick={() => void send(s)}>
                {s}
              </button>
            ))}
          </div>
        )}
        {msgs.map((m, i) => (
          <div key={i} className={`ai-msg ${m.role}`}>
            <div className="ai-bubble">{m.content}</div>
            {m.role === 'assistant' && (
              <div className="ai-meta small muted">
                {m.provider === 'anthropic' ? 'Claude' : '규칙'}
                {m.tools && m.tools.length > 0 && (
                  <> · 조회: {[...new Set(m.tools)].map((t) => TOOL_KO[t] ?? t).join(', ')}</>
                )}
                {m.schedule_id && onSchedule && (
                  <>
                    {' · '}
                    <button
                      type="button"
                      className="linklike"
                      onClick={() => onSchedule(m.schedule_id!)}
                    >
                      계획서 보기
                    </button>
                  </>
                )}
              </div>
            )}
          </div>
        ))}
        {pending && (
          <>
            <div className="ai-msg user">
              <div className="ai-bubble">{pending}</div>
            </div>
            <div className="ai-msg assistant">
              <div className="ai-bubble muted">생각하는 중…</div>
            </div>
          </>
        )}
      </div>
      <ErrorNote message={error} />
      <form
        className="ai-input"
        onSubmit={(e) => {
          e.preventDefault();
          void send(text);
        }}
      >
        <textarea
          value={text}
          rows={2}
          maxLength={4000}
          placeholder={channel === 'PLAN' ? '예) 오늘 레드 20, 블루 10 만들자' : '질문 입력…'}
          aria-label="AI 에게 보낼 메시지"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(text);
            }
          }}
        />
        <button className="btn-primary" disabled={!!pending || !text.trim()}>
          보내기
        </button>
      </form>
    </div>
  );
}

/** ERP · MES 개별 창 오른쪽 아래의 AI 도우미(열고 닫기). */
export function AssistantDock({ channel }: { channel: 'ERP' | 'MES' }) {
  const [open, setOpen] = useState(false);
  const [showKey, setShowKey] = useState(false);
  return (
    <>
      <button
        type="button"
        className="ai-fab"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        {open ? '✕ 닫기' : `✦ AI 도우미`}
      </button>
      {open && (
        <aside className="ai-dock" aria-label={`${channel} AI 도우미`}>
          <header className="card-head">
            <h2>{channel} AI 도우미</h2>
            <button type="button" className="btn-sm" onClick={() => setShowKey((v) => !v)}>
              🔑 키 설정
            </button>
          </header>
          {showKey && <AiKeyPanel compact />}
          <AiChat channel={channel} height="100%" />
          <p className="small muted">
            AI 는 조회 · 설명 · 권고만 합니다. 확정 · 시작은 직접 하세요.
          </p>
        </aside>
      )}
    </>
  );
}
