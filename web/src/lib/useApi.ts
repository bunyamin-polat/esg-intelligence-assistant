import { useEffect, useState } from 'react'

export type Loaded<T> =
  | { state: 'loading' }
  | { state: 'error'; message: string }
  | { state: 'ready'; data: T }

/** The result of an API call, loaded again when `key` changes. Until the call for the current
 * key returns, the result is loading, or with `keep` the last result that was ready. */
export function useApi<T>(call: () => Promise<T>, key: string, keep = false): Loaded<T> {
  const [result, setResult] = useState<{ key: string; value: Loaded<T> } | null>(null)
  useEffect(() => {
    let live = true
    call()
      .then((data) => live && setResult({ key, value: { state: 'ready', data } }))
      .catch((e: Error) => live && setResult({ key, value: { state: 'error', message: e.message } }))
    return () => {
      live = false
    }
  }, [key]) // eslint-disable-line react-hooks/exhaustive-deps -- the key names the call
  if (result && (result.key === key || (keep && result.value.state === 'ready'))) return result.value
  return { state: 'loading' }
}
