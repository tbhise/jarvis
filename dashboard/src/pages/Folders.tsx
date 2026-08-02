import { CatalogPage } from '../components/CatalogPage'

export function Folders() {
  return (
    <CatalogPage
      kind="folders"
      title="Folders"
      description="Shortcut folders such as Downloads or Documents."
      fields={[
        { key: 'path', label: 'Path', placeholder: '%USERPROFILE%\\Downloads', required: true },
        { key: 'display', label: 'Display name', placeholder: 'Downloads' },
      ]}
    />
  )
}
