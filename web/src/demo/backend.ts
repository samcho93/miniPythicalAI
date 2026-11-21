// 정적 데모(VITE_DEMO=1) 전용 브라우저 내 백엔드.
// 실제 서버(services/*)와 같은 경로 · JSON 모양으로 응답해 화면 코드는 그대로 씁니다.
// 라인은 demo/line.ts 의 공용 시뮬레이션이고, 적재함이 출고될 때마다 실제 서버의 mes_link 와 같은 규칙으로
// MES 실적 · LOT 계보 · 품질 → ERP 입고 · 백플러시 · 출고 확정을 반영합니다.
// 상태는 localStorage 에 두어 탭 · /all iframe 이 같은 데이터를 봅니다. 교육용 데모이며 서버 로직을 대신하지 않습니다.
import { DEFAULT_LINE_CONFIG } from '../twin/config';
import type { LineSnapshot } from '../twin/types';
import { demoLine } from './line';
import { kv } from './storage';

const DB_KEY = 'factory.demo.db.v1';
const BOX_CAP = DEFAULT_LINE_CONFIG.BOX_CAPACITY;
const CRATE_CAP = DEFAULT_LINE_CONFIG.CRATE_CAPACITY;
const IDEAL_CYCLE_S = 1.75;

type Json = Record<string, unknown>;

interface Item {
  id: number;
  code: string;
  name: string;
  item_type: string;
  uom: string;
}
interface Bom {
  id: number;
  parent_item_id: number;
  component_item_id: number;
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
interface ShipLine {
  id: number;
  sales_order_line_id: number;
  item_id: number;
  qty: number;
  lot_no: string | null;
}
interface Shipment {
  id: number;
  shipment_no: string;
  sales_order_id: number;
  status: string;
  created_at: string;
  shipped_at: string | null;
  lines: ShipLine[];
}
interface WorkOrder {
  id: number;
  wo_no: string;
  plan_no: string | null;
  item_id: number;
  target_qty: number;
  good_qty: number;
  defect_qty: number;
  status: string;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}
interface Lot {
  id: number;
  lot_no: string;
  lot_type: string;
  item_id: number | null;
  work_order_id: number | null;
  qty: number;
  created_at: string;
}
interface Result {
  id: number;
  work_order_id: number;
  lot_id: number;
  good_qty: number;
  defect_qty: number;
  erp_synced: boolean;
  created_at: string;
}
interface Quality {
  id: number;
  work_order_id: number | null;
  lot_id: number | null;
  defect_code: string;
  qty: number;
  detail: Json | null;
  ts: string;
}
interface Equipment {
  id: number;
  code: string;
  name: string;
  equipment_type: string;
  line_id: string;
  state: string;
}
interface Alarm {
  id: number;
  equipment_id: number;
  code: string;
  severity: string;
  message: string;
  raised_at: string;
  cleared_at: string | null;
}
interface Maint {
  id: number;
  mo_no: string;
  equipment_id: number;
  status: string;
  source: string;
  description: string;
  created_at: string;
  closed_at: string | null;
}
interface DemoEvent {
  ts: string;
  type: string;
  equipment_code: string;
  message: string;
}

interface Db {
  version: 1;
  seq: Record<string, number>;
  items: Item[];
  boms: Bom[];
  customers: Customer[];
  orders: Order[];
  inventory: Record<string, number>;
  txns: Txn[];
  plans: Plan[];
  shipments: Shipment[];
  workOrders: WorkOrder[];
  lots: Lot[];
  genealogy: [number, number][];
  results: Result[];
  quality: Quality[];
  equipment: Equipment[];
  alarms: Alarm[];
  maintenance: Maint[];
  events: DemoEvent[];
  /** 라인 공용 시작 시각과, 그 근무조에서 이미 반영한 출고 적재함 수 */
  epoch: number;
  processed: number;
  /** 작업오더가 없어 보류 중인 적재함 번호 */
  pending: number[];
  crateSeq: number;
  /** 적재함 출고 시각(구간별 생산량용) */
  crateTimes: string[];
  defectReported: number;
}

export class DemoHttpError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}
const fail = (status: number, msg: string): never => {
  throw new DemoHttpError(status, msg);
};

const iso = (ms = Date.now()) => new Date(ms).toISOString();
const no = (prefix: string, id: number) => `${prefix}-${String(id).padStart(6, '0')}`;
function next(db: Db, key: string): number {
  db.seq[key] = (db.seq[key] ?? 0) + 1;
  return db.seq[key];
}

