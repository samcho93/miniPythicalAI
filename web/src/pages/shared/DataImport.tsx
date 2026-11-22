// 기준정보 · 수요 파일 가져오기(ERP · MES 공용): 예시 · 파일 → 검증(미리 보기) → 적용 → 이력, 내보내기.
// 실제 ERP · MES 도입 때의 데이터 이관(마스터 업로드)처럼, 적용 전에 무엇이 생기고 바뀌는지 먼저 봅니다.
import { useQuery } from '@tanstack/react-query';
import { useRef, useState } from 'react';
import { Card, ErrorNote, QueryState, ToneBadge } from '../../components/ui';
import { errorMessage, get, post } from '../../lib/api';
import { fmtTime } from '../../lib/format';
import { useAction } from '../../lib/hooks';

interface Example {
  key: string;
  title: string;
  file: string;
}
interface ImportResult {
  ok: boolean;
  dry_run: boolean;
  errors: string[];
  warnings?: string[];
  summary: Record<string, Record<string, number>>;
  title?: string;
}
interface ImportLog {
  id: number;
  file_name: string;
  summary: Record<string, Record<string, number>>;
  imported_by: string;
  created_at: string;
}

const SECTION_KO: Record<string, string> = {
  items: '품목',
  boms: 'BOM',
  customers: '고객',
  suppliers: '공급사',
  stock: '재고(실사)',
  sales_orders: '수주',
  work_centers: '작업장',
  routings: '라우팅(공정)',
  shift_calendar: '근무 달력',
  inspection_plans: '검사 계획',
};
const KIND_KO: Record<string, string> = {
  created: '신규',
  updated: '변경',
  unchanged: '동일',
  replaced: '교체',
  adjusted: '조정',
  skipped: '건너뜀',
};

function download(name: string, data: unknown) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

