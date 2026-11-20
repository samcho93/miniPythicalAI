import { useState } from 'react';
import { appUrl, DEMO } from '../lib/demo';

// 각 셀은 독립 iframe(?embed=1). 개별 페이지에 만든 기능이 그대로 반영됩니다.
const CELLS = [
  { id: 'dashboard', title: '대시보드', src: '/dashboard?embed=1' },
  { id: 'line', title: '미니공장 라인 (3D)', src: '/line?embed=1&quality=low' },
  { id: 'erp', title: 'ERP', src: '/erp?embed=1' },
  { id: 'mes', title: 'MES', src: '/mes?embed=1' },
];

export function AllPage() {
  const [zoomed, setZoomed] = useState<string | null>(null);
  // 목(mock) 모드로 열면 라인 셀에도 전달합니다(백엔드 없이 확인할 때).
  const mock = DEMO || new URLSearchParams(window.location.search).get('mock') === '1';
  return (
    <div className={zoomed ? 'all-grid zoomed' : 'all-grid'}>
      {CELLS.map((c) => (
        <section
          key={c.id}
          className={zoomed && zoomed !== c.id ? 'all-cell hidden' : 'all-cell'}
          data-cell={c.id}
        >
          <button
            type="button"
            className="all-title"
            aria-pressed={zoomed === c.id}
            onClick={() => setZoomed(zoomed === c.id ? null : c.id)}
          >
            <span>{c.title}</span>
            <span aria-hidden="true">{zoomed === c.id ? '⤡ 4분할로' : '⤢ 확대'}</span>
          </button>
          <iframe
            title={c.title}
            src={appUrl(c.id === 'line' && mock ? `${c.src}&mock=1` : c.src)}
          />
        </section>
      ))}
    </div>
  );
}