// ---------------------------------------------------------------------------------------------
// 시드 (db/seed/seed.py 와 같은 기준정보 + 바로 생산이 돌도록 진행 중 작업오더 1건)
function seed(now: number): Db {
  const t = iso(now);
  const db: Db = {
    version: 1,
    seq: {},
    items: [],
    boms: [],
    customers: [],
    orders: [],
    inventory: {},
    txns: [],
    plans: [],
    shipments: [],
    workOrders: [],
    lots: [],
    genealogy: [],
    results: [],
    quality: [],
    equipment: [],
    alarms: [],
    maintenance: [],
    events: [],
    epoch: 0,
    processed: 0,
    pending: [],
    crateSeq: 0,
    crateTimes: [],
    defectReported: 0,
  };
  const item = (code: string, name: string, item_type: string, uom: string) => {
    const it = { id: next(db, 'item'), code, name, item_type, uom };
    db.items.push(it);
    return it;
  };
  const wp = item('WP-RECT', '직사각형 공작물', 'RAW', 'EA');
  const pk = item('PK-BOX', '포장박스(빈 박스)', 'PACKAGING', 'EA');
  const fg = item('FG-BOX4', '완제품 박스(공작물 4개입)', 'FINISHED', 'BOX');
  db.boms.push({
    id: next(db, 'bom'),
    parent_item_id: fg.id,
    component_item_id: wp.id,
    qty_per: BOX_CAP,
  });
  db.boms.push({
    id: next(db, 'bom'),
    parent_item_id: fg.id,
    component_item_id: pk.id,
    qty_per: 1,
  });
  for (const [it, qty] of [
    [wp, 2000],
    [pk, 500],
  ] as const) {
    db.inventory[it.id] = qty;
    db.txns.push({
      id: next(db, 'txn'),
      item_id: it.id,
      txn_type: 'ADJUST',
      qty,
      ref_type: 'seed',
      ref_no: null,
      note: '기초 재고',
      ts: t,
    });
  }
  db.inventory[fg.id] = 0;
  for (const [code, name] of [
    ['C-001', '한국대학교 실습센터'],
    ['C-002', '데모상사'],
  ] as const) {
    db.customers.push({ id: next(db, 'customer'), code, name });
  }
  const eqs: [string, string, string][] = [
    ['LINE-01', '미니공장 라인', 'LINE'],
    ['CONV-01', '공급 컨베이어', 'CONVEYOR'],
    ['DELTA-01', '델타 로봇', 'DELTA_ROBOT'],
    ['UR3-01', 'UR3 협동로봇', 'UR_ROBOT'],
    ['AIR-01', '공압 유닛', 'PNEUMATIC'],
    ['CAM-A', '카메라 A (공작물 검출)', 'CAMERA'],
    ['CAM-B', '카메라 B (예지보전 비전)', 'CAMERA'],
  ];
  for (const [code, name, type] of eqs) {
    const running = ['LINE-01', 'CONV-01', 'DELTA-01', 'UR3-01'].includes(code);
    db.equipment.push({
      id: next(db, 'equipment'),
      code,
      name,
      equipment_type: type,
      line_id: 'line1',
      state: running ? 'RUNNING' : 'IDLE',
    });
  }
  // 수주 2건: 1건은 생산계획 → MES 전송 → 작업 시작까지, 1건은 화면에서 직접 실습하도록 OPEN
  const o1 = addOrder(db, 1, null, [[fg.id, 10]], t);
  o1.order_no = 'SO-DEMO-001';
  addOrder(db, 2, null, [[fg.id, 20]], t).order_no = 'SO-DEMO-002';
  const plan = addPlan(db, (o1.lines[0] as OrderLine).id, fg.id, 10, t);
  startWo(db, releasePlan(db, plan, t), t);
  db.events.unshift({
    ts: t,
    type: 'STATE',
    equipment_code: 'LINE-01',
    message: '라인 상태: RUNNING (데모)',
  });
  return db;
}

function addOrder(
  db: Db,
  customerId: number,
  due: string | null,
  lines: [number, number][],
  t: string,
): Order {
  const id = next(db, 'order');
  const order: Order = {
    id,
    order_no: no('SO', id),
    customer_id: customerId,
    status: 'OPEN',
    due_date: due,
    created_at: t,
    lines: lines.map(([item_id, qty]) => ({
      id: next(db, 'order_line'),
      item_id,
      qty,
      shipped_qty: 0,
    })),
  };
  db.orders.push(order);
  return order;
}

function addPlan(db: Db, lineId: number | null, itemId: number, qty: number, t: string): Plan {
  const id = next(db, 'plan');
  const plan: Plan = {
    id,
    plan_no: no('PP', id),
    sales_order_line_id: lineId,
    item_id: itemId,
    planned_qty: qty,
    produced_qty: 0,
    status: 'DRAFT',
    work_order_no: null,
    created_at: t,
  };
  db.plans.push(plan);
  return plan;
}

function releasePlan(db: Db, plan: Plan, t: string): WorkOrder {
  if (plan.status !== 'DRAFT') fail(409, `이미 전송되었거나 완료된 계획입니다: ${plan.status}`);
  let wo = db.workOrders.find((w) => w.plan_no === plan.plan_no);
  if (!wo) {
    const id = next(db, 'wo');
    wo = {
      id,
      wo_no: no('WO', id),
      plan_no: plan.plan_no,
      item_id: plan.item_id,
      target_qty: plan.planned_qty,
      good_qty: 0,
      defect_qty: 0,
      status: 'WAITING',
      created_at: t,
      started_at: null,
      completed_at: null,
    };
    db.workOrders.push(wo);
  }
  plan.work_order_no = wo.wo_no;
  plan.status = 'RELEASED';
  const order = orderOfLine(db, plan.sales_order_line_id);
  if (order && order.status === 'OPEN') order.status = 'IN_PRODUCTION';
  return wo;
}

function startWo(db: Db, wo: WorkOrder, t: string): void {
  wo.status = 'RUNNING';
  wo.started_at = t;
  db.events.unshift({
    ts: t,
    type: 'MES',
    equipment_code: 'LINE-01',
    message: `작업오더 시작: ${wo.wo_no}`,
  });
}

function orderOfLine(db: Db, lineId: number | null): Order | undefined {
  return lineId === null ? undefined : db.orders.find((o) => o.lines.some((l) => l.id === lineId));
}

