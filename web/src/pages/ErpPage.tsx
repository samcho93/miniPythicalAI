import { useQuery } from '@tanstack/react-query';
import { useMemo, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { AssistantDock } from '../components/Ai';
import { Badge, Card, DataTable, ErrorNote, Field, QueryState } from '../components/ui';
import { errorMessage, get, post } from '../lib/api';
import { fmtNum, fmtTime, label } from '../lib/format';
import { useAction, useEmbed } from '../lib/hooks';
import { COLORS, colorOfItem } from '../twin/cells';
import { MaterialsModule } from './erp/Materials';
import { ErpOverview } from './erp/Overview';
import { ProductionOrdersModule } from './erp/ProductionOrders';
import { SchedulesModule } from './erp/Schedules';
import { DataImport } from './shared/DataImport';
import { IntegrationGraph } from './shared/IntegrationGraph';

interface Item {
  id: number;
  code: string;
  name: string;
  item_type: string;
  uom: string;
  color?: string | null;
  unit_cost?: number;
  safety_stock?: number;
  lead_time_days?: number;
}
interface Bom {
  id: number;
  parent_code: string;
  component_code: string;
  qty_per: number;
}
interface Customer {
  id: number;
  code: string;
  name: string;
}
interface OrderLine {
  id: number;
  item_id: number;
  qty: number;
  shipped_qty: number;
  unit_price?: number;
}
interface Order {
  id: number;
  order_no: string;
  customer_id: number;
  status: string;
  due_date: string | null;
  priority?: number;
  created_at: string;
  lines: OrderLine[];
}
interface Stock {
  item_code: string;
  item_name: string;
  item_type: string;
  qty_on_hand: number;
}
interface Txn {
  id: number;
  item_id: number;
  txn_type: string;
  qty: number;
  ref_type: string | null;
  ref_no: string | null;
  note: string | null;
  ts: string;
}
interface Shipment {
  id: number;
  shipment_no: string;
  sales_order_id: number;
  status: string;
  created_at: string;
  shipped_at: string | null;
  lines: {
    id: number;
    sales_order_line_id: number;
    item_id: number;
    qty: number;
    lot_no: string | null;
  }[];
}

function useList<T>(key: string, path: string, refetchMs = 5000) {
  const q = useQuery({
    queryKey: [key, path],
    queryFn: () => get<T[]>(path),
    refetchInterval: refetchMs,
  });
  return {
    rows: q.data ?? [],
    loading: q.isLoading,
    error: q.isError && !q.data ? errorMessage(q.error) : null,
  };
}

function useItemLookup() {
  const items = useList<Item>('erp-items', '/api/erp/items', 15000);
  const byId = useMemo(() => new Map(items.rows.map((i) => [i.id, i])), [items.rows]);
  return { ...items, code: (id: number) => byId.get(id)?.code ?? `#${id}` };
}

// ---------------------------------------------------------------- 품목·BOM
function MasterTab() {
  const items = useList<Item>('erp-items', '/api/erp/items');
  const boms = useList<Bom>('erp-boms', '/api/erp/boms');
  const [item, setItem] = useState({ code: '', name: '', item_type: 'RAW', uom: 'EA' });
  const [bom, setBom] = useState({ parent_code: '', component_code: '', qty_per: 1 });
  const addItem = useAction(
    (b: typeof item) => post('/api/erp/items', b),
    ['erp-items'],
    () => setItem({ code: '', name: '', item_type: 'RAW', uom: 'EA' }),
  );
  const addBom = useAction((b: typeof bom) => post('/api/erp/boms', b), ['erp-boms']);
  const submit = (fn: () => void) => (e: FormEvent) => {
    e.preventDefault();
    fn();
  };

  return (
    <div className="grid cols-2">
      <Card title="품목">
        <form className="form-row" onSubmit={submit(() => addItem.run(item))}>
          <Field label="코드">
            <input
              required
              value={item.code}
              onChange={(e) => setItem({ ...item, code: e.target.value })}
            />
          </Field>
          <Field label="품명">
            <input
              required
              value={item.name}
              onChange={(e) => setItem({ ...item, name: e.target.value })}
            />
          </Field>
          <Field label="유형">
            <select
              value={item.item_type}
              onChange={(e) => setItem({ ...item, item_type: e.target.value })}
            >
              {['RAW', 'PACKAGING', 'FINISHED'].map((t) => (
                <option key={t} value={t}>
                  {label(t)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="단위">
            <input
              style={{ width: 70 }}
              value={item.uom}
              onChange={(e) => setItem({ ...item, uom: e.target.value })}
            />
          </Field>
          <button className="btn-primary" disabled={addItem.pending}>
            품목 등록
          </button>
        </form>
        <ErrorNote message={addItem.error} />
        <QueryState loading={items.loading} error={items.error} empty={items.rows.length === 0}>
          <DataTable
            rows={items.rows}
            rowKey={(r) => r.id}
            columns={[
              {
                head: '코드',
                cell: (r) => (
                  <>
                    {r.color && (
                      <i className="swatch" style={{ background: COLORS[r.color]?.hex }} />
                    )}{' '}
                    {r.code}
                  </>
                ),
              },
              { head: '품명', cell: (r) => r.name },
              { head: '유형', cell: (r) => label(r.item_type) },
              { head: '단위', cell: (r) => r.uom },
              { head: '단가(원)', cell: (r) => fmtNum(r.unit_cost ?? 0), num: true },
              { head: '안전재고', cell: (r) => fmtNum(r.safety_stock ?? 0), num: true },
              { head: '리드타임', cell: (r) => `${r.lead_time_days ?? 0}일` },
            ]}
          />
        </QueryState>
      </Card>

      <Card title="BOM (자재 구성)">
        <form className="form-row" onSubmit={submit(() => addBom.run(bom))}>
          <Field label="부모 품목">
            <select
              required
              value={bom.parent_code}
              onChange={(e) => setBom({ ...bom, parent_code: e.target.value })}
            >
              <option value="">선택</option>
              {items.rows.map((i) => (
                <option key={i.id} value={i.code}>
                  {i.code}
                </option>
              ))}
            </select>
          </Field>
          <Field label="구성 품목">
            <select
              required
              value={bom.component_code}
              onChange={(e) => setBom({ ...bom, component_code: e.target.value })}
            >
              <option value="">선택</option>
              {items.rows.map((i) => (
                <option key={i.id} value={i.code}>
                  {i.code}
                </option>
              ))}
            </select>
          </Field>
          <Field label="소요량">
            <input
              type="number"
              min={1}
              style={{ width: 80 }}
              value={bom.qty_per}
              onChange={(e) => setBom({ ...bom, qty_per: Number(e.target.value) })}
            />
          </Field>
          <button className="btn-primary" disabled={addBom.pending}>
            BOM 등록
          </button>
        </form>
        <ErrorNote message={addBom.error} />
        <QueryState loading={boms.loading} error={boms.error} empty={boms.rows.length === 0}>
          <DataTable
            rows={boms.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '부모 품목', cell: (r) => r.parent_code },
              { head: '구성 품목', cell: (r) => r.component_code },
              { head: '소요량', cell: (r) => fmtNum(r.qty_per), num: true },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 수주
function OrdersTab({ go }: { go: (m: string) => void }) {
  const orders = useList<Order>('erp-orders', '/api/erp/orders');
  const customers = useList<Customer>('erp-customers', '/api/erp/customers', 15000);
  const items = useItemLookup();
  const finished = items.rows.filter((i) => i.item_type === 'FINISHED');
  const [form, setForm] = useState({
    customer_code: '',
    item_code: '',
    qty: 10,
    due_date: '',
    priority: 3,
  });
  const add = useAction(
    (f: typeof form) =>
      post('/api/erp/orders', {
        customer_code: f.customer_code,
        due_date: f.due_date || null,
        priority: f.priority,
        lines: [{ item_code: f.item_code, qty: f.qty }],
      }),
    ['erp-orders', 'erp-summary'],
  );
  const makePlan = useAction(
    (orderId: number) => post('/api/erp/schedules/from-orders', { order_ids: [orderId] }),
    ['erp-schedules'],
    () => go('plans'),
  );
  const customerName = (id: number) => customers.rows.find((c) => c.id === id)?.name ?? `#${id}`;

  return (
    <div className="stack">
      <Card title="수주 입력">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            add.run(form);
          }}
        >
          <Field label="고객">
            <select
              required
              value={form.customer_code}
              onChange={(e) => setForm({ ...form, customer_code: e.target.value })}
            >
              <option value="">선택</option>
              {customers.rows.map((c) => (
                <option key={c.id} value={c.code}>
                  {c.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="품목">
            <select
              required
              value={form.item_code}
              onChange={(e) => setForm({ ...form, item_code: e.target.value })}
            >
              <option value="">선택</option>
              {finished.map((i) => (
                <option key={i.id} value={i.code}>
                  {i.name}
                </option>
              ))}
            </select>
          </Field>
          <Field label="수량(박스)">
            <input
              type="number"
              min={1}
              style={{ width: 90 }}
              value={form.qty}
              onChange={(e) => setForm({ ...form, qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="납기">
            <input
              type="date"
              value={form.due_date}
              onChange={(e) => setForm({ ...form, due_date: e.target.value })}
            />
          </Field>
          <Field label="우선순위">
            <select
              value={form.priority}
              onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })}
            >
              {[1, 2, 3, 4, 5].map((p) => (
                <option key={p} value={p}>
                  {p}
                  {p === 1 ? ' 긴급' : ''}
                </option>
              ))}
            </select>
          </Field>
          <button className="btn-primary" disabled={add.pending}>
            수주 등록
          </button>
        </form>
        <ErrorNote message={add.error ?? makePlan.error} />
      </Card>

      <Card title="수주 조회">
        <QueryState loading={orders.loading} error={orders.error} empty={orders.rows.length === 0}>
          <DataTable
            rows={orders.rows.flatMap((o) => o.lines.map((l) => ({ o, l })))}
            rowKey={(r) => r.l.id}
            columns={[
              { head: '수주번호', cell: (r) => r.o.order_no },
              { head: '고객', cell: (r) => customerName(r.o.customer_id) },
              {
                head: '품목',
                cell: (r) => {
                  const code = items.code(r.l.item_id);
                  const c = colorOfItem(code);
                  return (
                    <>
                      {c && <i className="swatch" style={{ background: COLORS[c]?.hex }} />} {code}
                    </>
                  );
                },
              },
              { head: '수량', cell: (r) => fmtNum(r.l.qty), num: true },
              { head: '출고', cell: (r) => fmtNum(r.l.shipped_qty), num: true },
              {
                head: '금액(원)',
                cell: (r) => fmtNum(r.l.qty * (r.l.unit_price ?? 0)),
                num: true,
              },
              { head: '우선', cell: (r) => r.o.priority ?? 3 },
              { head: '납기', cell: (r) => r.o.due_date ?? '-' },
              { head: '상태', cell: (r) => <Badge code={r.o.status} /> },
              { head: '등록', cell: (r) => fmtTime(r.o.created_at) },
              {
                head: '',
                cell: (r) =>
                  r.o.lines[0]?.id === r.l.id ? (
                    <button
                      type="button"
                      className="btn-sm"
                      disabled={makePlan.pending || r.o.status === 'SHIPPED'}
                      onClick={() => makePlan.run(r.o.id)}
                      title="이 수주의 잔량으로 생산계획서를 만듭니다"
                    >
                      생산계획서로 →
                    </button>
                  ) : null,
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 재고
function InventoryTab() {
  const stock = useList<Stock>('erp-inventory', '/api/erp/inventory', 3000);
  const txns = useList<Txn>('erp-inventory', '/api/erp/inventory/txns?limit=50', 3000);
  const items = useItemLookup();
  const [form, setForm] = useState({ item_code: '', qty: 0, note: '' });
  const adjust = useAction(
    (f: typeof form) => post('/api/erp/inventory/adjustments', { ...f, note: f.note || null }),
    ['erp-inventory'],
  );
  return (
    <div className="grid cols-2">
      <Card title="재고 현황">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            adjust.run(form);
          }}
        >
          <Field label="품목">
            <select
              required
              value={form.item_code}
              onChange={(e) => setForm({ ...form, item_code: e.target.value })}
            >
              <option value="">선택</option>
              {stock.rows.map((s) => (
                <option key={s.item_code} value={s.item_code}>
                  {s.item_code}
                </option>
              ))}
            </select>
          </Field>
          <Field label="증감 수량(±)">
            <input
              type="number"
              style={{ width: 100 }}
              value={form.qty}
              onChange={(e) => setForm({ ...form, qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="사유">
            <input value={form.note} onChange={(e) => setForm({ ...form, note: e.target.value })} />
          </Field>
          <button className="btn-primary" disabled={adjust.pending || form.qty === 0}>
            재고 조정
          </button>
        </form>
        <ErrorNote message={adjust.error} />
        <QueryState loading={stock.loading} error={stock.error} empty={stock.rows.length === 0}>
          <DataTable
            rows={stock.rows}
            rowKey={(r) => r.item_code}
            columns={[
              { head: '코드', cell: (r) => r.item_code },
              { head: '품명', cell: (r) => r.item_name },
              { head: '유형', cell: (r) => label(r.item_type) },
              {
                head: '현재고',
                num: true,
                cell: (r) =>
                  r.qty_on_hand < 0 ? (
                    <span className="state-error">⚠ {fmtNum(r.qty_on_hand)}</span>
                  ) : (
                    fmtNum(r.qty_on_hand)
                  ),
              },
            ]}
          />
        </QueryState>
      </Card>
      <Card title="재고 이력 (최근 50건)">
        <QueryState loading={txns.loading} error={txns.error} empty={txns.rows.length === 0}>
          <DataTable
            rows={txns.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '시각', cell: (r) => fmtTime(r.ts) },
              { head: '품목', cell: (r) => items.code(r.item_id) },
              { head: '구분', cell: (r) => label(r.txn_type) },
              {
                head: '수량',
                cell: (r) => (r.qty > 0 ? `+${fmtNum(r.qty)}` : fmtNum(r.qty)),
                num: true,
              },
              { head: '참조', cell: (r) => r.ref_no ?? r.note ?? '-' },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- 출고
function ShipmentsTab() {
  const shipments = useList<Shipment>('erp-shipments', '/api/erp/shipments', 3000);
  const orders = useList<Order>('erp-orders', '/api/erp/orders');
  const items = useItemLookup();
  const openLines = orders.rows.flatMap((o) =>
    o.lines.filter((l) => l.shipped_qty < l.qty).map((l) => ({ o, l })),
  );
  const [form, setForm] = useState({ line_id: 0, qty: 5, lot_no: '' });
  const selected = openLines.find((x) => x.l.id === form.line_id);
  const add = useAction(
    (f: typeof form) =>
      post('/api/erp/shipments', {
        sales_order_id: selected?.o.id,
        lines: [{ sales_order_line_id: f.line_id, qty: f.qty, lot_no: f.lot_no || null }],
      }),
    ['erp-shipments'],
  );
  const confirm = useAction(
    (id: number) => post(`/api/erp/shipments/${id}/confirm`),
    ['erp-shipments', 'erp-orders', 'erp-inventory'],
  );
  const orderNo = (id: number) => orders.rows.find((o) => o.id === id)?.order_no ?? `#${id}`;

  return (
    <div className="stack">
      <Card title="출고 등록">
        <form
          className="form-row"
          onSubmit={(e) => {
            e.preventDefault();
            add.run(form);
          }}
        >
          <Field label="수주 라인 (잔량)">
            <select
              required
              value={form.line_id || ''}
              onChange={(e) => setForm({ ...form, line_id: Number(e.target.value) })}
            >
              <option value="">선택</option>
              {openLines.map(({ o, l }) => (
                <option key={l.id} value={l.id}>
                  {o.order_no} · {items.code(l.item_id)} · 잔량 {l.qty - l.shipped_qty}
                </option>
              ))}
            </select>
          </Field>
          <Field label="수량(박스)">
            <input
              type="number"
              min={1}
              style={{ width: 90 }}
              value={form.qty}
              onChange={(e) => setForm({ ...form, qty: Number(e.target.value) })}
            />
          </Field>
          <Field label="적재함 LOT (선택)">
            <input
              value={form.lot_no}
              onChange={(e) => setForm({ ...form, lot_no: e.target.value })}
            />
          </Field>
          <button className="btn-primary" disabled={add.pending || !selected}>
            출고 등록
          </button>
        </form>
        <ErrorNote message={add.error ?? confirm.error} />
      </Card>
      <Card title="출고 현황">
        <QueryState
          loading={shipments.loading}
          error={shipments.error}
          empty={shipments.rows.length === 0}
        >
          <DataTable
            rows={shipments.rows}
            rowKey={(r) => r.id}
            columns={[
              { head: '출고번호', cell: (r) => r.shipment_no },
              { head: '수주번호', cell: (r) => orderNo(r.sales_order_id) },
              {
                head: '수량',
                cell: (r) => fmtNum(r.lines.reduce((s, l) => s + l.qty, 0)),
                num: true,
              },
              { head: 'LOT', cell: (r) => r.lines.map((l) => l.lot_no ?? '-').join(', ') },
              { head: '상태', cell: (r) => <Badge code={r.status} /> },
              { head: '출고 시각', cell: (r) => fmtTime(r.shipped_at) },
              {
                head: '',
                cell: (r) =>
                  r.status === 'PENDING' ? (
                    <button
                      type="button"
                      className="btn-sm btn-primary"
                      disabled={confirm.pending}
                      onClick={() => confirm.run(r.id)}
                    >
                      출고 확정
                    </button>
                  ) : null,
              },
            ]}
          />
        </QueryState>
      </Card>
    </div>
  );
}

const MODULES = [
  { id: 'overview', label: '개요', icon: '▦' },
  { id: 'orders', label: '영업 · 수주', icon: '₩' },
  { id: 'plans', label: '생산계획 · 배정', icon: '▤' },
  { id: 'pro', label: '생산오더', icon: '⚑' },
  { id: 'materials', label: '자재(MRP) · 구매', icon: '⛁' },
  { id: 'inventory', label: '재고', icon: '▣' },
  { id: 'shipments', label: '출고', icon: '⇪' },
  { id: 'master', label: '기준정보', icon: '⚙' },
  { id: 'data', label: '데이터 가져오기', icon: '⇩' },
  { id: 'graph', label: 'ERP↔MES 연동', icon: '⇄' },
] as const;
type ModuleId = (typeof MODULES)[number]['id'];

export function ModuleNav<T extends string>(props: {
  title: string;
  modules: readonly { id: T; label: string; icon: string }[];
  value: T;
  onChange: (id: T) => void;
}) {
  return (
    <nav className="module-nav" aria-label={`${props.title} 메뉴`}>
      <strong className="module-title">{props.title}</strong>
      {props.modules.map((m) => (
        <button
          key={m.id}
          type="button"
          className={m.id === props.value ? 'active' : undefined}
          aria-current={m.id === props.value ? 'page' : undefined}
          onClick={() => props.onChange(m.id)}
        >
          <span aria-hidden="true">{m.icon}</span> {m.label}
        </button>
      ))}
    </nav>
  );
}

export function ErpPage() {
  const [params, setParams] = useSearchParams();
  const raw = params.get('m');
  const m: ModuleId = MODULES.some((x) => x.id === raw) ? (raw as ModuleId) : 'overview';
  const go = (id: string) =>
    setParams(
      (p) => {
        p.set('m', id);
        return p;
      },
      { replace: true },
    );
  const title = MODULES.find((x) => x.id === m)!.label;
  const embed = useEmbed();
  return (
    <div className="module-layout">
      <ModuleNav title="ERP" modules={MODULES} value={m} onChange={go} />
      <div className="module-body">
        <div className="page-head">
          <h1>ERP · {title}</h1>
          <Link className="btn-sm" to="/ai-plan">
            ✦ AI 로 생산계획 구성하기
          </Link>
        </div>
        {m === 'overview' && <ErpOverview go={go} />}
        {m === 'orders' && <OrdersTab go={go} />}
        {m === 'plans' && <SchedulesModule />}
        {m === 'pro' && <ProductionOrdersModule />}
        {m === 'data' && (
          <DataImport
            base="/api/erp/data"
            domain="ERP"
            exportName="erp_master.export.json"
            invalidate={['erp-items', 'erp-orders', 'erp-inventory', 'erp-summary', 'erp-mrp']}
            intro="기준정보(품목 · BOM · 고객 · 공급사 · 기초 재고)와 수요(고객 수주)를 파일로 가져옵니다. 예시 파일로 시작하거나 같은 형식(minifactory.erp-master.v1)의 JSON 을 올리세요. 먼저 검증 결과를 보고 「적용」합니다."
          />
        )}
        {m === 'materials' && <MaterialsModule />}
        {m === 'shipments' && <ShipmentsTab />}
        {m === 'inventory' && <InventoryTab />}
        {m === 'master' && <MasterTab />}
        {m === 'graph' && <IntegrationGraph />}
      </div>
      {/* AI 도우미는 개별 창에서만(2분할 안에서는 숨김) */}
      {!embed && <AssistantDock channel="ERP" />}
    </div>
  );
}
