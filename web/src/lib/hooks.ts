import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { errorMessage } from './api';
import { DEMO } from './demo';

/** `?embed=1` 이면 내비게이션·헤더를 숨깁니다(2분할 화면 /site · /ops 의 iframe 용). */
export function useEmbed(): boolean {
  const [params] = useSearchParams();
  return params.get('embed') === '1';
}

export function useFlag(name: string, value = '1'): boolean {
  const [params] = useSearchParams();
  if (name === 'mock' && DEMO) return true; // 정적 데모 빌드는 항상 목 모드
  return params.get(name) === value;
}

type Theme = 'light' | 'dark';
const THEME_KEY = 'factory.theme';

function initialTheme(): Theme {
  try {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === 'light' || saved === 'dark') return saved;
  } catch {
    /* 무시 */
  }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function useTheme(): [Theme, () => void] {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  const toggle = useCallback(() => {
    setTheme((t) => {
      const next = t === 'dark' ? 'light' : 'dark';
      try {
        localStorage.setItem(THEME_KEY, next);
      } catch {
        /* 무시 */
      }
      return next;
    });
  }, []);
  return [theme, toggle];
}

/** 변경 요청 공통: 성공 시 관련 조회를 다시 불러오고, 실패 메시지를 돌려줍니다. */
export function useAction<TArgs, TResult>(
  fn: (args: TArgs) => Promise<TResult>,
  invalidate: string[] = [],
  onDone?: (result: TResult) => void,
) {
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: fn,
    onSuccess: (result) => {
      for (const key of invalidate) void qc.invalidateQueries({ queryKey: [key] });
      onDone?.(result);
    },
  });
  return {
    run: (args: TArgs) => m.mutate(args),
    pending: m.isPending,
    error: m.isError ? errorMessage(m.error) : null,
    reset: m.reset,
  };
}

export function usePageVisible(): boolean {
  const [visible, setVisible] = useState(() => document.visibilityState !== 'hidden');
  useEffect(() => {
    const on = () => setVisible(document.visibilityState !== 'hidden');
    document.addEventListener('visibilitychange', on);
    return () => document.removeEventListener('visibilitychange', on);
  }, []);
  return visible;
}