function postTxn(
  db: Db,
  itemId: number,
  qty: number,
  type: string,
  refType: string | null,
  refNo: string | null,
  t: string,
  allowNegative = false,
): number {
  const cur = db.inventory[itemId] ?? 0;
  if (cur + qty < 0 && !allowNegative)
    fail(409, `재고 부족: 품목 ID ${itemId} 현재 ${cur}, 요청 ${-qty}`);
  db.inventory[itemId] = cur + qty;
  db.txns.push({
    id: next(db, 'txn'),
    item_id: itemId,
    txn_type: type,
    qty,
    ref_type: refType,
    ref_no: refNo,
    note: null,
    ts: t,
  });
  return db.inventory[itemId];
}

// ---------------------------------------------------------------------------------------------
// 라인 → MES/ERP 반영 (services/app/factory_app/mes_link.py 와 같은 규칙)
function reconcile(db: Db, now: number): LineSnapshot {
  const { line, epoch } = demoLine(now);
  if (db.epoch !== epoch) {
    db.epoch = epoch;
    db.processed = 0;
    db.defectReported = 0;
  }
  const t = iso(now);
  for (; db.processed < line.cratesShipped; db.processed++) {
    db.crateSeq += 1;
    db.pending.push(db.crateSeq);
    db.crateTimes.push(t);
    db.events.unshift({
      ts: t,
      type: 'CRATE_SHIPPED',
      equipment_code: 'LINE-01',
      message: `적재함 출고: CR-DEMO-${String(db.crateSeq).padStart(4, '0')} (박스 ${CRATE_CAP}개)`,
    });
  }
  while (db.pending.length) {
    let wo = db.workOrders.filter((w) => w.status === 'RUNNING').sort((a, b) => a.id - b.id)[0];
    if (!wo) {
      wo = db.workOrders.filter((w) => w.status === 'WAITING').sort((a, b) => a.id - b.id)[0];
      if (!wo) break; // 작업오더가 생길 때까지 보류
      startWo(db, wo, t);
    }
    applyCrate(db, wo, db.pending.shift() as number, t);
  }
  const snap = line.snapshot();
  const defects = snap.line.counters.defect - db.defectReported;
  const running = db.workOrders.find((w) => w.status === 'RUNNING');
  if (defects > 0 && running) {
    db.quality.push({
      id: next(db, 'quality'),
      work_order_id: running.id,
      lot_id: null,
      defect_code: 'MISSED_PICK',
      qty: defects,
      detail: { source: 'REJECT_SENSOR', unit: 'pieces' },
      ts: t,
    });
    db.defectReported += defects;
  }
  db.events = db.events.slice(0, 200);
  db.crateTimes = db.crateTimes.slice(-500);
  return snap;
}

function applyCrate(db: Db, wo: WorkOrder, crateNo: number, t: string): void {
  const fg = wo.item_id;
  const lot = (lot_no: string, lot_type: string, qty: number, item_id: number | null): Lot => {
    const l = {
      id: next(db, 'lot'),
      lot_no,
      lot_type,
      item_id,
      work_order_id: wo.id,
      qty,
      created_at: t,
    };
    db.lots.push(l);
    return l;
  };
  const crate = lot(`CR-DEMO-${String(crateNo).padStart(4, '0')}`, 'CRATE', CRATE_CAP, fg);
  const wpItem = db.items.find((i) => i.code === 'WP-RECT')?.id ?? null;
  for (let b = 0; b < CRATE_CAP; b++) {
    const boxNo = (crateNo - 1) * CRATE_CAP + b + 1;
    const box = lot(`BX-DEMO-${String(boxNo).padStart(5, '0')}`, 'BOX', BOX_CAP, fg);
    db.genealogy.push([crate.id, box.id]);
    for (let p = 0; p < BOX_CAP; p++) {
      const piece = lot(
        `WP-DEMO-${String((boxNo - 1) * BOX_CAP + p + 1).padStart(6, '0')}`,
        'WORKPIECE',
        1,
        wpItem,
      );
      db.genealogy.push([box.id, piece.id]);
    }
  }
  db.results.push({
    id: next(db, 'result'),
    work_order_id: wo.id,
    lot_id: crate.id,
    good_qty: CRATE_CAP,
    defect_qty: 0,
    erp_synced: true,
    created_at: t,
  });
  wo.good_qty += CRATE_CAP;
  if (wo.good_qty >= wo.target_qty) {
    wo.status = 'COMPLETED';
    wo.completed_at = t;
  }
  // ERP 생산 입고 + BOM 백플러시 + 계획 진척
  postTxn(db, fg, CRATE_CAP, 'RECEIPT', 'production_result', crate.lot_no, t);
  for (const bom of db.boms.filter((x) => x.parent_item_id === fg)) {
    postTxn(
      db,
      bom.component_item_id,
      -bom.qty_per * CRATE_CAP,
      'ISSUE',
      'production_result',
      crate.lot_no,
      t,
      true,
    );
  }
  const plan = db.plans.find((p) => p.work_order_no === wo.wo_no);
  if (plan) {
    plan.produced_qty += CRATE_CAP;
    if (wo.status === 'COMPLETED') plan.status = 'COMPLETED';
  }
  db.events.unshift({
    ts: t,
    type: 'MES',
    equipment_code: 'LINE-01',
    message: `실적 보고: ${crate.lot_no} → ${wo.wo_no}`,
  });
  // 자동 출고 확정
  const order = plan ? orderOfLine(db, plan.sales_order_line_id) : undefined;
  const sol = order?.lines.find((l) => l.id === plan?.sales_order_line_id);
  if (order && sol) {
    const qty = Math.min(CRATE_CAP, sol.qty - sol.shipped_qty);
    if (qty > 0) {
      const sh = addShipment(
        db,
        order,
        [{ sales_order_line_id: sol.id, qty, lot_no: crate.lot_no }],
        t,
      );
      confirmShipment(db, sh, t);
      db.events.unshift({
        ts: t,
        type: 'MES',
        equipment_code: 'LINE-01',
        message: `ERP 출고 확정: ${sh.shipment_no} (${qty}박스)`,
      });
    }
  }
}

