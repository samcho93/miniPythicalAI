import { beforeEach, describe, expect, it } from 'vitest';
import { demoRequest, DemoHttpError, resetDemo } from './backend';
import { demoLine, resetDemoLine } from './line';

type Row = Record<string, unknown>;
const first = <T>(rows: T[]): T => {
  const r = rows[0];
  if (r === undefined) throw new Error('빈 목록');
  return r;
};
const T0 = Date.UTC(2026, 10, 21, 0, 0, 0);
const at = (s: number) => T0 + s * 1000;
const get = (path: string, s: number) => demoRequest('GET', path, undefined, at(s)) as Row[] & Row;
const post = (path: string, body: unknown, s: number) =>
  demoRequest('POST', path, body, at(s)) as Row;

describe('정적 데모 백엔드', () => {
  beforeEach(() => {
    resetDemo();
    resetDemoLine();
  });

  it('시드: 진행 중 작업오더와 기준정보가 있다', () => {
    const wos = get('/api/mes/work-orders', 0);
    expect(wos).toHaveLength(1);
    expect(first(wos).status).toBe('RUNNING');
    expect(get('/api/erp/items', 0).map((i) => i.code)).toEqual(['FG-BOX4', 'PK-BOX', 'WP-RECT']);
    expect(get('/api/erp/orders', 0)).toHaveLength(2);
  });

  it('라인이 돌면 적재함 출고 → MES 실적 · LOT · ERP 입고 · 출고 확정', () => {
    get('/api/dashboard/summary', 0);
    const s = 260; // 적재함 2개 이상 출고되는 시간
    expect(demoLine(at(s)).line.cratesShipped).toBeGreaterThanOrEqual(2);
    const results = get('/api/mes/results', s);
    expect(results.length).toBeGreaterThanOrEqual(2);
    expect(results.every((r) => r.erp_synced)).toBe(true);

    const trace = get(`/api/mes/lots/${String(first(results).lot_no)}/trace`, s);
    const lot = trace.lot as Row & { children: (Row & { children: Row[] })[] };
    expect(lot.lot_type).toBe('CRATE');
    expect(lot.children).toHaveLength(5);
    expect(first(lot.children).children).toHaveLength(4);

    const wo = first(get('/api/mes/work-orders', s));
    expect(wo.status).toBe('COMPLETED');
    expect(wo.good_qty).toBe(10);
    const order = get('/api/erp/orders', s).find((o) => o.order_no === 'SO-DEMO-001');
    expect(order?.status).toBe('SHIPPED');
    const stock = Object.fromEntries(
      get('/api/erp/inventory', s).map((i) => [i.item_code, i.qty_on_hand]),
    );
    expect(stock['FG-BOX4']).toBe(0);
    expect(stock['WP-RECT']).toBe(2000 - 40);
    const dash = get('/api/dashboard/summary', s);
    expect((dash.kpi as Row).produced_boxes).toBe(10);
    expect((dash.logistics as Row).shipments_confirmed).toBe(2);
  });

  it('작업오더가 없으면 보류했다가, 화면에서 계획을 MES 로 전송하면 반영', () => {
    get('/api/dashboard/summary', 0);
    const s1 = 400;
    const pendingResults = get('/api/mes/results', s1).length;
    expect(pendingResults).toBe(2); // 첫 오더(10박스) 완료 후에는 보류
    const o2 = get('/api/erp/orders', s1).find((o) => o.order_no === 'SO-DEMO-002') as Row & {
      lines: Row[];
    };
    const plan = post('/api/erp/plans', { sales_order_line_id: first(o2.lines).id }, s1);
    expect(plan.planned_qty).toBe(20);
    post(`/api/erp/plans/${String(plan.id)}/release`, undefined, s1);
    const lineId = first(o2.lines).id;
    const after = get('/api/mes/results', s1 + 1);
    expect(after.length).toBeGreaterThan(pendingResults);
    // 보류됐던 적재함이 새 작업오더로 들어가 SO-DEMO-002 출고가 생김
    const shipped = get('/api/erp/shipments', s1 + 1).filter((x) =>
      (x.lines as Row[]).some((l) => l.sales_order_line_id === lineId),
    );
    expect(shipped.length).toBeGreaterThan(0);
  });

  it('수동 실적 등록: 실적 · 불량 기록 · ERP 입고', () => {
    const wo = first(get('/api/mes/work-orders', 0));
    const r = post(
      '/api/mes/results',
      { work_order_no: wo.wo_no, good_qty: 3, defect_qty: 1, defect_code: 'DENT' },
      1,
    );
    expect(r.lot_no).toBe(`CR-${String(wo.wo_no)}-001`);
    expect(first(get('/api/mes/quality', 1)).defect_code).toBe('DENT');
    const fg = get('/api/erp/inventory', 1).find((i) => i.item_code === 'FG-BOX4');
    expect(fg?.qty_on_hand).toBe(3);
  });

  it('검증 오류는 서버와 같은 상태 코드로 거부하고 데이터를 되돌린다', () => {
    expect(() =>
      post('/api/erp/items', { code: 'WP-RECT', name: 'x', item_type: 'RAW' }, 0),
    ).toThrow(DemoHttpError);
    try {
      post('/api/erp/inventory/adjustments', { item_code: 'PK-BOX', qty: -99999 }, 0);
    } catch (e) {
      expect((e as DemoHttpError).status).toBe(409);
    }
    const pk = get('/api/erp/inventory', 0).find((i) => i.item_code === 'PK-BOX');
    expect(pk?.qty_on_hand).toBe(500);
    expect(() => post('/api/line/commands', { command: 'start', confirm: true }, 0)).toThrow(
      /정적 데모/,
    );
  });

  it('같은 시작 시각이면 다른 화면(iframe)에서 계산해도 라인 상태가 같다', () => {
    const a = demoLine(at(123)).line.snapshot();
    resetDemoLine(); // 다른 페이지 = 새 모듈 상태, 같은 저장소 시작 시각
    const b = demoLine(at(123)).line.snapshot();
    expect(b.line.counters).toEqual(a.line.counters);
    expect(b.workpieces.map((w) => [w.id, w.x])).toEqual(a.workpieces.map((w) => [w.id, w.x]));
  });
});
