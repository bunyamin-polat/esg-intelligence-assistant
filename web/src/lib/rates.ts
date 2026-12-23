import { useEffect, useState } from 'react'
import { api, type Rates } from '../api'
import { RATES } from './format'

let asked: Promise<Rates | null> | null = null

/** The build rates measured on the reports built, asked once per page load; the app's own
 * figures until the API answers, or when too few reports are built to measure them. */
export function useRates(): Rates {
  const [rates, setRates] = useState<Rates>(RATES)
  useEffect(() => {
    let live = true
    asked ??= api.estimates().catch(() => null)
    asked.then((measured) => {
      if (live && measured && Array.isArray(measured.seconds_per_page)) setRates(measured)
    })
    return () => {
      live = false
    }
  }, [])
  return rates
}

/** Forget the rates asked, so the next page asks again (tests, and after a build). */
export function forgetRates(): void {
  asked = null
}