function addShipment(
  db: Db,
  order: Order,
  lines: { sales_order_line_id: number; qty: number; lot_no?: string | null }[],
  t: string,
): Shipment {
  const id = next(db, 'shipment');
  const sh: Shipment = {
    id,
    shipment_no: no('SH', id),
    sales_order_id: order.id,
    status: 'PENDING',
    created_at: t,
    shipped_at: null,
    lines: [],
  };
  for (const ln of lines) {
    const sol = order.lines.find((l) => l.id === ln.sales_order_line_id);
    if (!sol) fail(422, `해당 수주의 라인이 아닙니다: ${ln.sales_order_line_id}`);
    const s = sol as OrderLine;
    if (s.shipped_qty + ln.qty > s.qty)
      fail(409, `수주 잔량 초과: 잔량 ${s.qty - s.shipped_qty}, 요청 ${ln.qty}`);
    sh.lines.push({
      id: next(db, 'ship_line'),
      sales_order_line_id: s.id,
      item_id: s.item_id,
      qty: ln.qty,
      lot_no: ln.lot_no ?? null,
    });
  }
  db.shipments.push(sh);
  return sh;
}

function confirmShipment(db: Db, sh: Shipment, t: string): void {
  if (sh.status !== 'PENDING') fail(409, '이미 확정된 출고입니다.');
  const order = db.orders.find((o) => o.id === sh.sales_order_id) as Order;
  for (const ln of sh.lines) {
    const sol = order.lines.find((l) => l.id === ln.sales_order_line_id) as OrderLine;
    if ((db.inventory[ln.item_id] ?? 0) < ln.qty)
      fail(
        409,
        `재고 부족: 품목 ID ${ln.item_id} 현재 ${db.inventory[ln.item_id] ?? 0}, 요청 ${ln.qty}`,
      );
    if (sol.shipped_qty + ln.qty > sol.qty) fail(409, `수주 잔량 초과: 라인 ${sol.id}`);
  }
  for (const ln of sh.lines) {
    postTxn(db, ln.item_id, -ln.qty, 'SHIPMENT', 'shipment', sh.shipment_no, t);
    (order.lines.find((l) => l.id === ln.sales_order_line_id) as OrderLine).shipped_qty += ln.qty;
  }
  sh.status = 'CONFIRMED';
  sh.shipped_at = t;
  order.status = order.lines.every((l) => l.shipped_qty >= l.qty) ? 'SHIPPED' : 'PARTIALLY_SHIPPED';
}

// ---------------------------------------------------------------------------------------------
// 응답 모양 (서버 스키마와 같음)
const itemByCode = (db: Db, code: unknown): Item =>
  db.items.find((i) => i.code === code) ?? fail(404, `품목을 찾을 수 없습니다: ${String(code)}`);
const eqByCode = (db: Db, code: unknown): Equipment =>
  db.equipment.find((e) => e.code === code) ??
  fail(404, `설비를 찾을 수 없습니다: ${String(code)}`);
const byId = <T extends { id: number }>(rows: T[], id: number, what: string): T =>
  rows.find((r) => r.id === id) ?? fail(404, `${what}을(를) 찾을 수 없습니다.`);
const desc = <T extends { id: number }>(rows: T[]) => [...rows].sort((a, b) => b.id - a.id);
const limitOf = (q: URLSearchParams, d: number) =>
  Math.min(Math.max(Number(q.get('limit') ?? d) || d, 1), 1000);

function resultOut(db: Db, r: Result): Json {
  const wo = byId(db.workOrders, r.work_order_id, '작업오더');
  const lot = byId(db.lots, r.lot_id, 'LOT');
  return {
    id: r.id,
    work_order_no: wo.wo_no,
    work_order_status: wo.status,
    lot_no: lot.lot_no,
    good_qty: r.good_qty,
    defect_qty: r.defect_qty,
    erp_synced: r.erp_synced,
    created_at: r.created_at,
  };
}

function lotNode(db: Db, lot: Lot, seen: Set<number>): Json {
  seen.add(lot.id);
  const children = db.genealogy
    .filter(([p, c]) => p === lot.id && !seen.has(c))
    .map(([, c]) => byId(db.lots, c, 'LOT'))
    .sort((a, b) => a.id - b.id);
  return {
    lot_no: lot.lot_no,
    lot_type: lot.lot_type,
    qty: lot.qty,
    children: children.map((c) => lotNode(db, c, seen)),
  };
}

