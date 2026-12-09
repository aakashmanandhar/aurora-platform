import { Clock } from 'lucide-react'
import { useHealth } from '../lib/api'
import { formatDate } from '../lib/format'

/** Says plainly when the daily update is late, so old figures are never presented as current. */
export function StaleNotice() {
  const health = useHealth()
  if (health.data?.status !== 'stale') return null

  const days = Math.floor(health.data.age_hours / 24)
  const updated = formatDate(health.data.exported_at.slice(0, 10))

  return (
    <div
      role="status"
      className="flex items-start gap-3 rounded-2xl bg-amber-50 px-5 py-4 text-sm text-amber-950 ring-1 ring-amber-200"
    >
      <Clock className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
      <p className="text-pretty">
        <span className="font-semibold">The daily update is running late.</span> These figures were last refreshed on{' '}
        {updated}
        {days >= 2 ? `, ${days} days ago` : ''}, so recent days and the forecast are older than usual.
      </p>
    </div>
  )
}
