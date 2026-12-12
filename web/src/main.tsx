import '@fontsource/ibm-plex-sans/400.css'
import '@fontsource/ibm-plex-sans/500.css'
import '@fontsource/ibm-plex-sans/600.css'
import '@fontsource/ibm-plex-mono/400.css'
import '@fontsource/ibm-plex-mono/500.css'
import './styles.css'

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { Layout } from './components/Layout'
import { ComparePage } from './pages/ComparePage'
import { Planned } from './pages/Planned'
import { ReportPage } from './pages/ReportPage'
import { ReportsPage } from './pages/ReportsPage'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route index element={<Navigate to="/reports" replace />} />
          <Route path="reports" element={<ReportsPage />} />
          <Route path="reports/:docId" element={<ReportPage />} />
          <Route path="compare" element={<ComparePage />} />
          <Route path="ask" element={<Planned title="Ask" step="step 4" />} />
        </Route>
      </Routes>
    </BrowserRouter>
  </StrictMode>,
)
