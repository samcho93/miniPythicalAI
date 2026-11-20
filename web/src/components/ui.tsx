import { useEffect, useRef, type ReactNode } from 'react';
import { statusMeta, type Tone } from '../lib/format';

export function Card(props: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`card ${props.className ?? ''}`}>
      {(props.title || props.actions) && (
        <header className="card-head">
          <h2>{props.title}</h2>
          <div className="card-actions">{props.actions}</div>
        </header>
      )}
      {props.children}
    </section>
  );
}

export function Badge({ code, text }: { code: string | null | undefined; text?: string }) {
  const m = statusMeta(code);
  return (
    <span className={`badge tone-${m.tone}`}>
      <span aria-hidden="true">{m.icon}</span> {text ?? m.label}
    </span>
  );
}

export function ToneBadge({
  tone,
  icon,
  children,
}: {
  tone: Tone;
  icon: string;
  children: ReactNode;
}) {
  return (
    <span className={`badge tone-${tone}`}>
      <span aria-hidden="true">{icon}</span> {children}
    </span>
  );
}

export function Tabs<T extends string>(props: {
  tabs: { id: T; label: string }[];
  value: T;
  onChange: (id: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {props.tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          type="button"
          aria-selected={props.value === t.id}
          className={props.value === t.id ? 'tab active' : 'tab'}
          onClick={() => props.onChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** 조회 상태 공통 표시: 불러오는 중 / 연결 끊김 / 데이터 없음. */
export function QueryState(props: {
  loading: boolean;
  error: string | null;
  empty?: boolean;
  emptyText?: string;
  children: ReactNode;
}) {
  if (props.error)
    return (
      <p className="state state-error" role="status">
        <span aria-hidden="true">⚠</span> 연결 끊김 — {props.error}
      </p>
    );
  if (props.loading) return <p className="state">불러오는 중…</p>;
  if (props.empty) return <p className="state">{props.emptyText ?? '데이터 없음'}</p>;
  return <>{props.children}</>;
}

export interface Column<T> {
  head: string;
  cell: (row: T) => ReactNode;
  num?: boolean;
}

export function DataTable<T>(props: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {props.columns.map((c) => (
              <th key={c.head} className={c.num ? 'num' : undefined}>
                {c.head}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {props.rows.map((row) => (
            <tr key={props.rowKey(row)}>
              {props.columns.map((c) => (
                <td key={c.head} className={c.num ? 'num' : undefined}>
                  {c.cell(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ErrorNote({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p className="state state-error" role="alert">
      <span aria-hidden="true">⚠</span> {message}
    </p>
  );
}

export function ConfirmDialog(props: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirmLabel: string;
  danger?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (props.open && !el.open) el.showModal();
    if (!props.open && el.open) el.close();
  }, [props.open]);
  return (
    <dialog ref={ref} className="dialog" onCancel={props.onCancel} onClose={props.onCancel}>
      <h3>{props.title}</h3>
      <div className="dialog-body">{props.children}</div>
      <div className="dialog-actions">
        <button type="button" onClick={props.onCancel}>
          취소
        </button>
        <button
          type="button"
          className={props.danger ? 'btn-danger' : 'btn-primary'}
          onClick={props.onConfirm}
        >
          {props.confirmLabel}
        </button>
      </div>
    </dialog>
  );
}

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}