function summary(db: Db, snap: LineSnapshot, now: number): Json {
  const c = snap.line.counters;
  const elapsed = Math.max((now - db.epoch) / 1000, 1);
  const good = c.good;
  const defect = c.defect;
  const performance = Math.min(1, ((good + defect) * IDEAL_CYCLE_S) / elapsed);
  const quality = good + defect ? good / (good + defect) : 0;
  const active = db.workOrders.filter((w) => w.status !== 'ABORTED');
  const count = (s: string) => db.workOrders.filter((w) => w.status === s).length;
  // 5분 구간 12개: 양품 = UR 적재 박스(출고 적재함 × 용량), 불량 = 미픽 공작물
  const size = 5 * 60 * 1000;
  const end = Math.floor(now / size) * size + size;
  const hourly = Array.from({ length: 12 }, (_, i) => ({
    bucket: iso(end - size * (12 - i)),
    good: 0,
    defect: 0,
  }));
  for (const ts of db.crateTimes) {
    const i = Math.floor((Date.parse(ts) - (end - size * 12)) / size);
    const bucket = hourly[i];
    if (bucket) bucket.good += CRATE_CAP;
  }
  const last = hourly[11] as { good: number; defect: number };
  last.good += c.crate_count; // 적재 중인 박스
  last.defect += defect;
  return {
    ts: iso(now),
    line: { state: snap.line.state, hw_mode: 'sim', error_text: '' },
    kpi: {
      oee: round(performance * quality),
      availability: 1,
      performance: round(performance),
      quality: round(quality),
      produced_boxes: active.reduce((s, w) => s + w.good_qty, 0),
      planned_boxes: active.reduce((s, w) => s + w.target_qty, 0),
      defect_rate: good + defect ? round(defect / (good + defect)) : 0,
      window_hours: 8,
    },
    hourly,
    work_orders: {
      waiting: count('WAITING'),
      running: count('RUNNING'),
      completed: count('COMPLETED'),
      aborted: count('ABORTED'),
    },
    logistics: {
      box_count: c.box_count,
      box_capacity: BOX_CAP,
      crate_count: c.crate_count,
      crate_capacity: CRATE_CAP,
      crates_shipped: db.crateSeq,
      shipments_pending: db.shipments.filter((s) => s.status === 'PENDING').length,
      shipments_confirmed: db.shipments.filter((s) => s.status === 'CONFIRMED').length,
    },
    equipment: db.equipment
      .filter((e) => e.code !== 'LINE-01')
      .map((e) => ({
        code: e.code,
        name: e.name,
        state: e.state,
        health: ['CONV-01', 'DELTA-01'].includes(e.code) ? 0.97 : null,
        pdm_level: 'NORMAL',
      })),
    alerts: [],
  };
}
const round = (v: number) => Math.round(v * 10000) / 10000;

// ---------------------------------------------------------------------------------------------
type Handler = (
  db: Db,
  ctx: { q: URLSearchParams; body: Json; m: string[]; t: string; snap: LineSnapshot; now: number },
) => unknown;
const routes: [string, RegExp, Handler][] = [];
const route = (method: string, pattern: string, h: Handler) =>
  routes.push([method, new RegExp(`^${pattern.replace(/\{\w+\}/g, '([^/]+)')}$`), h]);

