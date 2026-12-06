/// <reference types="jest" />

import { renderHook, act } from '@testing-library/react-native';

describe('Test harness smoke test', () => {
  it('proves Jest executes and async renderHook returns usable result.current', async () => {
    const { result } = await renderHook(() => ({ counter: 0 }));

    expect(result.current.counter).toBe(0);

    await act(async () => {
      result.current.counter = 42;
    });

    expect(result.current.counter).toBe(42);
  });
});
