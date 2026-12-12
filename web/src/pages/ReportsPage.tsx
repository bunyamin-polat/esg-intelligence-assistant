import { Link } from 'react-router'
import { api } from '../api'
import { day, yearLabel } from '../lib/format'
import { useApi } from '../lib/useApi'

/** Every report in the catalogue, with what the pipeline has produced for it. */
export function ReportsPage() {
  const reports = useApi(api.reports, 'reports')
  if (reports.state === 'loading') return <p className="loading">Loading the catalogue…</p>
  if (reports.state === 'error') return <p className="error">{reports.message}</p>
  const processed = reports.data.filter((r) => r.kpis > 0).length
  return (
    <main className="page">
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 16, flexWrap: 'wrap' }}>
        <h1 style={{ fontSize: 26, fontWeight: 600 }}>Reports</h1>
        <span className="muted">
          {processed} of {reports.data.length} processed
        </span>
      </div>
      <div className="scroll">
        <table className="table">
          <thead>
            <tr>
              <th scope="col" style={{ width: '14%' }}>Company</th>
              <th scope="col" style={{ width: '30%' }}>Report</th>
              <th scope="col" style={{ width: '24%' }}>Period</th>
              <th scope="col" style={{ width: '10%' }}>Covers</th>
              <th scope="col" style={{ width: '22%' }}>Processed</th>
            </tr>
          </thead>
          <tbody>
            {reports.data.map((r) => (
              <tr key={r.doc_id}>
                <th scope="row" style={{ fontWeight: 500 }}>{r.company_name}</th>
                <td>
                  {r.kpis > 0 ? <Link to={`/reports/${r.doc_id}`}>{r.report_title}</Link> : r.report_title}
                </td>
                <td>
                  {yearLabel(r.fiscal_year, r.calendar_year)} · {day(r.period_start)} – {day(r.period_end)}
                </td>
                <td>
                  <span style={{ display: 'inline-flex', gap: 4 }}>
                    {r.coverage.map((c) => (
                      <span key={c} className={`esg ${c}`}>{c}</span>
                    ))}
                  </span>
                </td>
                <td className="muted">
                  {r.kpis > 0
                    ? `${r.kpis} KPIs · ${r.entities} entities${r.has_summary ? ' · summary' : ''}`
                    : 'In the catalogue, not processed yet'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  )
}
