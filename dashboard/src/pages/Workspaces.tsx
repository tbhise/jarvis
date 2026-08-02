import { CatalogPage } from '../components/CatalogPage'

export function Workspaces() {
  return (
    <CatalogPage
      kind="workspaces"
      title="Workspaces"
      description="Groups of projects and applications started with one phrase."
      fields={[
        { key: 'projects', label: 'Projects', placeholder: 'backend, frontend', list: true },
        { key: 'applications', label: 'Applications', placeholder: 'chrome', list: true },
        { key: 'speak', label: 'Spoken start message' },
        { key: 'done_message', label: 'Spoken done message' },
        { key: 'display', label: 'Display name' },
      ]}
    />
  )
}