export function SummaryTable({ summary }: { summary: Record<string, Record<string, number>> }) {
  const rows = Object.entries(summary);
  if (rows.length === 0) return <p className="state small">바뀌는 내용이 없습니다.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>구분</th>
            <th>내용</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([sec, kinds]) => (
            <tr key={sec}>
              <td>{SECTION_KO[sec] ?? sec}</td>
              <td>
                {Object.entries(kinds)
                  .map(([k, n]) => `${KIND_KO[k] ?? k} ${n}`)
                  .join(' · ')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function DataImport(props: {
  base: string; // '/api/erp/data' 또는 '/api/mes/master'
  domain: 'ERP' | 'MES';
  intro: string;
  invalidate: string[];
  exportName: string;
}) {
  const examples = useQuery({
    queryKey: ['import-examples', props.base],
    queryFn: () => get<Example[]>(`${props.base}/examples`),
  });
  const logs = useQuery({
    queryKey: ['import-logs', props.base],
    queryFn: () => get<ImportLog[]>(`${props.base}/imports`),
  });
  const [file, setFile] = useState<{ name: string; content: Record<string, unknown> } | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [applied, setApplied] = useState<ImportResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const check = async (name: string, content: Record<string, unknown>) => {
    setFile({ name, content });
    setApplied(null);
    setErr(null);
    try {
      setPreview(
        await post<ImportResult>(`${props.base}/import`, {
          file_name: name,
          content,
          dry_run: true,
        }),
      );
    } catch (e) {
      setPreview(null);
      setErr(errorMessage(e));
    }
  };
  const apply = useAction(
    () =>
      post<ImportResult>(`${props.base}/import`, {
        file_name: file!.name,
        content: file!.content,
        dry_run: false,
      }),
    [...props.invalidate, 'import-logs'],
    (r) => {
      setApplied(r);
      setPreview(null);
    },
  );
  const loadExample = async (ex: Example) => {
    try {
      await check(ex.file, await get<Record<string, unknown>>(`${props.base}/examples/${ex.key}`));
    } catch (e) {
      setErr(errorMessage(e));
    }
  };
  const onFile = async (f: File | undefined) => {
    if (!f) return;
    try {
      const content = JSON.parse(await f.text()) as Record<string, unknown>;
      await check(f.name, content);
    } catch {
      setErr('JSON 파일을 읽을 수 없습니다.');
    }
    if (inputRef.current) inputRef.current.value = '';
  };

  return (
    <>
      <Card title={`${props.domain} 데이터 가져오기`}>
        <p className="muted small">{props.intro}</p>
        <div className="form-row">
          {(examples.data ?? []).map((ex) => (
            <span key={ex.key} className="cmd-row">
              <button type="button" className="btn-sm" onClick={() => void loadExample(ex)}>
                📄 예시: {ex.title}
              </button>
              <button
                type="button"
                className="linklike small"
                onClick={async () =>
                  download(ex.file, await get(`${props.base}/examples/${ex.key}`))
                }
              >
                내려받기
              </button>
            </span>
          ))}
        </div>
        <div className="form-row">
          <label className="btn-sm file-btn">
            📂 파일 선택(JSON)…
            <input
              ref={inputRef}
              type="file"
              accept=".json,application/json"
              onChange={(e) => void onFile(e.target.files?.[0])}
            />
          </label>
          <button
            type="button"
            className="btn-sm"
            onClick={async () => download(props.exportName, await get(`${props.base}/export`))}
          >
            ⬇ 현재 데이터 내보내기
          </button>
        </div>
        <ErrorNote message={err ?? apply.error} />
      </Card>

      {preview && file && (
        <Card
          title={
            <>
              검증 결과 · {file.name}{' '}
              {preview.ok ? (
                <ToneBadge tone="ok" icon="✔">
                  적용 가능
                </ToneBadge>
              ) : (
                <ToneBadge tone="bad" icon="✖">
                  오류 {preview.errors.length}건
                </ToneBadge>
              )}
            </>
          }
          actions={
            <button
              type="button"
              className="btn-primary"
              disabled={!preview.ok || apply.pending}
              onClick={() => apply.run(undefined)}
            >
              {apply.pending ? '적용 중…' : '적용'}
            </button>
          }
        >
          {preview.title && <p className="small">{preview.title}</p>}
          {preview.errors.length > 0 && (
            <ul className="small state-error">
              {preview.errors.map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
          {preview.ok && <SummaryTable summary={preview.summary} />}
          {(preview.warnings ?? []).length > 0 && (
            <ul className="small muted">
              {preview.warnings!.map((w) => (
                <li key={w}>⚠ {w}</li>
              ))}
            </ul>
          )}
          <p className="small muted">
            아직 반영하지 않았습니다. 내용을 확인한 뒤 「적용」을 누르세요. 같은 파일을 다시
            적용해도 중복되지 않습니다(코드 · 고객 발주 번호 기준).
          </p>
        </Card>
      )}

      {applied && (
        <Card
          title={
            <ToneBadge tone="ok" icon="✔">
              적용 완료
            </ToneBadge>
          }
        >
          <SummaryTable summary={applied.summary} />
        </Card>
      )}

      <Card title="가져오기 이력">
        <QueryState
          loading={logs.isLoading}
          error={logs.isError ? errorMessage(logs.error) : null}
          empty={(logs.data?.length ?? 0) === 0}
          emptyText="아직 가져온 파일이 없습니다."
        >
          <ul className="list">
            {(logs.data ?? []).map((l) => (
              <li key={l.id}>
                <span className="grow small">
                  {fmtTime(l.created_at)} · <strong>{l.file_name}</strong> · {l.imported_by} ·{' '}
                  {Object.entries(l.summary)
                    .map(
                      ([s, k]) =>
                        `${SECTION_KO[s] ?? s} ${Object.values(k).reduce((a, b) => a + b, 0)}`,
                    )
                    .join(', ')}
                </span>
              </li>
            ))}
          </ul>
        </QueryState>
      </Card>
    </>
  );
}