// --- ERP
route('GET', '/api/erp/items', (db) => [...db.items].sort((a, b) => a.code.localeCompare(b.code)));
route('POST', '/api/erp/items', (db, { body }) => {
  if (db.items.some((i) => i.code === body.code))
    fail(409, `이미 존재하는 품목 코드입니다: ${String(body.code)}`);
  const it = {
    id: next(db, 'item'),
    code: String(body.code),
    name: String(body.name),
    item_type: String(body.item_type),
    uom: String(body.uom ?? 'EA'),
  };
  db.items.push(it);
  return it;
});
route('GET', '/api/erp/boms', (db, { q }) =>
  db.boms
    .map((b) => ({
      id: b.id,
      parent_code: byId(db.items, b.parent_item_id, '품목').code,
      component_code: byId(db.items, b.component_item_id, '품목').code,
      qty_per: b.qty_per,
    }))
    .filter((b) => !q.get('parent_code') || b.parent_code === q.get('parent_code')),
);
route('POST', '/api/erp/boms', (db, { body }) => {
  const p = itemByCode(db, body.parent_code);
  const c = itemByCode(db, body.component_code);
  if (p.id === c.id) fail(422, '부모 품목과 구성 품목이 같을 수 없습니다.');
  if (db.boms.some((b) => b.parent_item_id === p.id && b.component_item_id === c.id))
    fail(409, '이미 등록된 BOM 구성입니다.');
  const id = next(db, 'bom');
  db.boms.push({
    id,
    parent_item_id: p.id,
    component_item_id: c.id,
    qty_per: Number(body.qty_per),
  });
  return { id, parent_code: p.code, component_code: c.code, qty_per: Number(body.qty_per) };
});
route('GET', '/api/erp/customers', (db) => db.customers);
route('POST', '/api/erp/customers', (db, { body }) => {
  if (db.customers.some((c) => c.code === body.code))
    fail(409, `이미 존재하는 고객 코드입니다: ${String(body.code)}`);
  const c = { id: next(db, 'customer'), code: String(body.code), name: String(body.name) };
  db.customers.push(c);
  return c;
});
route('GET', '/api/erp/orders', (db, { q }) =>
  desc(db.orders).filter((o) => !q.get('status') || o.status === q.get('status')),
);
route('GET', '/api/erp/orders/{id}', (db, { m }) => byId(db.orders, Number(m[0]), '수주'));
route('POST', '/api/erp/orders', (db, { body, t }) => {
  const cust =
    db.customers.find((c) => c.code === body.customer_code) ??
    fail(404, `고객을 찾을 수 없습니다: ${String(body.customer_code)}`);
  const lines = (body.lines as { item_code: string; qty: number }[] | undefined) ?? [];
  if (!lines.length) fail(422, '수주 라인이 1개 이상 필요합니다.');
  const parsed = lines.map((l) => {
    if (!(Number(l.qty) > 0)) fail(422, '수량은 1 이상이어야 합니다.');
    return [itemByCode(db, l.item_code).id, Number(l.qty)] as [number, number];
  });
  return addOrder(db, cust.id, (body.due_date as string | null) ?? null, parsed, t);
});
route('GET', '/api/erp/inventory', (db) =>
  [...db.items]
    .sort((a, b) => a.code.localeCompare(b.code))
    .map((i) => ({
      item_code: i.code,
      item_name: i.name,
      item_type: i.item_type,
      qty_on_hand: db.inventory[i.id] ?? 0,
    })),
);
route('GET', '/api/erp/inventory/txns', (db, { q }) => {
  const code = q.get('item_code');
  const itemId = code ? itemByCode(db, code).id : null;
  return desc(db.txns)
    .filter((x) => itemId === null || x.item_id === itemId)
    .slice(0, limitOf(q, 100));
});
route('POST', '/api/erp/inventory/adjustments', (db, { body, t }) => {
  const qty = Number(body.qty);
  if (!qty) fail(422, '조정 수량은 0 이 될 수 없습니다.');
  const it = itemByCode(db, body.item_code);
  const onHand = postTxn(db, it.id, qty, 'ADJUST', 'adjustment', null, t);
  const txn = db.txns[db.txns.length - 1];
  if (txn) txn.note = (body.note as string | null) ?? null;
  return { item_code: it.code, item_name: it.name, item_type: it.item_type, qty_on_hand: onHand };
});
route('GET', '/api/erp/plans', (db, { q }) =>
  desc(db.plans).filter((p) => !q.get('status') || p.status === q.get('status')),
);
route('POST', '/api/erp/plans', (db, { body, t }) => {
  if (body.sales_order_line_id != null) {
    const order =
      orderOfLine(db, Number(body.sales_order_line_id)) ??
      fail(404, '수주 라인을 찾을 수 없습니다.');
    const sol = order.lines.find((l) => l.id === Number(body.sales_order_line_id)) as OrderLine;
    const qty = Number(body.planned_qty) || sol.qty - sol.shipped_qty;
    if (qty <= 0) fail(409, '이미 전량 출고된 수주 라인입니다.');
    return addPlan(db, sol.id, sol.item_id, qty, t);
  }
  if (body.item_code && Number(body.planned_qty) > 0)
    return addPlan(db, null, itemByCode(db, body.item_code).id, Number(body.planned_qty), t);
  return fail(422, 'sales_order_line_id 또는 item_code + planned_qty 가 필요합니다.');
});
route('POST', '/api/erp/plans/{id}/release', (db, { m, t }) => {
  const plan = byId(db.plans, Number(m[0]), '생산계획');
  releasePlan(db, plan, t);
  return plan;
});
route('GET', '/api/erp/shipments', (db, { q }) =>
  desc(db.shipments).filter((s) => !q.get('status') || s.status === q.get('status')),
);
route('POST', '/api/erp/shipments', (db, { body, t }) => {
  const order = byId(db.orders, Number(body.sales_order_id), '수주');
  const lines =
    (body.lines as
      { sales_order_line_id: number; qty: number; lot_no?: string | null }[] | undefined) ?? [];
  if (!lines.length) fail(422, '출고 라인이 1개 이상 필요합니다.');
  return addShipment(
    db,
    order,
    lines.map((l) => ({
      ...l,
      sales_order_line_id: Number(l.sales_order_line_id),
      qty: Number(l.qty),
    })),
    t,
  );
});
route('POST', '/api/erp/shipments/{id}/confirm', (db, { m, t }) => {
  const sh = byId(db.shipments, Number(m[0]), '출고');
  confirmShipment(db, sh, t);
  return sh;
});

