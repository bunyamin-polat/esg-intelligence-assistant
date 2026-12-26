/** The mark of a value a check flagged, its warnings on hover; nothing for a value without any. */
export function Flagged({ warnings = [] }: { warnings?: string[] }) {
  if (warnings.length === 0) return null
  const text = warnings.join('; ')
  return (
    <sup className="flagged" role="img" aria-label={`Warning: ${text}`} title={text}>
      ⚠
    </sup>
  )
}
