import { HashRouter, Routes, Route } from 'react-router-dom'
import { Layout } from './components/Layout'
import { Home } from './pages/Home'
import { Assistant } from './pages/Assistant'
import { Projects } from './pages/Projects'
import { Applications } from './pages/Applications'
import { Folders } from './pages/Folders'
import { Commands } from './pages/Commands'
import { Websites } from './pages/Websites'
import { Workspaces } from './pages/Workspaces'
import { Reminders } from './pages/Reminders'
import { History } from './pages/History'
import { Memory } from './pages/Memory'
import { Learning } from './pages/Learning'
import { Diagnostics } from './pages/Diagnostics'
import { Settings } from './pages/Settings'
import { Overlay } from './pages/Overlay'

// HashRouter: the dashboard is served from a bundled static root (or
// file://) with no server-side routing, so path-based history would 404 on
// refresh - the hash never round-trips through the server at all.
export default function App() {
  return (
    <HashRouter>
      <Routes>
        {/* No Layout: the floating overlay is its own chrome-less window
            (see desktop/window.py::create_overlay_window), not a dashboard
            page. */}
        <Route path="overlay" element={<Overlay />} />
        <Route element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="assistant" element={<Assistant />} />
          <Route path="projects" element={<Projects />} />
          <Route path="applications" element={<Applications />} />
          <Route path="folders" element={<Folders />} />
          <Route path="commands" element={<Commands />} />
          <Route path="websites" element={<Websites />} />
          <Route path="workspaces" element={<Workspaces />} />
          <Route path="reminders" element={<Reminders />} />
          <Route path="history" element={<History />} />
          <Route path="memory" element={<Memory />} />
          <Route path="learning" element={<Learning />} />
          <Route path="diagnostics" element={<Diagnostics />} />
          <Route path="settings" element={<Settings />} />
        </Route>
      </Routes>
    </HashRouter>
  )
}