// --- MES
route('GET', '/api/mes/work-orders', (db, { q }) =>
  desc(db.workOrders).filter((w) => !q.get('status') || w.status === q.get('status')),
);
route('GET', '/api/mes/work-orders/{id}', (db, { m }) =>
  byId(db.workOrders, Number(m[0]), '작업오더'),
);
route('POST', '/api/mes/work-orders/{id}/{verb}', (db, { m, t }) => {
  const wo = byId(db.workOrders, Number(m[0]), '작업오더');
  const rules: Record<string, [string[], string]> = {
    start: [['WAITING'], 'RUNNING'],
    complete: [['RUNNING'], 'COMPLETED'],
    abort: [['WAITING', 'RUNNING'], 'ABORTED'],
  };
  const rule = rules[m[1] ?? ''] ?? fail(404, '없는 명령입니다.');
  if (!rule[0].includes(wo.status))
    fail(409, `현재 상태(${wo.status})에서는 ${rule[1]} 로 바꿀 수 없습니다.`);
  wo.status = rule[1];
  if (rule[1] === 'RUNNING') wo.started_at = t;
  else wo.completed_at = t;
  return wo;
});
route('GET', '/api/mes/results', (db, { q }) =>
  desc(db.results)
    .map((r) => resultOut(db, r))
    .filter((r) => !q.get('work_order_no') || r.work_order_no === q.get('work_order_no'))
    .filter((r) => q.get('erp_synced') === null || String(r.erp_synced) === q.get('erp_synced')),
);
route('POST', '/api/mes/results', (db, { body, t }) => {
  // 수동 실적(적재함 1개) — 서버의 POST /api/mes/results 와 같은 규칙, ERP 입고는 바로 반영
  const wo =
    db.workOrders.find((w) => w.wo_no === body.work_order_no) ??
    fail(404, `작업오더를 찾을 수 없습니다: ${String(body.work_order_no)}`);
  if (wo.status !== 'RUNNING') fail(409, `진행 중인 작업오더가 아닙니다: ${wo.status}`);
  const good = Number(body.good_qty ?? 0);
  const defect = Number(body.defect_qty ?? 0);
  if (good < 0 || defect < 0 || good + defect <= 0)
    fail(422, '양품 또는 불량 수량이 1 이상이어야 합니다.');
  const seqNo = db.results.filter((r) => r.work_order_id === wo.id).length + 1;
  const lotNo = String(body.lot_no || `CR-${wo.wo_no}-${String(seqNo).padStart(3, '0')}`);
  if (db.lots.some((l) => l.lot_no === lotNo)) fail(409, `이미 존재하는 LOT 번호입니다: ${lotNo}`);
  const lot: Lot = {
    id: next(db, 'lot'),
    lot_no: lotNo,
    lot_type: 'CRATE',
    item_id: wo.item_id,
    work_order_id: wo.id,
    qty: good,
    created_at: t,
  };
  db.lots.push(lot);
  const res: Result = {
    id: next(db, 'result'),
    work_order_id: wo.id,
    lot_id: lot.id,
    good_qty: good,
    defect_qty: defect,
    erp_synced: true,
    created_at: t,
  };
  db.results.push(res);
  if (defect) {
    db.quality.push({
      id: next(db, 'quality'),
      work_order_id: wo.id,
      lot_id: lot.id,
      defect_code: String(body.defect_code || 'UNSPECIFIED'),
      qty: defect,
      detail: null,
      ts: t,
    });
  }
  wo.good_qty += good;
  wo.defect_qty += defect;
  if (wo.good_qty >= wo.target_qty) {
    wo.status = 'COMPLETED';
    wo.completed_at = t;
  }
  if (good > 0) {
    postTxn(db, wo.item_id, good, 'RECEIPT', 'production_result', lotNo, t);
    for (const bom of db.boms.filter((x) => x.parent_item_id === wo.item_id)) {
      postTxn(
        db,
        bom.component_item_id,
        -bom.qty_per * good,
        'ISSUE',
        'production_result',
        lotNo,
        t,
        true,
      );
    }
    const plan = db.plans.find((p) => p.work_order_no === wo.wo_no);
    if (plan) {
      plan.produced_qty += good;
      if (wo.status === 'COMPLETED') plan.status = 'COMPLETED';
    }
  }
  return resultOut(db, res);
});
route('POST', '/api/pdm/alerts/{id}/ack', () => fail(404, '알람을 찾을 수 없습니다.'));
route('POST', '/api/mes/results/{id}/sync', (db, { m }) =>
  resultOut(db, byId(db.results, Number(m[0]), '실적')),
);
route('GET', '/api/mes/lots', (db, { q }) =>
  desc(db.lots)
    .filter((l) => !q.get('lot_type') || l.lot_type === q.get('lot_type'))
    .slice(0, limitOf(q, 200)),
);
route('GET', '/api/mes/lots/{lot}/trace', (db, { m }) => {
  const lotNo = decodeURIComponent(m[0] ?? '');
  const lot =
    db.lots.find((l) => l.lot_no === lotNo) ?? fail(404, `LOT 을 찾을 수 없습니다: ${lotNo}`);
  const ancestors: Json[] = [];
  let frontier = [lot.id];
  const visited = new Set(frontier);
  while (frontier.length) {
    const parents = db.genealogy
      .filter(([, c]) => frontier.includes(c))
      .map(([p]) => p)
      .filter((p) => !visited.has(p));
    parents.forEach((p) => visited.add(p));
    for (const p of parents) {
      const pl = byId(db.lots, p, 'LOT');
      ancestors.push({ lot_no: pl.lot_no, lot_type: pl.lot_type, qty: pl.qty, children: [] });
    }
    frontier = parents;
  }
  return { ancestors, lot: lotNode(db, lot, new Set()) };
});
route('GET', '/api/mes/quality', (db, { q }) => desc(db.quality).slice(0, limitOf(q, 200)));
route('POST', '/api/mes/quality', (db, { body, t }) => {
  const wo = body.work_order_no
    ? (db.workOrders.find((w) => w.wo_no === body.work_order_no) ??
      fail(404, `작업오더를 찾을 수 없습니다: ${String(body.work_order_no)}`))
    : null;
  const lot = body.lot_no
    ? (db.lots.find((l) => l.lot_no === body.lot_no) ??
      fail(404, `LOT 을 찾을 수 없습니다: ${String(body.lot_no)}`))
    : null;
  const rec: Quality = {
    id: next(db, 'quality'),
    work_order_id: wo?.id ?? null,
    lot_id: lot?.id ?? null,
    defect_code: String(body.defect_code),
    qty: Number(body.qty ?? 1),
    detail: (body.detail as Json | null) ?? null,
    ts: t,
  };
  db.quality.push(rec);
  return rec;
});
route('GET', '/api/mes/equipment', (db) =>
  [...db.equipment].sort((a, b) => a.code.localeCompare(b.code)),
);
route('GET', '/api/mes/alarms', (db, { q }) =>
  desc(db.alarms)
    .filter(
      (a) => q.get('active') === null || (q.get('active') === 'true') === (a.cleared_at === null),
    )
    .slice(0, limitOf(q, 200)),
);
route('POST', '/api/mes/alarms', (db, { body, t }) => {
  const eq = eqByCode(db, body.equipment_code);
  const a: Alarm = {
    id: next(db, 'alarm'),
    equipment_id: eq.id,
    code: String(body.code),
    severity: String(body.severity),
    message: String(body.message),
    raised_at: t,
    cleared_at: null,
  };
  db.alarms.push(a);
  return a;
});
route('POST', '/api/mes/alarms/{id}/clear', (db, { m, t }) => {
  const a = byId(db.alarms, Number(m[0]), '알람');
  a.cleared_at ??= t;
  return a;
});
route('GET', '/api/mes/maintenance', (db, { q }) =>
  desc(db.maintenance).filter((x) => !q.get('status') || x.status === q.get('status')),
);
route('POST', '/api/mes/maintenance', (db, { body, t }) => {
  const eq = eqByCode(db, body.equipment_code);
  const id = next(db, 'mo');
  const mo: Maint = {
    id,
    mo_no: no('MO', id),
    equipment_id: eq.id,
    status: 'OPEN',
    source: String(body.source ?? 'MANUAL'),
    description: String(body.description),
    created_at: t,
    closed_at: null,
  };
  db.maintenance.push(mo);
  return mo;
});
route('POST', '/api/mes/maintenance/{id}/close', (db, { m, t }) => {
  const mo = byId(db.maintenance, Number(m[0]), '정비 오더');
  mo.status = 'CLOSED';
  mo.closed_at ??= t;
  return mo;
});
route('GET', '/api/mes/oee', (db, { snap, now }) => {
  const k = summary(db, snap, now).kpi as Json;
  const run = (now - db.epoch) / 1000;
  return {
    availability: k.availability,
    performance: k.performance,
    quality: k.quality,
    oee: k.oee,
    run_seconds: round(run),
    planned_seconds: round(run),
    good_pieces: snap.line.counters.good,
    defect_pieces: snap.line.counters.defect,
    window_hours: 8,
  };
});

