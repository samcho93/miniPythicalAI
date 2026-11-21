// 데모 상태 저장소: 브라우저에서는 localStorage(탭 · iframe 간 공유), 그 밖(테스트 · 저장 불가)에서는 메모리.
const memory = new Map<string, string>();

function store(): Storage | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null;
  }
}

export const kv = {
  get(key: string): string | null {
    try {
      const s = store();
      return s ? s.getItem(key) : (memory.get(key) ?? null);
    } catch {
      return memory.get(key) ?? null;
    }
  },
  set(key: string, value: string): void {
    memory.set(key, value);
    try {
      store()?.setItem(key, value);
    } catch {
      /* 용량 초과 · 차단: 메모리에만 둡니다 */
    }
  },
  remove(key: string): void {
    memory.delete(key);
    try {
      store()?.removeItem(key);
    } catch {
      /* 무시 */
    }
  },
};
