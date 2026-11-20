import { useQuery } from '@tanstack/react-query';
import { useMemo, useState, type FormEvent } from 'react';
import { Badge, Card, DataTable, ErrorNote, Field, QueryState, Tabs } from '../components/ui';
import { errorMessage, get, post } from '../lib/api';
import { fmtNum, fmtTime, label } from '../lib/format';
import { useAction } from '../lib/hooks';

interface Item {
  id: number;
  code: string;
  name: string;
  item_type: string;
  uom: string;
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
}
interface Order {
  id: number;
  order_no: string;
  customer_id: number;
  status: string;
  due_date: string | null;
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
interface Plan {
  id: number;
  plan_no: string;
  sales_order_line_id: number | null;
  item_id: number;
  planned_qty: number;
  produced_qty: number;
  status: string;
  work_order_no: string | null;
  created_at: string;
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
              { head: '코드', cell: (r) => r.code },
              { head: '품명', cell: (r) => r.name },
              { head: '유형', cell: (r) => label(r.item_type) },
              { head: '단위', cell: (r) => r.uom },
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
function OrdersTab() {
  const orders = useList<Order>('erp-orders', '/api/erp/orders');
  const customers = useList<Customer>('erp-customers', '/api/erp/customers', 15000);
  const items = useItemLookup();
  const finished = items.rows.filter((i) => i.item_type === 'FINISHED');
  const [form, setForm] = useState({ customer_code: '', item_code: '', qty: 10, due_date: '' });
  const add = useAction(
    (f: typeof form) =>
      post('/api/erp/orders', {
        customer_code: f.customer_code,
        due_date: f.due_date || null,
        lines: [{ item_code: f.item_code, qty: f.qty }],
      }),
    ['erp-orders'],
  );
  const makePlan = useAction(
    (lineId: number) => post('/api/erp/plans', { sales_order_line_id: lineId }),
    ['erp-plans'],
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
              { head: '품목', cell: (r) => items.code(r.l.item_id) },
              { head: '수량', cell: (r) => fmtNum(r.l.qty), num: true },
              { head: '출고', cell: (r) => fmtNum(r.l.shipped_qty), num: true },
              { head: '납기', cell: (r) => r.o.due_date ?? '-' },
              { head: '상태', cell: (r) => <Badge code={r.o.status} /> },
              { head: '등록', cell: (r) => fmtTime(r.o.created_at) },
              {
                head: '',
                cell: (r) => (
                  <button
                    type="button"
                    className="btn-sm"
                    disabled={makePlan.pending || r.l.shipped_qty >= r.l.qty}
                    onClick={() => makePlan.run(r.l.id)}
                  >
                    생산계획 생성
                  </button>
                ),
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

// ---------------------------------------------------------------- 생산계획
function PlansTab() {
  const plans = useList<Plan>('erp-plans', '/api/erp/plans', 3000);
  const items = useItemLookup();
  const finished = items.rows.filter((i) => i.item_type === 'FINISHED');
  const [form, setForm] = useState({ item_code: '', planned_qty: 10 });
  const add = useAction((f: typeof form) => post('/api/erp/plans', f), ['erp-plans']);
  const release = useAction(
    (id: number) => post(`/api/erp/plans/${id}/release`),
    ['erp-plans', 'erp-orders', 'mes-work-orders'],
  );
  return (
    <Card title="생산계획">
      <p className="muted small">
        수주 기준 계획은 「수주」 탭의 “생산계획 생성”으로 만듭니다. 아래는 수주 없이 품목을 직접
        지정하는 계획입니다.
      </p>
      <form
        className="form-row"
        onSubmit={(e) => {
          e.preventDefault();
          add.run(form);
        }}
      >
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
        <Field label="계획 수량(박스)">
          <input
            type="number"
            min={1}
            style={{ width: 110 }}
            value={form.planned_qty}
            onChange={(e) => setForm({ ...form, planned_qty: Number(e.target.value) })}
          />
        </Field>
        <button className="btn-primary" disabled={add.pending}>
          계획 등록
        </button>
      </form>
      <ErrorNote message={add.error ?? release.error} />
      <QueryState loading={plans.loading} error={plans.error} empty={plans.rows.length === 0}>
        <DataTable
          rows={plans.rows}
          rowKey={(r) => r.id}
          columns={[
            { head: '계획번호', cell: (r) => r.plan_no },
            { head: '품목', cell: (r) => items.code(r.item_id) },
            { head: '계획', cell: (r) => fmtNum(r.planned_qty), num: true },
            { head: '생산', cell: (r) => fmtNum(r.produced_qty), num: true },
            { head: '상태', cell: (r) => <Badge code={r.status} /> },
            { head: '작업오더', cell: (r) => r.work_order_no ?? '-' },
            { head: '등록', cell: (r) => fmtTime(r.created_at) },
            {
              head: '',
              cell: (r) =>
                r.status === 'DRAFT' ? (
                  <button
                    type="button"
                    className="btn-sm btn-primary"
                    disabled={release.pending}
                    onClick={() => release.run(r.id)}
                  >
                    MES 전송
                  </button>
                ) : null,
            },
          ]}
        />
      </QueryState>
    </Card>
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

type TabId = 'orders' | 'plans' | 'shipments' | 'inventory' | 'master';

export function ErpPage() {
  const [tab, setTab] = useState<TabId>('orders');
  return (
    <div>
      <div className="page-head">
        <h1>ERP</h1>
      </div>
      <Tabs
        value={tab}
        onChange={setTab}
        tabs={[
          { id: 'orders', label: '수주' },
          { id: 'plans', label: '생산계획' },
          { id: 'shipments', label: '출고' },
          { id: 'inventory', label: '재고' },
          { id: 'master', label: '품목·BOM' },
        ]}
      />
      {tab === 'orders' && <OrdersTab />}
      {tab === 'plans' && <PlansTab />}
      {tab === 'shipments' && <ShipmentsTab />}
      {tab === 'inventory' && <InventoryTab />}
      {tab === 'master' && <MasterTab />}
    </div>
  );
}