// --- 예지보전 · 대시보드 · 라인
route('GET', '/api/pdm/alerts', () => []);
route('GET', '/api/pdm/health', (db) =>
  db.equipment
    .filter((e) => ['CONV-01', 'DELTA-01'].includes(e.code))
    .map((e) => ({
      equipment_code: e.code,
      name: e.name,
      level: 'NORMAL',
      health: 0.97,
      anomaly_score: 0.2,
      model: null,
      ts: null,
    })),
);
route('GET', '/api/pdm/llm/status', () => ({ provider: 'rules', model: 'rules-v1', llm: false }));
route('GET', '/api/pdm/llm/advice', () => []);
route('POST', '/api/pdm/llm/advice', () =>
  fail(
    403,
    '정적 데모에는 예지보전 데이터가 쌓이지 않아 정비 권고를 만들 수 없습니다. 로컬 실행(run.bat)에서 사용하세요.',
  ),
);
route('GET', '/api/dashboard/summary', (db, { snap, now }) => summary(db, snap, now));
route('GET', '/api/line/state', (_db, { snap }) => snap);
route('GET', '/api/line/config', () => DEFAULT_LINE_CONFIG);
route('GET', '/api/line/events', (db, { q }) => db.events.slice(0, limitOf(q, 50)));
route('GET', '/api/line/sensors', (_db, { snap }) => snap.sensors);
route('GET', '/api/line/cameras', () => []);
route('POST', '/api/line/commands', () =>
  fail(
    403,
    '정적 데모에서는 라인 명령을 보낼 수 없습니다. 전체 기능은 로컬 실행(run.bat)에서 사용하세요.',
  ),
);

// ---------------------------------------------------------------------------------------------
function load(now: number): Db {
  try {
    const raw = kv.get(DB_KEY);
    if (raw) {
      const db = JSON.parse(raw) as Db;
      if (db.version === 1) return db;
    }
  } catch {
    /* 손상: 새로 만듦 */
  }
  return seed(now);
}

/** 데모 백엔드 요청 처리. 실패는 DemoHttpError(status, 한국어 메시지)로 던집니다. */
export function demoRequest(method: string, url: string, body: unknown, now = Date.now()): unknown {
  const u = new URL(url, 'http://demo.local');
  const db = load(now);
  const snap = reconcile(db, now);
  for (const [m, re, h] of routes) {
    if (m !== method) continue;
    const match = re.exec(u.pathname);
    if (!match) continue;
    const before = JSON.stringify(db);
    try {
      const out = h(db, {
        q: u.searchParams,
        body: (body ?? {}) as Json,
        m: match.slice(1),
        t: iso(now),
        snap,
        now,
      });
      kv.set(DB_KEY, JSON.stringify(db));
      return out;
    } catch (e) {
      // 실패한 요청은 되돌림(서버의 트랜잭션 롤백과 같음). 라인 반영분은 다시 계산되므로 유지 불필요
      kv.set(DB_KEY, before);
      throw e;
    }
  }
  kv.set(DB_KEY, JSON.stringify(db));
  return fail(404, `데모에 없는 API 입니다: ${method} ${u.pathname}`);
}

/** 데모 데이터를 처음 상태로 되돌립니다(라인 시작 시각 포함). */
export function resetDemo(): void {
  kv.remove(DB_KEY);
  kv.remove('factory.demo.epoch.v1');
}
